"""D4 rider -- GET /api/engine-rebuild/audit resolves a session from `chat`.

THE GAP THIS PINS. The approval-surface fix (7e687ea3) taught the panel and the
grants chip to survive an approval card LEAVING the DOM. It could not help the
original motivating case: a fresh Rebuild turn that never shows a card at all.
The Rebuild client publishes a session id at exactly two points -- a RESUMED
turn's own `options.session_id` and the `approval_request` frame -- and its SSE
router has no session-start case, so in bypass/auto mode (tools run uncarded)
the frontend has NO id to ask about and the history read silently scoped to ''
while the server held every decision.

WHY THE FIX IS SERVER-SIDE. The id is a server-minted `chat_uuid` looked up
through edit_log; the client cannot compute it, and a second JS implementation
of the read/write transform is precisely what server/engine_rebuild/session_ids
.py exists to prevent. The route ALREADY imports `_resolve_session_id` (the same
function the write path and /stop and /set-mode key on), so the fallback is a
reuse, not a new keyspace.

THE LOAD-BEARING ASSERTION is the EQUIVALENCE one (group 2): asking by `chat`
and asking by the explicit minted `session_id` must return the SAME id and the
SAME rows. A test that only checked "chat produces some id" would pass against a
string-concatenated id that matches nothing on disk -- which is mutation (a).

FIXTURE PRECONDITION. `test_fixture_chat_has_a_minted_uuid` guards the whole
file: for a chat with NO minted uuid, `_resolve_session_id` falls through to the
transitional `{stem}__{agent}` synthetic -- exactly what the concatenation
mutant emits -- so the mutation proof would go green while proving nothing. That
guard failing means the proofs below are NOT_EXERCISED, not that they passed.
"""
import io
import json

import pytest

import server.routes.engine_rebuild as er
from server.engine_rebuild.confinement.audit_log import AuditLog
from server.engine_rebuild.edit_log import resolve_chat_uuid
from server.routes.stream_request_parser import _resolve_session_id

CHAT_NAME = "d4 rider chat.json"          # a space on purpose: sanitize-sensitive
CHAT_UUID = "f" * 32


class _StubHandler:
    """Captures send_json_response output (mirrors tests/test_cleanup_sidecars_route)."""

    def __init__(self):
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *a, **k):
        pass

    def end_headers(self):
        pass

    def body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


@pytest.fixture
def minted_chat(tmp_path, monkeypatch):
    """A chats_dir holding ONE chat whose envelope carries a minted chat_uuid."""
    chats = tmp_path / "chats"
    chats.mkdir()
    (chats / CHAT_NAME).write_text(
        json.dumps({"chat_uuid": CHAT_UUID, "messages": []}), encoding="utf-8"
    )
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    return chats


@pytest.fixture
def captured_sid(monkeypatch):
    """Capture the session id the route resolves, without touching the store."""
    seen = {}

    def _fake(session_id, limit=200):
        seen["session_id"] = session_id
        seen["limit"] = limit
        return {"entries": []}

    monkeypatch.setattr(er, "_audit_list_body", _fake)
    return seen


# --- 0. fixture precondition (guards mutation proof (a)) ---------------------


def test_fixture_chat_has_a_minted_uuid(minted_chat):
    """If this fails, mutation proof (a) is NOT_EXERCISED -- an unminted chat
    makes the real code and the concatenation mutant emit the same string."""
    assert resolve_chat_uuid(CHAT_NAME) == CHAT_UUID


# --- 1. an explicit session_id still wins ------------------------------------


def test_explicit_session_id_wins_over_chat(minted_chat, captured_sid):
    er._get_audit(_StubHandler(), {"session_id": ["explicit-id"], "chat": [CHAT_NAME]})
    assert captured_sid["session_id"] == "explicit-id"


def test_explicit_session_id_alone_is_unchanged(minted_chat, captured_sid):
    er._get_audit(_StubHandler(), {"session_id": ["explicit-id"]})
    assert captured_sid["session_id"] == "explicit-id"


def test_empty_session_id_param_falls_through_to_chat(minted_chat, captured_sid):
    """`?session_id=&chat=...` -- the shape the client sends today. Empty is
    absent, not an instruction to scope the read to nothing."""
    er._get_audit(_StubHandler(), {"session_id": [""], "chat": [CHAT_NAME]})
    assert captured_sid["session_id"] == CHAT_UUID


# --- 2. the equivalence that IS the point ------------------------------------


def test_chat_only_resolves_to_the_writers_id(minted_chat, captured_sid):
    er._get_audit(_StubHandler(), {"chat": [CHAT_NAME]})
    # The id the WRITE path (the chat POST) would key this same chat on.
    assert captured_sid["session_id"] == _resolve_session_id({"chat": CHAT_NAME})
    assert captured_sid["session_id"] == CHAT_UUID


def test_chat_only_and_explicit_session_id_return_identical_bodies(
    minted_chat, monkeypatch, tmp_path
):
    """END TO END, over a REAL AuditLog: a row written under the minted id is
    readable by BOTH query shapes, byte-identical. This is the assertion the
    concatenation mutant cannot satisfy."""
    base = tmp_path / "audit"
    log = AuditLog(base)
    log.record(
        CHAT_UUID, mode="bypass", tool_name="file_write", tier="SAFE_AUTO",
        never_auto=False, promoted=True, reason="auto-ran under bypass",
        resolved_path="/repo/x.py",
    )
    monkeypatch.setattr(
        "server.engine_rebuild.tool_dispatcher._get_audit_log", lambda: log
    )

    by_chat = _StubHandler()
    er._get_audit(by_chat, {"chat": [CHAT_NAME]})
    by_sid = _StubHandler()
    er._get_audit(by_sid, {"session_id": [CHAT_UUID]})

    assert by_chat.body() == by_sid.body()
    assert len(by_chat.body()["entries"]) == 1
    assert by_chat.body()["entries"][0]["tool_name"] == "file_write"


def test_agent_id_is_honored_when_supplied(tmp_path, monkeypatch, captured_sid):
    """A PRE-MINT chat (no uuid) falls to the transitional synthetic, and the
    optional agent_id must reach the resolver so the read key matches the write
    key on that path too. Deliberately a bare-array chat: this is the ONLY case
    where the synthetic is the correct answer."""
    chats = tmp_path / "chats"
    chats.mkdir()
    (chats / "bare.json").write_text("[]", encoding="utf-8")
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)

    er._get_audit(_StubHandler(), {"chat": ["bare.json"], "agent_id": ["gemini"]})
    assert captured_sid["session_id"] == _resolve_session_id(
        {"chat": "bare.json", "agent_id": "gemini"}
    )
    assert captured_sid["session_id"] == "bare__gemini"


# --- 3. neither present / malformed: the existing empty body, never a 500 -----


def test_neither_param_present_keeps_the_empty_scoped_read(minted_chat, captured_sid):
    er._get_audit(_StubHandler(), {})
    assert captured_sid["session_id"] == ""


def test_malformed_query_shapes_never_raise(minted_chat, captured_sid):
    """Every shape the route has no reason to expect still answers 200 with the
    empty-entries body. A history panel must never be the thing that 500s."""
    for q in (None, [], "session_id=x", {"chat": []}, {"chat": [None]},
              {"session_id": None}, {"chat": "notalist"}):
        h = _StubHandler()
        assert er._get_audit(h, q) is True
        assert h.status == 200
        assert "entries" in h.body()


def test_limit_parsing_is_unchanged(minted_chat, captured_sid):
    er._get_audit(_StubHandler(), {"chat": [CHAT_NAME], "limit": ["9999"]})
    assert captured_sid["limit"] == 500          # capped
    er._get_audit(_StubHandler(), {"chat": [CHAT_NAME], "limit": ["junk"]})
    assert captured_sid["limit"] == 200          # default
