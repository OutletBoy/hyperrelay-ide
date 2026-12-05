"""Track-3 S1a -- chat-envelope read fabric.

Proves the neutral envelope helper (server/core/chat_envelope.py) plus the
dual-read routed into every backend chat-file reader. S1a is PURELY ADDITIVE:
no reader mints a wrapped chat; readers merely TOLERATE the wrapped form so a
future wrapped chat can never be misread as empty (the data-loss-shaped bug).

Test groups:
  Task 1 -- helper unit tests (pure/total read + format-preserving write + mint).
  Task 2 -- load_chat_history (Rebuild) reads wrapped + bare.
  Task 3 -- chat_history_writer upsert preserves wrapped uuid / keeps bare bare.
  Task 4 -- fork_engine forks a WRAPPED parent (today raises "not a JSON array").
  Task 5 -- Stable engine ChatHistoryLoader yields a wrapped chat's messages.
"""
from __future__ import annotations

import json

import pytest

from server.core.chat_envelope import (
    read_chat_envelope,
    to_chat_payload,
    ensure_chat_uuid,
)


# ---------------------------------------------------------------------------
# Task 1 -- helper unit tests
# ---------------------------------------------------------------------------


def test_read_bare_list():
    assert read_chat_envelope([{"id": "m1"}]) == (None, [{"id": "m1"}])


def test_read_wrapped_dict():
    assert read_chat_envelope({"chat_uuid": "abc", "messages": [{"id": "m1"}]}) == ("abc", [{"id": "m1"}])


def test_read_wrapped_missing_messages_is_empty_not_crash():
    assert read_chat_envelope({"chat_uuid": "abc"}) == ("abc", [])


def test_read_garbage_fail_safe():
    assert read_chat_envelope(None) == (None, [])
    assert read_chat_envelope("nope") == (None, [])


def test_to_payload_format_preserving():
    assert to_chat_payload(None, [{"id": "m1"}]) == [{"id": "m1"}]
    assert to_chat_payload("abc", [{"id": "m1"}]) == {"chat_uuid": "abc", "messages": [{"id": "m1"}]}


def test_round_trip_bare_then_wrapped():
    assert read_chat_envelope(to_chat_payload("abc", [{"id": "m1"}])) == ("abc", [{"id": "m1"}])


def test_ensure_chat_uuid_defined_for_s1b():
    assert ensure_chat_uuid("keep") == "keep"
    minted = ensure_chat_uuid(None)
    assert isinstance(minted, str) and len(minted) == 32


# ---------------------------------------------------------------------------
# Task 2 -- load_chat_history (Rebuild) dual-read
# ---------------------------------------------------------------------------

from server.engine_rebuild.chat_history_loader import load_chat_history


def test_load_chat_history_reads_wrapped(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"chat_uuid": "u1", "messages": [{"id": "m1", "role": "user"}]}), encoding="utf-8")
    assert load_chat_history(p) == [{"id": "m1", "role": "user"}]   # today returns [] -- this is the repro


def test_load_chat_history_reads_bare_unchanged(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps([{"id": "m1", "role": "user"}]), encoding="utf-8")
    assert load_chat_history(p) == [{"id": "m1", "role": "user"}]


# ---------------------------------------------------------------------------
# Task 3 -- chat_history_writer read-modify-write via the envelope
# ---------------------------------------------------------------------------

from server.routes.chat_history_writer import _upsert_assistant_entry

_NEW_CONTENT = [{"type": "text", "text": "new"}]


def test_upsert_preserves_wrapped_envelope(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(
        json.dumps({"chat_uuid": "u1", "messages": [{"id": "a1", "role": "assistant", "content": "old"}]}),
        encoding="utf-8",
    )
    _upsert_assistant_entry(p, "a1", sender="X", target="x", content=_NEW_CONTENT, completed=True)
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == "u1"                      # uuid preserved (NOT flattened to a bare list)
    assert on_disk["messages"][0]["content"] == _NEW_CONTENT


def test_upsert_bare_chat_mints(tmp_path):
    # S1b: a legacy bare chat MINTS a wrapped envelope on its next write
    # (lazy wrap-on-next-write); the upsert content still lands.
    p = tmp_path / "c.json"
    p.write_text(
        json.dumps([{"id": "a1", "role": "assistant", "content": "old"}]),
        encoding="utf-8",
    )
    _upsert_assistant_entry(p, "a1", sender="X", target="x", content=_NEW_CONTENT, completed=True)
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                         # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert on_disk["messages"][0]["content"] == _NEW_CONTENT


# ---------------------------------------------------------------------------
# Task 4 -- fork_engine parent-read dual-read (forking a WRAPPED parent)
# ---------------------------------------------------------------------------

from server.engine_rebuild.fork_engine import create_fork


def _fork_messages():
    return [
        {"id": "msg_0", "role": "user", "content": [{"type": "text", "text": "hello"}]},
        {"id": "msg_1", "role": "assistant", "content": [{"type": "text", "text": "world"}]},
        {"id": "msg_2", "role": "user", "content": [{"type": "text", "text": "anchor here"}]},
    ]


def test_create_fork_wrapped_parent_mints_own_uuid(tmp_path):
    # S1b: forking a WRAPPED parent -> the fork MINTS its OWN fresh uuid (distinct
    # from the parent's); provenance sentinel + pre-anchor messages carried.
    p = tmp_path / "Parent.json"
    p.write_text(json.dumps({"chat_uuid": "u1", "messages": _fork_messages()}), encoding="utf-8")
    result = create_fork("Parent.json", "msg_2", chats_dir=str(tmp_path))
    fork_on_disk = json.loads((tmp_path / result.fork_chat_id).read_text(encoding="utf-8"))
    assert isinstance(fork_on_disk, dict)                        # minted wrapped
    assert isinstance(fork_on_disk["chat_uuid"], str) and len(fork_on_disk["chat_uuid"]) == 32
    assert fork_on_disk["chat_uuid"] != "u1"                     # fork's OWN identity, not parent's
    ids = [m.get("id") for m in fork_on_disk["messages"]]
    assert "msg_0" in ids and "msg_1" in ids        # pre-anchor copied
    assert "msg_2" not in ids                        # anchor (exclusive) + after excluded
    assert result.message_count == 2


def test_create_fork_bare_parent_unchanged(tmp_path):
    p = tmp_path / "Parent.json"
    p.write_text(json.dumps(_fork_messages()), encoding="utf-8")
    result = create_fork("Parent.json", "msg_2", chats_dir=str(tmp_path))
    assert result.message_count == 2


# ---------------------------------------------------------------------------
# Task 5 -- Stable engine ChatHistoryLoader dual-read (cross-engine reader)
# ---------------------------------------------------------------------------

from server.engine.chat_history import ChatHistoryLoader


def _stable_loader(tmp_path):
    return ChatHistoryLoader(
        relay_dir=str(tmp_path),
        chats_dir=str(tmp_path),
        project_root=str(tmp_path),
    )


def test_stable_loader_reads_wrapped(tmp_path):
    (tmp_path / "default.json").write_text(
        json.dumps({"chat_uuid": "u1", "messages": [
            {"id": "m1", "role": "user", "sender": "User", "content": [{"type": "text", "text": "hi"}]},
        ]}),
        encoding="utf-8",
    )
    msgs = _stable_loader(tmp_path).load_chat_history_legacy("default.json")
    assert len(msgs) == 1                                    # today returns [] (dict not iterated as array)
    assert msgs[0]["role"] == "user"
    assert msgs[0]["content"] == "hi"


def test_stable_loader_reads_bare_unchanged(tmp_path):
    (tmp_path / "default.json").write_text(
        json.dumps([
            {"id": "m1", "role": "user", "sender": "User", "content": [{"type": "text", "text": "hi"}]},
        ]),
        encoding="utf-8",
    )
    msgs = _stable_loader(tmp_path).load_chat_history_legacy("default.json")
    assert len(msgs) == 1
    assert msgs[0]["content"] == "hi"
