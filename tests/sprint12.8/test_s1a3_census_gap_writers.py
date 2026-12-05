"""Track-3 S1a.3 Task 0 -- census-gap chat-writers routed through chat_io.

The S1a.2b write-side grep surfaced five chat-file writers that hand-rolled
``json.load`` / ``json.dump`` outside the ``chat_io`` chokepoint. This suite
pins each one's wrapped-preservation (RMW sites) or byte-shape (CREATE sites)
contract so the routing lands without flattening a wrapped ``{chat_uuid,
messages}`` envelope or perturbing the legacy bare-array shape.

RMW sites (route read+write together, inside the existing lock):
  - staging.py  _patch_chat_staged_flags   (registry-A locked; tool_result staged-flag patch)
  - misc.py     _post_track_edit           (registry-A locked; [TRACK_EDIT] edit-meta append)
  - external_ai.py handle_stream           (DEPRECATED-LEGACY, 410-guarded; Tier B tripwire)

CREATE sites (bare-[] create; S1b mint-on-create hook sites; byte-equivalent today):
  - chat.py        _get_chats              (auto-create default.json)
  - chat_helpers.py init_json_file         (callers all pass [])

Run with:
    py -m pytest tests/sprint12.8/test_s1a3_census_gap_writers.py -v
"""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Stub HTTP handler (mirrors tests/test_fork_route.py:_StubHandler)
# ---------------------------------------------------------------------------

class _StubHandler:
    """Minimal stand-in for the HTTP handler the route dispatcher hands us."""

    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None
        self._sent_headers: list[tuple[str, str]] = []
        self._headers_ended = False

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self._sent_headers.append((name, value))

    def end_headers(self) -> None:
        self._headers_ended = True

    @property
    def body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _make_handler(payload: dict) -> _StubHandler:
    return _StubHandler(json.dumps(payload).encode("utf-8"))


# ===========================================================================
# RMW site 1 -- staging._patch_chat_staged_flags
# ===========================================================================

def test_staging_patch_wrapped_chat_preserves_uuid(tmp_path, monkeypatch):
    """A wrapped chat whose tool_result is accepted keeps its chat_uuid and
    has staged flipped to False.

    RED today: the raw ``json.load`` returns the envelope DICT; iterating it
    yields its string keys, ``str.get`` raises AttributeError, the except
    swallows it, and the staged flag is NEVER patched (silent no-op)."""
    from server.routes import staging

    monkeypatch.setattr(staging.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(json.dumps({
        "chat_uuid": "u1",
        "messages": [
            {"id": "m1", "role": "assistant", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "staged": True},
            ]},
        ],
    }), encoding="utf-8")

    staging._patch_chat_staged_flags("c.json", ["call_1"])

    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == "u1"                       # uuid PRESERVED (not flattened)
    assert on_disk["messages"][0]["content"][0]["staged"] is False  # patch landed


def test_staging_patch_bare_chat_mints(tmp_path, monkeypatch):
    """S1b: a legacy bare chat, on its next write through the chokepoint, MINTS a
    wrapped envelope (lazy wrap-on-next-write); the staged flag still lands."""
    from server.routes import staging

    monkeypatch.setattr(staging.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(json.dumps([
        {"id": "m1", "role": "assistant", "content": [
            {"type": "tool_result", "tool_use_id": "call_1", "staged": True},
        ]},
    ]), encoding="utf-8")

    staging._patch_chat_staged_flags("c.json", ["call_1"])

    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                          # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert on_disk["messages"][0]["content"][0]["staged"] is False


# ===========================================================================
# RMW site 2 -- misc._post_track_edit
# ===========================================================================

def test_track_edit_wrapped_chat_preserves_uuid(tmp_path, monkeypatch):
    """[TRACK_EDIT] on a wrapped chat appends the edit to the last AI message
    and keeps the chat_uuid.

    RED today: the raw ``json.load`` returns the envelope DICT; the
    ``history[i]`` list-indexed loop raises KeyError on the int index, the
    outer except sends 500, and the edit is never tracked."""
    from server.routes import misc

    monkeypatch.setattr(misc.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(json.dumps({
        "chat_uuid": "u1",
        "messages": [
            {"id": "m1", "sender": "Claude", "turn_id": 1},
        ],
    }), encoding="utf-8")

    handler = _make_handler({
        "chat": "c.json",
        "file": "src/foo.py",
        "old_string": "x",
        "new_string": "y",
    })
    misc._post_track_edit(handler)

    assert handler.status == 200                              # not a 500 crash
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == "u1"                       # uuid PRESERVED
    edits = on_disk["messages"][0]["edits"]
    assert edits[0]["file"] == "src/foo.py"                   # edit tracked


def test_track_edit_bare_chat_mints(tmp_path, monkeypatch):
    """S1b: [TRACK_EDIT] on a legacy bare chat tracks the edit and MINTS a wrapped
    envelope on the write (lazy wrap-on-next-write)."""
    from server.routes import misc

    monkeypatch.setattr(misc.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(json.dumps([
        {"id": "m1", "sender": "Claude", "turn_id": 1},
    ]), encoding="utf-8")

    handler = _make_handler({
        "chat": "c.json",
        "file": "src/foo.py",
        "old_string": "x",
        "new_string": "y",
    })
    misc._post_track_edit(handler)

    assert handler.status == 200
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                          # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert on_disk["messages"][0]["edits"][0]["file"] == "src/foo.py"


# ===========================================================================
# RMW site 3 -- external_ai.handle_stream (Tier B static-text tripwire)
# ===========================================================================
# DEPRECATED-LEGACY: /api/external_ai/stream V1 is unwired from the UI and
# 410-guarded for every engine_mode; only out-of-band callers reach the write.
# The RMW is buried inside the large handle_stream provider-routing function
# (real provider stream calls), so a behavioral unit test is infeasible
# (universal-test-discipline §8 Tier B). NO live smoke for this site (per plan).

def test_external_ai_stream_routes_through_chat_io():
    """The deprecated stream path must read+write the chat through the chat_io
    chokepoint, not via a bare json.load/json.dump that would flatten a
    post-mint wrapped chat for an out-of-band caller."""
    src = Path("server/routes/external_ai.py").read_text(encoding="utf-8")
    assert "load_chat_messages(chat_path" in src, (
        "external_ai must read the chat history via load_chat_messages"
    )
    assert "save_chat_messages(chat_path" in src, (
        "external_ai must write the chat history via save_chat_messages"
    )
    assert "json.dump(history, f" not in src, (
        "the bare flatten write must be gone (it strips chat_uuid)"
    )


# ===========================================================================
# CREATE site 1 -- chat._get_chats auto-create default.json
# ===========================================================================
# S1b FLIP: the create now routes None through the chokepoint, which MINTS a
# wrapped {chat_uuid, messages: []} envelope at this exact site (was: bare []).
# This is the M2a create-hook convergence verification.

def test_get_chats_autocreate_default_mints(tmp_path, monkeypatch):
    """S1b: auto-created default.json MINTS a wrapped envelope (was: bare ``[]``)."""
    from server.routes import chat

    monkeypatch.setattr(chat.state, "chats_dir", str(tmp_path))
    handler = _make_handler({})
    chat._get_chats(handler, {})

    default_path = tmp_path / "default.json"
    assert default_path.exists()
    on_disk = json.loads(default_path.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                          # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert on_disk["messages"] == []


# ===========================================================================
# CREATE site 2 -- chat_helpers.init_json_file
# ===========================================================================

def test_init_json_file_chat_create_mints(tmp_path):
    """S1b: a chat-file create (``[]``) routes through the chokepoint and MINTS a
    wrapped envelope (the S1b mint hook site; was: bare list)."""
    from server.routes.chat_helpers import init_json_file

    p = tmp_path / "fresh.json"
    init_json_file(str(p), [])

    assert p.exists()
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                          # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert on_disk["messages"] == []


def test_init_json_file_non_chat_content_preserved(tmp_path):
    """A non-list default_content (no current caller, but defensive) keeps the
    raw primitive -- only the chat-file (list) branch routes through chat_io."""
    from server.routes.chat_helpers import init_json_file

    p = tmp_path / "config.json"
    init_json_file(str(p), {"setting": "value"})

    assert json.loads(p.read_text(encoding="utf-8")) == {"setting": "value"}


def test_init_json_file_no_clobber_when_exists(tmp_path):
    """init_json_file never overwrites an existing file."""
    from server.routes.chat_helpers import init_json_file

    p = tmp_path / "exists.json"
    p.write_text(json.dumps([{"id": "keep"}]), encoding="utf-8")
    init_json_file(str(p), [])

    assert json.loads(p.read_text(encoding="utf-8")) == [{"id": "keep"}]
