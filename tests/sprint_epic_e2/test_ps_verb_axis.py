"""ADR-072 named enforcer for the PowerShell write-verb enumeration.

The set in shell_ps_verbs.py stands for a CLASS ("PowerShell cmdlets that write
to a filesystem location"). An enumeration cannot see its own absences, so the
enforcer DERIVES the roster from the live shell at test time and fails in BOTH
directions. Skipping on a non-Windows host is honest, not a loophole: the
alternative -- a frozen snapshot compared against itself -- is the defect.
"""
import shutil
import subprocess

import pytest

from server.engine_rebuild.confinement.shell_ps_verbs import (
    ps_delete_cmdlets, ps_write_cmdlets,
)

_PS = shutil.which("pwsh") or shutil.which("powershell")

# SKIP-vs-FAIL IS A DECISION, AND IT GOES THE OTHER WAY FROM ITS SIBLING.
# The phantom-argument enforcer chose FAIL on the same question two weeks ago
# ("the oracle reached only 0 of 16 declared verbs, so a green run here would be
# the appearance of coverage"). This one SKIPS, deliberately, because the two
# situations differ: that enforcer's oracle was per-verb `--help`, available on
# any host with coreutils; this one needs PowerShell itself, which a Linux CI box
# genuinely does not have, so FAIL would make the suite permanently red there for
# a reason unrelated to the code.
#
# THE COST IS REAL AND IS NOT HIDDEN: on a host without PowerShell this ADR-072
# guard reports GREEN BY ABSENCE. That is why the handback contract requires the
# worker to state whether it RAN or SKIPPED, and why a seal on a skipped run is
# not evidence the roster is current. If this project later gains a Windows CI
# leg, revisit and flip to FAIL.
requires_powershell = pytest.mark.skipif(
    _PS is None, reason="no PowerShell on this host; the verb axis cannot be re-derived here"
)

#: THE VERB LIST IS THE THIRD ENUMERATION, and it gates BOTH the roster and the
#: enforcer -- so a write-ish verb missing here is invisible to both. The last
#: five entries are NOT decoration: measured 2026-08-04, omitting them hid
#: `Tee-Object -FilePath` (and `tee` is already in `_SHELL_WRITE_VERBS` on the
#: BASH side, so the same action was mapped for one shell and missed for the
#: other -- the ADR-073 class this slice serves), plus `Protect-CmsMessage`,
#: `Unprotect-CmsMessage`, `Unblock-File` and `Trace-Command -FilePath`.
#: Re-measured at authoring time: without them
#: `test_no_pathtaking_in_scope_cmdlet_has_an_unclassified_verb` fails with
#: exactly ['protect', 'tee', 'trace', 'unblock', 'unprotect'].
_WRITEISH = ("add", "clear", "copy", "move", "new", "remove", "rename", "set",
             "export", "import", "out", "write", "save", "install", "update",
             "backup", "restore",
             "tee", "protect", "unprotect", "unblock", "trace")
_PATHPARAMS = ("path", "literalpath", "filepath", "destination", "pspath")
#: The scope axis (Task 1 Step 4b). Module, not parameter shape -- the
#: Path+LiteralPath hypothesis was falsified by New-Item (Path only, yet the
#: canonical filesystem write) and Set-Location (both, yet it is cd).
_IN_SCOPE_MODULES = ("microsoft.powershell.management",
                     "microsoft.powershell.utility",
                     "microsoft.powershell.security")


def _derive_pathful_write_cmdlets() -> set[str]:
    """Re-derive the roster from the live shell, BY NAME.

    By name, deliberately: a bulk `Get-Command` sweep returns degraded
    CmdletInfo whose .Parameters holds a single null-keyed entry, so a sweep
    would under-report and the test would pass vacuously.
    """
    script = (
        "$W=@('" + "','".join(_WRITEISH) + "');"
        "$P=@('" + "','".join(_PATHPARAMS) + "');"
        "$M=@('" + "','".join(_IN_SCOPE_MODULES) + "');"
        "foreach($n in (Get-Command -CommandType Cmdlet | ForEach-Object {$_.Name} | Sort-Object -Unique)){"
        "  if($n -match '^([A-Za-z]+)-'){$v=$Matches[1].ToLower()}else{continue};"
        "  if($W -notcontains $v){continue};"
        "  $r=Get-Command $n -ErrorAction SilentlyContinue; if(-not $r){continue};"
        "  if($M -notcontains \"$($r.ModuleName)\".ToLower()){continue};"
        "  $k=@(); try{$k=@($r.Parameters.Keys|ForEach-Object{\"$_\".ToLower()})}catch{};"
        "  if($k.Count -eq 0){continue};"
        "  if(@($k|Where-Object{$P -contains $_}).Count){$n.ToLower()}}"
    )
    out = subprocess.run([_PS, "-NoProfile", "-Command", script],
                         capture_output=True, text=True, timeout=180)
    return {ln.strip() for ln in out.stdout.splitlines() if ln.strip()}


@requires_powershell
def test_the_derivation_harness_is_not_broken():
    """KNOWN-POSITIVE CONTROL, and it runs FIRST.

    A zero from a broken probe is indistinguishable from a real absence, and
    this exact harness produced 19/701 where the truth was 89/281 during design.
    If the control fails, every assertion below is meaningless.
    """
    derived = _derive_pathful_write_cmdlets()
    for known in ("set-content", "add-content", "new-item", "copy-item",
                  "remove-item", "rename-item", "out-file", "export-csv"):
        assert known in derived, (
            f"HARNESS BROKEN: {known!r} missing from the derived roster "
            f"({len(derived)} entries). Fix the derivation before trusting this suite."
        )


@requires_powershell
def test_every_in_scope_module_has_a_control():
    """THE SCOPE TUPLE IS ITSELF AN ENUMERATION, so it gets its own property.

    The F1 fix moved the gaming vector rather than closing it: with a
    per-cmdlet exemption list, greening a red parity test cost one entry; with
    a module tuple, it costs one DELETION -- and removing a module shrinks
    `derived`, greens the test, and hides every cmdlet in that module at once.

    Dropping Management or Utility aborts the known-positive control above.
    Dropping SECURITY tripped nothing, because no control lived there -- and
    Security holds `Set-Acl`, the PowerShell sibling of `chmod`.

    Asserting the PROPERTY rather than adding one control cmdlet: the modules
    the controls span must EQUAL the declared scope. A fourth module added
    without a control now fails loudly.
    """
    controls = ("set-content", "add-content", "new-item", "copy-item",
                "remove-item", "rename-item", "out-file", "export-csv",
                "set-acl")          # <- Security's control; the property is what requires it
    script = "".join(
        f"$c=Get-Command '{c}' -ErrorAction SilentlyContinue; if($c){{\"$($c.ModuleName)\".ToLower()}};"
        for c in controls
    )
    out = subprocess.run([_PS, "-NoProfile", "-Command", script],
                         capture_output=True, text=True, timeout=120)
    spanned = {ln.strip() for ln in out.stdout.splitlines() if ln.strip()}
    assert spanned == set(_IN_SCOPE_MODULES), (
        f"controls span {sorted(spanned)} but the declared scope is "
        f"{sorted(_IN_SCOPE_MODULES)}. Every in-scope module needs a control, or "
        "deleting that module silently greens the parity tests below."
    )


@requires_powershell
def test_no_pathtaking_in_scope_cmdlet_has_an_unclassified_verb():
    """THE THIRD ENUMERATION, and the one that hides its own absences.

    `_WRITEISH` gates the roster AND this enforcer, so a write-ish verb missing
    from it is invisible to both -- the roster never sees the cmdlet, and the
    parity test never looks for it. Measured 2026-08-04, that blind spot held
    real writes:

        Tee-Object -FilePath     verb=tee        <- "tee" IS in _SHELL_WRITE_VERBS
                                                    on the BASH side: the same
                                                    action mapped for one shell
                                                    and missed for the other,
                                                    which is the ADR-073 class
        Protect-CmsMessage       verb=protect    writes -- but to -OutFile,
                                                    NOT to the -Path it reads
        Unprotect-CmsMessage     verb=unprotect  DOES NOT WRITE A FILE. Emits
                                                    System.String to the
                                                    pipeline; excluded below.
                                                    (An earlier draft of this
                                                    docstring said "writes
                                                    decrypted output" -- FALSE,
                                                    falsified by the implementer
                                                    and confirmed by the Planner
                                                    ruling. Corrected here rather
                                                    than only at the exclusion
                                                    entry, because a file holding
                                                    both a claim and its
                                                    correction lets the claim
                                                    scan as coherent.)
        Unblock-File             verb=unblock    modifies the file
        Trace-Command -FilePath  verb=trace      writes a trace file

    This surfaces them. Verbs that genuinely do not write are dispositioned in
    the frozenset below, WITH their reason; anything else fails. Absence is what
    an enumeration cannot see, so it is made visible here rather than trusted.
    """
    #: Path-taking, in-scope, and genuinely a READ. Plan-supplied and CLOSED --
    #: extending it is the same self-service defect F1 closed. Enumerated, not
    #: sampled: get (Get-Acl, Get-AuthenticodeSignature, Get-ChildItem,
    #: Get-CmsMessage, Get-Content, Get-Item, Get-ItemProperty,
    #: Get-ItemPropertyValue, Get-PfxCertificate), test (Test-FileCatalog,
    #: Test-Path), select (Select-String, Select-Xml), convert (Convert-Path),
    #: join (Join-Path), split (Split-Path), resolve (Resolve-Path),
    #: push (Push-Location). Not one writes.
    _NON_WRITING_VERBS = frozenset({
        "get", "test", "resolve", "split", "join", "convert", "select", "push",
    })
    #: EXECUTION -- neither a write nor a read, and it gets its own name so it
    #: cannot be laundered through a list called NON_WRITING.
    #:
    #: `Start-Process -FilePath <exe>` launches a process; `Invoke-Item <path>`
    #: opens a file with its default handler. Filing a PROCESS LAUNCHER under
    #: "non-writing" is LITERALLY TRUE and reads to the next maintainer as
    #: harmless -- the sec.11 label-names-a-mechanism class, where the label
    #: passes every overclaim gate by being accurate while carrying a safety
    #: implication the code never made.
    #:
    #: MEASURED 2026-08-04, and it is why this list is a NAME rather than a
    #: pointer to existing coverage: `spawn_argv` is set for EVERY PowerShell
    #: command -- 8 of 8 probed, including `Get-Date` -- so MARKER_SPAWN
    #: (a3_band.py:100-102) fires on all of them and DISTINGUISHES NOTHING on
    #: this route. "Execution already feeds the spawn axis" is true of the field
    #: and useless as a signal. **The execution axis is OUT OF THIS SLICE'S
    #: SCOPE and is named here so it is not mistaken for covered.**
    _EXECUTING_VERBS = frozenset({"invoke", "start"})
    script = (
        "$P=@('" + "','".join(_PATHPARAMS) + "');"
        "$M=@('" + "','".join(_IN_SCOPE_MODULES) + "');"
        "foreach($n in (Get-Command -CommandType Cmdlet | ForEach-Object {$_.Name} | Sort-Object -Unique)){"
        "  if($n -match '^([A-Za-z]+)-'){$v=$Matches[1].ToLower()}else{continue};"
        "  $r=Get-Command $n -ErrorAction SilentlyContinue; if(-not $r){continue};"
        "  if($M -notcontains \"$($r.ModuleName)\".ToLower()){continue};"
        "  $k=@(); try{$k=@($r.Parameters.Keys|ForEach-Object{\"$_\".ToLower()})}catch{};"
        "  if($k.Count -eq 0){continue};"
        "  if(@($k|Where-Object{$P -contains $_}).Count){\"$v`t$($n.ToLower())\"}}"
    )
    out = subprocess.run([_PS, "-NoProfile", "-Command", script],
                         capture_output=True, text=True, timeout=180)
    unclassified = sorted({
        ln.split("\t", 1)[0] for ln in out.stdout.splitlines() if "\t" in ln
    } - set(_WRITEISH) - _NON_WRITING_VERBS - _EXECUTING_VERBS)
    assert not unclassified, (
        "path-taking in-scope cmdlets carry verbs classified as NONE of write-ish, "
        f"read, or executing: {unclassified}. Each is invisible to the roster AND to "
        "the parity tests. Disposition them in the plan, not here -- and if one is "
        "an EXECUTION verb, it goes in _EXECUTING_VERBS, never in _NON_WRITING_VERBS."
    )


@requires_powershell
def test_every_declared_ps_write_cmdlet_still_takes_a_path_parameter():
    """Direction 1: nothing in our set has stopped naming a location."""
    derived = _derive_pathful_write_cmdlets()
    declared = ps_write_cmdlets() | ps_delete_cmdlets()
    stale = sorted(declared - derived)
    assert not stale, (
        "declared write/delete cmdlets that the live shell no longer reports "
        f"as path-taking: {stale}"
    )


@requires_powershell
def test_no_pathful_write_cmdlet_is_silently_absent():
    """Direction 2 -- THE ONE AN ENUMERATION CANNOT SEE FOR ITSELF.

    A cmdlet the shell reports as write-ish AND path-taking, that we do not
    classify, is a SILENT BYPASS: it emits no effect, so the floor never sees
    its target. Deliberate exclusions are listed here WITH their reason, so an
    exclusion is a decision on the record rather than an omission.
    """
    derived = _derive_pathful_write_cmdlets()
    declared = ps_write_cmdlets() | ps_delete_cmdlets()
    # PLAN-SUPPLIED and CLOSED. The executor may NOT extend this to green a
    # failing run -- an exemption list written by the party the enforcer
    # constrains is not an enforcer, and adding an entry is the fastest route
    # to green. A path-taking in-scope cmdlet that is neither declared nor
    # listed here is a BLOCKING handback item; leave this test RED.
    _PLAN_SUPPLIED_EXCLUSIONS = frozenset({
        "set-location",     # navigation (cd); takes a path, writes nothing
        "set-clipboard",    # clipboard target, not a file
        "add-type",         # compiles source; -Path is an input
        "remove-typedata",  # in-memory type table, not a file
        "set-tracesource",  # -FilePath is a log sink; out of scope
        "remove-wmiobject", # WMI object, not a path
        "set-wmiinstance",  # WMI instance, not a path
        # PLANNER RULING 2026-08-04, on the implementer's BLOCKING handback item.
        # These four carry a write-ish VERB and READ their -Path. Re-derived by a
        # second seat rather than inherited: none declares an output-file
        # parameter -- only `OutVariable`, which is a COMMON parameter present on
        # Set-Content and Export-Csv too, so it discriminates nothing. Declaring
        # them WRITE would fabricate a write target from a read source, which is
        # the exact defect this slice removes. Same class as `add-type` above;
        # the plan simply did not enumerate `import`'s members.
        "import-alias",     # reads -Path, emits AliasInfo to the pipeline
        "import-clixml",    # reads -Path, emits objects to the pipeline
        "import-csv",       # reads -Path, emits objects to the pipeline
        "unprotect-cmsmessage",  # reads -Path, emits String to the pipeline;
                                 # the plan's "writes decrypted output" was wrong
    })
    # NOT excluded, and deliberately so -- see the ruling in the plan's Task 1:
    # `new-filecatalog` and `protect-cmsmessage` DO write, to `-CatalogFilePath`
    # and `-OutFile`, which are outside `_PATHPARAMS`. They are a WRONG-PARAMETER
    # capture, not a non-writer. Folding them in here would have recorded a
    # writer as a non-writer -- the §11 label-names-a-mechanism class.
    # THEY DO NOT FAIL SAFE, and an earlier revision of this comment claimed they
    # did: the input is over-attributed (a harmless refusal) but the real
    # destination is INVISIBLE, so a write into a protected location is not
    # refused -- measured against a system path with a `-Path` control that IS
    # caught. Pinned, with the full measurement, at
    # test_ps_parameter_roles.py::test_inverted_path_cmdlets_attribute_the_write_to_their_INPUT_KNOWN_GAP.
    # PRE-EXISTING (`f800b3be~1` has zero occurrences): this slice neither
    # opened it nor closes it.
    missing = sorted(derived - declared - _PLAN_SUPPLIED_EXCLUSIONS)
    assert not missing, (
        "path-taking write cmdlets the shell knows and we do NOT classify "
        f"(each emits no effect, so the floor is blind to its target): {missing}. "
        "DO NOT add these to the exclusion set -- report them in the handback."
    )
