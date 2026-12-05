"""chatsync-core Decision 1 -- every chat mutation is a sequenced event.

Plan: docs/PLANS/done/ide-multiwindow/2026-09-18-chatsync-core-the-event-log-and-the-first-three-edge-cases.md

The stored chat is the fold of its events. A client that knows sequence N
asks for everything after N. Sequence numbers are per-chat, not global.

Every operand of a guard gets its own negative test (AGENTS.md hard rule 8).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _log(tmp_path=None):
    from server.chatsync import ChatEventLog
    return ChatEventLog(persist_dir=tmp_path)


def _user_message(text, msg_id="m1"):
    return {"id": msg_id, "role": "user", "content": text}


def test_append_assigns_sequence_one_then_two_on_the_same_chat(tmp_path):
    """NEGATIVE for 'seq is not incremented': both events would share seq 1."""
    log = _log(tmp_path)
    first = log.append("a.json", "message_added", {"message": _user_message("hi")})
    second = log.append("a.json", "message_added", {"message": _user_message("yo", "m2")})
    assert first["seq"] == 1
    assert second["seq"] == 2
    assert first["chat_id"] == "a.json"
    assert second["chat_id"] == "a.json"


def test_two_chats_each_start_at_sequence_one(tmp_path):
    """NEGATIVE for 'one global counter': the second chat would get seq 2."""
    log = _log(tmp_path)
    a = log.append("a.json", "message_added", {"message": _user_message("a")})
    b = log.append("b.json", "message_added", {"message": _user_message("b")})
    assert a["seq"] == 1
    assert b["seq"] == 1
    assert a["chat_id"] != b["chat_id"]


def test_empty_chat_id_is_refused(tmp_path):
    """NEGATIVE for the chat_id operand of the append guard."""
    log = _log(tmp_path)
    with pytest.raises(ValueError, match="chat_id"):
        log.append("", "message_added", {"message": _user_message("x")})


def test_empty_event_type_is_refused(tmp_path):
    """NEGATIVE for the event_type operand of the append guard."""
    log = _log(tmp_path)
    with pytest.raises(ValueError, match="event_type"):
        log.append("a.json", "", {"message": _user_message("x")})


def test_unknown_event_type_is_refused(tmp_path):
    """NEGATIVE for the known-type operand of the append guard."""
    log = _log(tmp_path)
    with pytest.raises(ValueError, match="unknown"):
        log.append("a.json", "not_a_mutation", {"message": _user_message("x")})


def test_events_after_n_excludes_n_itself(tmp_path):
    """NEGATIVE for inclusive-after: seq 1 would leak into after=1."""
    log = _log(tmp_path)
    log.append("a.json", "message_added", {"message": _user_message("one")})
    log.append("a.json", "message_added", {"message": _user_message("two", "m2")})
    later = log.events_after("a.json", 1)
    assert [e["seq"] for e in later] == [2]
    assert log.events_after("a.json", 2) == []
    assert [e["seq"] for e in log.events_after("a.json", 0)] == [1, 2]


def test_events_after_an_unknown_chat_is_empty(tmp_path):
    log = _log(tmp_path)
    assert log.events_after("missing.json", 0) == []
    assert log.last_seq("missing.json") == 0


def test_fold_of_message_added_events_is_the_stored_chat(tmp_path):
    log = _log(tmp_path)
    msg = _user_message("hello")
    log.append("a.json", "message_added", {"message": msg}, action_id="act-1")
    folded = log.fold("a.json")
    assert folded == [msg]


def test_fold_appends_streamed_chunks_onto_the_message(tmp_path):
    log = _log(tmp_path)
    assistant = {"id": "a1", "role": "assistant", "content": ""}
    log.append("a.json", "message_added", {"message": assistant})
    log.append("a.json", "message_chunk_streamed", {"message_id": "a1", "chunk": "hel"})
    log.append("a.json", "message_chunk_streamed", {"message_id": "a1", "chunk": "lo"})
    folded = log.fold("a.json")
    assert len(folded) == 1
    assert folded[0]["content"] == "hello"


def test_reload_from_disk_keeps_sequence_and_events(tmp_path):
    """NEGATIVE for 'memory only': a new log on the same dir would start at 1."""
    first = _log(tmp_path)
    first.append("a.json", "message_added", {"message": _user_message("keep")})
    first.append("a.json", "title_changed", {"title": "Kept"})
    reloaded = _log(tmp_path)
    assert reloaded.last_seq("a.json") == 2
    types = [e["type"] for e in reloaded.events_after("a.json", 0)]
    assert types == ["message_added", "title_changed"]
    sidecar = tmp_path / "a.chatsync.json"
    assert sidecar.is_file()
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["events"][0]["seq"] == 1


def test_action_id_and_device_name_ride_the_event(tmp_path):
    log = _log(tmp_path)
    event = log.append(
        "a.json",
        "message_added",
        {"message": _user_message("hi")},
        action_id="client-9",
        device_name="Pixel",
    )
    assert event["action_id"] == "client-9"
    assert event["device_name"] == "Pixel"


def test_the_send_route_appends_through_the_event_log():
    """Decision 1: /api/send is on the one path that writes chat state."""
    src = (REPO_ROOT / "server" / "routes" / "chat.py").read_text(encoding="utf-8")
    assert "from server.chatsync import record_mutation" in src, (
        "/api/send does not import the event log; mutations would skip sequence numbers"
    )
    assert "record_mutation(" in src
    assert '"message_added"' in src


def test_named_mutation_types_all_append(tmp_path):
    """The mechanism's mutation list is accepted, not only message_added."""
    from server.chatsync import MUTATION_TYPES

    log = _log(tmp_path)
    for index, kind in enumerate(sorted(MUTATION_TYPES), start=1):
        event = log.append("a.json", kind, {"n": index})
        assert event["type"] == kind
        assert event["seq"] == index
    assert log.last_seq("a.json") == len(MUTATION_TYPES)
