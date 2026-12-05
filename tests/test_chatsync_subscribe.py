"""chatsync-core Decision 2 -- per-chat subscription and gap catch-up.

Plan: subscribe over the existing StreamBroker SSE transport, keyed by chat
id. A gap (received N+2 without N+1) fetches everything after N; the client
never guesses. Every guard operand has its own negative test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture
def broker():
    from server.engine.stream_broker import StreamBroker
    return StreamBroker()


@pytest.fixture
def log(tmp_path):
    from server.chatsync import ChatEventLog
    ChatEventLog.reset_instance()
    return ChatEventLog(persist_dir=tmp_path)


def _drain(q, n=1):
    items = []
    for _ in range(n):
        items.append(q.get_nowait())
    return items


def test_keyed_subscriber_receives_events_for_its_chat(broker):
    from server.engine.stream_broker import StreamBroker

    assert hasattr(StreamBroker, "broadcast_chat_event"), (
        "chatsync must reuse StreamBroker, not a parallel bus"
    )
    _sub, q = broker.subscribe(chat_id="a.json")
    broker.broadcast_chat_event({
        "chat_id": "a.json", "seq": 1, "type": "message_added", "payload": {},
    })
    raw = q.get_nowait()
    assert raw.startswith("event: chatsync\n")
    data = json.loads(raw.split("data: ", 1)[1].strip())
    assert data["seq"] == 1
    assert data["chat_id"] == "a.json"


def test_keyed_subscriber_does_not_receive_another_chats_events(broker):
    """NEGATIVE for the chat_id filter operand."""
    _sub, q = broker.subscribe(chat_id="a.json")
    broker.broadcast_chat_event({
        "chat_id": "b.json", "seq": 1, "type": "message_added", "payload": {},
    })
    with pytest.raises(Exception):
        q.get_nowait()


def test_unfiltered_subscriber_still_receives_chatsync_events(broker):
    """Existing EventSource('/api/agent/v1/subscribe') keeps working."""
    _sub, q = broker.subscribe()
    broker.broadcast_chat_event({
        "chat_id": "a.json", "seq": 1, "type": "message_added", "payload": {},
    })
    raw = q.get_nowait()
    assert "chatsync" in raw


def test_non_chatsync_broadcast_still_reaches_a_keyed_subscriber(broker):
    """NEGATIVE: keyed filter must not swallow Telegram/legacy SSE."""
    _sub, q = broker.subscribe(chat_id="a.json")
    broker.broadcast("event: heartbeat\ndata: {}\n\n")
    assert "heartbeat" in q.get_nowait()


def test_gap_is_incoming_more_than_last_plus_one():
    from server.chatsync import is_seq_gap

    assert is_seq_gap(last_seq=5, incoming_seq=7) is True
    assert is_seq_gap(last_seq=5, incoming_seq=6) is False
    assert is_seq_gap(last_seq=0, incoming_seq=1) is False


def test_gap_catchup_starts_from_last_known_seq_not_a_guess(log):
    """NEGATIVE for guessing N+1: catch-up is events_after(last), not after(last+1)."""
    from server.chatsync import catchup, is_seq_gap

    log.append("a.json", "message_added", {"message": {"id": "m1", "content": "one"}})
    log.append("a.json", "message_added", {"message": {"id": "m2", "content": "two"}})
    log.append("a.json", "message_added", {"message": {"id": "m3", "content": "three"}})
    last = 1
    incoming = 3
    assert is_seq_gap(last, incoming)
    body = catchup("a.json", after=last, log=log)
    seqs = [e["seq"] for e in body["events"]]
    assert seqs == [2, 3]
    assert 1 not in seqs


def test_catchup_refuses_empty_chat_id(log):
    """NEGATIVE for the chat operand of the catch-up guard."""
    from server.chatsync import catchup

    with pytest.raises(ValueError, match="chat"):
        catchup("", after=0, log=log)


def test_catchup_after_must_be_an_int(log):
    """NEGATIVE for the after operand of the catch-up guard."""
    from server.chatsync import catchup

    with pytest.raises(ValueError, match="after"):
        catchup("a.json", after="nope", log=log)


def test_subscribe_route_passes_chat_query_to_the_broker():
    src = (REPO_ROOT / "server" / "routes" / "agents_chat.py").read_text(
        encoding="utf-8"
    )
    assert "subscribe(chat_id=" in src or "broker.subscribe(chat_id" in src, (
        "GET /api/agent/v1/subscribe does not key the existing transport by chat id"
    )


def test_catchup_route_is_registered():
    from server.routes import _GET_DISPATCH

    prefixes = [row[0] for row in _GET_DISPATCH]
    assert "/api/chatsync" in prefixes, (
        "catch-up fetch has no route; a gapped client cannot ask for events after N"
    )
