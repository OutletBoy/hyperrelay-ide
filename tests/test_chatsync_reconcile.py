"""chatsync-core Decision 3 -- optimistic reconcile by client action id.

The sender renders immediately, then adopts the server's event for the same
client-generated action id so two windows converge byte for byte.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _msg(text, msg_id="m1"):
    return {"id": msg_id, "role": "user", "content": text}


def test_sender_adopts_the_server_event_for_the_same_action_id():
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.optimistic("act-1", _msg("hello"))
    assert view.messages[0]["content"] == "hello"
    server = {
        "seq": 1,
        "type": "message_added",
        "action_id": "act-1",
        "payload": {"message": _msg("hello", "msg_server")},
    }
    view.apply(server)
    assert view.messages[0]["id"] == "msg_server"
    assert "act-1" not in view.pending
    assert view.last_seq == 1


def test_two_windows_converge_byte_for_byte_on_the_same_action_id():
    from server.chatsync import ChatSyncView

    sender = ChatSyncView()
    watcher = ChatSyncView()
    sender.optimistic("act-9", _msg("draft-shaped"))
    server = {
        "seq": 1,
        "type": "message_added",
        "action_id": "act-9",
        "payload": {"message": _msg("hello", "msg_server")},
    }
    sender.apply(server)
    watcher.apply(server)
    assert json.dumps(sender.messages, sort_keys=True) == json.dumps(
        watcher.messages, sort_keys=True
    )


def test_a_different_action_id_does_not_replace_the_pending_message():
    """NEGATIVE for the action_id match operand."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.optimistic("act-keep", _msg("mine", "local"))
    view.apply({
        "seq": 1,
        "type": "message_added",
        "action_id": "act-other",
        "payload": {"message": _msg("theirs", "other")},
    })
    ids = [m["id"] for m in view.messages]
    assert "local" in ids
    assert "other" in ids
    assert "act-keep" in view.pending


def test_optimistic_without_action_id_is_refused():
    """NEGATIVE for the action_id operand of the optimistic guard."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    with pytest.raises(ValueError, match="action_id"):
        view.optimistic("", _msg("x"))


def test_apply_without_action_id_still_appends_by_seq():
    """NEGATIVE: missing action_id must not drop a real server event."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.apply({
        "seq": 1,
        "type": "message_added",
        "action_id": None,
        "payload": {"message": _msg("from-elsewhere", "e1")},
    })
    assert view.messages[0]["id"] == "e1"


def test_send_path_forwards_the_client_action_id():
    src = (REPO_ROOT / "js" / "features" / "streaming" / "stream-controller.js").read_text(
        encoding="utf-8"
    )
    assert "action_id" in src, (
        "the sender never mints an action id, so two windows cannot reconcile"
    )


def test_chat_sync_client_is_not_an_orphan():
    index = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    assert "js/features/chatsync/chat-sync.js" in index, (
        "chat-sync.js is an orphan -- not in index.html"
    )
