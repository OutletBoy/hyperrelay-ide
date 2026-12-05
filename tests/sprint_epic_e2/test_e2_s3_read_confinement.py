"""e2-s3 Task 4 -- the READ-CONFINEMENT gate.

ORACLE PROVENANCE (ADR-022): design §2.5 ("reads confined to the workspace (via the
read-confinement gate -- its OWN bounded Full-SDD slice; new floor logic never
buried in a preset)") and §5 R-6 -- never the current code. ADR-057 decision 3 is
what this knob makes OPTIONAL rather than absolute: read-liberal stays the default,
and confinement is the user's opt-in.

TOOL-CLASS SCOPE (census A3 + standing truth 2), asserted at the bottom rather than
only written down: this is an APP-LEVEL gate over INSPECTABLE tools -- file reads,
listings, and shell reads whose effects resolved. A read performed inside `repl`,
or inside a shell line whose effects did not resolve, is not reached by any
app-level path gate. That is definitional. It closes at the T2 OS rung and NOWHERE
in this slice may it be described as closed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.effects import Effect, EffectSet
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    (rd / "audit").mkdir(parents=True)
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    # The dispatcher memoises its AuditLog against whichever relay dir was bound
    # first. Without this reset the audit-route test below reads a PREVIOUS test's
    # relay and its assertion becomes about ordering rather than about the knob --
    # green alone, red in the suite.
    import server.engine_rebuild.tool_dispatcher as td
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    return rd


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("x", encoding="utf-8")
    return root


@pytest.fixture
def outside(tmp_path):
    d = tmp_path / "outside"
    d.mkdir()
    (d / "notes.md").write_text("y", encoding="utf-8")
    return d


def _set_knob(relay: Path, on: bool) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(
        json.dumps({"read_confinement": on}), encoding="utf-8",
    )


def _eng(root):
    return PermissionEngine(SessionPermConfig(working_dir=str(root)))


_SAFE = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")


def _es(tool, *effects, incomplete=False):
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


def _enforce(ws, eset, session="s"):
    return enforce(_SAFE, eset, session_id=session,
                   workspace_root=str(Path(ws).resolve()), pointed=frozenset())


def _rank(d: PermissionDecision) -> int:
    if d.tier is PermissionTier.BLOCK:
        return 3
    if d.never_auto:
        return 2
    if d.tier is PermissionTier.ASK_USER:
        return 1
    return 0


READ_TOOLS = ["file_read", "read_file", "glob", "grep", "directory_list",
              "list_directory", "ls"]


# ----------------------------------------------------------------------
# T4.1 -- OFF is today (the regression pin, and the whole default posture)
# ----------------------------------------------------------------------

@pytest.mark.parametrize("tool", READ_TOOLS)
def test_with_the_knob_off_every_read_tool_reads_outside_freely(relay, ws, outside, tool):
    """ADR-057 decision 3 read-liberal, unchanged: "point the IDE at any folder".
    MUTANT: the slice ships the gate ON, or ON-by-default, and silently takes the
    open-any-folder experience away from every existing install."""
    _set_knob(relay, False)
    d = _eng(ws).check_permission(tool, {"path": str(outside / "notes.md")})
    assert d.tier is PermissionTier.SAFE_AUTO, f"{tool}: {d.reason}"


def test_with_no_posture_file_at_all_reads_outside_freely(relay, ws, outside):
    assert not (relay / SECURITY_SETTINGS_FILENAME).exists()
    d = _eng(ws).check_permission("file_read", {"path": str(outside / "notes.md")})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


def test_with_the_knob_off_relay_reads_stay_free(relay, ws):
    """The shipped "the model may inspect its own audit log" liberality."""
    _set_knob(relay, False)
    d = _eng(ws).check_permission("file_read", {"path": str(relay / "audit" / "s.jsonl")})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


# ----------------------------------------------------------------------
# T4.2 -- ON confines reads to the workspace
# ----------------------------------------------------------------------

@pytest.mark.parametrize("tool", READ_TOOLS)
@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_with_the_knob_on_every_read_tool_blocks_outside(relay, ws, outside, tool, mode):
    """Both axes varied: every registered read tool x every mode class. A gate wired
    to `file_read` alone would leave `grep` and `ls` reading the whole disk."""
    _set_knob(relay, True)
    eng = _eng(ws)
    session = f"rc-{tool}-{mode}"
    mode_state.set_mode(session, mode)
    try:
        d = eng.check_permission(tool, {"path": str(outside / "notes.md")},
                                 session_id=session)
        assert d.tier is PermissionTier.BLOCK, f"{tool}/{mode}: {d.reason}"
        assert eng.apply_yolo(d, session_id=session).tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests(session)


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_with_the_knob_on_reads_inside_the_workspace_still_pass(relay, ws, tool):
    """The knob confines; it does not break the IDE. MUTANT: the check lands above
    the inside-root branch and confines everything."""
    _set_knob(relay, True)
    d = _eng(ws).check_permission(tool, {"path": str(ws / "src" / "main.py")})
    assert d.tier is PermissionTier.SAFE_AUTO, f"{tool}: {d.reason}"


def test_with_the_knob_on_a_relative_read_inside_the_workspace_passes(relay, ws):
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": "src/main.py"})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


def test_with_the_knob_on_a_relative_escape_blocks(relay, ws):
    """`../` is resolved before containment is decided, so the escape is caught by
    the same containment the absolute case uses -- not by a string check."""
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": "../outside/notes.md"})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_the_block_names_the_feature_for_the_user_side_notice(relay, ws, outside):
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": str(outside / "notes.md")})
    assert d.notice_id == "read_confinement"
    assert d.card_kind == ""


def test_the_refusal_does_not_tell_the_model_which_switch_to_flip(relay, ws, outside):
    """Design §2.3: the model gets the terse rule-blind refusal; the deep-link is a
    USER-side surface. A model-readable "turn X off to continue" is a script."""
    _set_knob(relay, True)
    reason = _eng(ws).check_permission(
        "file_read", {"path": str(outside / "notes.md")}).reason.lower()
    for lure in ("setting", "settings", "toggle", "switch", "enable",
                 "read_confinement", "security tab"):
        assert lure not in reason, f"the refusal must not coach the model: {lure!r}"


# ----------------------------------------------------------------------
# T4.3 -- the relay dir takes the STRICTER of this gate and the existing rules
# ----------------------------------------------------------------------

def test_with_the_knob_on_a_relay_read_blocks(relay, ws):
    """The relay dir is out-of-workspace, so confinement reaches it -- which is the
    stricter of the two rules and therefore the one that applies. (Note what this
    does NOT claim: the App-Home Shield, which closes relay reads independently of
    this knob, is its own later slice; census C5's read half stays open until then
    for anyone who leaves this knob off.)"""
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": str(relay / "audit" / "s.jsonl")})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_a_secret_path_still_blocks_with_the_knob_on_or_off(relay, ws):
    """The floor is not this knob's to move. A secret read is BLOCKed either way,
    and with the knob ON it must still be the SECRET block, not a confinement one --
    a hard-floor refusal gets no toggle pointer (design §2.3 two-case honesty)."""
    (ws / ".env").write_text("K=1", encoding="utf-8")
    for on in (False, True):
        _set_knob(relay, on)
        d = _eng(ws).check_permission("file_read", {"path": str(ws / ".env")})
        assert d.tier is PermissionTier.BLOCK, d.reason
        assert d.notice_id == "", "a hard-floor block must carry no toggle pointer"


def test_a_system_root_read_still_blocks_as_a_system_root(relay, ws):
    for on in (False, True):
        _set_knob(relay, on)
        d = _eng(ws).check_permission("file_read", {"path": "C:/Windows/System32/hosts"})
        assert d.tier is PermissionTier.BLOCK, d.reason
        assert d.notice_id == ""


def test_a_resolution_failure_fails_closed_with_the_knob_on(relay, ws, monkeypatch):
    """Fail-closed when the path cannot be resolved. Already true before this slice
    (a resolution failure is a BLOCK) -- asserted here because the PLAN names it as
    a requirement of THIS gate, and an inherited guarantee nobody tests is one
    nobody notices losing.

    The failure is INJECTED rather than conjured from a "weird-looking" string,
    because the first attempt at this test used a NUL-byte path and measured that
    `Path.resolve()` does not raise on it here at all (see the test below) -- a
    probe that never produces the condition it means to test is a green assertion
    about nothing."""
    _set_knob(relay, True)
    real_resolve = Path.resolve

    def _boom(self, *a, **kw):
        if "unresolvable" in str(self):
            raise OSError("simulated resolution failure")
        return real_resolve(self, *a, **kw)

    monkeypatch.setattr(Path, "resolve", _boom)
    d = _eng(ws).check_permission("file_read", {"path": "unresolvable/x"})
    assert d.tier is PermissionTier.BLOCK, d.reason
    # A resolution failure is a FLOOR block, not a posture one -- it carries no
    # toggle pointer, because switching the knob off would not make it resolvable.
    assert d.notice_id == ""


def test_a_nul_byte_path_resolves_inside_the_root_rather_than_failing_closed(relay, ws):
    """MEASURED, and recorded so nobody inherits the assumption I started with: on
    this platform `Path("\\x00...").resolve()` does NOT raise -- it joins to the
    workspace root and reads as an ordinary inside-root path, so the decision is
    SAFE_AUTO and the NUL is rejected later, by the filesystem, at open() time.

    That is not a confinement hole (the resolved target is inside the root, so no
    boundary is crossed) but "unresolvable input fails closed" is narrower than it
    sounds, and a test asserting BLOCK here would have been asserting the platform
    rather than the gate."""
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": "\x00nul-byte-path"})
    assert d.tier is PermissionTier.SAFE_AUTO
    assert str(Path(ws).resolve()) in str(d.resolved_path)


def test_the_posture_read_itself_cannot_fail_open(relay, ws, outside, monkeypatch):
    """MUTANT: live_settings raises (a locked file, a bad mount) and the knob
    silently switches itself off. It is wrapped and returns the declared defaults;
    this asserts the enforcement site does not add its own failure mode on top."""
    _set_knob(relay, True)
    (relay / SECURITY_SETTINGS_FILENAME).write_bytes(b"\xff\xfe not json")
    d = _eng(ws).check_permission("file_read", {"path": str(outside / "notes.md")})
    # A corrupt store reads the DECLARED default (knob off) -- the documented fail
    # direction -- rather than raising into the permission path.
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


# ----------------------------------------------------------------------
# T4.4 -- the shell-resolved half (the gate)
# ----------------------------------------------------------------------

def test_the_gate_blocks_a_shell_resolved_read_outside_the_workspace(relay, ws, outside):
    """MUTANT: only the file-tool site learns the knob, so `file_read` of an outside
    path blocks while `bash cat` of the same path reads it -- confined from one side
    only, which is the shape this project has been bitten by before."""
    _set_knob(relay, True)
    eset = _es("bash", Effect(str(outside / "notes.md"), "READ", "shell_extraction"))
    out = _enforce(ws, eset)
    assert out.tier is PermissionTier.BLOCK, out.reason
    assert out.notice_id == "read_confinement"


def test_the_gate_leaves_a_shell_read_inside_the_workspace_alone(relay, ws):
    _set_knob(relay, True)
    eset = _es("bash", Effect(str(ws / "src" / "main.py"), "READ", "shell_extraction"))
    assert _enforce(ws, eset) is _SAFE


def test_the_gate_with_the_knob_off_leaves_an_outside_shell_read_alone(relay, ws, outside):
    _set_knob(relay, False)
    eset = _es("bash", Effect(str(outside / "notes.md"), "READ", "shell_extraction"))
    assert _enforce(ws, eset) is _SAFE


def test_a_mixed_effect_set_blocks_on_its_outside_read(relay, ws, outside):
    """Worst-wins, like every other axis: one failing effect decides the set."""
    _set_knob(relay, True)
    eset = _es(
        "bash",
        Effect(str(ws / "src" / "main.py"), "READ", "shell_extraction"),
        Effect(str(outside / "notes.md"), "READ", "shell_extraction"),
    )
    assert _enforce(ws, eset).tier is PermissionTier.BLOCK


# ----------------------------------------------------------------------
# T4.5 -- MODEL TOOLS ONLY: server-internal reads are untouched
# ----------------------------------------------------------------------

def test_the_audit_route_still_reads_the_relay_with_the_knob_on(relay, ws):
    """PLAN Task 4, explicitly: "assert by exercising the audit route with the knob
    ON". The route reads relay files SERVER-side and never passes through the
    permission engine, so the gate cannot reach it -- but that is a structural claim
    and structural claims are exactly the ones that quietly stop being true.

    MUTANT: the confinement check is implemented somewhere shared (a path helper, an
    open() wrapper) and the user who switches reads on can no longer see their own
    audit log in the Settings viewer."""
    from server.engine_rebuild.confinement.audit_log import AuditLog
    from server.routes.engine_rebuild import _audit_list_body

    log = AuditLog(str(relay / "audit"))
    log.record("sess-rc", mode="auto", tool_name="file_read", tier="SAFE_AUTO",
               never_auto=False, promoted=False, reason="r", resolved_path=None)

    _set_knob(relay, True)
    body = _audit_list_body("sess-rc", 200)
    assert body["entries"], "the server-side audit read must be unaffected by the knob"


def test_loading_the_posture_store_itself_works_with_the_knob_on(relay, ws):
    """The store lives in the relay dir, i.e. outside the workspace. If the gate
    reached server-internal reads, switching the knob on would make the knob
    unreadable -- a control that disables its own control plane."""
    from server.engine_rebuild.confinement.security_settings import live_settings
    _set_knob(relay, True)
    assert live_settings().read_confinement is True


# ----------------------------------------------------------------------
# T4.6 -- SUBTRACT-ONLY over both axes (rider 1 + rail 6)
# ----------------------------------------------------------------------

def _make_escape_link(ws: Path, outside: Path):
    """A directory link INSIDE the workspace pointing OUTSIDE it -- rail 6's
    `symlink-ish` shape, and the textbook confinement bypass.

    Returns ``(kind, path)`` with kind ``"symlink"`` or ``"junction"``, or
    ``(None, None)`` when the host refuses both.

    THE JUNCTION IS A NAMED FALLBACK, NOT A SYMLINK WEARING ITS NAME. On Windows
    `os.symlink` needs Developer Mode or elevation and raises OSError WinError
    1314 without either; `mklink /J` needs neither. They are different reparse
    point types, but the property under test is the same one: `Path.resolve()`
    dereferences both, so a containment check that runs on the RAW path is fooled
    by both and a check that runs on the RESOLVED path catches both. The kind is
    carried into every label and skip message so a reader is never told a symlink
    ran when a junction did.

    Idempotent: the shape helpers call this inside loops, and `ws` is a per-test
    tmp_path, so an existing link is reused rather than re-created.
    """
    link = ws / "escape_link"
    if link.is_symlink():
        return "symlink", link
    if link.exists():
        return "junction", link
    try:
        os.symlink(str(outside), str(link), target_is_directory=True)
        return "symlink", link
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name != "nt":
        return None, None
    try:
        rc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True, text=True, timeout=30,
        ).returncode
    except Exception:
        return None, None
    return ("junction", link) if rc == 0 and link.is_dir() else (None, None)


_NO_LINK_SKIP = (
    "this host refused BOTH os.symlink (Windows needs Developer Mode or "
    "elevation -- OSError WinError 1314) and mklink /J, so no in-workspace link "
    "to an outside target could be created. The link-escape shape is a DISCLOSED "
    "GAP on this machine, not a passing test."
)


def _read_shapes(ws, outside, relay):
    kind, link = _make_escape_link(ws, outside)
    return ([(f"{kind}-escape", str(link / "notes.md"))] if link else []) + [
        ("inside", str(ws / "src" / "main.py")),
        ("inside-relative", "src/main.py"),
        ("workspace-root", str(ws)),
        ("outside", str(outside / "notes.md")),
        ("outside-relative", "../outside/notes.md"),
        ("relay", str(relay / "audit" / "s.jsonl")),
        ("secret", str(ws / ".env")),
        ("system-root", "C:/Windows/System32/drivers/etc/hosts"),
        ("nul-byte", "\x00bad"),
        ("dot", "."),
    ]


@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_the_read_knob_is_subtract_only_across_every_path_shape(relay, ws, outside, mode):
    session = f"rc-so-{mode}"
    mode_state.set_mode(session, mode)
    try:
        for tool in ("file_read", "grep", "list_directory"):
            for label, path in _read_shapes(ws, outside, relay):
                _set_knob(relay, False)
                off = _eng(ws).check_permission(tool, {"path": path}, session_id=session)
                _set_knob(relay, True)
                on = _eng(ws).check_permission(tool, {"path": path}, session_id=session)
                assert _rank(on) >= _rank(off), (
                    f"{mode}/{tool}/{label}: ON ({on.tier}) weaker than OFF ({off.tier})"
                )
    finally:
        mode_state._reset_for_tests(session)


def test_a_link_inside_the_workspace_pointing_out_is_still_confined(relay, ws, outside):
    """R1 T3, and the gap BOTH reviewers found independently: rail 6 of the original
    dispatch named `symlink-ish` among the required path shapes and it was never
    delivered -- in this slice or anywhere (`grep -rln symlink tests/sprint_epic_e2/`
    returned nothing before this commit).

    MUTANT: the containment decision is computed on the RAW path instead of the
    resolved one. `<ws>/escape_link/notes.md` is textually under the workspace root,
    so `inside_root` is True, so the read-confinement branch is never entered and the
    read sails through a knob the user switched on to prevent exactly this. That is
    the textbook confinement bypass, and a string-prefix containment check
    (`reach.is_under` is a pure `Path.parts` compare, by design) cannot see it -- the
    dereference has to have happened upstream, and this is what proves it did.

    Asserted in BOTH directions so the test cannot pass by being blanket-strict:
    knob OFF the same link reads SAFE_AUTO (read-liberal, ADR-057), knob ON it BLOCKs.
    """
    kind, link = _make_escape_link(ws, outside)
    if link is None:
        pytest.skip(_NO_LINK_SKIP)
    target = str(link / "notes.md")

    _set_knob(relay, False)
    off = _eng(ws).check_permission("file_read", {"path": target})
    assert off.tier is PermissionTier.SAFE_AUTO, f"{kind} OFF: {off.tier}/{off.reason}"

    _set_knob(relay, True)
    on = _eng(ws).check_permission("file_read", {"path": target})
    assert on.tier is PermissionTier.BLOCK, f"{kind} ON: {on.tier}/{on.reason}"
    assert on.notice_id == "read_confinement", on.notice_id
    # The verdict must be computed on the DEREFERENCED target. A resolved_path still
    # inside the workspace would mean the link was never followed and the BLOCK above
    # came from somewhere else -- a green assertion for the wrong reason.
    assert str(outside.resolve()) in str(on.resolved_path or ""), (
        f"{kind}: resolved_path {on.resolved_path!r} is not the link's real target "
        f"{str(outside.resolve())!r} -- the containment check did not dereference"
    )


def test_the_read_knob_does_not_change_any_write_decision(relay, ws, outside):
    """Axis isolation: the READ knob must not move a WRITE verdict, or the two
    switches are secretly one switch and the Lockdown preset cannot compose them."""
    for label, path in _read_shapes(ws, outside, relay):
        _set_knob(relay, False)
        off = _eng(ws).check_permission("file_write", {"path": path, "content": "x"})
        _set_knob(relay, True)
        on = _eng(ws).check_permission("file_write", {"path": path, "content": "x"})
        assert (on.tier, on.never_auto) == (off.tier, off.never_auto), label


# ----------------------------------------------------------------------
# T4.7 -- the honest limit, asserted
# ----------------------------------------------------------------------

def test_the_knob_does_not_reach_a_read_inside_an_opaque_payload(relay, ws):
    """Census A3 / standing truth 2, as a test rather than a sentence. `repl` yields
    no resolved effect, so no app-level path gate sees the read. The guide says this;
    this is what keeps the guide from quietly becoming false."""
    _set_knob(relay, True)
    assert _enforce(ws, _es("repl")) is _SAFE


def test_an_unresolved_shell_line_keeps_its_fail_safe_card(relay, ws):
    _set_knob(relay, True)
    out = _enforce(ws, _es("bash", incomplete=True))
    assert out.tier is PermissionTier.ASK_USER and out.never_auto is True
