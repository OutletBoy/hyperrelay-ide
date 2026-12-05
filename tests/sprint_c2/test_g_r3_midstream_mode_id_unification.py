"""C2-RCA (2026-07-20) -- midstream mode-switch id-unification tripwire.

Root cause (LA live repro, 2026-07-20, evidence verified): a live mode switch
to bypass, sent mid-stream but BEFORE the first tool call of a Full Auto turn,
never reached the server. The Rebuild transport emits no session_start event
(window.activeAgenticSessionId stays null all turn) and no pending-approval
card exists until a tool actually pauses -- so the old frontend funnel's
`if (_liveSessionId)` guard had nothing to push under and silently skipped the
/set-mode POST for the entire turn. relay/audit/
10722414ba9a4273a0a572c79fbc26f0.jsonl shows mode "auto" on every file_delete
line across the whole turn despite the completed bypass consent.

The fix (js/services/interaction-mode.js, js/services/rebuild_stream_client.js)
feeds the /set-mode route the same (chat, agent_id) pair the just-launched
turn's chat POST already carries -- fields the frontend has from the moment a
message is sent, independent of any SSE event. server/routes/engine_rebuild.py
_apply_set_mode already resolves (chat, agent_id) via _resolve_session_id --
the IDENTICAL function the turn assembler calls to key the dispatcher's
session (server/routes/stream_request_parser.py:747) -- so this was dormant,
correct server-side support the frontend never exercised; no backend change
was needed to fix the defect.

This test pins that the dormant path (a) stays wired: a /set-mode POST
carrying ONLY (chat, agent_id) -- no session_id at all, the exact shape the
frontend fallback now sends when no session id has surfaced yet -- lands in
mode_state under the SAME key the dispatcher reads for tool decisions in the
already-running turn; and (b) does not silently collapse onto a shared bucket
(which would pass for the wrong reason).
"""
from pathlib import Path
import json

import pytest

from server.engine_rebuild import mode_state
from server.routes.engine_rebuild import _apply_set_mode
from server.routes.stream_request_parser import _resolve_session_id

_CHAT_FILE = "midstream-rca.json"


def _seed_chat(chats_dir, filename, chat_uuid):
    """Seed a wrapped {chat_uuid, messages} chat file the seam reads exactly
    (mirrors tests/sprint12.8/test_revert_session_id_normalization.py)."""
    chats_dir.mkdir(parents=True, exist_ok=True)
    (chats_dir / filename).write_text(
        json.dumps({"chat_uuid": chat_uuid, "messages": []}), encoding="utf-8")


@pytest.fixture
def live_chats_dir(tmp_path, monkeypatch):
    """Point state.chats_dir at a temp chats dir -- resolve_chat_uuid reads it live."""
    from server.routes.shared_state import state
    chats = tmp_path / "chats"
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    return chats


@pytest.fixture(autouse=True)
def _reset_mode_state():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def test_set_mode_by_chat_and_agent_lands_on_dispatcher_key(live_chats_dir):
    # The dispatcher's own resolution for this chat -- the exact key the turn
    # assembler (stream_request_parser.py:747) uses to seed mode_state, and the
    # exact key the running dispatcher reads for every tool decision.
    _seed_chat(live_chats_dir, _CHAT_FILE, "d" * 32)
    dispatcher_key = _resolve_session_id({"chat": _CHAT_FILE, "agent_id": "windsurf"})
    assert dispatcher_key == "d" * 32
    mode_state.set_mode(dispatcher_key, "auto")   # the turn started in Full Auto

    # The frontend's mid-stream fallback POST: NO session_id at all (the exact
    # gap the repro hit) -- only the (chat, agent_id) pair it always has.
    status, body = _apply_set_mode({
        "chat": _CHAT_FILE,
        "agent_id": "windsurf",
        "interaction_mode": "bypass",
        "consent": "bypass",
    })

    assert status == 200, f"chat+agent_id-only set-mode must be accepted; got {status} {body}"
    assert mode_state.get_mode(dispatcher_key) == "bypass", (
        "the chat-keyed set-mode must land on the SAME id the dispatcher reads for "
        "tool decisions in the already-running turn -- an id-space split here "
        "silently strands the mode change on a session nobody reads (the live defect)."
    )


def test_set_mode_without_session_id_does_not_collapse_onto_a_shared_bucket(live_chats_dir):
    # Guards against a regression where an absent session_id resolves to a
    # shared/default bucket instead of the chat's own uuid -- which would make
    # the assertion above pass for the wrong reason (every chat colliding on
    # one key instead of each landing on its own dispatcher session).
    _seed_chat(live_chats_dir, _CHAT_FILE, "e" * 32)
    status, body = _apply_set_mode({
        "chat": _CHAT_FILE,
        "agent_id": "windsurf",
        "interaction_mode": "plan",
    })
    assert status == 200, f"expected 200; got {status} {body}"
    assert mode_state.get_mode("default") != "plan"
    assert mode_state.get_mode("e" * 32) == "plan"
