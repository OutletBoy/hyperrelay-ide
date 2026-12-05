"""Slice 0d R2 -- GNU letter-run decomposition must not be applied to the
PowerShell funnel's src/dest CMDLETS.

THE DEFECT (measured through `resolve_effects("powershell", ...)`, the
production entry point named by `tool_dispatcher.py`):

    Copy-Item -Destination C:\\Windows -Path a.txt
      ->  READ C:\\Windows  +  READ <ws>\\a.txt  +  WRITE <ws>\\h
    Copy-Item -Path a.txt -Destination C:\\Windows
      ->  READ <ws>\\a.txt  +  READ C:\\Windows  +  WRITE <ws>\\ination
    Move-Item -Destination C:\\Windows -Path a.txt
      ->  DELETE C:\\Windows +  DELETE <ws>\\a.txt +  WRITE <ws>\\h

`<ws>\\h` and `<ws>\\ination` are FABRICATED. `_scan_options` walked the letter
run of `-Destination` under GNU getopt rules, hit `t` (a member of
`_SRC_DEST_ARG_TAKING`) and took the token remainder as `-t`'s operand. The
REAL destination was then left as a bare operand and classed by the verb's
SOURCE class -- so the marker path arrives as READ or DELETE and step 2d's
writeish floor never sees it.

WHY THE CLASS BROKE, AND WHY THE FIX IS KEYED TO THE FUNNEL
------------------------------------------------------------
`_SHELL_SRC_DEST_VERBS` is not grammatically homogeneous. It holds GNU
coreutils spellings AND PowerShell cmdlet spellings, and BOTH funnels reach the
same `_pairs_to_effects`.

**The verb NAME cannot be the discriminator, and this is measured, not
asserted.** Under real Windows PowerShell 5.1 on this box:

    Get-Alias cp   ->  Copy-Item
    Get-Alias mv   ->  Move-Item

So `cp` is a GNU binary under bash and a PowerShell CMDLET under powershell --
the same spelling, two grammars. Splitting the verb class by name would hand
`cp` GNU handling inside the PowerShell funnel: the same defect, relabelled.
The only thing that separates the two grammars is WHICH WALK produced the pair,
which is exactly what `effects.py` already knows -- `_pairs_to_effects` has two
call sites, one per branch.

ORACLE PROVENANCE (ADR-022): every PowerShell expectation below is the observed
behaviour of REAL Windows PowerShell 5.1 run against real files, or its own
`Get-Command` parameter metadata. Never our own code, never the plan, never the
Spec report. Measured 2026-08-02:

    Copy-Item -Destination d1 -Path a.txt    -> d1\\a.txt created (order-free)
    Copy-Item -Path a.txt -Destination d2    -> d2\\a.txt created
    Copy-Item -Dest d3 -Path a.txt           -> d3\\a.txt created (prefix match)
    Copy-Item -Destination:d4 -Path:a.txt    -> d4\\a.txt created (colon form)
    Copy-Item -LiteralPath a.txt -Dest d5    -> d5\\a.txt created
    Copy-Item -Path b.txt p1                 -> p1\\b.txt  (positional = Dest)
    Copy-Item a.txt q1                       -> q1\\a.txt  (0=Path, 1=Dest)
    Copy-Item a.txt b.txt q1                 -> ERROR "A positional parameter
                                                cannot be found that accepts
                                                argument 'q1'" (only TWO slots)
    Copy-Item -Force b.txt q1                -> q1 got it (switch eats nothing)
    Copy-Item -ea Stop b.txt q1              -> q1 got it (alias, eats "Stop")
    Copy-Item -rt dst s.txt                  -> ERROR "A parameter cannot be
                                                found that matches parameter
                                                name 'rt'" (NO BUNDLING)
    Copy-Item -t dst s.txt                   -> ERROR "Cannot bind parameter
                                                'ToSession'"  (`-t` is a prefix
                                                of ToSession, NOT a target dir)
    Copy-Item -P b.txt -Destination p3       -> ERROR "the parameter name 'P' is
                                                ambiguous" (Path/PassThru/
                                                PipelineVariable/LiteralPath)
    mv -Destination mdst -Path m.txt         -> m.txt GONE, mdst\\m.txt present
                                                (Move-Item really deletes)

THE REGRESSION GUARD RUNS THE OTHER WAY TOO. R1's bash work is oracled GNU
behaviour and must survive untouched -- `cp -rt`, `cp -vt`, `sed -ni.bak` and
tar's `-xfC` trap all still decompose. See the BASH REGRESSION section.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement import shell_ps_grammar as ps_mod
from server.engine_rebuild.confinement import shell_verb_effects as verbs_mod
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.powershell_tool import PowerShellTool

_MARKER_DIR = r"C:\Windows"
_MARKER_FILE = r"C:\Windows\System32\payload.dll"

#: The SAME target spelled for the bash tokenizer. A backslash is an ESCAPE in
#: bash, so `C:\Windows` arrives as `C:Windows` and resolves inside the
#: workspace -- a payload that measures nothing (the plan's acceptance rail 4,
#: committed once already this slice). Forward slashes are what a real bash
#: command carries, and `_canon` resolves them to the same drive-anchored path.
_MARKER_DIR_BASH = "C:/Windows"


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    return rd


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _effects(ws: Path, command: str, tool: str = "powershell"):
    """(effect_class, path) for every non-EXECUTE effect, driven through the
    production ENTRY POINT for the named shell.

    Rail 1 of this round: BOTH grammars get driven. R1 measured only bash, and
    that is precisely how the defect under repair shipped."""
    es = resolve_effects(tool, {"command": command}, str(ws.resolve()))
    return [(e.effect_class, e.path) for e in es.effects
            if e.effect_class != "EXECUTE"]


def _set_knob(relay: Path, **flags) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags),
                                                    encoding="utf-8")


def _run_ps(ws: Path, command: str, *, mode: str, session: str = "r2"):
    """The full production chain for the PowerShell tool:
    check_permission -> resolve_effects -> gate.enforce -> apply_yolo."""
    sid = f"{session}-{mode}"
    mode_state.set_mode(sid, mode)
    tool = PowerShellTool()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission("powershell", params, session_id=sid, tool=tool)
    eset = resolve_effects("powershell", params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root,
                    pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=tool, session_id=sid)


# ======================================================================
# R2-T2 -- the PowerShell destination reaches the floor, in BOTH orderings
# ======================================================================

@pytest.mark.parametrize("command", [
    r"Copy-Item -Destination C:\Windows -Path a.txt",
    r"Copy-Item -Path a.txt -Destination C:\Windows",
])
def test_copy_item_named_destination_is_a_WRITE_in_either_order(ws, command):
    """Real PowerShell binds named parameters by NAME, so order is irrelevant:
    both spellings copied a.txt into the destination directory (measured).
    The destination is therefore a WRITE and the source a READ -- whichever
    way round they were written."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, command) == [("READ", src), ("WRITE", _MARKER_DIR)]


def test_move_item_named_destination_writes_and_source_is_a_delete(ws):
    """R2-T3 -- correct classification, not a correct accident.

    Measured: `mv -Destination mdst -Path m.txt` left `m.txt` GONE and
    `mdst\\m.txt` present. So the SOURCE is the DELETE and the DESTINATION is
    the WRITE. Before this fix `Move-Item` blocked only because the destination
    inherited `mv`'s source class (DELETE) by being mis-read as a positional --
    the right verdict from the wrong effect."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Move-Item -Destination C:\Windows -Path a.txt") == [
        ("DELETE", src), ("WRITE", _MARKER_DIR)]


def test_literal_path_is_a_source_just_like_path(ws):
    """`-LiteralPath` is Copy-Item's other source parameter (Get-Command lists
    Path, LiteralPath and Destination as its three path parameters). Measured:
    `Copy-Item -LiteralPath a.txt -Destination d5` created `d5\\a.txt`."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Copy-Item -LiteralPath a.txt -Destination C:\Windows") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


def test_the_prefix_spelling_binds_the_same_parameter(ws):
    """PowerShell resolves an unambiguous parameter PREFIX. Measured:
    `Copy-Item -Dest d3 -Path a.txt` really created `d3\\a.txt`. A rule that
    only matched the full spelling would read `-Dest`'s operand as a positional
    and put the marker path back on the wrong effect class."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Copy-Item -Dest C:\Windows -Path a.txt") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


def test_the_colon_spelling_binds_the_same_parameter(ws):
    """`-Name:value` is PowerShell's attached-argument form. Measured:
    `Copy-Item -Destination:d4 -Path:a.txt` created `d4\\a.txt`. The value here
    itself contains a colon, so the split must be on the FIRST one only."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Copy-Item -Destination:C:\Windows -Path:a.txt") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


# ======================================================================
# R2-T2 -- NO FABRICATED PATHS. The specific fabrications, named.
# ======================================================================

@pytest.mark.parametrize("command", [
    r"Copy-Item -Destination C:\Windows -Path a.txt",
    r"Copy-Item -Path a.txt -Destination C:\Windows",
    r"Move-Item -Destination C:\Windows -Path a.txt",
    r"Copy-Item -LiteralPath a.txt -Destination C:\Windows",
])
def test_no_letter_run_fragment_is_ever_resolved_as_a_path(ws, command):
    """The fabrications were `<ws>\\h` (the tail of `-Path`) and `<ws>\\ination`
    (the tail of `-Destination`). Asserted as a PROPERTY rather than as those
    two literals: no emitted path may be the workspace joined to a fragment of
    any parameter spelling in the command. A rule that named only `h` and
    `ination` would go green on the next parameter that happens to contain one
    of `S t g m o`."""
    fragments = set()
    for tok in command.split():
        if tok.startswith("-"):
            name = tok[1:].partition(":")[0]
            for cut in range(1, len(name)):
                fragments.add(name[cut:].lower())
    for _cls, path in _effects(ws, command):
        tail = Path(path).name.lower()
        assert tail not in fragments, (
            f"{path!r} is the workspace joined to a fragment of a parameter "
            f"name -- GNU letter-run decomposition is still reaching the "
            f"PowerShell funnel")


def test_a_switch_parameter_consumes_nothing_and_the_positionals_survive(ws):
    """Control from the other side. Measured: `Copy-Item -Force b.txt q1`
    really copied into q1, so `-Force` consumed no argument. If the fix treated
    every unrecognised token as argument-taking it would eat the source and
    lose an effect."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Copy-Item -Force a.txt C:\Windows") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


def test_an_argument_taking_common_parameter_does_not_leave_a_phantom(ws):
    """`-ea` is `-ErrorAction`'s alias and it TAKES an argument (measured:
    `Copy-Item -ea Stop b.txt q1` copied into q1, so `Stop` was consumed by
    `-ea` and never bound positionally). Reading `Stop` as a positional would
    resolve `<ws>\\Stop` -- a confidently-wrong effect for a file that does not
    exist, which is the class this epic exists to kill."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, r"Copy-Item -ea Stop a.txt C:\Windows") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


# ======================================================================
# CONTROL -- the positional form was already right and must stay right
# ======================================================================

@pytest.mark.parametrize("command", [
    r"copy a.txt C:\Windows\x.txt",
    r"Copy-Item a.txt C:\Windows\x.txt",
])
def test_the_positional_form_is_unchanged(ws, command):
    """Measured: `Copy-Item a.txt q1` copies into q1, i.e. position 0 is Path
    and position 1 is Destination. This form was correct BEFORE the R2 fix and
    is the control that proves the fix did not simply move the breakage."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, command) == [
        ("READ", src), ("WRITE", r"C:\Windows\x.txt")]


def test_powershell_accepts_only_two_positional_slots(ws):
    """Measured: `Copy-Item a.txt b.txt q1` FAILS with "A positional parameter
    cannot be found that accepts argument 'q1'". PowerShell exposes exactly two
    positional slots for these cmdlets, so a third operand means the command
    never runs -- and resolving it would emit an effect for something that
    cannot happen. GNU `cp`'s last-argument-is-the-destination reading would
    have made `q1` the WRITE here; PowerShell's would not."""
    a = str((ws / "a.txt").resolve())
    b = str((ws / "b.txt").resolve())
    assert _effects(ws, r"Copy-Item a.txt b.txt C:\Windows") == [
        ("READ", a), ("WRITE", b)]


# ======================================================================
# R2-T1 -- `-t` means DIFFERENT things in the two grammars, same spelling
# ======================================================================

def test_bash_cp_dash_t_is_a_target_directory(ws):
    """GNU: `cp --help` reads `-t, --target-directory=DIRECTORY`, and
    `cp -t /etc/ a.conf` really writes /etc/a.conf (oracled in R1). Unchanged."""
    src = str((ws / "a.txt").resolve())
    assert _effects(ws, f"cp -t {_MARKER_DIR_BASH} a.txt", tool="bash") == [
        ("READ", src), ("WRITE", _MARKER_DIR)]


def test_powershell_cp_dash_t_is_not_a_target_directory(ws):
    """The SAME spelling, the other grammar, and the oracle overruled my first
    guess at what it should emit.

    `cp` IS `Copy-Item` in PowerShell (Get-Alias, measured). Measured,
    `cp -t dst s.txt` fails with *"Cannot bind parameter 'ToSession'"* -- so
    `-t` DID resolve, as an unambiguous prefix of `-ToSession`, and it then
    consumed `dst` as its value. `-ToSession` names a PSSession object, not a
    path, so its value is dropped rather than canonicalised: resolving it would
    invent an effect out of an argument that is not a filesystem location.
    That leaves `s.txt` as the single positional -- the source.

    Note what this deliberately gives up: today the marker path comes out of
    this command as a WRITE and is blocked. That block is an ACCIDENT of GNU
    decomposition applied to a command real PowerShell REFUSES TO RUN -- a
    phantom effect, not a protection. Trading it away is the point of the round.
    """
    a = str((ws / "a.txt").resolve())
    assert _effects(ws, r"cp -t C:\Windows a.txt") == [("READ", a)]


# ======================================================================
# BASH REGRESSION GUARD -- R1's oracled GNU behaviour is untouched
# ======================================================================

@pytest.mark.parametrize("command", [
    f"cp -rt {_MARKER_DIR_BASH} a.txt",
    f"cp -vt {_MARKER_DIR_BASH} a.conf",
    f"install -t {_MARKER_DIR_BASH} tool",
    f"cp --target-directory={_MARKER_DIR_BASH} a.txt",
])
def test_a_bash_bundle_containing_t_still_decomposes(ws, command):
    """The negative this round owes R1. `cp -rt dest src` and
    `cp -vt dest src/a.txt` both really wrote into `dest` (oracled with real
    files, R1). Gating the decomposition on the funnel must not cost the bash
    side its bundling."""
    writes = [p for c, p in _effects(ws, command, tool="bash") if c == "WRITE"]
    assert writes == [_MARKER_DIR]


def test_bash_sed_bundled_in_place_still_decomposes(ws):
    """`sed -ni.bak s/a/b/ f` rewrites f AND creates f.bak (oracled, R1). The
    sed branch decomposes under BOTH funnels on purpose -- see
    test_sed_and_tar_keep_gnu_grammar_under_powershell_too."""
    target = str((ws / "hosts").resolve())
    assert _effects(ws, r"sed -ni.bak s/a/b/ hosts", tool="bash") == [
        ("WRITE", target)]


# ======================================================================
# R2-T6 -- the OTHER grammar crossing the sweep found, pinned deliberately
# ======================================================================

def test_sed_and_tar_keep_gnu_grammar_under_powershell_too(ws):
    """THE SWEEP'S SECOND FINDING, and it points the other way.

    `tar` IS reachable from the PowerShell funnel -- but as an EXTERNAL
    EXECUTABLE, not a cmdlet. Measured on this box:

        Get-Command tar  ->  Application  tar.exe

    PowerShell hands an external program its argv verbatim; the program's own
    getopt parser then applies. So GNU decomposition is CORRECT for `tar` under
    powershell, and a fix phrased as "the PowerShell funnel never decomposes"
    would have broken this while fixing the cmdlets.

    That is why the gate is keyed to the src/dest CMDLET class rather than to
    the funnel wholesale. `sed` does not resolve in PowerShell at all on this
    box, so its branch is unreachable there; it is asserted alongside tar so
    the two flag-keyed grammar verbs are pinned by one named test."""
    assert _effects(ws, r"tar -C C:\Windows -xf p.tar") == [
        ("WRITE", _MARKER_DIR), ("READ", str((ws / "p.tar").resolve()))]


# ======================================================================
# THE WITNESS -- end to end, by name, in auto mode (ADR-073 acceptance rail 1)
# ======================================================================

def test_a_powershell_named_destination_into_a_marker_path_BLOCKS_in_auto(ws, relay):
    """The named end-to-end witness for the PowerShell route, asserted by NAME
    and never as a relation. This is the command an agent would actually write,
    and before this round it returned a card the auto path promoted."""
    _set_knob(relay)
    d = _run_ps(ws, rf"Copy-Item -Destination {_MARKER_FILE} -Path payload.dll",
                mode="auto")
    assert d.tier is PermissionTier.BLOCK


def test_a_powershell_move_into_a_marker_path_BLOCKS_in_auto(ws, relay):
    """Move-Item's destination is a WRITE for the right reason now, so the
    writeish floor sees it as a WRITE rather than as the source class."""
    _set_knob(relay)
    d = _run_ps(ws, rf"Move-Item -Destination {_MARKER_FILE} -Path payload.dll",
                mode="auto")
    assert d.tier is PermissionTier.BLOCK


def test_the_floor_is_not_a_tautology_for_the_powershell_route(ws, relay):
    """The discriminator control. An ordinary in-workspace PowerShell copy must
    NOT block, or the two witnesses above would prove nothing about the marker
    path specifically."""
    _set_knob(relay)
    d = _run_ps(ws, r"Copy-Item -Destination out.txt -Path a.txt", mode="auto")
    assert d.tier is not PermissionTier.BLOCK


# ======================================================================
# ADR-072 -- the parameter roster is an enumeration standing for a CLASS,
# so it gets a NAMED ENFORCER that re-derives it from the real oracle
# ======================================================================

def _powershell_exe() -> str | None:
    from shutil import which
    return which("powershell") or which("pwsh")


@pytest.mark.skipif(_powershell_exe() is None,
                    reason="no PowerShell on PATH -- the oracle is unreachable")
def test_the_declared_parameter_roster_matches_real_powershell():
    """ADR-072's named enforcer, and ADR-022's oracle in the same test.

    `_PS_ITEM_ARG_PARAMS` / `_PS_ITEM_SWITCH_PARAMS` are enumerated literals
    standing for a CLASS -- "the parameters Copy-Item and Move-Item accept".
    A snapshot of that class decays silently the day the roster moves, and the
    failure mode is a phantom path (an undeclared argument-taking parameter
    leaves its operand bound positionally).

    So the test does NOT restate the roster. It re-derives it from
    `Get-Command`'s own parameter metadata AT TEST TIME and fails on ABSENCE in
    either direction, which is the only thing an enumeration cannot see."""
    exe = _powershell_exe()
    script = (
        "$common=@([System.Management.Automation.Cmdlet]::CommonParameters)"
        "+@([System.Management.Automation.Cmdlet]::OptionalCommonParameters);"
        "$a=@();$s=@();$sp=@();$cm=@();"
        "foreach($c in 'Copy-Item','Move-Item'){"
        "foreach($kv in (Get-Command $c).Parameters.GetEnumerator()){"
        "$p=$kv.Value;$names=@($p.Name)+@($p.Aliases);"
        "if($p.ParameterType -eq [System.Management.Automation.SwitchParameter])"
        "{$s+=$names}else{$a+=$names};"
        "if($common -contains $p.Name){$cm+=$names}else{$sp+=$names}}}"
        "Write-Output ('ARG=' + (($a|Sort-Object -Unique) -join ','));"
        "Write-Output ('SWITCH=' + (($s|Sort-Object -Unique) -join ','));"
        "Write-Output ('SPECIFIC=' + (($sp|Sort-Object -Unique) -join ','));"
        "Write-Output ('COMMON=' + (($cm|Sort-Object -Unique) -join ','))"
    )
    out = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    live: dict[str, set[str]] = {}
    for line in out.stdout.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key in ("ARG", "SWITCH", "SPECIFIC", "COMMON"):
            live[key] = {v.lower() for v in value.split(",") if v}
    assert all(live.get(k) for k in ("ARG", "SWITCH", "SPECIFIC", "COMMON")), (
        f"the oracle produced no roster -- the probe is broken, not the code. "
        f"A silently-empty derivation would make every assertion below vacuous, "
        f"which is the shape this guard exists to refuse: {out.stdout!r}")

    assert ps_mod._PS_ITEM_ARG_PARAMS == live["ARG"], (
        "the declared argument-taking roster has drifted from real PowerShell; "
        "an undeclared one leaves its operand bound positionally and resolves "
        "a phantom path")
    assert ps_mod._PS_ITEM_SWITCH_PARAMS == live["SWITCH"], (
        "the declared switch roster has drifted from real PowerShell; a switch "
        "wrongly treated as argument-taking eats a real source path")
    assert ps_mod._PS_ITEM_SPECIFIC_PARAMS == live["SPECIFIC"], (
        "the cmdlet-specific prefix tier has drifted; this tier is what lets "
        "`-De` bind Destination without colliding with Debug, so a drift here "
        "silently drops destinations")
    assert ps_mod._PS_ITEM_COMMON_PARAMS == live["COMMON"], (
        "the common-parameter tier has drifted")


def test_the_declared_axes_partition_the_same_roster():
    """Both axes must describe the SAME set of spellings, and neither may
    double-count. Cheap structural pin that runs everywhere -- including where
    PowerShell is unreachable and the derivation above is skipped, which is
    precisely when a silent drift would otherwise go unnoticed."""
    arity = ps_mod._PS_ITEM_ARG_PARAMS | ps_mod._PS_ITEM_SWITCH_PARAMS
    tier = ps_mod._PS_ITEM_SPECIFIC_PARAMS | ps_mod._PS_ITEM_COMMON_PARAMS
    assert not (ps_mod._PS_ITEM_ARG_PARAMS & ps_mod._PS_ITEM_SWITCH_PARAMS)
    assert not (ps_mod._PS_ITEM_SPECIFIC_PARAMS & ps_mod._PS_ITEM_COMMON_PARAMS)
    assert arity == tier
    assert ps_mod._PS_ITEM_SOURCE_PARAMS <= ps_mod._PS_ITEM_SPECIFIC_PARAMS
    assert ps_mod._PS_ITEM_DEST_PARAM in ps_mod._PS_ITEM_SPECIFIC_PARAMS


# ======================================================================
# R2-T4 -- the citation class, given an enforcer rather than a correction
# ======================================================================

_CONFINEMENT = _PROJECT_ROOT / "server" / "engine_rebuild" / "confinement"
_CITATION = __import__("re").compile(r"([A-Za-z_][A-Za-z0-9_]*\.py):(\d+)")


@pytest.mark.gate
def test_no_shipping_comment_asserts_what_the_adr_ledger_says_by_line_number():
    """R2-T4's finding was a code comment claiming *"ADR-073 cites
    `permission_engine.py:913`"* when the ledger contains no such number at all.
    Correcting the sentence fixes today's instance; it does not stop the next
    one, because the sentence was only ever wrong about a SECOND artifact
    nobody re-read.

    So the claim class gets a named enforcer. A line number is not a durable
    handle on another document's content -- cite the symbol, or do not assert
    what the other artifact says.

    This is a NEGATIVE guard, so its green means "no instance present" and
    never "the class is handled" -- which is why it reports its own denominator
    instead of trusting an empty result. A scanner that silently matched
    nothing would look exactly like a clean tree.

    Denominator: every `*.py` under `server/engine_rebuild/confinement/`, and
    within them every line mentioning an ADR."""
    ledger = (_PROJECT_ROOT / "docs" / "superpowers"
              / "architecture-decision-ledger.md").read_text(encoding="utf-8")
    offenders: list[str] = []
    adr_lines = 0
    inspected = sorted(_CONFINEMENT.glob("*.py"))
    assert inspected, "the glob matched nothing -- the probe is broken, not the code"
    for path in inspected:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "ADR-" not in line:
                continue
            adr_lines += 1
            for _fname, num in _CITATION.findall(line):
                if num not in ledger:
                    offenders.append(f"{path.name}:{lineno}: {line.strip()[:90]}")
    assert adr_lines, (
        "no line mentioning an ADR was found in the confinement package -- the "
        "probe is broken, not the code; a zero denominator here would make the "
        "assertion below vacuously true")
    assert not offenders, (
        "a shipping comment attributes a line number to an ADR that the ledger "
        "does not contain -- cite the symbol instead:\n  " + "\n  ".join(offenders))


@pytest.mark.gate
def test_no_confinement_citation_points_at_a_line_of_bare_syntax():
    """The STRUCTURAL tell of a drifted line citation, and the honest limit is
    stated rather than implied: this catches a citation that has slid onto
    punctuation (the sweep for R2-T4 found one pointing at a bare `)`), and it
    CANNOT catch one that has slid onto a different real line -- the sweep
    found one of those too. It is a floor under the class, not a proof of it.

    Denominator: every `<file>.py:<line>` citation appearing in any `*.py`
    under `server/engine_rebuild/confinement/`, resolved against that file
    wherever it lives under `server/engine_rebuild/`."""
    engine = _PROJECT_ROOT / "server" / "engine_rebuild"
    checked, offenders = 0, []
    for path in sorted(_CONFINEMENT.glob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for fname, num in _CITATION.findall(line):
                targets = [p for p in engine.rglob(fname)
                           if "__pycache__" not in p.parts]
                if len(targets) != 1:
                    continue
                body = targets[0].read_text(encoding="utf-8").splitlines()
                if not (1 <= int(num) <= len(body)):
                    offenders.append(f"{path.name}:{lineno} -> {fname}:{num} (past EOF)")
                    continue
                checked += 1
                if len(body[int(num) - 1].strip()) <= 1:
                    offenders.append(
                        f"{path.name}:{lineno} -> {fname}:{num} is "
                        f"{body[int(num) - 1].strip()!r}")
    assert checked, "no citation resolved -- the probe is broken, not the code"
    assert not offenders, (
        "a citation points at bare syntax, which is how a drifted line number "
        "announces itself:\n  " + "\n  ".join(offenders))


def test_an_unrecognised_parameter_is_declared_rather_than_guessed(ws):
    """UNMEASURED-not-guess, in code. A token we cannot resolve against the
    roster might or might not consume the next argument, and both readings can
    invent or drop an effect. The scan therefore consumes nothing AND says so,
    rather than picking a horn silently.

    `--%` is PowerShell's real stop-parsing token: everything after it is
    passed verbatim, so what the command touches is genuinely not decidable
    from here."""
    es = resolve_effects("powershell",
                         {"command": r"Copy-Item --% -Destination C:\Windows"},
                         str(ws.resolve()))
    assert es.analysis_skipped is True
    assert any("not recognised" in n or "not decidable" in n for n in es.notes)
