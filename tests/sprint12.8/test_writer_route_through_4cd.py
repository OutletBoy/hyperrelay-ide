"""Track-3 S1a.2b CQ-I2 follow-up -- wrapped-fixture coverage for the 4c/4d
high-traffic handler writers.

CQ review (2026-06-11) flagged that the 4c/4d handlers carried no dedicated
wrapped-preserve + bare-stays-bare tests; the named MUST is `_post_send` (the
single highest-traffic chat writer in the product). This module covers:
  - chat.py `_post_send` (4d): wrapped-preserve + bare-stays-bare
  - chat_mutation_revert `_post_revert` Time-Travel leg (4c, representative):
    wrapped-preserve through the truncation save

HONEST GAP (documented, not hidden): `handle_external_ai_nonstream` (4d) has
no handler-level test here -- its chat save sits ~1000 lines deep behind live
provider HTTP calls, so a full-handler unit test would be mostly provider
mocking, not writer verification. Its call shape (load -> append ->
save(chat_uuid)) is idiom-identical to `_post_send` (Spec-verified hunk by
hunk) and remains covered by the F1 guard + the two-sided grep; the S1a.3
live-stream smoke exercises the live persistence legs end-to-end.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from io import BytesIO

import pytest

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.routes.shared_state import state


class _StubLock:
    def acquire(self) -> None:
        pass

    def release(self) -> None:
        pass


class _StubLockManager:
    """Mimics FileLockManager's two consumption styles: the `lock(path)`
    context manager (chat.py `_post_send`) and `get_lock(path)` returning an
    acquire/release object (chat_mutation_revert Time-Travel)."""

    @contextmanager
    def lock(self, path):
        yield

    def get_lock(self, path):
        return _StubLock()


class _StubHandler:
    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, *a) -> None:
        pass

    def end_headers(self) -> None:
        pass


def _make_handler(payload: dict) -> _StubHandler:
    return _StubHandler(json.dumps(payload).encode("utf-8"))


@pytest.fixture(autouse=True)
def _fresh_turn_hold():
    """A successful /api/send takes the chat's process-wide turn hold and keeps
    it for the reply (send_turn_gate.begin_turn); these tests send to the same
    chat name with no reply, so the earlier test's hold refused the later one
    with 409 (nightly-a group N). Each test starts and ends with a fresh gate."""
    from server.chatsync import TurnGate
    TurnGate.reset_instance()
    yield
    TurnGate.reset_instance()


@pytest.fixture()
def _chat_state(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    monkeypatch.setattr(state, "file_lock_manager", _StubLockManager())
    return tmp_path


def test_post_send_preserves_wrapped_uuid(_chat_state):
    from server.routes.chat import _post_send

    chat_path = _chat_state / "c.json"
    save_chat_messages(chat_path, "u7", [
        {"id": "m1", "sender": "User", "message": "earlier", "turn_id": 1},
    ])

    # target outside ('windsurf','antigravity') skips the command-queue leg;
    # the heartbeat / indexer / broker hooks are non-fatal try/except.
    handler = _make_handler({"message": "hello", "target": "some_agent",
                             "chat": "c.json"})
    _post_send(handler)

    assert handler.status == 200
    uuid_on_disk, msgs = load_chat_messages(chat_path)
    assert uuid_on_disk == "u7"                       # identity survives the send
    assert len(msgs) == 2
    assert msgs[1]["message"] == "hello"
    assert msgs[1]["turn_id"] == 2


def test_post_send_mints_then_preserves(_chat_state):
    # S1b convergence: the bare create now MINTS; _post_send reads the minted uuid
    # and preserves it (was: bare-stays-bare).
    from server.routes.chat import _post_send

    chat_path = _chat_state / "c.json"
    save_chat_messages(chat_path, None, [
        {"id": "m1", "sender": "User", "message": "earlier", "turn_id": 1},
    ])
    uuid, _ = load_chat_messages(chat_path)
    assert isinstance(uuid, str) and len(uuid) == 32

    handler = _make_handler({"message": "hi again", "target": "some_agent",
                             "chat": "c.json"})
    _post_send(handler)

    assert handler.status == 200
    u2, msgs = load_chat_messages(chat_path)
    assert u2 == uuid                                 # identity survives the send
    assert len(msgs) == 2


def test_time_travel_revert_preserves_wrapped_uuid(_chat_state):
    from server.routes.chat_mutation_revert import _post_revert

    chat_path = _chat_state / "c.json"
    save_chat_messages(chat_path, "u8", [
        {"id": "m1", "role": "user", "message": "keep me", "turn_id": 1},
        {"id": "m2", "role": "assistant", "message": "revert from here", "turn_id": 2},
        {"id": "m3", "role": "user", "message": "dead", "turn_id": 3},
    ])

    # Fixture carries no checkpoint metadata -> the file-restore legs no-op;
    # the chat truncation (the routed 4c write) is what executes.
    handler = _make_handler({"message_id": "m2", "chat": "c.json"})
    _post_revert(handler)

    uuid_on_disk, msgs = load_chat_messages(chat_path)
    assert uuid_on_disk == "u8"                       # identity survives the revert
    assert [m["id"] for m in msgs] == ["m1"]          # truncated AT m2 (m2+m3 dead)
