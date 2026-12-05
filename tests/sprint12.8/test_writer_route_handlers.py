"""Track-3 S1a.2b -- HTTP-handler writer route-through (wrapped-preservation).

The handler writers route their chat read+write through the chat_io chokepoint
inside their existing lock span. This exercises the engine_rebuild_revert
delete-message handler (4e, write site :2097) against a WRAPPED fixture to prove
the uuid survives a single-message delete. The other handler writers (4c
chat_mutation_*, 4d chat.py / external_ai_nonstream, 4e OG-revert reset) share
the same chokepoint call shape and are covered by their existing endpoint suites
plus the two-sided exhaustiveness grep (S1a.2b seal) + the F1 anti-flatten guard
(test_chat_io_chokepoint.py), which makes a wrapped->bare flatten structurally
impossible for every routed writer regardless of the caller's uuid argument.
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest import mock

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.routes import engine_rebuild_revert
from server.routes.engine_rebuild_revert import DELETE_MESSAGE_PATH


class _StubHandler:
    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, *a) -> None:  # noqa: D401
        pass

    def end_headers(self) -> None:
        pass


def _make_handler(payload: dict) -> _StubHandler:
    return _StubHandler(json.dumps(payload).encode("utf-8"))


def test_delete_message_preserves_wrapped_uuid(tmp_path):
    chats_dir = tmp_path
    chat_path = chats_dir / "session.json"
    save_chat_messages(chat_path, "u9", [
        {"id": "m1", "role": "user", "content": [{"type": "text", "text": "a"}]},
        {"id": "m2", "role": "assistant", "content": [{"type": "text", "text": "b"}]},
        {"id": "m3", "role": "user", "content": [{"type": "text", "text": "c"}]},
    ])

    handler = _make_handler({"chat_file": "session.json", "message_id": "m2"})
    with mock.patch.object(engine_rebuild_revert, "_resolve_chats_dir", return_value=str(chats_dir)):
        engine_rebuild_revert.handle_post(handler, DELETE_MESSAGE_PATH)

    assert handler.status == 200
    uuid, msgs = load_chat_messages(chat_path)
    assert uuid == "u9"                       # identity survives the delete
    assert [m["id"] for m in msgs] == ["m1", "m3"]


def test_delete_message_mints_then_preserves(tmp_path):
    # S1b convergence: the bare create now MINTS; the delete handler reads the
    # minted uuid and preserves it (was: bare-stays-bare).
    chats_dir = tmp_path
    chat_path = chats_dir / "session.json"
    save_chat_messages(chat_path, None, [
        {"id": "m1", "role": "user"},
        {"id": "m2", "role": "assistant"},
    ])
    uuid, _ = load_chat_messages(chat_path)
    assert isinstance(uuid, str) and len(uuid) == 32

    handler = _make_handler({"chat_file": "session.json", "message_id": "m2"})
    with mock.patch.object(engine_rebuild_revert, "_resolve_chats_dir", return_value=str(chats_dir)):
        engine_rebuild_revert.handle_post(handler, DELETE_MESSAGE_PATH)

    assert handler.status == 200
    u2, msgs = load_chat_messages(chat_path)
    assert u2 == uuid                                 # identity survives the delete
    assert [m["id"] for m in msgs] == ["m1"]
