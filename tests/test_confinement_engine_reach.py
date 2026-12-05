"""T1-c engine reach (Tasks 1-2): the SessionPermConfig.user_turn_text field,
user-pointed-path extraction + session-grant seeding, the process-wide grant
singleton, and the `_validate_path` read-liberal / grant relaxation enforcer
battery (ADR-057).

The relaxation is NET-NEW behavior: today `_validate_path` hard-BLOCKs every
out-of-root path; after T1-c an out-of-root READ is SAFE_AUTO (read-liberal;
egress-contained), an ungranted out-of-root WRITE is a never_auto reach card
that survives bypass, and a granted/user-pointed out-of-root WRITE is a plain
(auto-promotable) ASK_USER. Secret paths still hard-BLOCK from anywhere.
"""
import pytest
from pathlib import Path

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.confinement import grant_singleton


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "main.py").write_text("x", encoding="utf-8")
    return root


def _eng(root, text=""):
    return PermissionEngine(
        SessionPermConfig(working_dir=str(root), user_turn_text=text)
    )


# --- Task 1: config field + pointed extraction + grant seeding + singleton ---

def test_config_user_turn_text_defaults_empty():
    cfg = SessionPermConfig(working_dir=".")
    assert cfg.user_turn_text == ""


def test_engine_extracts_pointed_paths_from_turn_text(tmp_path):
    target = tmp_path / "notes.md"
    cfg = SessionPermConfig(
        working_dir=str(tmp_path), user_turn_text=f'please read "{target}"'
    )
    eng = PermissionEngine(cfg)
    assert str(target.resolve()) in eng.pointed


def test_seed_pointed_grants_records_session_grant(tmp_path):
    outside = tmp_path / "outside" / "doc.txt"
    cfg = SessionPermConfig(
        working_dir=str(tmp_path / "ws"), user_turn_text=f"@{outside}"
    )
    eng = PermissionEngine(cfg)
    eng.seed_pointed_grants("sessP")
    assert grant_singleton.get_grant_store().is_granted(
        str(outside.resolve()), "sessP"
    )


def test_grant_store_singleton_identity():
    assert grant_singleton.get_grant_store() is grant_singleton.get_grant_store()


class _AtLiveSite(Exception):
    """Raised by the live site's spy: the request went far enough."""


def _turn_texts(tmp_path, monkeypatch, body):
    """The ``user_turn_text`` each SessionPermConfig construction site was
    given for one request through the real route (``_stream``): the offered
    registry's (the parser) and the live engine's (``_stream_parsed``). The
    request stops at the live site; nothing is sent."""
    from unittest.mock import MagicMock

    import server.routes.engine_rebuild_stream as live
    import server.routes.stream_request_parser as offered
    from server.routes.shared_state import state
    from test_keypool_continue_request import AGENT, FakeManager, GEMINI, _chat, _roster

    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"))
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    (tmp_path / "relay").mkdir(parents=True, exist_ok=True)
    _chat(tmp_path)
    record = {"name": "Gem", "provider": "google", "model": GEMINI, "api_key_pool": "pool_w"}
    for module in (offered, live):
        monkeypatch.setattr(module, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(offered, "model_supports_tool_calling", lambda m, *_a: False)
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: FakeManager(_roster(1)),
                        raising=False)
    monkeypatch.setattr(live, "_resolve_handoff_context", lambda data, cfg: (None, None, None))
    seen: dict = {}

    def spy(site, stop):
        def build(**kw):
            seen[site] = kw.get("user_turn_text")
            if stop:
                raise _AtLiveSite()
            return SessionPermConfig(**kw)
        return build
    monkeypatch.setattr(offered, "SessionPermConfig", spy("offered", False))
    monkeypatch.setattr(live, "SessionPermConfig", spy("live", True))
    with pytest.raises(_AtLiveSite):
        live._stream(MagicMock(), dict({"chat": "chat.json", "agent_id": AGENT}, **body))
    return seen


def test_both_construction_sites_thread_same_turn_text(tmp_path, monkeypatch):
    """Divergence tripwire, as behaviour (keypool-c1g item 7): BOTH
    SessionPermConfig construction sites are given the same turn text, so
    pointed-path extraction never diverges between the live engine and the
    offered registry -- a new message's words, and a Continue's question
    (keypool-c1d fold 8: the question the paused reply answers, whatever
    words the Continue's request carried)."""
    assert _turn_texts(tmp_path / "send", monkeypatch, {"message": "read notes.md"}) == {
        "offered": "read notes.md", "live": "read notes.md"}
    continued = _turn_texts(tmp_path / "continue", monkeypatch,
                            {"continue_of": "msg_paused000", "message": "stray words"})
    assert continued == {"offered": "the ask", "live": "the ask"}


# --- Task 2: _validate_path relaxation enforcer battery ---

def test_out_of_root_read_is_safe_auto(ws, tmp_path):
    outside = tmp_path / "other.txt"
    outside.write_text("y", encoding="utf-8")
    d = _eng(ws).check_permission("file_read", {"path": str(outside)})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


def test_out_of_root_secret_read_still_blocks(ws, tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("K=1", encoding="utf-8")
    d = _eng(ws).check_permission("file_read", {"path": str(secret)})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_out_of_root_ungranted_write_is_plain_reach_card(ws, tmp_path):
    # T1-e1s / ADR-058: an ungranted out-of-root write is NO LONGER a never_auto
    # floor card -- it is a PLAIN ASK_USER reach card (card_kind still "reach" so
    # the scope buttons render), so bypass's promotion path can auto-proceed it.
    # (FLIPPED from test_out_of_root_ungranted_write_is_never_auto_card, which
    # asserted `d.never_auto`; the deliberate ADR-058 posture change.)
    outside = tmp_path / "other.txt"
    d = _eng(ws).check_permission("file_write", {"path": str(outside)})
    assert d.tier is PermissionTier.ASK_USER and not d.never_auto, d.reason
    assert d.card_kind == "reach", d.reason


def test_out_of_root_ungranted_write_auto_proceeds_in_bypass(ws, tmp_path):
    # T1-e1s / ADR-058: bypass NEVER blocks-and-waits -- the reach card auto-proceeds
    # via the EXISTING apply_yolo promotion path (EDIT tier auto-posture in bypass),
    # with NO mode conditional in the gate. (FLIPPED from
    # test_out_of_root_ungranted_write_survives_bypass, which asserted the card
    # SURVIVED bypass because it was never_auto.)
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.tools.file_write import FileWriteTool

    outside = tmp_path / "other.txt"
    eng = _eng(ws)
    tool = FileWriteTool()
    d = eng.check_permission("file_write", {"path": str(outside)}, tool=tool)
    assert d.tier is PermissionTier.ASK_USER and not d.never_auto, d.reason
    mode_state.set_mode("sessBP-reach", "bypass")
    try:
        promoted = eng.apply_yolo(d, tool=tool, session_id="sessBP-reach")
        assert promoted.tier is PermissionTier.SAFE_AUTO, promoted.reason
    finally:
        mode_state._reset_for_tests("sessBP-reach")


def test_bypass_promoted_reach_still_rides_a3_band(ws, tmp_path):
    # T1-e1s T1 assertion: the flip must NOT take a promoted reach OUT of the SEALED
    # A3 overseer band. Pre-flip the reach card was never_auto -> OUTSIDE A3's band
    # (a3_overseer.in_band excludes never_auto floor cards). Post-flip it is a plain
    # ASK_USER reach that promotes to SAFE_AUTO in bypass -> IN band, so A3 still
    # gets its Stage-2 look (subject to the ADR-062 marker gate). in_band is the
    # exact structural predicate the dispatcher's audit line keys `a3_verdict` on.
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.confinement import a3_overseer
    from server.engine_rebuild.tools.file_write import FileWriteTool

    outside = tmp_path / "other.txt"
    eng = _eng(ws)
    tool = FileWriteTool()
    pre = eng.check_permission("file_write", {"path": str(outside)}, tool=tool)
    mode_state.set_mode("sessBP-a3", "bypass")
    try:
        promoted = eng.apply_yolo(pre, tool=tool, session_id="sessBP-a3")
        assert promoted.tier is PermissionTier.SAFE_AUTO
        assert a3_overseer.in_band(pre, promoted), (
            "a bypass-promoted reach must be in A3's band -- the flip must not "
            "bypass the overseer's Stage-2 consult"
        )
    finally:
        mode_state._reset_for_tests("sessBP-a3")


def test_bash_parse_failed_still_cards_in_bypass(ws):
    # T1-e1s T1 interim guard: the flip removes never_auto from REACH/EGRESS only.
    # The deterministic dangerous-action never_auto class (here: an unparseable bash
    # command, the ADR-056 fail-safe) is UNTOUCHED -- it still CARDS in bypass (a
    # card is the accepted interim until the batch-review-panel hold-and-continue
    # plumbing ships, ADR-058 addendum 5).
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.tools.bash_tool import BashTool

    eng = _eng(ws)
    tool = BashTool()
    d = eng.check_permission("bash", {"command": "rm -rf /home/Bob's Files"})
    assert d.never_auto, d.reason  # ADR-056 opaque-parse fail-safe
    mode_state.set_mode("sessBP-bash", "bypass")
    try:
        promoted = eng.apply_yolo(d, tool=tool, session_id="sessBP-bash")
        assert promoted.tier is PermissionTier.ASK_USER, promoted.reason
    finally:
        mode_state._reset_for_tests("sessBP-bash")


def test_out_of_root_granted_write_is_plain_ask_user(ws, tmp_path):
    outside = tmp_path / "granted" / "f.txt"
    eng = _eng(ws)
    grant_singleton.get_grant_store().grant(
        str(outside.parent.resolve()), "sessG", "session"
    )
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessG")
    assert d.tier is PermissionTier.ASK_USER and not d.never_auto, d.reason


def test_out_of_root_pointed_write_is_plain_ask_user(ws, tmp_path):
    outside = tmp_path / "pointed" / "f.txt"
    eng = _eng(ws, text=f"@{outside.parent}")
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessX")
    assert d.tier is PermissionTier.ASK_USER and not d.never_auto, d.reason


# --- copy pass 2026-07-25: the granted-location reason NAMES ITS ORIGIN ------
#
# One reason string served both origins ("write target in a granted location"),
# so the approval card could not tell the user WHY the location was granted --
# although the data existed and the grants panel already branched on it. The
# card now says either "a location you named in your message" or "a location
# you allowed earlier", reusing the grants panel's shipped vocabulary verbatim.
#
# THE TRAP THESE TESTS EXIST FOR. `_reach_allows` reads as two arms, one per
# origin -- `is_granted(...) or any(is_under(path, p) for p in self._pointed)`.
# Splitting them mislabels every pointed path, because `seed_pointed_grants`
# has ALREADY written every pointed path INTO the grant store before any tool
# is checked: `is_granted` returns True on the FIRST arm, short-circuits, and
# the second arm never runs. The card would then tell the user they "allowed
# this earlier" when they merely mentioned a path in a sentence -- an assertion
# about their own past consent that is FALSE, on the surface where consent is
# reviewed. Worse than the vague wording it replaces. The origin therefore
# comes from the STORE ENTRY, never from which arm fired.

_POINTED_REASON = "write target in a location you named in your message -- defer to user"
_BUTTON_REASON = "write target in a location you allowed earlier -- defer to user"


def test_pointed_only_write_reason_says_the_user_NAMED_it(ws, tmp_path):
    """THE DISCRIMINATING TEST. This path is reached through the LIVE sequence:
    the user names it in their turn text, `seed_pointed_grants` records it as a
    session grant, and only then is the tool checked. The naive `or`-splitting
    implementation passes every other assertion in this group and fails exactly
    here -- it reports a scope-button consent the user never gave."""
    outside = tmp_path / "pointed" / "f.txt"
    eng = _eng(ws, text=f"@{outside.parent}")
    eng.seed_pointed_grants("sessP1")            # what the live stream handler does
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessP1")
    assert d.tier is PermissionTier.ASK_USER and not d.never_auto, d.reason
    assert d.reason == _POINTED_REASON, d.reason


def test_pointed_write_reason_holds_even_when_grants_were_not_seeded(ws, tmp_path):
    """The other pointed shape: `_reach_allows`'s SECOND arm alone (no store
    entry, because nothing seeded one). The store returns no origin, and the
    only thing that could have made this reachable is the pointed set -- so the
    label must still be the pointed one, never a fallback to a consent the user
    did not give."""
    outside = tmp_path / "pointed" / "f.txt"
    eng = _eng(ws, text=f"@{outside.parent}")
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessP2")
    assert d.reason == _POINTED_REASON, d.reason


def test_button_granted_write_reason_says_the_user_ALLOWED_it(ws, tmp_path):
    outside = tmp_path / "granted" / "f.txt"
    eng = _eng(ws)
    grant_singleton.get_grant_store().grant(
        str(outside.parent.resolve()), "sessG1", "session"
    )
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessG1")
    assert d.reason == _BUTTON_REASON, d.reason


def test_clicked_then_named_still_reads_as_ALLOWED(ws, tmp_path):
    """The store settles provenance precedence (a button click is the stronger,
    deliberate act; a later text mention never downgrades it), and the card
    READS that decision rather than re-deriving it. Re-derivation would risk
    contradicting the grants panel about the same grant."""
    outside = tmp_path / "both" / "f.txt"
    grant_singleton.get_grant_store().grant(
        str(outside.parent.resolve()), "sessB", "session"
    )                                             # clicked first
    eng = _eng(ws, text=f"@{outside.parent}")     # ... and named later
    eng.seed_pointed_grants("sessB")
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessB")
    assert d.reason == _BUTTON_REASON, d.reason


def test_granted_reason_resolves_through_a_SUBPATH_match(ws, tmp_path):
    """A grant on a DIRECTORY authorizes every file under it. The origin lookup
    must use the same containment matching, or the deep file silently takes the
    other label."""
    outside = tmp_path / "granted" / "deep" / "nested" / "f.txt"
    eng = _eng(ws)
    grant_singleton.get_grant_store().grant(
        str((tmp_path / "granted").resolve()), "sessS", "session", origin="user_pointed"
    )
    d = eng.check_permission("file_write", {"path": str(outside)}, session_id="sessS")
    assert d.reason == _POINTED_REASON, d.reason


def test_the_two_granted_reasons_are_distinct_and_the_old_one_is_gone(ws, tmp_path):
    """Vocabulary tripwire: the two origins produce DIFFERENT reasons, and the
    single origin-blind sentence they replace is produced by neither.

    Asserted on the two decisions this engine actually returns rather than on
    the module's source text. The reason is COMPOSED at runtime (one sentence
    frame, two clauses), so no full literal exists to grep -- a source-text
    assertion here would fail against a correct implementation, which is how
    this test was first written and what running it caught. Collapsing the two
    clauses back into one string reddens this by construction."""
    pointed = tmp_path / "named" / "f.txt"
    clicked = tmp_path / "allowed" / "f.txt"

    eng_p = _eng(ws, text=f"@{pointed.parent}")
    eng_p.seed_pointed_grants("sessV")
    r_pointed = eng_p.check_permission(
        "file_write", {"path": str(pointed)}, session_id="sessV"
    ).reason

    grant_singleton.get_grant_store().grant(
        str(clicked.parent.resolve()), "sessV", "session"
    )
    r_clicked = _eng(ws).check_permission(
        "file_write", {"path": str(clicked)}, session_id="sessV"
    ).reason

    assert r_pointed != r_clicked, "one grant origin is being described two ways"
    assert "granted location" not in r_pointed
    assert "granted location" not in r_clicked


def test_system_root_still_blocks(ws):
    d = _eng(ws).check_permission("file_write", {"path": "/etc/passwd"})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_in_root_unchanged(ws):
    eng = _eng(ws)
    assert eng.check_permission(
        "file_read", {"path": str(ws / "main.py")}
    ).tier is PermissionTier.SAFE_AUTO
    assert eng.check_permission(
        "file_write", {"path": str(ws / "main.py")}
    ).tier is PermissionTier.ASK_USER


def test_secret_write_still_blocks_in_bypass(ws, tmp_path):
    # T1-e1s guard (ADR-058 consequences): a secret path stays a hard BLOCK in
    # bypass -- BLOCK short-circuits apply_yolo in every mode, so the flip cannot leak it.
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.tools.file_write import FileWriteTool

    secret = tmp_path / ".env"
    eng = _eng(ws)
    tool = FileWriteTool()
    d = eng.check_permission("file_write", {"path": str(secret)}, tool=tool)
    assert d.tier is PermissionTier.BLOCK, d.reason
    mode_state.set_mode("sessBP-sec", "bypass")
    try:
        assert eng.apply_yolo(d, tool=tool, session_id="sessBP-sec").tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests("sessBP-sec")


def test_system_root_still_blocks_in_bypass(ws):
    # T1-e1s guard: a system-root target stays BLOCK in bypass.
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.tools.file_write import FileWriteTool

    eng = _eng(ws)
    tool = FileWriteTool()
    d = eng.check_permission("file_write", {"path": "/etc/passwd"}, tool=tool)
    assert d.tier is PermissionTier.BLOCK, d.reason
    mode_state.set_mode("sessBP-sys", "bypass")
    try:
        assert eng.apply_yolo(d, tool=tool, session_id="sessBP-sys").tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests("sessBP-sys")


def test_resolution_incomplete_refuses_promotion_in_bypass(ws):
    # T1-e1s guard: the ADR-056 resolution_incomplete fail-safe card STAYS never_auto
    # after the flip -- it refuses promotion in bypass (fail-safe unpromotable).
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.confinement.effects import EffectSet
    from server.engine_rebuild.tools.bash_tool import BashTool

    eng = _eng(ws)
    tool = BashTool()
    from server.engine_rebuild.permission_engine import PermissionDecision
    incomplete = EffectSet("bash", (), (), (), True, ())
    gated = enforce(
        PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre"),
        incomplete,
        session_id="s",
        workspace_root=eng.root,
        pointed=frozenset(),
    )
    assert gated.tier is PermissionTier.ASK_USER and gated.never_auto, gated.reason
    mode_state.set_mode("sessBP-inc", "bypass")
    try:
        assert eng.apply_yolo(gated, tool=tool, session_id="sessBP-inc").tier is PermissionTier.ASK_USER
    finally:
        mode_state._reset_for_tests("sessBP-inc")


def test_grant_singleton_rebinds_once_relay_dir_binds(monkeypatch, tmp_path):
    """T1-c CQ finding 2 tripwire: a first call BEFORE relay_dir binds must not
    bake the CWD fallback path in forever -- the singleton rebinds to the real
    relay dir on the first post-bind call (the audit-log cached-forever class)."""
    from server.engine_rebuild.confinement import grant_singleton as gs

    gs._reset_for_tests()
    try:
        monkeypatch.setattr("server.routes.shared_state.state.relay_dir", "", raising=False)
        pre = gs.get_grant_store()
        assert not str(pre._project_file).startswith(str(tmp_path))  # CWD fallback era

        monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False)
        post = gs.get_grant_store()
        assert post is not pre                                       # rebound, not stuck
        assert str(post._project_file).startswith(str(tmp_path))     # real relay dir
        assert gs.get_grant_store() is post                          # stable once bound
    finally:
        gs._reset_for_tests()
