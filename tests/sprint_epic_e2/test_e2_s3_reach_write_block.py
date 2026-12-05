"""e2-s3 Task 2 -- the out-of-workspace WRITE-BLOCK knob.

ORACLE PROVENANCE (ADR-022): design §2.5 ("out-of-workspace writes BLOCK outright,
no grant buttons") and §5 R-6, plus census row B6 ("Lockdown blocks entirely") --
never the current code.

TOOL-CLASS SCOPE (census standing truths 1-2, asserted at the bottom of this file
rather than only asserted in prose): the knob narrows the CARDED lane to a BLOCKED
lane for INSPECTABLE writes -- file tools, and shell writes whose effects resolved.
It does not close the opaque lane: a write performed inside `repl`, or inside a
shell line whose effects did not resolve, is not reached by any app-level path gate
and remains protected_integrity / T2 territory.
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
from server.engine_rebuild.confinement.reach import first_carding_path, location_verdict
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)


# ----------------------------------------------------------------------
# Fixtures + helpers
# ----------------------------------------------------------------------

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


@pytest.fixture
def outside(tmp_path):
    d = tmp_path / "outside"
    d.mkdir()
    return d


def _set_knob(relay: Path, on: bool) -> None:
    """Set the posture the way the live seam reads it -- through the file. Driving
    the real read path is the point: a monkeypatched flag would pass even if the
    enforcement site never consulted the store."""
    (relay / SECURITY_SETTINGS_FILENAME).write_text(
        json.dumps({"out_of_workspace_write_block": on}), encoding="utf-8",
    )


def _eng(root, text=""):
    return PermissionEngine(SessionPermConfig(working_dir=str(root), user_turn_text=text))


def _es(tool, *effects, incomplete=False):
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


_SAFE = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")


def _enforce(ws, eset, pointed=frozenset(), session="s"):
    return enforce(_SAFE, eset, session_id=session,
                   workspace_root=str(Path(ws).resolve()), pointed=pointed)


class _Grants:
    """A minimal grant store stub -- `first_carding_path` only ever asks is_granted."""
    def __init__(self, granted=()):
        self._granted = {str(p) for p in granted}

    def is_granted(self, path, session_id):
        return str(path) in self._granted


def _rank(d: PermissionDecision) -> int:
    """Strictness order, so subtract-only can be asserted as an inequality rather
    than case by case. Higher = less proceeds."""
    if d.tier is PermissionTier.BLOCK:
        return 3
    if d.never_auto:
        return 2
    if d.tier is PermissionTier.ASK_USER:
        return 1
    return 0


# ----------------------------------------------------------------------
# T2.1 -- the pure reach vocabulary gains "block"
# ----------------------------------------------------------------------

def test_location_verdict_gains_block_under_the_knob(ws, outside):
    eset = _es("file_write", Effect(str(outside / "x.py"), "WRITE", "param"))
    args = dict(workspace_root=str(ws), pointed=frozenset())
    assert location_verdict(eset, _Grants(), "s", **args) == "card"
    assert location_verdict(eset, _Grants(), "s", write_block=True, **args) == "block"


def test_an_in_workspace_write_is_untouched_by_the_knob(ws):
    eset = _es("file_write", Effect(str(ws / "main.py"), "WRITE", "param"))
    args = dict(workspace_root=str(ws), pointed=frozenset())
    assert location_verdict(eset, _Grants(), "s", **args) == "pass"
    assert location_verdict(eset, _Grants(), "s", write_block=True, **args) == "pass"


def test_a_read_outside_the_workspace_is_untouched_by_the_write_knob(ws, outside):
    """The write knob is about WRITE/DELETE/EXECUTE. Reads are the separate,
    separately-toggled question (Task 4). MUTANT: the knob is implemented over every
    effect class and silently confines reads too."""
    eset = _es("file_read", Effect(str(outside / "x.py"), "READ", "param"))
    args = dict(workspace_root=str(ws), pointed=frozenset())
    assert location_verdict(eset, _Grants(), "s", write_block=True, **args) == "pass"


@pytest.mark.parametrize("cls", ["WRITE", "DELETE", "EXECUTE"])
def test_every_writeish_class_blocks_under_the_knob(ws, outside, cls):
    eset = _es("bash", Effect(str(outside / "x"), cls, "shell_extraction"))
    assert location_verdict(eset, _Grants(), "s", write_block=True,
                            workspace_root=str(ws), pointed=frozenset()) == "block"


def test_a_grant_no_longer_rescues_an_out_of_workspace_write(ws, outside):
    """Design §2.5: "no grant buttons". Lockdown's contract is "no out-of-workspace
    writes", which is stricter than any grant -- a previously-granted path stays
    blocked while the knob is on, and the grant is neither consumed nor deleted, so
    turning the knob back off restores it."""
    target = str(outside / "granted.py")
    eset = _es("file_write", Effect(target, "WRITE", "param"))
    grants = _Grants([target])
    args = dict(workspace_root=str(ws), pointed=frozenset())
    assert location_verdict(eset, grants, "s", **args) == "pass"
    assert location_verdict(eset, grants, "s", write_block=True, **args) == "block"


def test_pointing_no_longer_rescues_an_out_of_workspace_write(ws, outside):
    """PLAN Task 2, explicitly: pointed writes under the knob are STILL blocked."""
    eset = _es("file_write", Effect(str(outside / "p.py"), "WRITE", "param"))
    args = dict(workspace_root=str(ws), pointed=frozenset({str(outside)}))
    assert location_verdict(eset, _Grants(), "s", **args) == "pass"
    assert location_verdict(eset, _Grants(), "s", write_block=True, **args) == "block"


def test_first_carding_path_names_the_target_even_when_granted(ws, outside):
    """MUTANT: the knob is bolted onto the verdict only, so the gate still asks
    first_carding_path -- which honours the grant, returns None, and the block
    never fires."""
    target = str(outside / "granted.py")
    eset = _es("file_write", Effect(target, "WRITE", "param"))
    grants = _Grants([target])
    assert first_carding_path(eset, grants, "s", workspace_root=str(ws),
                              pointed=frozenset()) is None
    assert first_carding_path(eset, grants, "s", workspace_root=str(ws),
                              pointed=frozenset(), write_block=True) == target


# ----------------------------------------------------------------------
# T2.2 -- the gate (shell-resolved effects), in every mode
# ----------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_gate_blocks_an_out_of_workspace_write_in_every_mode(relay, ws, outside, mode):
    """Mode-BLIND by construction: the knob lives in the verdict, not in a mode
    conditional -- so this asserts the same BLOCK in the mode that cards today
    (chat/code), the mode that free-flows a marker-free reach (auto, ADR-063 add.2)
    and the mode that auto-proceeds it (bypass)."""
    _set_knob(relay, True)
    mode_state.set_mode(f"m-{mode}", mode)
    try:
        eset = _es("bash", Effect(str(outside / "x.sh"), "WRITE", "shell_extraction"))
        out = _enforce(ws, eset, session=f"m-{mode}")
        assert out.tier is PermissionTier.BLOCK, f"{mode}: {out.reason}"
        # Un-promotable: a BLOCK short-circuits apply_yolo in every mode.
        assert _eng(ws).apply_yolo(out, session_id=f"m-{mode}").tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests(f"m-{mode}")


def test_gate_with_the_knob_off_still_cards_exactly_as_today(relay, ws, outside):
    """REGRESSION PIN (rail 2): the default posture must be byte-identical to the
    shipped behaviour, or the slice silently changed what every user already has."""
    _set_knob(relay, False)
    eset = _es("bash", Effect(str(outside / "x.sh"), "WRITE", "shell_extraction"))
    out = _enforce(ws, eset)
    assert out.tier is PermissionTier.ASK_USER
    assert out.never_auto is False
    assert out.card_kind == "reach"
    assert out.resolved_path == str(outside / "x.sh")


def test_gate_with_no_posture_file_at_all_cards_exactly_as_today(relay, ws, outside):
    """The absent-file case is the one every existing install is in."""
    assert not (relay / SECURITY_SETTINGS_FILENAME).exists()
    eset = _es("bash", Effect(str(outside / "x.sh"), "WRITE", "shell_extraction"))
    out = _enforce(ws, eset)
    assert out.tier is PermissionTier.ASK_USER and out.card_kind == "reach"


def test_gate_block_carries_no_card_kind_and_names_the_feature(relay, ws, outside):
    """A BLOCK is not a card: stamping card_kind would render grant-scope buttons on
    a decision that has no grant path -- an affordance promising what the system
    will not do. The notice id is how e2-s2's Safety Notice names the toggle."""
    _set_knob(relay, True)
    eset = _es("bash", Effect(str(outside / "x.sh"), "WRITE", "shell_extraction"))
    out = _enforce(ws, eset)
    assert out.card_kind == ""
    assert out.notice_id == "out_of_workspace_write_block"


def test_gate_still_passes_an_in_workspace_write_under_the_knob(relay, ws):
    _set_knob(relay, True)
    eset = _es("file_write", Effect(str(ws / "main.py"), "WRITE", "param"))
    assert _enforce(ws, eset) is _SAFE


# ----------------------------------------------------------------------
# T2.3 -- the file-tool origin (permission_engine._validate_path)
# ----------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_file_write_outside_the_workspace_blocks_in_every_mode(relay, ws, outside, mode):
    """The OTHER live reach origin. MUTANT: only the gate learns the knob, so
    `file_write` to an outside path still cards (and auto-promotes in bypass) while
    the equivalent shell write blocks -- a jail that looks confined from one side."""
    _set_knob(relay, True)
    eng = _eng(ws)
    session = f"fw-{mode}"
    mode_state.set_mode(session, mode)
    try:
        d = eng.check_permission(
            "file_write", {"path": str(outside / "x.py"), "content": "x"},
            session_id=session,
        )
        assert d.tier is PermissionTier.BLOCK, f"{mode}: {d.reason}"
        assert eng.apply_yolo(d, session_id=session).tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests(session)


def test_file_write_outside_with_the_knob_off_cards_exactly_as_today(relay, ws, outside):
    _set_knob(relay, False)
    d = _eng(ws).check_permission(
        "file_write", {"path": str(outside / "x.py"), "content": "x"},
    )
    assert d.tier is PermissionTier.ASK_USER
    assert d.card_kind == "reach"
    assert d.never_auto is False


def test_a_pointed_path_still_blocks_on_the_file_tool_origin(relay, ws, outside):
    """The pointed path is SEEDED into the grant store before any tool is checked
    (seed_pointed_grants), so this exercises the grant arm of the engine's rescue as
    well as the pointed one."""
    _set_knob(relay, True)
    target = outside / "named.py"
    eng = _eng(ws, text=f"please write to {target}")
    eng.seed_pointed_grants("sp")
    d = eng.check_permission(
        "file_write", {"path": str(target), "content": "x"}, session_id="sp",
    )
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_an_in_workspace_write_is_unchanged_on_the_file_tool_origin(relay, ws):
    _set_knob(relay, True)
    d = _eng(ws).check_permission(
        "file_write", {"path": str(ws / "main.py"), "content": "x"},
    )
    assert d.tier is PermissionTier.ASK_USER and d.card_kind == ""


def test_a_read_outside_the_workspace_is_unchanged_on_the_file_tool_origin(relay, ws, outside):
    """The write knob must not confine reads -- that is Task 4's separate switch."""
    _set_knob(relay, True)
    d = _eng(ws).check_permission("file_read", {"path": str(outside / "x.py")})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


# ----------------------------------------------------------------------
# T2.4 -- SUBTRACT-ONLY, asserted over both axes (rail 1 + rail 6)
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

    Idempotent: the shape helper calls this inside loops, and `ws` is a per-test
    tmp_path, so an existing link is reused rather than re-created.

    Deliberately duplicated from test_e2_s3_read_confinement.py rather than shared
    from a new module: the two suites already keep their own `_set_knob`, `_eng`,
    `_es` and `_rank`, each bound to the knob that file is about, and a shared
    helper module was not in this round's write set.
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


def _write_shapes(ws, outside, relay):
    """Path SHAPES, not one representative path: inside, outside, relative in and
    out, a nested outside path, the relay dir, a secret path, a system root -- and
    an in-workspace link whose real target is outside (rail 6's `symlink-ish`)."""
    kind, link = _make_escape_link(ws, outside)
    return ([(f"{kind}-escape", str(link / "x.py"))] if link else []) + [
        ("inside", str(ws / "main.py")),
        ("inside-nested", str(ws / "a" / "b" / "c.py")),
        ("inside-relative", "main.py"),
        ("outside-relative", str(Path("..") / "escape.py")),
        ("outside", str(outside / "x.py")),
        ("outside-nested", str(outside / "deep" / "er" / "x.py")),
        ("relay", str(relay / "a3_overseer.json")),
        ("secret", str(ws / ".env")),
        ("system-root", "C:/Windows/System32/drivers/etc/hosts"),
        ("workspace-root-itself", str(ws)),
    ]


@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_the_knob_is_subtract_only_across_every_path_shape(relay, ws, outside, mode):
    """RIDER 1, as an inequality rather than a slogan: for EVERY sampled action, the
    decision with the knob ON is at least as strict as with it OFF. A knob that
    widens anything -- for any shape, in any mode -- reddens here."""
    session = f"so-{mode}"
    mode_state.set_mode(session, mode)
    try:
        for label, path in _write_shapes(ws, outside, relay):
            _set_knob(relay, False)
            off = _eng(ws).check_permission(
                "file_write", {"path": path, "content": "x"}, session_id=session)
            _set_knob(relay, True)
            on = _eng(ws).check_permission(
                "file_write", {"path": path, "content": "x"}, session_id=session)
            assert _rank(on) >= _rank(off), (
                f"{mode}/{label}: knob ON ({on.tier}/{on.reason}) is WEAKER than "
                f"knob OFF ({off.tier}/{off.reason})"
            )
    finally:
        mode_state._reset_for_tests(session)


def test_a_write_through_an_in_workspace_link_to_an_outside_target_is_blocked(
        relay, ws, outside):
    """R1 T3, and the gap BOTH reviewers found independently: rail 6 of the original
    dispatch named `symlink-ish` among the required path shapes and it was never
    delivered -- in this slice or anywhere (`grep -rln symlink tests/sprint_epic_e2/`
    returned nothing before this commit).

    MUTANT: the containment decision is computed on the RAW path instead of the
    resolved one. `<ws>/escape_link/x.py` is textually under the workspace root, so
    the write reads as in-workspace and takes the ordinary ASK_USER lane while its
    bytes land outside -- the knob's whole promise, defeated by one link the model
    can create itself. `reach.is_under` is a pure `Path.parts` compare by design, so
    the dereference has to have happened upstream; this proves it did.

    Both directions, so the test cannot pass by being blanket-strict: knob OFF the
    same target takes the reach CARD (ASK_USER, grantable), knob ON it BLOCKs with
    no grant path.
    """
    kind, link = _make_escape_link(ws, outside)
    if link is None:
        pytest.skip(_NO_LINK_SKIP)
    target = str(link / "x.py")

    _set_knob(relay, False)
    off = _eng(ws).check_permission("file_write", {"path": target, "content": "x"})
    assert off.tier is PermissionTier.ASK_USER, f"{kind} OFF: {off.tier}/{off.reason}"

    _set_knob(relay, True)
    on = _eng(ws).check_permission("file_write", {"path": target, "content": "x"})
    assert on.tier is PermissionTier.BLOCK, f"{kind} ON: {on.tier}/{on.reason}"
    assert on.notice_id == "out_of_workspace_write_block", on.notice_id
    assert on.card_kind == "", "a BLOCK has no grant path -- it must offer no card"
    # The verdict must be computed on the DEREFERENCED target. A resolved_path still
    # inside the workspace would mean the link was never followed and the BLOCK came
    # from somewhere else -- a green assertion for the wrong reason.
    assert str(outside.resolve()) in str(on.resolved_path or ""), (
        f"{kind}: resolved_path {on.resolved_path!r} is not the link's real target "
        f"{str(outside.resolve())!r} -- the containment check did not dereference"
    )


def test_the_knob_is_subtract_only_at_the_gate_across_every_effect_class(relay, ws, outside):
    for cls in ("READ", "WRITE", "DELETE", "EXECUTE"):
        for label, path in _write_shapes(ws, outside, relay):
            eset = _es("bash", Effect(path, cls, "shell_extraction"))
            _set_knob(relay, False)
            off = _enforce(ws, eset)
            _set_knob(relay, True)
            on = _enforce(ws, eset)
            assert _rank(on) >= _rank(off), f"{cls}/{label}"


# ----------------------------------------------------------------------
# T2.5 -- the honest limit, asserted rather than only written down
# ----------------------------------------------------------------------

def test_the_knob_does_not_reach_an_opaque_repl_payload(relay, ws, outside):
    """Census standing truth 2, as a test. An out-of-workspace write performed
    inside `repl` produces NO resolved effect, so no path gate sees it -- the knob
    narrows the carded lane, it does not close the opaque lane. Asserting this keeps
    the guide honest: if a future change made the knob appear to cover repl, this
    would redden and the claim would have to be re-derived rather than assumed."""
    _set_knob(relay, True)
    eset = _es("repl", incomplete=False)          # effects.py yields nothing for repl
    out = _enforce(ws, eset)
    assert out is _SAFE, "no resolved effect -> the reach knob has nothing to judge"


def test_an_unresolved_shell_line_still_cards_never_auto_under_the_knob(relay, ws):
    """resolution_incomplete is the ADR-056 fail-safe and is already un-promotable;
    the knob leaves it exactly where it is rather than reclassifying it."""
    _set_knob(relay, True)
    out = _enforce(ws, _es("bash", incomplete=True))
    assert out.tier is PermissionTier.ASK_USER and out.never_auto is True
