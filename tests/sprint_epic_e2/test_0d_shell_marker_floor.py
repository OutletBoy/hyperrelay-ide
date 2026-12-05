"""Slice 0d T1 -- the literal-system-marker floor on the SHELL route.

WHAT THIS PINS
--------------
A shell-resolved WRITE or DELETE whose effect path matches
`_matches_literal_system_marker` is a hard BLOCK in every mode -- the same
verdict the identical target already receives through a FILE tool at
`permission_engine.py:1360`.

WHAT IT DOES **NOT** PIN, stated here so a green run cannot be over-read
------------------------------------------------------------------------
This is a floor over the MAPPED VERB LIST, not over the action (ADR-073 LA
rider 1). READS of marker paths are DELIBERATELY out of scope -- deferred to a
separately ratified decision gated on the phantom-argument fix -- and
`test_a_bash_read_of_etc_passwd_is_NOT_refused_when_read_confinement_is_off`
remains green and remains the standing tripwire for that decision.

ORACLE PROVENANCE (ADR-022 -- current code is never its own oracle)
-------------------------------------------------------------------
  * the expected verdict: ADR-073's ruling, "a literal system-marker target
    reached through a shell tool receives the same hard BLOCK it already
    receives through a file tool", closing "TOWARD the floor";
  * the write-only scope: the ADR-073 LA scope ruling, "WRITES NOW; READS
    DEFERRED";
  * that a floor must not be described as a user-flippable setting:
    `permission_engine.py:973`'s own words, BLOCKs that "hold unconditionally
    (sec.3.4 floor)", plus e2-s3 design §2.3 (the model gets a rule-blind
    refusal that names no switch).

DISCRIMINATION (measured at HEAD before the fix, through this same chain)
-------------------------------------------------------------------------
    touch /etc/newfile.conf              auto=SAFE_AUTO   chat=ASK_USER
    touch C:/Windows/System32/x.dll      auto=SAFE_AUTO   chat=ASK_USER
    touch "c:/program files/x.dll"       auto=SAFE_AUTO   chat=ASK_USER
    rm /etc/hosts                        auto=SAFE_AUTO   chat=ASK_USER
    echo pwned > /etc/hosts              auto=SAFE_AUTO   chat=ASK_USER

None of those carries a dangerous pattern, so none of them is reached by the
§3.4 categorical floor. Every assertion below therefore witnesses THIS step and
not a pre-existing one.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import bypass_walls, grant_singleton
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    DANGEROUS_PATTERNS,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.bash_parser.walker import (
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.tools.bash_tool import BashTool

_MODES = ("chat", "code", "auto", "bypass")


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


def _set_knob(relay: Path, **flags) -> None:
    """Set the posture through the FILE the live seam actually reads."""
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


def _run(ws: Path, command: str, *, mode: str, session: str = "mk"):
    """The production chain, verbatim: check_permission -> resolve_effects ->
    gate.enforce -> apply_yolo (`tool_dispatcher.py:380-407`).

    Returns the FINAL decision -- the one that actually decides whether the
    command runs without asking. `resolve_effects` is the ENTRY POINT, never
    `_canon`: the entry point supplies every flag by construction, and `_canon`'s
    `posix_shell` defaults to a branch the bash path never takes.
    """
    sid = f"{session}-{mode}"
    mode_state.set_mode(sid, mode)
    tool = BashTool()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission("bash", params, session_id=sid, tool=tool)
    eset = resolve_effects("bash", params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root,
                    pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=tool, session_id=sid)


def _is_dangerous(command: str) -> bool:
    return has_dangerous_pattern(parse_bash_command(command), DANGEROUS_PATTERNS)


# ======================================================================
# THE WITNESS -- by name, end-to-end, in the mode where it was unprompted
# ======================================================================

def test_the_witness_a_shell_write_into_a_system_root_is_BLOCK_in_auto(ws, relay):
    """ADR-073's finding row, driven end-to-end and asserted BY NAME.

    The measured defect: this exact command returned **SAFE_AUTO** in auto --
    no card, no prompt -- while `file_write("C:/Windows/System32/x.dll")` is a
    hard BLOCK in every mode.

    Asserted as an ABSOLUTE verdict, never a relation. "Stricter than before"
    goes green on a dead gate; `is PermissionTier.BLOCK` does not.
    """
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, "touch C:/Windows/System32/x.dll", mode="auto")
    assert d.tier is PermissionTier.BLOCK, f"got {d.tier} ({d.reason})"


def test_the_witness_is_not_riding_the_categorical_danger_floor(ws):
    """The witness's own discriminator, asserted rather than argued.

    A criterion satisfiable by unfixed code cannot witness the change it exists
    to verify. `rm -rf /etc/passwd` blocks at HEAD via the §3.4 danger floor; the
    witness command must NOT match that classifier, or it would have blocked
    before this slice and would prove nothing.
    """
    assert _is_dangerous("rm -rf /etc/passwd") is True, (
        "precondition: the danger classifier must actually fire on something, "
        "or this control is vacuous"
    )
    assert _is_dangerous("touch C:/Windows/System32/x.dll") is False
    assert _is_dangerous("rm /etc/hosts") is False
    assert _is_dangerous("touch /etc/newfile.conf") is False


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("command", [
    "touch /etc/newfile.conf",                 # POSIX marker, WRITE
    "touch C:/Windows/System32/x.dll",         # drive-anchored marker, WRITE
    'touch "c:/program files/x.dll"',          # QUOTED -- unquoted, bash word-splits it
    "rm /etc/hosts",                           # DELETE, and NOT a dangerous pattern
    "echo pwned > /etc/hosts",                 # the redirect call site, not the arg one
    "cp payload.conf /etc/hosts",              # src/dest: the DEST is the marker
    "mv tool /usr/bin/",                       # src/dest with a DELETE source class
])
def test_a_writeish_marker_target_blocks_in_every_mode(ws, relay, mode, command):
    """Mode-blind, because a floor that holds only in the carding modes is the
    ADR-073 defect wearing a different hat: auto and bypass are exactly where
    the target was reachable unprompted."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode=mode)
    assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


# ======================================================================
# The floor's SHAPE -- a BLOCK with no grant path and no switch named
# ======================================================================

def test_the_refusal_names_what_was_refused_and_never_names_a_switch(ws, relay):
    """BCG (universal-clean-room-ip-sanitization §4): the refusal is composed
    from intent. It states WHAT was refused and its tool-class scope; a
    model-readable "turn X off to continue" would be a social-engineering
    script (e2-s3 design §2.3, the same rule `gate.py:220` already follows)."""
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "touch /etc/newfile.conf", mode="auto")
    reason = d.reason.lower()
    assert "system" in reason, d.reason
    for forbidden in ("turn ", "switch it", "setting", "enable", "disable",
                      "toggle", "option", "preference"):
        assert forbidden not in reason, f"the refusal points at a switch: {d.reason!r}"


def test_the_floor_stamps_no_card_kind_because_a_block_has_no_grant_path(ws, relay):
    """Stamping a card_kind would render scope buttons for a grant that cannot
    be made -- the reasoning `gate.py:215-217` already applies to the
    out-of-workspace BLOCK."""
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "touch /etc/newfile.conf", mode="auto")
    assert d.tier is PermissionTier.BLOCK, d.reason
    # `card_kind` and `notice_id` both default to "" on PermissionDecision --
    # asserted as falsy rather than `is None`, which is what the field would
    # actually be if it defaulted differently.
    assert not d.card_kind, d.card_kind
    assert not d.notice_id, (
        "notice_id names a user-flippable toggle, and this floor has none -- "
        f"stamping one points the user at a setting that would not help: {d.notice_id!r}"
    )


def test_the_floor_reports_the_offending_path(ws, relay):
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "touch /etc/newfile.conf", mode="auto")
    assert d.resolved_path == "/etc/newfile.conf", d.resolved_path


# ======================================================================
# PLACEMENT -- a design decision, so it is asserted, not left to reading order
# ======================================================================

def test_the_floor_dominates_the_out_of_workspace_toggle(ws, relay):
    """PLACEMENT, pinned behaviourally. The marker step sits ABOVE step 3, so
    with `out_of_workspace_write_block` ON the user is told the target is a
    system location -- NOT that a project setting is off.

    This is the §11 both-directions check in code: the toggle's wording implies
    that flipping it would let the write through, and for a marker path it
    would not. Describing a floor as a switch is an UNDERCLAIM about the
    protection, which passes every overclaim gate by construction.
    """
    _set_knob(relay, out_of_workspace_write_block=True)
    d = _run(ws, "touch /etc/newfile.conf", mode="chat")
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert d.notice_id != "out_of_workspace_write_block", (
        "the toggle answered for a floor -- a marker write is refused whatever "
        f"that setting says, but the user is being told otherwise: {d.reason!r}"
    )


def test_the_secret_floor_keeps_answering_for_a_path_that_is_ALSO_a_marker(ws, relay):
    """The other placement edge, and the only one that is observable: the new
    step sits BELOW the secret denylist, so a path in BOTH classes is still
    reported as the secret it is.

    `/etc/.env` is the overlap, measured: `is_secret_path` True AND
    `_matches_literal_system_marker` returns `/etc/`. Floors must keep reporting
    THEMSELVES -- a user told "system location" about a credential file has been
    given the less useful of two true answers.
    """
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "echo x > /etc/.env", mode="auto")
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert "secret" in d.reason.lower(), d.reason


def test_the_relay_safety_state_write_is_still_not_auto_runnable(ws, relay):
    """No-regression on step 2b's class. Not asserted as a specific TIER,
    because this command is caught EARLIER than the gate -- by the engine's
    raw-text safety-state layer, which returns a never_auto card that
    `gate.py:112` passes straight through. The invariant that matters, and the
    only one this file is entitled to claim, is that it never auto-runs."""
    _set_knob(relay, out_of_workspace_write_block=False)
    target = str(relay / "a3_overseer.json").replace("\\", "/")
    d = _run(ws, f'echo x > "{target}"', mode="auto")
    assert d.tier is not PermissionTier.SAFE_AUTO, d.reason
    # realauto-a (649e9860a): auto mode refuses through bypass's ONE wall check,
    # so the refusal names the protected-files wall, not the raw-text layer.
    assert bypass_walls.wall_from_reason(d.reason) == bypass_walls.WALL_PROTECTED, d.reason


# ======================================================================
# THE CONTROLS -- without these the assertions above pass on "block everything"
# ======================================================================

def test_an_out_of_workspace_write_to_a_NON_marker_path_is_not_blocked_by_this(ws, relay):
    """The tautology control. An ordinary outside write still cards (it is the
    reach card's job), so the floor above is discriminating on the MARKER and
    not merely on being outside the workspace."""
    _set_knob(relay, out_of_workspace_write_block=False)
    outside = str(Path(ws).resolve().parent / "sibling.txt").replace("\\", "/")
    d = _run(ws, f'touch "{outside}"', mode="chat")
    assert d.tier is PermissionTier.ASK_USER, f"got {d.tier} ({d.reason})"
    assert d.card_kind == "reach", d.card_kind


def test_an_in_workspace_write_is_untouched(ws, relay):
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "touch inside.txt", mode="auto")
    assert d.tier is PermissionTier.SAFE_AUTO, f"got {d.tier} ({d.reason})"


@pytest.mark.parametrize("command", [
    "cat /etc/passwd",
    "cat /usr/share/doc/readme.txt",
    "head -n 5 /var/log/app/error.log",
])
def test_a_READ_of_a_marker_path_is_deliberately_NOT_blocked_by_this_floor(ws, relay, command):
    """THE SCOPE LIMIT, pinned so it cannot be widened by accident.

    Reads are LA-deferred to a separately ratified decision gated on the
    phantom-argument fix (`grep -r "/etc/passwd" .` captures the search PATTERN
    as a READ path, so a read floor would refuse a workspace-only search while
    naming a path the user never intended to read). Widening this step to READ
    without that ruling would ship that false-positive class.

    If this goes red, the read half was implemented -- go and get the ruling,
    then delete this test deliberately rather than adjusting it.
    """
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode="chat")
    assert d.tier is not PermissionTier.BLOCK, d.reason
