"""S7a route wiring: POST /api/chats/delete reference-completely GCs the chat.

Tier A (REAL invocation): drives the actual _post_chats_delete handler via the
_StubHandler pattern from tests/test_fork_route.py:43-69. Proves the GC is
actually CALLED, with the loaded chat_uuid, AFTER the content file is removed.
"""
import json
from io import BytesIO
from pathlib import Path

import server.routes.chat as chat_route
from server.routes.shared_state import state


class _StubHandler:  # mirror of tests/test_fork_route.py:43-69
    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status = None
    def send_response(self, status): self.status = status
    def send_header(self, name, value): pass
    def end_headers(self): pass
    @property
    def body(self): return json.loads(self.wfile.getvalue().decode("utf-8"))


def test_delete_route_calls_gc_with_loaded_uuid_after_removing_content(monkeypatch, tmp_path):
    chats_dir = tmp_path / "chats"; chats_dir.mkdir()
    monkeypatch.setattr(state, "chats_dir", str(chats_dir))
    # checkpoint manager is the OUT system; the route's try/except (:344-348)
    # swallows a stub gap, but give a no-op so the GC assertions stay clean.
    class _CM:
        def remove_checkpoints_by_message_ids(self, ids): return 0
    monkeypatch.setattr(state, "get_checkpoint_manager", lambda *_a, **_k: _CM(), raising=False)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(tmp_path), raising=False)

    uuid = "feedfacefeedfacefeedfacefeedface"
    chat = chats_dir / "My Chat.json"
    chat.write_text(json.dumps({"chat_uuid": uuid, "messages": [{"id": "m0"}]}), encoding="utf-8")

    calls = {}
    def _spy(chat_uuid, *, chats_dir, edit_log=None):
        calls["chat_uuid"] = chat_uuid
        calls["content_gone_at_gc_time"] = not chat.exists()   # ordering proof
        return {"editlog_purged": bool(chat_uuid), "sidecars_removed": 2}
    monkeypatch.setattr(chat_route, "gc_deleted_chat", _spy)   # module-level name (Task-2 Step 3 import)

    chat_route._post_chats_delete(_StubHandler(json.dumps({"name": "My Chat"}).encode("utf-8")))

    assert calls["chat_uuid"] == uuid                  # captured from the chat.py:330 load
    assert calls["content_gone_at_gc_time"] is True    # GC runs AFTER os.remove (ordering)
    assert not chat.exists()                           # content file deleted
    # (response body carries the counts; status path validated by the handler running clean)
