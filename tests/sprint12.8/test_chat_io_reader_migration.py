"""Track-3 S1a.2a -- pure-reader migration to the chat_io chokepoint.

Each pure reader is re-pointed from its hand-rolled ``json.load`` to
``server.core.chat_io.load_chat_messages`` so it TOLERATES the wrapped
``{chat_uuid, messages}`` envelope (and the read-side exhaustiveness grep reaches
it). S1a.2a is purely additive: no wrapped chat exists yet, so bare-array
behavior is byte-identical; these tests prove the wrapped form is now tolerated.

Sharp REDs (fail before migration):
  - revert_preview_compute._read_chat_messages -> wrapped silently blanks []  (spec S4 oracle)
  - chat_helpers.compute_chat_revision_hash    -> wrapped returns '' (isinstance(history,list) False)
  - chat_helpers.resolve_chat_for_message_id   -> wrapped chat skipped -> ''

The 3 already-tolerating S1a re-points (load_chat_history / create_fork /
ChatHistoryLoader) keep their coverage in test_chat_envelope_read_fabric.py;
this file proves they stay green through the chokepoint via that suite.
"""
from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# revert_preview_compute._read_chat_messages -- sharp RED (wrapped -> [] today)
# ---------------------------------------------------------------------------

from server.routes.revert_preview_compute import _read_chat_messages


def test_revert_preview_read_wrapped_returns_messages(tmp_path):
    (tmp_path / "c.json").write_text(
        json.dumps({"chat_uuid": "u1", "messages": [{"id": "m1"}, {"id": "m2"}]}),
        encoding="utf-8",
    )
    assert _read_chat_messages("c.json", str(tmp_path)) == [{"id": "m1"}, {"id": "m2"}]


def test_revert_preview_read_bare_unchanged(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps([{"id": "m1"}]), encoding="utf-8")
    assert _read_chat_messages("c.json", str(tmp_path)) == [{"id": "m1"}]


def test_revert_preview_read_missing_is_empty(tmp_path):
    assert _read_chat_messages("nope.json", str(tmp_path)) == []


# ---------------------------------------------------------------------------
# chat_helpers.compute_chat_revision_hash -- sharp RED (wrapped -> '' today)
# ---------------------------------------------------------------------------

from server.routes import chat_helpers


def test_revision_hash_wrapped_equals_bare(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_helpers.state, "chats_dir", str(tmp_path))
    messages = [{"id": "m1", "role": "user"}, {"id": "m2", "role": "assistant"}]
    bare_hash = chat_helpers.compute_message_revision_hash(messages)

    (tmp_path / "c.json").write_text(
        json.dumps({"chat_uuid": "u1", "messages": messages}), encoding="utf-8"
    )
    # today: wrapped dict is not a list -> compute_chat_revision_hash returns ''
    assert chat_helpers.compute_chat_revision_hash("c.json") == bare_hash


def test_revision_hash_bare_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_helpers.state, "chats_dir", str(tmp_path))
    messages = [{"id": "m1", "role": "user"}]
    (tmp_path / "c.json").write_text(json.dumps(messages), encoding="utf-8")
    assert chat_helpers.compute_chat_revision_hash("c.json") == \
        chat_helpers.compute_message_revision_hash(messages)


# ---------------------------------------------------------------------------
# chat_helpers.resolve_chat_for_message_id -- sharp RED (wrapped skipped today)
# ---------------------------------------------------------------------------


def test_resolve_message_id_in_wrapped_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_helpers.state, "chats_dir", str(tmp_path))
    (tmp_path / "Found.json").write_text(
        json.dumps({"chat_uuid": "u1", "messages": [{"id": "needle"}]}),
        encoding="utf-8",
    )
    assert chat_helpers.resolve_chat_for_message_id("needle") == "Found.json"


def test_resolve_message_id_in_bare_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_helpers.state, "chats_dir", str(tmp_path))
    (tmp_path / "Found.json").write_text(
        json.dumps([{"id": "needle"}]), encoding="utf-8"
    )
    assert chat_helpers.resolve_chat_for_message_id("needle") == "Found.json"
