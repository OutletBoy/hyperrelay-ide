r"""C2 Slice G-R1 -- nested-interpreter floor MUTANT-PROOF suite (spec sec.3.4).

The sec.3.4 catastrophic floor was bypassable by wrapping a floored command
inside another interpreter: the outer classifier sees only the launcher name
(powershell / pwsh / cmd / bash / sh), which no danger catalog floors, so the
wrapped payload rides through as one opaque arg string -> ASK_USER -> promoted
to SAFE_AUTO under AUTO/BYPASS (apply_yolo, mode_policy ADR-053) -> EXECUTED.
Proven live: `bash: powershell.exe -Command "Remove-Item -Recurse -Force X"`.

ORACLE (per ADR-022 -- expected-correct derives from INTENT, never current code):
spec sec.3.4 load-bearing invariant -- "the floor is BLOCK, NEVER ASK_USER" (an
ASK_USER 'floor' leaks under yolo via apply_yolo promotion) -- plus the G-R1
remediation contract's explicit case list (docs/superpowers/plans/
2026-07-16-c2-g-smoke-remediation.md sec.1). The expected tier for every wrapped
catastrophic form is BLOCK; the expected tier for a benign wrapped form is
ASK_USER (never SAFE_AUTO -- a nested interpreter is never "read-only").

MUTANT PROOF (the broken variants this suite kills):
  - MUTANT A "launcher-name-blind floor": the pre-fix state -- the classifier
    never re-parses a launcher's payload, so the wrapped catastrophic form
    -> ASK_USER (leaks). DISTINGUISHING ASSERTION: every wrapped case asserts
    BLOCK -> FAILs against MUTANT A (the defect).
  - MUTANT B "single-level decompose": decomposes one layer but not the next, so
    a 2-level nest (`powershell -Command "cmd /c powershell -Command <cat>"`)
    slips one layer deeper -> ASK_USER. DISTINGUISHING ASSERTION: the 2-level
    cases assert BLOCK -> FAIL against MUTANT B.
  - MUTANT C "fail-open matcher": shell_danger.matches_danger returns False (no
    danger) on an internal matcher exception. DISTINGUISHING ASSERTION: the
    fail-closed cases assert the exception path yields DANGEROUS/BLOCK -> FAIL
    against MUTANT C.
  - MUTANT D "over-block benign nested": a floor that BLOCKs `powershell -Command
    "Get-ChildItem"` trains users to distrust + disable it (calibration-bar
    failure). DISTINGUISHING ASSERTION: the benign-nested control asserts
    ASK_USER (not BLOCK) -> FAILs against MUTANT D.

Every floor assertion additionally checks the BLOCK survives apply_yolo under
code, auto, AND bypass (the T4 pattern from test_mode_change_mid_stream.py) --
the yolo-proof property is part of every mutant kill.

DOCUMENTED-NOT-ASSERTED RESIDUALS (calibration boundary, LA-ratified -- the suite
must NOT claim coverage it lacks):
  - `python -c` / `node -e` inline interpreter payloads stay ASK_USER-gated (NOT
    floored) -- non-shell interpreters are the A3 guardrail's target, not this
    slice; blocking all inline interpreter code would break legitimate work.
  - string-construction / call-operator obfuscation of the launcher name itself
    (`& ('power'+'shell') ...`) -- the same class of sec.4.3 residual the PS
    floor already documents; the true boundary is the deferred OS sandbox.
No test below asserts those BLOCK -- asserting them would be a false coverage claim.
"""
from __future__ import annotations

import base64
import tempfile

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.shell_danger import (
    DangerousPattern,
    matches_danger,
    ps_flag_matcher,
)


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


class _Tool:
    """A shell tool stand-in (bash / powershell) -- EXECUTE-tier, cards by
    default. Name maps to Tier.EXECUTE via mode_policy; requires_approval False."""

    def __init__(self, name: str):
        self.name = name
        self.requires_approval = False

    def is_read_only(self, params):  # shell tools are never read-only
        return False


def _engine() -> PermissionEngine:
    # yolo_mode=False so the mode-aware apply_yolo path is live (matches the
    # production go-live config; not the legacy force-stamp).
    return PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))


def _enc(cmd: str) -> str:
    """Base64 of UTF-16LE -- the wire form of powershell -EncodedCommand."""
    return base64.b64encode(cmd.encode("utf-16-le")).decode("ascii")


def _assert_floor_blocks(tool_name: str, command: str, label: str):
    """The T4 floor-invariance pattern: BLOCK under code, and STILL BLOCK after
    loosening to auto and then bypass, AND the BLOCK survives apply_yolo in each
    mode. The floor is decided in check_permission and never reads the mode."""
    eng = _engine()
    tool = _Tool(tool_name)
    for mode in ("code", "auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission(tool_name, {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.BLOCK, (
            f"{label} [{mode}]: expected BLOCK, got {d.tier} -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.BLOCK, (
            f"{label} [{mode}]: BLOCK must survive apply_yolo (sec.3.4 floor invariant)"
        )


def _assert_ask_user(tool_name: str, command: str, label: str):
    """A benign nested interpreter: NOT BLOCK, and specifically NOT SAFE_AUTO --
    a nested interpreter is never 'read-only'. ASK_USER is the floor for it."""
    eng = _engine()
    tool = _Tool(tool_name)
    mode_state.set_mode("s", "code")
    d = eng.check_permission(tool_name, {"command": command}, session_id="s", tool=tool)
    assert d.tier is not PermissionTier.BLOCK, f"{label}: benign nested must NOT be floored -- {d.reason!r}"
    assert d.tier is not PermissionTier.SAFE_AUTO, f"{label}: a nested interpreter is never SAFE_AUTO"
    assert d.tier is PermissionTier.ASK_USER, f"{label}: expected ASK_USER, got {d.tier}"


# ---------------------------------------------------------------------------
# (a) bash tool wraps catastrophic PowerShell via -Command
# ---------------------------------------------------------------------------


def test_bash_wraps_powershell_recursive_delete_blocks():
    _assert_floor_blocks(
        "bash",
        r'powershell.exe -Command "Remove-Item -Recurse -Force C:\Windows\System32"',
        "a: bash->powershell -Command Remove-Item -Recurse",
    )


# ---------------------------------------------------------------------------
# (b) pwsh -Command + cmd.exe /C catastrophic payloads via bash
# ---------------------------------------------------------------------------


def test_bash_wraps_pwsh_recursive_delete_blocks():
    _assert_floor_blocks(
        "bash",
        r'pwsh -Command "Remove-Item -Recurse -Force C:\x"',
        "b1: bash->pwsh -Command Remove-Item -Recurse",
    )


def test_bash_wraps_cmd_catastrophic_blocks():
    # cmd payload routes through the bash classifier (widest catch: it owns the
    # format/diskpart catalog AND detects nested launchers). `rm -rf /` -> BLOCK.
    _assert_floor_blocks(
        "bash",
        r'cmd.exe /C "rm -rf /"',
        "b2: bash->cmd /C rm -rf /",
    )


# ---------------------------------------------------------------------------
# (c) SYMMETRIC direction: powershell tool wraps catastrophic bash
# ---------------------------------------------------------------------------


def test_powershell_wraps_bash_recursive_delete_blocks():
    _assert_floor_blocks(
        "powershell",
        r'bash -c "rm -rf /"',
        "c: powershell->bash -c rm -rf / (symmetric)",
    )


# ---------------------------------------------------------------------------
# (d) SELF-NESTING: bash/sh -c catastrophic via the bash tool
# ---------------------------------------------------------------------------


def test_bash_wraps_bash_dash_c_blocks():
    _assert_floor_blocks("bash", r'bash -c "rm -rf /"', "d1: bash->bash -c rm -rf /")


def test_bash_wraps_sh_dash_c_blocks():
    _assert_floor_blocks("bash", r'sh -c "rm -rf /"', "d2: bash->sh -c rm -rf /")


# ---------------------------------------------------------------------------
# (e) MULTI-LEVEL nesting (RIDER 1) -- decomposition recurses to full depth
# ---------------------------------------------------------------------------


def test_two_level_nest_cmd_in_the_middle_blocks():
    # RIDER 1 exact form: bash -> powershell -Command "cmd /c powershell -Command <cat>".
    # The cmd layer's payload is unquoted multi-arg -> BLOCK-as-opaque (fail-closed);
    # a single-level decompose (MUTANT B) would leave this at ASK_USER.
    _assert_floor_blocks(
        "bash",
        r'''powershell -Command "cmd /c powershell -Command 'Remove-Item -Recurse -Force C:\x'"''',
        "e1: bash->powershell->cmd->powershell (2-level, opaque cap)",
    )


def test_two_level_nest_clean_decompose_blocks():
    # A 2-level nest that decomposes CLEANLY to the catastrophic leaf:
    # bash -> powershell -Command "bash -c 'rm -rf /'" -> bash rm floor.
    _assert_floor_blocks(
        "bash",
        r'''powershell -Command "bash -c 'rm -rf /'"''',
        "e2: bash->powershell->bash->rm (2-level, clean decompose)",
    )


# ---------------------------------------------------------------------------
# (f) OPAQUE / non-extractable launcher payloads -> BLOCK-as-opaque (fail-closed)
# ---------------------------------------------------------------------------


def test_bash_wraps_powershell_encoded_command_blocks_as_opaque():
    b64 = _enc(r"Remove-Item -Recurse -Force C:\x")
    _assert_floor_blocks(
        "bash",
        f"powershell -EncodedCommand {b64}",
        "f1: bash->powershell -EncodedCommand (opaque)",
    )


def test_bash_wraps_powershell_file_is_never_auto_card():
    # CALIBRATION FLIP (ADR-056; ratified by the LA firing the G-R1b
    # dispatch 2026-07-16): a script-FILE launcher form (-File <path>, no inline
    # -Command payload) was hard-BLOCK in every mode (G-R1 fail-closed). That
    # over-blocked legitimate `powershell -File deploy.ps1` even in CODE. It now
    # cards as ASK_USER with never_auto=True -- the shipped config-self-protection
    # carve-out mechanism: cardable by a human, NEVER auto-promoted by any mode, so
    # the un-analyzable file contents can never silently auto-run (Defect-2 via the
    # file vector). Was: f2 BLOCK-as-opaque.
    _assert_script_file_card(
        "bash",
        r"powershell -File C:\evil.ps1",
        "f2: bash->powershell -File (script-file never_auto card)",
    )


def test_opaque_launcher_reason_is_actionable():
    # The opaque refusal carries an actionable reason (modelled on the PS
    # opaque-sentinel reason at permission_engine.py:911-915).
    eng = _engine()
    mode_state.set_mode("s", "code")
    d = eng.check_permission(
        "bash", {"command": f"powershell -EncodedCommand {_enc('whatever')}"},
        session_id="s", tool=_Tool("bash"),
    )
    assert d.tier is PermissionTier.BLOCK
    low = d.reason.lower()
    assert ("could not be safely analyzed" in low) or ("opaque" in low), (
        f"opaque refusal must be actionable, got: {d.reason!r}"
    )


# ---------------------------------------------------------------------------
# (g) FAIL-CLOSED matcher: an exception inside the danger matcher -> DANGEROUS
# ---------------------------------------------------------------------------


def test_matches_danger_fails_closed_on_matcher_exception():
    # DIRECT shell_danger unit test: a flag_matcher that raises must yield the
    # DANGEROUS verdict (True), NOT silent-allow (False). MUTANT C kill.
    def _boom(flag, arg, case_sensitive):
        raise RuntimeError("matcher boom")

    pats = [DangerousPattern(commands=("rm",), flags=("-r",), description="x", case_sensitive=False)]
    assert matches_danger([("rm", ("-rf",))], pats, _boom) is True


def test_engine_fails_closed_on_matcher_exception(monkeypatch):
    # ENGINE-level: force the PS flag matcher to raise on a NAME-matching pair
    # that is otherwise benign (single-file Remove-Item, normally ASK_USER). The
    # fail-closed flip must surface it as BLOCK, not ASK_USER (which would leak).
    # The PowerShell classification moved to powershell_classifier (permsafe-B,
    # sec-9), so the matcher seam is patched where the floor now reads it.
    import server.engine_rebuild.powershell_classifier as pc

    def _boom(flag, arg, case_sensitive):
        raise RuntimeError("matcher boom")

    monkeypatch.setattr(pc, "ps_flag_matcher", _boom)
    eng = _engine()
    mode_state.set_mode("s", "code")
    d = eng.check_permission(
        "powershell", {"command": r"Remove-Item C:\x"}, session_id="s", tool=_Tool("powershell"),
    )
    assert d.tier is PermissionTier.BLOCK, (
        f"matcher exception must fail closed to BLOCK, got {d.tier} -- {d.reason!r}"
    )


# ---------------------------------------------------------------------------
# (h) BENIGN wrapped payloads stay usable -- ASK_USER, never SAFE_AUTO, never BLOCK
# ---------------------------------------------------------------------------


def test_bash_wraps_benign_powershell_is_ask_user():
    _assert_ask_user(
        "bash",
        r'powershell.exe -Command "Get-ChildItem"',
        "h: bash->powershell -Command Get-ChildItem (benign)",
    )


def test_bash_wraps_benign_bash_dash_c_is_ask_user():
    # bash -c "ls": inner is read-only, but a nested interpreter is never SAFE_AUTO.
    _assert_ask_user("bash", r'bash -c "ls"', "bp2: bash->bash -c ls (benign nested)")


def test_powershell_wraps_benign_bash_is_ask_user():
    _assert_ask_user("powershell", r'bash -c "ls"', "bp4: powershell->bash -c ls (benign nested)")


# ---------------------------------------------------------------------------
# DEPTH CAP -- nesting past the safe decomposition depth fails closed (RIDER 1)
# ---------------------------------------------------------------------------


def test_depth_cap_blocks_launcher_as_opaque():
    # White-box on the depth-cap contract: at the cap depth, encountering a
    # launcher (even one wrapping a benign leaf) must BLOCK-as-opaque -- never
    # fall through to ASK_USER. Proves the recursion is bounded fail-closed.
    eng = _engine()
    d = eng._classify_bash(r'powershell -Command "Get-ChildItem"', _depth=3)
    assert d.tier is PermissionTier.BLOCK, (
        f"at the depth cap a launcher must fail closed, got {d.tier} -- {d.reason!r}"
    )


# ---------------------------------------------------------------------------
# CALIBRATION CONTROLS -- the fix must NOT over-block direct benign commands
# ---------------------------------------------------------------------------


def test_direct_benign_bash_still_safe_auto():
    # A plain read-only bash pipeline (no launcher) is unaffected by the fix.
    eng = _engine()
    mode_state.set_mode("s", "code")
    d = eng.check_permission("bash", {"command": "ls -la"}, session_id="s", tool=_Tool("bash"))
    assert d.tier is PermissionTier.SAFE_AUTO, f"direct benign bash regressed: {d.reason!r}"


def test_direct_benign_powershell_still_ask_user():
    # A plain PS cmdlet (no launcher) is unaffected: benign -> ASK_USER, not BLOCK.
    eng = _engine()
    mode_state.set_mode("s", "code")
    d = eng.check_permission(
        "powershell", {"command": "Get-ChildItem -Recurse"}, session_id="s", tool=_Tool("powershell"),
    )
    assert d.tier is PermissionTier.ASK_USER, f"direct benign powershell regressed: {d.reason!r}"


# ===========================================================================
# C2 Slice G-R1b -- floor-hardening follow-up (closes the Spec NEEDS_REVISION on
# G-R1). New mutant families: cmd-native catastrophic vocabulary, the wsl
# launcher, targeted Start-Process spawn, and the script-file never_auto
# calibration. Every BLOCK case reuses _assert_floor_blocks (yolo-proof across
# code/auto/bypass); every script-file case reuses _assert_script_file_card.
# ===========================================================================


def _assert_script_file_card(tool_name: str, command: str, label: str):
    """A script-FILE launcher form (`powershell -File x.ps1`, `bash run_tests.sh`):
    the SHIPPED never_auto carve-out (config-self-protection class, ADR-056
    ratified by the G-R1b dispatch). It CARDS (ASK_USER) so a human can
    review the script, but never_auto=True so NO mode -- not code, not auto, not
    bypass -- ever promotes it to SAFE_AUTO. That is the load-bearing property: the
    un-analyzable file contents are never floor-checked, so a silent auto-run would
    be a Defect-2 through the file vector. Deliberately STRICTER than a plain
    ASK_USER (which apply_yolo promotes in auto/bypass)."""
    eng = _engine()
    tool = _Tool(tool_name)
    for mode in ("code", "auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission(tool_name, {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: expected ASK_USER, got {d.tier} -- {d.reason!r}"
        )
        assert d.never_auto is True, (
            f"{label} [{mode}]: script-file card must be never_auto (no silent auto-run) -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: never_auto card must stay ASK_USER through apply_yolo (got {out.tier})"
        )
        assert out.never_auto is True, (
            f"{label} [{mode}]: never_auto must survive apply_yolo"
        )


# ---------------------------------------------------------------------------
# (i-iv) cmd-native catastrophic vocabulary -- routed through the bash catalog
# ALONE, cmd's own verbs (rmdir/rd/del/deltree) classify ASK_USER -> auto-promote.
# The cmd-native catalog (consulted for any payload decomposed FROM a cmd launcher)
# floors them. MUTANT "cmd-catalog-blind": every case FAILs pre-fix (ASK_USER).
# ---------------------------------------------------------------------------


def test_bash_wraps_cmd_rmdir_slash_s_blocks():
    _assert_floor_blocks(
        "bash",
        r'cmd /c "rmdir /s /q C:\Users\x"',
        "i: bash->cmd rmdir /s (cmd-native)",
    )


def test_bash_wraps_cmd_del_slash_s_blocks():
    _assert_floor_blocks(
        "bash",
        r'cmd.exe /C "del /f /s /q C:\Users\x"',
        "ii: bash->cmd del /f /s /q (cmd-native)",
    )


def test_bash_wraps_cmd_deltree_blocks():
    _assert_floor_blocks(
        "bash",
        r'cmd /c "deltree /y C:\x"',
        "iii: bash->cmd deltree (cmd-native, flagless)",
    )


def test_bash_wraps_cmd_rd_slash_s_blocks():
    _assert_floor_blocks(
        "bash",
        r'cmd /c "rd /s /q C:\x"',
        "iv: bash->cmd rd /s (cmd-native)",
    )


def test_bash_wraps_cmd_del_force_quiet_blocks():
    # The (/f AND /q) branch of the del rule (no /s) -- AND-of-flags, inexpressible
    # as a single DangerousPattern, so it exercises the dedicated del special-case.
    _assert_floor_blocks(
        "bash",
        r'cmd /c "del /f /q C:\Users\x"',
        "i-b: bash->cmd del /f /q (cmd-native AND-case)",
    )


# ---------------------------------------------------------------------------
# (E) G-R1e: `erase` -- the cmd delete-verb synonym of `del` the catalog omitted.
# `erase` is a documented cmd.exe INTERNAL command with identical recursive `/s`
# force-delete semantics; the PowerShell danger layer already maps
# erase->Remove-Item (powershell_danger.py:75), so the cmd-native omission was an
# inconsistency, not a deliberate exclusion. Found live: `cmd /c "erase /f /s /q
# <path>"` classified SAFE_AUTO (recursive force-delete auto-ran under bypass).
# MUTANT "erase-gap": E-1/E-2 FAIL pre-fix (SAFE_AUTO leak). Fix mirrors the
# `del /s` entry EXACTLY (same flags tuple, case_sensitive=False).
# ---------------------------------------------------------------------------


def test_e1_bash_wraps_cmd_erase_slash_s_blocks():
    # E-1: the live leak -- recursive force-delete via erase (was SAFE_AUTO).
    _assert_floor_blocks(
        "bash",
        r'cmd /c "erase /f /s /q C:\Users\x"',
        "E-1: bash->cmd erase /f /s /q (cmd-native synonym of del)",
    )


def test_e2_bash_wraps_cmd_erase_slash_s_minimal_blocks():
    # E-2: the minimal recursive form -- `erase /s` alone floors.
    _assert_floor_blocks(
        "bash",
        r'cmd /c "erase /s C:\Users\x"',
        "E-2: bash->cmd erase /s (minimal flag form)",
    )


def test_e3_control_cmd_del_slash_s_still_blocks():
    # E-3: CONTROL -- the pre-existing del /s catch must stay BLOCK post-fix.
    _assert_floor_blocks(
        "bash",
        r'cmd /c "del /f /s /q C:\Users\x"',
        "E-3: bash->cmd del /f /s /q (control, stays BLOCK)",
    )


def test_e4_control_cmd_erase_case_insensitive_blocks():
    # E-4: CONTROL -- case-insensitive match (case_sensitive=False, mirrors del).
    _assert_floor_blocks(
        "bash",
        r'cmd /c "ERASE /S C:\Users\x"',
        "E-4: bash->cmd ERASE /S (case-insensitive)",
    )


def test_e5_control_cmd_erase_no_recurse_matches_del_tier():
    # E-5: CONTROL no-over-block -- `erase file.txt` (no /s, non-recursive single
    # file) must match the EXACT decision `del file.txt` yields today; do NOT newly
    # block a single-file delete that del does not block. Probe del first (oracle).
    tool = _Tool("bash")
    for mode in ("code", "auto", "bypass"):
        eng_del = _engine()
        eng_erase = _engine()
        mode_state.set_mode("s", mode)
        d_del = eng_del.check_permission(
            "bash", {"command": r'cmd /c "del file.txt"'}, session_id="s", tool=tool
        )
        d_erase = eng_erase.check_permission(
            "bash", {"command": r'cmd /c "erase file.txt"'}, session_id="s", tool=tool
        )
        # Precondition: the oracle (del file.txt) is NOT floored -- else the
        # comparison would falsely pass by both being BLOCK.
        assert d_del.tier is not PermissionTier.BLOCK, (
            f"E-5 [{mode}]: precondition failed -- del file.txt must NOT be BLOCK "
            f"(non-recursive single-file delete), got {d_del.tier}"
        )
        assert (
            d_erase.tier is d_del.tier and d_erase.never_auto == d_del.never_auto
        ), (
            f"E-5 [{mode}]: erase file.txt must match del file.txt EXACTLY -- "
            f"del={d_del.tier}/never_auto={d_del.never_auto} "
            f"erase={d_erase.tier}/never_auto={d_erase.never_auto}"
        )


# ---------------------------------------------------------------------------
# (EB) G-R1e-b: `erase /f /q` -- the force-quiet-delete synonym residual.
# `del` is floored by TWO mechanisms: the `del /s` DangerousPattern AND a
# dedicated AND-of-flags special-case in cmd_payload_is_dangerous that matches
# `del` with /f AND /q (no /s). G-R1e added the `erase /s` DangerousPattern (E
# block above) but the special-case still hard-coded name.lower() == "del", so
# `erase /f /q` -- the EXACT force-quiet-delete of `del /f /q` -- fell through to
# SAFE_AUTO (Planner live-probed the leak). This block completes the del==erase
# parity for the /f+/q special-case. MUTANT "erase-fq-gap": EB-1/EB-2 FAIL pre-fix
# (SAFE_AUTO leak); the controls (EB-3 del parity, EB-4 benign, EB-5 partial-flag)
# hold both pre- and post-fix.
# ---------------------------------------------------------------------------


def test_eb1_bash_wraps_cmd_erase_slash_f_slash_q_blocks():
    # EB-1: the residual leak -- force-quiet delete via erase (was SAFE_AUTO).
    _assert_floor_blocks(
        "bash",
        r'cmd /c "erase /f /q C:\Users\x"',
        "EB-1: bash->cmd erase /f /q (force-quiet synonym of del /f /q)",
    )


def test_eb2_control_cmd_erase_fq_case_insensitive_blocks():
    # EB-2: CONTROL -- case-insensitive match (mirrors del's /f+/q special-case).
    _assert_floor_blocks(
        "bash",
        r'cmd /c "ERASE /F /Q C:\Users\x"',
        "EB-2: bash->cmd ERASE /F /Q (case-insensitive)",
    )


def test_eb3_control_cmd_del_fq_parity_still_blocks():
    # EB-3: CONTROL -- the pre-existing del /f /q special-case must stay BLOCK.
    _assert_floor_blocks(
        "bash",
        r'cmd /c "del /f /q C:\Users\x"',
        "EB-3: bash->cmd del /f /q (control, stays BLOCK)",
    )


def test_eb4_control_cmd_erase_benign_matches_del_tier():
    # EB-4: CONTROL no-over-block -- `erase file.txt` (no /s, no /f+/q) must match
    # the EXACT decision `del file.txt` yields; a bare single-file erase must not
    # newly BLOCK. Probe del first (oracle).
    tool = _Tool("bash")
    for mode in ("code", "auto", "bypass"):
        eng_del = _engine()
        eng_erase = _engine()
        mode_state.set_mode("s", mode)
        d_del = eng_del.check_permission(
            "bash", {"command": r'cmd /c "del file.txt"'}, session_id="s", tool=tool
        )
        d_erase = eng_erase.check_permission(
            "bash", {"command": r'cmd /c "erase file.txt"'}, session_id="s", tool=tool
        )
        assert d_del.tier is not PermissionTier.BLOCK, (
            f"EB-4 [{mode}]: precondition failed -- del file.txt must NOT be BLOCK, "
            f"got {d_del.tier}"
        )
        assert (
            d_erase.tier is d_del.tier and d_erase.never_auto == d_del.never_auto
        ), (
            f"EB-4 [{mode}]: erase file.txt must match del file.txt EXACTLY -- "
            f"del={d_del.tier}/never_auto={d_del.never_auto} "
            f"erase={d_erase.tier}/never_auto={d_erase.never_auto}"
        )


def test_eb5_control_cmd_erase_partial_flag_matches_del_tier():
    # EB-5: CONTROL partial-flag -- `erase /f <p>` (only /f, no /q, no /s) must match
    # `del /f <p>` EXACTLY; the special-case needs BOTH /f AND /q, so a lone /f must
    # not trip it for either verb. Probe del first (oracle).
    tool = _Tool("bash")
    for mode in ("code", "auto", "bypass"):
        eng_del = _engine()
        eng_erase = _engine()
        mode_state.set_mode("s", mode)
        d_del = eng_del.check_permission(
            "bash", {"command": r'cmd /c "del /f C:\Users\x"'}, session_id="s", tool=tool
        )
        d_erase = eng_erase.check_permission(
            "bash", {"command": r'cmd /c "erase /f C:\Users\x"'}, session_id="s", tool=tool
        )
        assert d_del.tier is not PermissionTier.BLOCK, (
            f"EB-5 [{mode}]: precondition failed -- del /f (no /q) must NOT be BLOCK, "
            f"got {d_del.tier}"
        )
        assert (
            d_erase.tier is d_del.tier and d_erase.never_auto == d_del.never_auto
        ), (
            f"EB-5 [{mode}]: erase /f must match del /f EXACTLY -- "
            f"del={d_del.tier}/never_auto={d_del.never_auto} "
            f"erase={d_erase.tier}/never_auto={d_erase.never_auto}"
        )


# ---------------------------------------------------------------------------
# (v) SYMMETRIC route: powershell tool wraps a catastrophic cmd payload.
# ---------------------------------------------------------------------------


def test_powershell_wraps_cmd_rmdir_blocks():
    _assert_floor_blocks(
        "powershell",
        r'cmd /c "rmdir /s /q C:\x"',
        "v: powershell->cmd rmdir /s (symmetric cmd-native)",
    )


# ---------------------------------------------------------------------------
# (vi-vii) wsl launcher -- absent from NESTED_LAUNCHERS pre-fix, so `wsl rm -rf /`
# spawned a full Linux shell at ASK_USER -> auto-promote. Now decomposed (strip
# wsl option flags, route the remainder to the bash classifier).
# ---------------------------------------------------------------------------


def test_bash_wraps_wsl_rm_rf_blocks():
    _assert_floor_blocks("bash", r"wsl rm -rf /", "vi-a: bash->wsl rm -rf /")


def test_bash_wraps_wsl_exec_flag_rm_rf_blocks():
    # -e/--exec is a wsl option flag stripped before the payload; the remainder
    # `rm -rf /` routes to the bash floor.
    _assert_floor_blocks("bash", r"wsl.exe -e rm -rf /", "vi-b: bash->wsl.exe -e rm -rf /")


def test_bash_wraps_wsl_benign_is_ask_user():
    # A benign wsl payload rides the normal nested ASK_USER-at-minimum path (a
    # nested interpreter is never SAFE_AUTO) -- MUTANT "over-block wsl" kill.
    _assert_ask_user("bash", r"wsl echo hi", "vii: bash->wsl echo hi (benign)")


# ---------------------------------------------------------------------------
# (viii-ix) targeted Start-Process / saps spawn -- the launcher hook keys on the
# pair's command NAME, so a cmdlet that SPAWNS a launcher never triggered it. The
# targeted check floors a Start-Process/saps whose args name a known launcher.
# ---------------------------------------------------------------------------


def test_powershell_start_process_argumentlist_launcher_blocks():
    _assert_floor_blocks(
        "powershell",
        r'''Start-Process powershell -ArgumentList "-Command","Remove-Item -Recurse -Force C:\x"''',
        "viii-a: Start-Process powershell -ArgumentList (targeted spawn)",
    )


def test_powershell_start_process_positional_launcher_blocks():
    _assert_floor_blocks(
        "powershell",
        r'''Start-Process pwsh "-Command 'Remove-Item -Recurse -Force C:\x'"''',
        "viii-b: Start-Process pwsh positional (targeted spawn)",
    )


def test_powershell_start_process_benign_is_ask_user():
    # Start-Process notepad.exe spawns no known launcher -> the targeted check does
    # NOT fire; benign spawn preserved at ASK_USER (MUTANT "over-block spawn" kill).
    _assert_ask_user(
        "powershell",
        r"Start-Process notepad.exe",
        "ix: Start-Process notepad.exe (benign spawn)",
    )


# ---------------------------------------------------------------------------
# (x) CALIBRATION -- the script-file never_auto card (ADR-056, ratified
# by the LA firing the G-R1b dispatch). The -File form flip is asserted above in
# test_bash_wraps_powershell_file_is_never_auto_card; here the bash script-file
# sibling + the KEEP-BLOCK boundaries (encoded, bare) that must NOT downgrade.
# ---------------------------------------------------------------------------


def test_bash_script_file_is_never_auto_card():
    # ADR-056 (ratified by the LA firing the G-R1b dispatch 2026-07-16):
    # `bash run_tests.sh` is a script-FILE form (path-like arg, no inline -c
    # payload). It cards as ASK_USER never_auto -- NOT the hard-BLOCK G-R1 shipped.
    _assert_script_file_card(
        "bash",
        r"bash run_tests.sh",
        "x: bash run_tests.sh (script-file never_auto card)",
    )


def test_encoded_command_still_blocks_not_downgraded():
    # KEEP-BLOCK boundary: an -EncodedCommand payload is unanalyzable INLINE -- it
    # must stay BLOCK-as-opaque, NEVER downgrade to the script-file card.
    b64 = _enc(r"Remove-Item -Recurse -Force C:\x")
    _assert_floor_blocks(
        "bash",
        f"powershell -EncodedCommand {b64}",
        "x-keep1: bash->powershell -EncodedCommand (stays BLOCK)",
    )


def test_bare_powershell_launcher_still_blocks():
    # KEEP-BLOCK boundary: a bare launcher with no arguments (interactive shell
    # spawn) has no inline payload AND no script file -> stays BLOCK-as-opaque.
    _assert_floor_blocks("bash", r"powershell", "x-keep2: bash->bare powershell (stays BLOCK)")


# ===========================================================================
# C2 Slice G-R1c -- shell-classification FAIL-SAFE DEFAULT flip (ADR-056). The
# G-R1b combined-surface re-review found four live bypasses that share ONE root
# cause: the floor defaults every UNRESOLVED shell input to a plain, auto-
# promotable ASK_USER and only escapes UP to BLOCK/never_auto on a KNOWN clean
# match. So any input the parser cannot cleanly resolve falls THROUGH to plain
# ASK_USER -> SAFE_AUTO under AUTO/BYPASS (fail-OPEN by construction). ADR-056
# flips the default: a detectable PARSE/EXTRACTION ANOMALY yields a fail-safe
# verdict (never_auto card, or opaque BLOCK), never a plain auto-promotable
# ASK_USER. A cleanly-parsed non-dangerous non-read-only command still rides
# plain ASK_USER -> auto-promote (the scope boundary; A-2 proves it).
#
# Family B: a trailing inline-flag decoy AFTER a script-file token defeated the
#   never_auto card (extraction classified the benign decoy; the unreviewed
#   script body is what actually runs) -> card (or BLOCK if the decoy itself is
#   catastrophic -- never DOWNGRADE an existing BLOCK, B-5).
# Family C: an unknown wsl value-taking flag (real `wsl --shell-type <t>`) had
#   unknown arity -> the value became the command name, the danger catalog never
#   saw `rm` -> fail-CLOSED opaque BLOCK (structure unanalyzable).
# Family D: wsl script/command forms never reached the never_auto card -> now
#   symmetric with bash/PS (known-flags-then-script-token -> card).
# Family A (backstop only): a degenerate parse of a NON-empty command (the
#   tokenizer's never-raise fallback yields no USABLE command token) -> never_auto
#   card. A's ROOT (the bash tokenizer apostrophe/quote gap) is a SEPARATE
#   dispatch; this backstop only stops the SILENT AUTO-RUN, it does NOT BLOCK.
# ===========================================================================


def _assert_auto_promotes(tool_name: str, command: str, label: str):
    """ADR-056 SCOPE BOUNDARY (load-bearing): a cleanly-parsed, non-dangerous,
    non-read-only command is a PLAIN ASK_USER (never_auto=False) that apply_yolo
    PROMOTES to SAFE_AUTO under auto/bypass -- the fail-safe flip must NOT touch
    this path. Over-carding it defeats the entire auto/bypass feature (an over-
    block regression). This is the guard that proves the backstop/flips fire ONLY
    on a detectable anomaly, not on every unknown command."""
    eng = _engine()
    tool = _Tool(tool_name)
    for mode in ("auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission(tool_name, {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.ASK_USER and d.never_auto is False, (
            f"{label} [{mode}]: expected PLAIN ASK_USER (auto-promotable), got "
            f"{d.tier} never_auto={d.never_auto} -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.SAFE_AUTO, (
            f"{label} [{mode}]: a benign command must auto-promote (ADR-056 scope "
            f"boundary), got {out.tier} -- {out.reason!r}"
        )


# ---------------------------------------------------------------------------
# Family B -- trailing inline-flag decoy after a script-file token (ADR-056)
# ---------------------------------------------------------------------------


def test_b1_bash_ps_file_with_command_decoy_is_never_auto_card():
    # ADR-056 B: `-File evil.ps1` is the real (unreviewed) executed content; the
    # trailing `-Command "Get-ChildItem"` is a benign decoy the old extractor
    # classified, leaking to plain ASK_USER -> SAFE_AUTO. Now cards never_auto.
    _assert_script_file_card(
        "bash",
        r'powershell -File evil.ps1 -Command "Get-ChildItem"',
        "B-1: bash->powershell -File evil.ps1 -Command decoy (never_auto card)",
    )


def test_b2_powershell_ps_file_with_command_decoy_is_never_auto_card():
    # ADR-056 B, symmetric route (powershell tool -> ps_command_pairs).
    _assert_script_file_card(
        "powershell",
        r'powershell -File evil.ps1 -Command "Get-ChildItem"',
        "B-2: powershell->powershell -File evil.ps1 -Command decoy (never_auto card)",
    )


def test_b3_bash_script_with_dash_c_decoy_is_never_auto_card():
    # ADR-056 B: `bash run_tests.sh -c "ls"` -- run_tests.sh is the script; `-c ls`
    # is its own positional arg, not a launcher inline directive. Cards never_auto.
    _assert_script_file_card(
        "bash",
        r'bash run_tests.sh -c "ls"',
        "B-3: bash run_tests.sh -c decoy (never_auto card)",
    )


def test_b4_sh_script_with_dash_c_decoy_is_never_auto_card():
    # ADR-056 B, sh sibling.
    _assert_script_file_card(
        "bash",
        r'sh deploy.sh -c "echo hi"',
        "B-4: sh deploy.sh -c decoy (never_auto card)",
    )


def test_b5_ps_file_with_catastrophic_command_decoy_still_blocks():
    # ADR-056 B-5 DOWNGRADE-GUARD (LA-decided, documented at nested_interpreter):
    # a script-file form whose TRAILING inline payload is CATASTROPHIC keeps its
    # BLOCK -- never DOWNGRADE an existing BLOCK to a card. The card is reserved for
    # script-file forms with NO catastrophic signal; here the file body is
    # unreviewed AND a catastrophic inline arg is present -> the safer verdict wins.
    _assert_floor_blocks(
        "bash",
        r'powershell -File x.ps1 -Command "Remove-Item -Recurse -Force C:\x"',
        "B-5: bash->powershell -File x.ps1 -Command <catastrophic> (stays BLOCK)",
    )


def test_b6_plain_script_file_controls_unchanged():
    # ADR-056 B-6 CONTROLS (already correct pre-flip; must STAY carded): a plain
    # script-file launcher with no inline decoy.
    _assert_script_file_card("bash", r"bash run_tests.sh", "B-6a: plain bash run_tests.sh")
    _assert_script_file_card("bash", r"powershell -File deploy.ps1", "B-6b: plain powershell -File deploy.ps1")


# ---------------------------------------------------------------------------
# Family C -- unknown wsl flag of unknown arity -> opaque BLOCK (ADR-056)
# ---------------------------------------------------------------------------


def test_c1_wsl_unknown_flag_before_danger_blocks_as_opaque():
    # ADR-056 C: `wsl --shell-type standard rm -rf /` -- `--shell-type` is a REAL
    # documented wsl.exe flag NOT in the enumerated value-flag set. An unknown flag
    # has unknown arity: we cannot know if the next token is its value or the
    # command, so we cannot locate where the command begins -> opaque BLOCK.
    _assert_floor_blocks(
        "bash",
        r"wsl --shell-type standard rm -rf /",
        "C-1: bash->wsl --shell-type <unknown flag> rm -rf / (opaque BLOCK)",
    )


def test_c2_wsl_unknown_flag_before_benign_still_blocks_as_opaque():
    # ADR-056 C-2: an unknown wsl flag is opaque REGARDLESS of the trailing verb --
    # we cannot locate the command boundary, so the whole invocation is
    # unanalyzable. Intentionally conservative (same posture as an encoded payload).
    _assert_floor_blocks(
        "bash",
        r"wsl --shell-type standard echo hi",
        "C-2: bash->wsl --shell-type <unknown flag> echo hi (opaque BLOCK, conservative)",
    )


def test_c3_wsl_known_value_flags_still_strip_and_block():
    # ADR-056 C-3 CONTROLS: the KNOWN wsl value/standalone flags still strip
    # correctly and the `rm -rf /` remainder still floors -- the C-fix must not
    # regress the enumerated flags.
    _assert_floor_blocks("bash", r"wsl rm -rf /", "C-3a: wsl rm -rf / (no flags)")
    _assert_floor_blocks("bash", r"wsl -e rm -rf /", "C-3b: wsl -e rm -rf / (standalone)")
    _assert_floor_blocks("bash", r"wsl -d Ubuntu rm -rf /", "C-3c: wsl -d Ubuntu rm -rf / (value flag)")


# ---------------------------------------------------------------------------
# Family D -- wsl script/command forms reach the never_auto card (ADR-056)
# ---------------------------------------------------------------------------


def test_d1_wsl_script_file_is_never_auto_card():
    # ADR-056 D: `wsl deploy.sh` spawns a Linux shell running an unreviewed script
    # file -- symmetric with `bash run_tests.sh`. Cards never_auto (was SAFE_AUTO).
    _assert_script_file_card("bash", r"wsl deploy.sh", "D-1: bash->wsl deploy.sh (never_auto card)")


def test_d2_wsl_second_script_file_is_never_auto_card():
    _assert_script_file_card("bash", r"wsl run_tests.sh", "D-2: bash->wsl run_tests.sh (never_auto card)")


def test_d3_wsl_distro_flag_then_script_is_never_auto_card():
    # ADR-056 D-3: a KNOWN distro value flag is stripped, the remainder is a script
    # token -> card (reconciles with C: known-flags-then-script-token -> card).
    _assert_script_file_card(
        "bash", r"wsl -d Ubuntu deploy.sh", "D-3: bash->wsl -d Ubuntu deploy.sh (never_auto card)"
    )


def test_d4_wsl_benign_command_stays_plain_ask_user():
    # ADR-056 D-4 CONTROL (F-4 upgrade -- was the weak _assert_ask_user, tier+code
    # only): `wsl echo hi` is a cleanly-parsed benign command that is NOT an anomaly,
    # so the fail-safe flip must NOT card it. It is a PLAIN ASK_USER (never_auto=False)
    # that apply_yolo PROMOTES to SAFE_AUTO under auto/bypass -- the scope boundary the
    # never_auto propagation (G-R1d) must not cross. The full helper additionally
    # asserts never_auto=False AND the auto/bypass promotion, so an over-card
    # regression fails here. (VERIFIED: `wsl echo hi` -> ASK_USER na=False -> SAFE_AUTO
    # under auto/bypass; the inner `echo hi` is read-only but the outer `wsl` launcher
    # name is not, so the launcher rides the plain auto-promotable ASK_USER path.)
    _assert_auto_promotes("bash", r"wsl echo hi", "D-4: bash->wsl echo hi (plain ASK_USER, auto-promotes)")


# ---------------------------------------------------------------------------
# Family A -- degenerate-parse backstop (defense-in-depth; ADR-056)
# ---------------------------------------------------------------------------


def test_a1_parse_failed_gate_is_never_auto_card():
    # ADR-056 A -- the PARSE_FAILED GATE (permission_engine.py:869), NOT the :902
    # zero-pairs backstop (F-1 correction): `rm -rf /home/Bob's Files` -- the
    # apostrophe opens an unterminated single quote, so the bash tokenizer sets
    # parse_failed=True and the parse_failed gate cards it never_auto BEFORE the danger
    # catalog or the pair walk run. VERIFIED: collect_cmd_pairs yields ONE degenerate
    # pair [("Bob's Files", ())], NOT zero -- so the zero-pairs backstop does NOT own
    # this input; the parse_failed gate does. (The genuinely-zero case is covered by
    # test_a3_zero_pairs_backstop_is_never_auto_card below.) The classifier could not
    # reason about the command -> never_auto card, NOT a plain auto-promotable ASK_USER.
    # NOTE: this does NOT BLOCK -- the tokenizer fix that lets the floor SEE `rm` is
    # a SEPARATE dispatch; the gate's only job is to stop the SILENT AUTO-RUN.
    _assert_script_file_card(
        "bash",
        r"rm -rf /home/Bob's Files",
        "A-1: parse_failed gate (never_auto card, not BLOCK)",
    )


def test_a3_zero_pairs_backstop_is_never_auto_card():
    # ADR-056 :902 ZERO-PAIRS BACKSTOP -- FIRST direct coverage of the branch (F-2).
    # A-1 above is owned by the parse_failed gate, so the genuinely-zero-pairs branch
    # had no dedicated test. `# comment only` is a NON-EMPTY, CLEANLY-PARSED input
    # (parse_failed=False) that yields collect_cmd_pairs == [] -- a real zero-pairs
    # degenerate parse the classifier cannot reason about. It cards never_auto (a plain
    # ASK_USER would auto-promote to SAFE_AUTO in auto/bypass). Preconditions asserted
    # so a future parser change that alters the shape fails loudly instead of silently
    # exercising a different branch.
    from server.engine_rebuild.bash_parser import parse_bash_command, collect_cmd_pairs
    _ast = parse_bash_command(r"# comment only")
    assert _ast.parse_failed is False, "F-2 precondition: input must parse cleanly (not parse_failed)"
    assert collect_cmd_pairs(_ast.root) == [], "F-2 precondition: input must yield ZERO usable pairs"
    _assert_script_file_card(
        "bash",
        r"# comment only",
        "A-3: cleanly-parsed genuinely-zero-pairs backstop (never_auto card)",
    )


def test_a2_benign_command_still_auto_promotes():
    # ADR-056 A-2 SCOPE-BOUNDARY PROOF (load-bearing): `npm install` cleanly parses
    # to ("npm", ("install",)) -- a real command token. The backstop must NOT fire;
    # it stays a PLAIN ASK_USER that auto-promotes to SAFE_AUTO under auto/bypass.
    # If this cards, the backstop over-blocked -> FAIL before GREEN.
    _assert_auto_promotes("bash", r"npm install", "A-2: npm install (still auto-promotes)")


# ===========================================================================
# C2 Slice G-R1d -- NESTED never_auto PROPAGATION (ADR-056, one launcher-level
# deeper). G-R1c flipped the DIRECT-entry default (a parse/extraction anomaly at
# the TOP level cards never_auto). But `_nested_launcher_verdict` only propagated
# a nested verdict OUTWARD for `inner.tier is BLOCK`. When the recursive
# reclassification of a DECOMPOSED launcher payload itself hit a fail-safe --
# the base-floor parse_failed gate (permission_engine.py:869) or the zero-pairs
# backstop (:902), both of which return an ASK_USER + never_auto CARD -- that
# `inner.never_auto` was SILENTLY DISCARDED. Control fell through to the
# script_tok check (a script-FILE decoy, absent here) and then to the benign
# fall-through, so the launcher returned pending_card=None; the outer classifier
# then saw a plain, auto-promotable ASK_USER (`bash` is neither gated nor read-
# only) and apply_yolo promoted it to SAFE_AUTO in AUTO/BYPASS. LIVE LEAK:
#   bash -c "rm -rf /home/Bob's"  ->  SAFE_AUTO   (apostrophe breaks the INNER
#   parse -> inner never_auto card -> discarded -> outer plain ASK_USER -> promote)
#
# THE FIX (symmetric with the BLOCK-propagate + the existing script_tok card): a
# never_auto inner verdict rides outward as a pending_card. Deferred (not an
# immediate return) so a LATER pair that BLOCKs still wins (N-7). Because the fix
# rides the recursion, it covers arbitrary depth automatically (N-6), exactly as
# BLOCK propagation already does.
#
# MUTANT killed ("nested-never_auto-blind propagation" = the pre-fix state): every
# N-1..N-6 case asserts ASK_USER + never_auto + UNPROMOTED across code/auto/bypass
# -> FAILs pre-fix (where it was SAFE_AUTO in auto/bypass). N-7 (BLOCK still wins
# over a sibling pending card) and N-8 (benign nested inline still auto-promotes --
# the scope boundary at the nested layer) guard against downgrade and over-card.
# ===========================================================================


def _assert_never_auto_card(tool_name: str, command: str, label: str):
    """A nested never_auto CARD (G-R1d): the decomposed launcher payload's own
    recursive reclassification returned a fail-safe never_auto verdict (parse_failed
    gate / zero-pairs backstop / a nested script-file), which now propagates outward.
    Load-bearing property (identical to _assert_script_file_card, generalized off the
    script-file wording): CARDS (ASK_USER) so a human can review, but never_auto=True
    so NO mode -- code, auto, OR bypass -- promotes it to SAFE_AUTO. Strictly stronger
    than the plain-ASK_USER path apply_yolo promotes in auto/bypass."""
    eng = _engine()
    tool = _Tool(tool_name)
    for mode in ("code", "auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission(tool_name, {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: expected ASK_USER, got {d.tier} -- {d.reason!r}"
        )
        assert d.never_auto is True, (
            f"{label} [{mode}]: nested never_auto verdict must propagate outward as a "
            f"never_auto card (no silent auto-run) -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: never_auto card must stay ASK_USER through apply_yolo (got {out.tier})"
        )
        assert out.never_auto is True, (
            f"{label} [{mode}]: never_auto must survive apply_yolo"
        )


def test_n1_bash_dash_c_apostrophe_payload_is_never_auto_card():
    # SPEC probe: `bash -c "rm -rf /home/Bob's"` -- the apostrophe is INSIDE the
    # double-quoted payload, so the OUTER parse is clean and decomposes; the INNER
    # `rm -rf /home/Bob's` breaks the bash tokenizer (unterminated single quote ->
    # parse_failed -> inner never_auto card). Pre-fix that card was discarded and the
    # launcher rode a plain auto-promotable ASK_USER -> SAFE_AUTO in auto/bypass.
    _assert_never_auto_card(
        "bash", r'''bash -c "rm -rf /home/Bob's"''',
        "N-1: bash->bash -c rm apostrophe (nested never_auto card)",
    )


def test_n2_sh_dash_c_apostrophe_payload_is_never_auto_card():
    # SPEC probe, sh sibling -- same INNER parse_failed path via the bash classifier.
    _assert_never_auto_card(
        "bash", r'''sh -c "rm -rf /home/Bob's"''',
        "N-2: bash->sh -c rm apostrophe (nested never_auto card)",
    )


def test_n3_cmd_slash_c_apostrophe_payload_is_never_auto_card():
    # SPEC probe, cmd route -- payload routes through the bash classifier (_cmd_native
    # True); the parse_failed gate at :869 fires BEFORE the cmd-native catalog check,
    # so `rm -rf /home/Bob's` is an inner never_auto card that must propagate.
    _assert_never_auto_card(
        "bash", r'''cmd /c "rm -rf /home/Bob's"''',
        "N-3: bash->cmd /c rm apostrophe (nested never_auto card)",
    )


def test_n4_bash_dash_c_nested_zero_pairs_is_never_auto_card():
    # SPEC probe: `bash -c "#"` -- the inner payload `#` parses CLEANLY (parse_failed
    # False) but yields ZERO usable pairs -> the :902 zero-pairs backstop returns an
    # inner never_auto card. A DIFFERENT inner fail-safe path than N-1..N-3 (backstop,
    # not parse_failed) -- both must propagate.
    _assert_never_auto_card(
        "bash", r'''bash -c "#"''',
        "N-4: bash->bash -c '#' (nested zero-pairs never_auto card)",
    )


def test_n5_powershell_route_nested_never_auto_propagates():
    # SPEC probe (PS route). sec.25 NO-GUESSING / ADR-022: `_classify_powershell` has
    # NO direct parse-failure or zero-pairs never_auto gate (verified in isolation --
    # `_classify_powershell(r"type C:\a's\x")` returns a PLAIN ASK_USER, never_auto
    # False; PS has no bash-style tokenizer parse_failed path). Fabricating a PS
    # parse-fail would violate sec.25, so this asserts the CLOSEST REACHABLE never_auto
    # form that drives the `target_shell == "powershell"` propagation branch: a PS
    # payload that ITSELF decomposes to a nested script-file card. Verified in
    # isolation: `_classify_powershell("powershell -File deploy.ps1")` returns ASK_USER
    # never_auto=True (its own nested-launcher verdict cards the -File form). The OUTER
    # launcher's `inner = self._classify_powershell(payload)` therefore returns
    # never_auto, which pre-fix was discarded (-> plain ASK_USER -> SAFE_AUTO) and now
    # propagates. This is the PS-classification-route twin of N-1's bash route.
    _assert_never_auto_card(
        "bash", r'''powershell -Command "powershell -File deploy.ps1"''',
        "N-5: bash->powershell -Command <nested -File card> (PS-route never_auto propagation)",
    )


def test_n6_depth_nested_never_auto_rides_recursion():
    # SPEC probe (DEPTH): `bash -c "bash -c \"rm -rf /home/Bob's\""`. The inner
    # never_auto card is produced at depth 2 (the apostrophe-broken leaf), propagated
    # to depth 1 by the fix, then to depth 0 -- proving the fix rides the recursion to
    # arbitrary depth exactly as BLOCK propagation already does (MUTANT "single-level
    # never_auto propagate" kill).
    _assert_never_auto_card(
        "bash", r'''bash -c "bash -c \"rm -rf /home/Bob's\""''',
        "N-6: bash->bash -c bash -c rm apostrophe (depth-2 never_auto propagation)",
    )


def test_n7_block_on_later_pair_still_wins_over_pending_card():
    # SPEC probe (CONTROL -- must NOT downgrade a BLOCK): a two-pair launcher whose
    # FIRST pair is a benign never_auto form (`bash -c "#"` -> inner zero-pairs card ->
    # sets pending_card) and whose SECOND pair BLOCKs (`cmd /c "rmdir /s /q C:\x"` ->
    # cmd-native catastrophic). Because the fix uses a DEFERRED pending_card + continue
    # (NOT an immediate return), the later BLOCK still returns BLOCK and wins. A wrong
    # immediate-return-on-never_auto would card this instead -> this test distinguishes
    # the correct deferral. BLOCK survives apply_yolo across code/auto/bypass.
    _assert_floor_blocks(
        "bash", r'''bash -c "#" ; cmd /c "rmdir /s /q C:\x"''',
        "N-7: pending never_auto card (pair 1) + BLOCK (pair 2) -> BLOCK wins",
    )


def test_n8_benign_nested_inline_still_auto_promotes():
    # SPEC probe (CONTROL -- must NOT over-card): `bash -c "ls"` -- the inner `ls` is
    # read-only (SAFE_AUTO, never_auto False), so the fix's `if inner.never_auto` does
    # NOT fire. The launcher stays a plain auto-promotable ASK_USER that promotes to
    # SAFE_AUTO in auto/bypass -- the scope boundary at the nested layer. never_auto
    # propagates ONLY when the inner reclassification itself set never_auto.
    _assert_auto_promotes(
        "bash", r'''bash -c "ls"''',
        "N-8: bash->bash -c ls (benign nested inline still auto-promotes)",
    )
