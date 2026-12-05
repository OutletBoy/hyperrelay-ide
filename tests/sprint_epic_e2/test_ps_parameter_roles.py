"""Slice 2: unmapped PowerShell write cmdlets reach the floor.

The defect, measured 2026-08-03 and recorded in ADR-073: a real write into a
protected system location emitted NO effects at all, so the step-2d marker
floor had no path to test and never fired.
"""
import shutil
import subprocess

import pytest

from server.engine_rebuild.confinement import shell_ps_grammar as ps_mod
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.shell_ps_verbs import (
    ps_delete_cmdlets, ps_write_cmdlets,
)

WD = r"C:\ws"

_PS = shutil.which("pwsh") or shutil.which("powershell")

#: Same skip-vs-fail reasoning as the verb-axis enforcer, and the same honest
#: cost: on a host without PowerShell this guard reports GREEN BY ABSENCE, so a
#: seal on a skipped run is not evidence the roster is current.
requires_powershell = pytest.mark.skipif(
    _PS is None, reason="no PowerShell on this host; the roster cannot be re-derived here"
)

#: The two cmdlets served by `bind_src_dest` instead of the file roster. They
#: need a SOURCE-vs-DESTINATION answer the file walk does not produce.
_SRC_DEST_SERVED = frozenset({"copy-item", "move-item"})


def _writes(command):
    es = resolve_effects("powershell", {"command": command}, WD)
    return {(e.effect_class, str(e.path)) for e in es.effects
            if e.effect_class in ("WRITE", "DELETE")}


def _all_effects(command):
    """EVERY effect, not just the writeish ones.

    Load-bearing for the fabrication tests: if the fix RECLASSIFIES -Value's
    token to READ rather than DROPPING it, a writeish-only filter goes green
    while the phantom persists. That is not hypothetical -- the phantom-argument
    slice established PATH-READ as a real role, so "reclassified, not dropped"
    is a live outcome of the very pattern this slice extends.
    """
    es = resolve_effects("powershell", {"command": command}, WD)
    return {(e.effect_class, str(e.path)) for e in es.effects
            if e.effect_class != "EXECUTE"}


@pytest.mark.parametrize("command", [
    "Add-Content -Path C:/Windows/x.dll -Value hi",
    "New-Item -Path C:/Windows/x.dll",
    "Export-Csv -Path C:/Windows/x.dll",
])
def test_unmapped_write_cmdlets_now_emit_the_marker_target(command):
    """Each of these emitted NOTHING before this slice -- not even the genuine
    -Path write -- so the floor was blind to a real write into C:\\Windows."""
    got = _writes(command)
    assert any(p.replace("/", "\\").lower().startswith("c:\\windows")
               for _c, p in got), (
        f"{command!r} emitted {got or 'NO EFFECTS'}; the marker target must appear "
        "or the floor cannot see it"
    )


def test_value_is_content_not_a_path():
    """-Value is the CONTENT to write, not a location. Fabricating a write
    target from it produced a refusal naming a path the user never touched.

    Asserted over ALL effect classes: a fix that reclassifies the token to READ
    instead of dropping it leaves the phantom in place, and a writeish-only
    filter would call that green.
    """
    got = _all_effects("Set-Content -Path notes.txt -Value C:/Windows/System32/x.dll")
    fabricated = {(c, p) for c, p in got if "windows" in p.lower()}
    assert not fabricated, (
        f"-Value's content was captured as a path effect: {fabricated} "
        "(any class -- reclassifying it is not fixing it)"
    )
    assert any(p.lower().endswith("notes.txt") for _c, p in got), (
        f"the genuine -Path write disappeared; got {got}"
    )


def test_encoding_value_is_not_a_path():
    got = _all_effects("Set-Content -Path notes.txt -Value hi -Encoding UTF8")
    assert not any(p.lower().endswith("utf8") for _c, p in got), (
        f"-Encoding's value was captured as a path effect (any class): {got}"
    )


def test_the_floor_actually_refuses_the_marker_write():
    """THE SLICE'S STATED GOAL, asserted directly rather than by proxy.

    Every other test here asserts that an EFFECT is emitted. That is a proxy.
    The goal is that the confinement floor FIRES -- and "effects now emitted"
    and "the write is now refused" are two claims. This asserts the second.

    Reading the floor is not modifying it: this slice's scope bans a DIFF
    touching gate.py, not a test that drives it.
    """
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.permission_engine import (
        PermissionEngine, SessionPermConfig)
    from server.engine_rebuild.tools.powershell_tool import PowerShellTool

    command = "Add-Content -Path C:/Windows/x.dll -Value hi"
    params = {"command": command}
    eng = PermissionEngine(SessionPermConfig(working_dir=WD))
    tool = PowerShellTool()
    pre = eng.check_permission("powershell", params, session_id="slice2", tool=tool)
    gated = enforce(pre, resolve_effects("powershell", params, eng.root),
                    session_id="slice2", workspace_root=eng.root, pointed=eng.pointed)
    assert gated.tier.name == "BLOCK", (
        f"the floor did not refuse {command!r}: tier={gated.tier.name}. "
        "Emitting the effect is not the goal; refusing the write is."
    )


# ======================================================================
# ADR-072 -- the named enforcers for the file-family parameter roster
# ======================================================================


def test_the_file_roster_covers_exactly_the_declared_verb_axis():
    """EXACT COVERAGE, and it is the absence the roster cannot see for itself.

    A cmdlet added to `shell_ps_verbs` without a parameter roster does not fail
    loudly -- `bind_path_operands` returns None and the funnel silently keeps
    the old class-every-token behaviour, which is the phantom this slice exists
    to remove. So the property is asserted rather than trusted: the roster's
    keys must EQUAL the declared verb axis minus the two cmdlets `bind_src_dest`
    serves.

    Runs everywhere, including where PowerShell is unreachable and the
    derivation below is skipped -- which is precisely when a drift would
    otherwise go unnoticed.
    """
    declared = ps_write_cmdlets() | ps_delete_cmdlets()
    expected = declared - _SRC_DEST_SERVED
    actual = set(ps_mod._PS_FILE_CMDLET_PARAMS)
    assert actual == expected, (
        f"file roster covers {sorted(actual)} but the verb axis declares "
        f"{sorted(expected)}. Missing: {sorted(expected - actual)} (each one "
        f"silently keeps the phantom). Extra: {sorted(actual - expected)}."
    )


def test_the_two_ps_rosters_are_disjoint():
    """One cmdlet, one roster. `copy-item` and `move-item` are described by the
    `_PS_ITEM_*` sets; everything else by `_PS_FILE_CMDLET_PARAMS`. A cmdlet in
    both would be two sources for one fact -- the ADR-072 drift shape -- and the
    two would disagree the day either is edited alone."""
    assert not (set(ps_mod._PS_FILE_CMDLET_PARAMS) & _SRC_DEST_SERVED), (
        "a src/dest cmdlet also carries a file roster; delete one of them")


def test_every_declared_write_cmdlet_names_at_least_one_location():
    """A cmdlet in the write/delete axis whose roster has an EMPTY path axis
    would emit nothing at all -- the exact blindness this slice closes, wearing
    a roster. Cheap structural pin; no shell needed."""
    empty = sorted(c for c in ps_mod._PS_FILE_CMDLET_PARAMS
                   if not ps_mod.path_params(c))
    assert not empty, (
        f"declared write/delete cmdlets whose roster names no location: {empty}")


def test_the_path_axis_agrees_with_the_verb_axis_derivation():
    """ONE path family, not two. The verb-axis enforcer derives its roster by
    testing parameters against `_PATHPARAMS`; this module decides PATH-vs-CONTENT
    against `_PS_PATH_FAMILY_PARAMS`. If the two ever disagree, a cmdlet enters
    the roster on one definition and is walked on another -- so the agreement is
    pinned rather than assumed."""
    from sprint_epic_e2 import test_ps_verb_axis as verb_axis
    assert ps_mod._PS_PATH_FAMILY_PARAMS == set(verb_axis._PATHPARAMS), (
        "the PATH family used to SELECT cmdlets and the one used to WALK them "
        "have drifted apart")


def test_the_content_axis_is_the_complement_of_the_path_axis():
    """The CONTENT axis is derived, not declared, and this is what makes that
    safe: for every cmdlet the two axes must partition its argument-taking set
    exactly, with no token belonging to both and none to neither."""
    for cmdlet, (arg, switch) in ps_mod._PS_FILE_CMDLET_PARAMS.items():
        paths, content = ps_mod.path_params(cmdlet), ps_mod.content_params(cmdlet)
        assert not (paths & content), (cmdlet, sorted(paths & content))
        assert paths | content == arg, (cmdlet, sorted(arg ^ (paths | content)))
        assert not (arg & switch), (
            f"{cmdlet}: a spelling is declared both argument-taking and switch; "
            "wrong toward SWITCH leaves a phantom positional, wrong toward ARG "
            "eats a real path")


@requires_powershell
def test_the_file_cmdlet_roster_matches_real_powershell():
    """ADR-072's named enforcer for the file roster, ADR-022's oracle in the
    same test: the roster is NOT restated here, it is re-derived from
    `Get-Command`'s own metadata AT TEST TIME and compared per cmdlet, failing
    on ABSENCE in either direction.

    BY NAME, deliberately -- a bulk `Get-Command` sweep returns degraded
    CmdletInfo whose `.Parameters` holds a single null-keyed entry, so a sweep
    would under-report and every comparison below would pass vacuously.
    """
    names = sorted(ps_mod._PS_FILE_CMDLET_PARAMS)
    script = (
        "$common=@([System.Management.Automation.Cmdlet]::CommonParameters)"
        "+@([System.Management.Automation.Cmdlet]::OptionalCommonParameters);"
        "foreach($n in @('" + "','".join(names) + "')){"
        "$c=Get-Command $n -ErrorAction SilentlyContinue; if(-not $c){continue};"
        "$a=@();$s=@();"
        "foreach($kv in $c.Parameters.GetEnumerator()){"
        "$p=$kv.Value; if($common -contains $p.Name){continue};"
        "$names=@($p.Name)+@($p.Aliases);"
        "if($p.ParameterType -eq [System.Management.Automation.SwitchParameter])"
        "{$s+=$names}else{$a+=$names}};"
        "Write-Output ($n+'|'+((($a|ForEach-Object{\"$_\".ToLower()}|Sort-Object -Unique)) -join ',')"
        "+'|'+((($s|ForEach-Object{\"$_\".ToLower()}|Sort-Object -Unique)) -join ','))}"
    )
    out = subprocess.run([_PS, "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    live = {}
    for line in out.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) == 3 and parts[0]:
            live[parts[0].lower()] = ({v for v in parts[1].split(",") if v},
                                      {v for v in parts[2].split(",") if v})

    # KNOWN-POSITIVE CONTROL, and it runs before any comparison: a silently
    # empty derivation would make every assertion below vacuously true, which
    # is the shape this guard refuses.
    assert set(live) == set(names), (
        f"the oracle resolved {len(live)} of {len(names)} cmdlets -- the probe "
        f"is broken, not the code. Missing: {sorted(set(names) - set(live))}")
    assert live.get("set-content", (set(), set()))[0] >= {"path", "value"}, (
        f"the oracle returned a roster for set-content that lacks -Path or "
        f"-Value; the probe is broken: {live.get('set-content')!r}")

    for cmdlet in names:
        declared_arg, declared_switch = ps_mod._PS_FILE_CMDLET_PARAMS[cmdlet]
        live_arg, live_switch = live[cmdlet]
        assert declared_arg == live_arg, (
            f"{cmdlet}: the argument-taking roster has drifted from real "
            f"PowerShell. Undeclared: {sorted(live_arg - declared_arg)} (each "
            f"leaves its operand bound positionally and resolves a phantom "
            f"path). Stale: {sorted(declared_arg - live_arg)}")
        assert declared_switch == live_switch, (
            f"{cmdlet}: the switch roster has drifted. Undeclared: "
            f"{sorted(live_switch - declared_switch)}. Stale: "
            f"{sorted(declared_switch - live_switch)} (a switch wrongly treated "
            f"as argument-taking eats a real path)")


def test_inverted_path_cmdlets_attribute_the_write_to_their_INPUT_KNOWN_GAP():
    """REDDEN-WHEN-FIXED PIN. `Protect-CmsMessage` and `New-FileCatalog` carry a
    write-ish verb and a `-Path` they only READ; their real output goes to
    `-OutFile` / `-CatalogFilePath`, which are outside `_PATHPARAMS`.

    Measured 2026-08-04, and it is TWO defects rather than one:
        Protect-CmsMessage -Path in.txt -OutFile out.txt  -> WRITE <ws>\\in.txt
        New-FileCatalog -Path src -CatalogFilePath cat.cat -> WRITE <ws>\\src
    The INPUT is attributed as a write (false, over-refusing) AND the real
    output file is invisible to the floor entirely.

    IT DOES **NOT** FAIL SAFE, and an earlier revision of this docstring said it
    did. The two halves fail in OPPOSITE directions:
      - the INPUT is over-attributed as a write -- a refusal, harmless;
      - the real DESTINATION is invisible to the floor, so a write into a
        PROTECTED location is NOT refused.
    Measured 2026-08-05 against a system path, with a control that IS caught:
        Protect-CmsMessage -Path in.txt -OutFile C:/Windows/System32/x.dll
                                       -> WRITE <ws>\\in.txt          only
        New-FileCatalog -Path src -CatalogFilePath C:/Windows/System32/x.dll
                                       -> WRITE <ws>\\src             only
        CONTROL Set-Content -Path C:/Windows/System32/x.dll -Value hi
                                       -> WRITE C:\\Windows\\System32\\x.dll
    The control is what makes this a finding rather than a broken probe: the
    floor resolves that exact destination through a CAPTURED parameter and does
    not see it through `-OutFile`. An invisible write is a permitted write.
    Worse, `analysis_skipped` and `resolution_incomplete` are BOTH False here --
    the cmdlet IS mapped, so no honesty flag fires and the floor-consumption
    slice would not catch it either. It is confidently invisible.

    PRE-EXISTING, verified on a time axis rather than from recall: `git log -S
    "protect-cmsmessage" -- server/` returns only this slice's commits, and
    `f800b3be~1` contains the name ZERO times. Before this slice these cmdlets
    were unmapped and emitted nothing, so the destination was equally invisible.
    THIS SLICE NEITHER OPENED IT NOR CLOSES IT.

    NOT FIXED HERE, deliberately: the fix is adding `outfile` and
    `catalogfilepath` to the path-family set WITH source/destination roles,
    which is the same per-cmdlet parameter-roster work this slice did for the
    Set-Content family -- a slice, not a patch, and the enumeration-instead-of-
    derivation defect if rushed.

    A PIN RATHER THAN A COMMENT, on the phantom-argument slice's precedent: a
    comment does not redden, so the next person to touch `_PATHPARAMS` gets a
    signal instead of a paragraph they may never open.

    WHEN THE INVERTED-PATH FIX LANDS, THIS GOES RED. Delete it then; do not
    weaken it.
    """
    protect = _writes("Protect-CmsMessage -Path in.txt -OutFile out.txt -To me")
    assert any(p.lower().endswith("in.txt") for _c, p in protect), (
        f"the inverted-path attribution is GONE for Protect-CmsMessage -- if that "
        f"is deliberate, delete this pin and say so; if not, something else "
        f"changed: {protect}")
    catalog = _writes("New-FileCatalog -Path src -CatalogFilePath cat.cat")
    assert any(p.lower().endswith("src") for _c, p in catalog), (
        f"the inverted-path attribution is GONE for New-FileCatalog: {catalog}")
