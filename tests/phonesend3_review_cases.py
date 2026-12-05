"""phonesend-3 review fixes (dispatch addendum 2: B1, N1-N5, N8) -- the cases.

Collected THROUGH tests/test_phonesend3_steer.py (it imports every name in
``__all__`` at its end), so the dispatch's check line runs them; this file's
name does not match ``test_*.py`` and is never collected on its own. It uses
that module's helpers and fixtures (``env``, ``chromium``, ``server``,
``model``), and exists only because that file is at the 700-line ceiling.

WHAT THIS MEASURES

  B1  the saved chat matches what the model saw: an answer that read a steer
      message is saved in two parts around it (question, answer part 1 with
      its tool call and tool result, the steer message, answer part 2), so a
      reload builds the next turn's request in that order. Control: an answer
      with nothing sent stays one entry. The internal delivery event never
      reaches the wire.
  N1  a turn cannot end between "is an answer running?" and "hold the
      message": the end waits, so every page hears steer_queued before
      turn_ended.
  N2  a save that fails holds nothing (the page says "Could not send it").
  N3  a repeated action id is the same message, never a second copy, even
      after it was delivered; the id's shape and length are checked.
  N4  the stream binding is keyed on the action id: an old stream ending
      cannot unbind a newer one.
  N5  words claimed for a follow-up that cannot go out are put back on the
      server as waiting messages (release route, by claim), and never written into the
      text box of the page that tried.
  N8  a page that missed turn_ended and catches up on it later starts the
      follow-up (catch-up events reach the steer module).

DISCLOSED SUBSTITUTIONS: as in tests/test_phonesend3_steer.py (fake model on
127.0.0.1; the agent loop's model call faked in the server cases). N8's "next
event on the feed" is a probe the test hands the page (a real event log gap,
a probe event with the next sequence number): after an answer ends nothing
else is broadcast in the chat, so the test supplies the later event a real
feed would deliver.
"""
import io
import json
import re
import threading
import time
import types
from pathlib import Path

import pytest

import test_phonesend3_steer as steer  # noqa: E402 -- imported at its end, helpers defined
from lib_phonesend3_browser import (  # noqa: E402
    _edges, bodies_with, describe_bodies, drop_turn_ended, steer_bubbles, steer_diag, wait_for, watch_steer,
)

STEER = steer.STEER
PENDING_MARK = steer.PENDING_MARK

__all__ = [
    "test_b1_the_saved_answer_splits_where_the_steer_message_was_read",
    "test_b1_control_an_answer_with_nothing_sent_is_saved_as_one_entry",
    "test_n1_the_turn_cannot_end_while_a_steer_message_is_being_held",
    "test_n2_a_save_that_fails_holds_nothing",
    "test_n3_a_repeated_action_id_is_the_same_message",
    "test_n3_the_action_id_shape_and_length_are_checked",
    "test_n4_an_old_stream_ending_cannot_unbind_a_newer_one",
    "test_n5_release_puts_claimed_words_back_first_without_a_turn",
    "test_n5_a_follow_up_that_cannot_go_out_puts_the_words_back",
    "test_n8_a_steering_page_that_missed_the_end_catches_up_and_starts_the_follow_up",
]


# ================================================================ B1

class _TalkingModel(steer._FakeModel):
    """Says a few words before its tool call, then answers in plain text."""

    async def stream_turn(self, ctx, stream_fn):
        from server.engine_rebuild.stream_events import TextDelta
        if len(self.requests) < self.tool_steps:
            yield TextDelta(text="Looking.")
        async for event in super().stream_turn(ctx, stream_fn):
            yield event


def _stream_and_save(env, chat, monkeypatch, on_tool=None):
    """One answer through the real stream loop, finalized as the route does."""
    from server.engine_rebuild.tool_base import ToolContext
    from server.routes.chat_history_writer import _upsert_assistant_entry
    from server.routes.engine_rebuild_stream import run_sse_loop
    from server import chatsync_steer
    steer._hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=steer._steers(True))
    model = _TalkingModel(tool_steps=1)
    steer._patch_loop(monkeypatch, model)
    handler = types.SimpleNamespace(wfile=io.BytesIO())
    chat_path = Path(str(env)) / chat
    # On its own thread, as the server runs it: the browser tests of this
    # module keep Playwright's event loop running on the test thread.
    result = {}

    def run():
        result["out"] = run_sse_loop(
            handler, steer._config(), ToolContext(session_id="sess-1", agent_id="agent", working_dir="."),
            steer._dispatcher(on_tool), chat_path=chat_path, agent_name="Agent", agent_id="agent")

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(60)
    assert "out" in result, "the stream loop did not finish"
    parts, entry_id, _gone, _stopped = result["out"]
    _upsert_assistant_entry(chat_path, entry_id, "Agent", "agent", parts,
                            completed=True, allow_create=False)
    return model, handler.wfile.getvalue().decode("utf-8")


def _request_order(env, chat):
    from server.routes.stream_request_parser import _load_chat_history
    return [(m["role"], m["content"]) for m in _load_chat_history(chat, "agent")]


def _add_question(env, chat, text):
    saved = steer._saved(env, chat)
    saved.append({"id": "u-next", "sender": "User", "message": text, "turn_id": 99})
    with open(str(Path(str(env)) / chat), "w", encoding="utf-8") as handle:
        json.dump(saved, handle)


def test_b1_the_saved_answer_splits_where_the_steer_message_was_read(env, monkeypatch):
    chat = steer._new_chat(env, "b1.json", [{"id": "u1", "sender": "User",
                                             "message": "list the files", "turn_id": 1}])
    model, wire = _stream_and_save(env, chat, monkeypatch,
                                   on_tool=lambda: steer._post(chat, STEER, "st-b1"))
    assert len(model.requests) == 2 and STEER in json.dumps(model.requests[1])

    saved = steer._saved(env, chat)
    who = [m.get("id") if m.get("sender") == "User" else m.get("role") for m in saved]
    assert who == ["u1", "assistant", "st-b1", "assistant"], (
        "saved: question, answer part 1, the steer message, answer part 2: %s" % who)
    part1, part2 = saved[1], saved[3]
    assert [p["type"] for p in part1["content"]] == ["text", "tool_use", "tool_result"], (
        "the tool call and its result stay where they were: %s" % part1["content"])
    assert part1["completed"] is True and part1["interrupted"] is False
    assert part2["content"] == [{"type": "text", "text": "done"}]
    assert part1["id"] != part2["id"]

    order = _request_order(env, chat)
    # toolsfirst S1: a saved person's entry replays behind its own clock note
    # (rendered from its saved time); the steer message is saved with one.
    assert re.match(r"\[Sent [^\]\n]+\]\n", order[2][1]), order[2]
    # ... and the live request read it with that same note, so the next
    # request replays the bytes this one sent (toolsfirst S1 fix-1, finding 4)
    assert json.dumps(order[2][1])[1:-1] in json.dumps(model.requests[1]), (
        "the live steer message differs from its saved replay: %s" % order[2][1])
    order =[(role, re.sub(r"^\[Sent [^\]\n]+\]\n", "", words)) for role, words in order]
    assert order == [("user", "list the files"), ("assistant", "Looking."),
                     ("user", STEER), ("assistant", "done")], order
    _add_question(env, chat, "the next question")
    assert _request_order(env, chat)[-2:] == [("assistant", "done"), ("user", "the next question")], (
        "the steer message was answered; it must not join the next question")

    events = [line for line in wire.splitlines() if line.startswith("event:")]
    assert events and not any("steer" in line.lower() for line in events), (
        "the internal delivery event reached the wire: %s" % events)


def test_b1_control_an_answer_with_nothing_sent_is_saved_as_one_entry(env, monkeypatch):
    chat = steer._new_chat(env, "b1c.json", [{"id": "u1", "sender": "User",
                                              "message": "list the files", "turn_id": 1}])
    _stream_and_save(env, chat, monkeypatch)
    saved = steer._saved(env, chat)
    assert [m.get("role") or m.get("sender") for m in saved] == ["User", "assistant"]
    assert [p["type"] for p in saved[1]["content"]] == ["text", "tool_use", "tool_result", "text"]
    assert _request_order(env, chat) == [("user", "list the files"), ("assistant", "Looking. done")]


# ================================================================ N1 - N4

def test_n1_the_turn_cannot_end_while_a_steer_message_is_being_held(env, monkeypatch):
    from server.chatsync import TurnGate, record_mutation
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "n1.json")
    steer._hold(chat)
    inbox = SteerInbox.get_instance()
    inside = threading.Event()
    real = inbox._persist_locked

    def slow_save(chat_id):
        inside.set()
        time.sleep(0.4)
        return real(chat_id)
    monkeypatch.setattr(inbox, "_persist_locked", slow_save)

    def end_the_turn():
        inside.wait(5)
        if TurnGate.get_instance().end_if(chat, "a1") is not None:
            record_mutation(chat, "turn_ended", {"reason": "stream_end"}, action_id="a1")
    ender = threading.Thread(target=end_the_turn)
    ender.start()
    result = steer._post(chat, STEER, "st-n1")
    ender.join(5)
    kinds = steer._event_types(chat)
    assert result["status"] == "queued"
    assert kinds.index("steer_queued") < kinds.index("turn_ended"), (
        "a page would hear the answer end before the message it must follow up: %s" % kinds)


def test_n2_a_save_that_fails_holds_nothing(env, monkeypatch):
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "n2.json")
    steer._hold(chat)
    inbox = SteerInbox.get_instance()

    def broken(_chat_id):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(inbox, "_persist_locked", broken)
        with pytest.raises(OSError):
            steer._post(chat, STEER, "st-n2")
        assert chatsync_steer.pending(chat) == [], "held while the page says it could not send"
        assert "steer_queued" not in steer._event_types(chat)
        status, body = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": STEER,
                                                                 "action_id": "st-n2"})
        assert status == 500 and body.get("ok") is False, (status, body)
        assert chatsync_steer.pending(chat) == []
    assert steer._post(chat, STEER, "st-n2")["status"] == "queued", (
        "a send that failed to save is not remembered as sent")


def test_n3_a_repeated_action_id_is_the_same_message(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "n3.json")
    steer._hold(chat)
    assert steer._post(chat, STEER, "st-n3")["status"] == "queued"
    again = steer._post(chat, STEER, "st-n3")
    assert again["status"] == "duplicate", again
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-n3"]
    assert steer._event_types(chat).count("steer_queued") == 1
    status, body = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": STEER,
                                                             "action_id": "st-n3"})
    assert status == 200 and body["id"] == "st-n3" and body.get("duplicate") is True, body
    assert [c["id"] for c in chatsync_steer.claim(chat)["items"]] == ["st-n3"]
    after = steer._post(chat, STEER, "st-n3")
    assert after["status"] == "duplicate", "handed over already; a retry must not hold it again"
    assert chatsync_steer.pending(chat) == []


def test_n3_the_action_id_shape_and_length_are_checked(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "n3s.json")
    steer._hold(chat)
    for bad in ("", "x" * 129, "has space", "<b>id</b>", "a/b", 12, None, ["st-1"]):
        with pytest.raises(ValueError):
            steer._post(chat, STEER, bad)
    status, _body = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": STEER,
                                                              "action_id": "x" * 129})
    assert status == 400
    assert chatsync_steer.pending(chat) == []
    for good in ("3f2a9c1e-5b7d-4e2f-9a1b-0c3d5e7f9a1b", "act-1727190000000-9f3a", "x" * 128):
        assert steer._post(chat, STEER, good)["status"] == "queued", good


def test_n4_an_old_stream_ending_cannot_unbind_a_newer_one(env):
    from server import chatsync_steer
    chatsync_steer.bind("sess-n4", "n4.json", "act-old")
    chatsync_steer.bind("sess-n4", "n4.json", "act-new")     # took the hold over
    chatsync_steer.unbind("sess-n4", "n4.json", "act-old")   # the old stream ends late
    assert chatsync_steer.bound_chat("sess-n4") == "n4.json"
    chatsync_steer.unbind("sess-n4", "n4.json", "act-new")
    assert chatsync_steer.bound_chat("sess-n4") is None


# ================================================================ N5 server

def test_n5_release_puts_claimed_words_back_first_without_a_turn(env):
    """Attempt 3 (G2) changed this: words come back by their CLAIM, not by a
    copy the page sends, so a page can never put back words another page has
    claimed and sent since (sent twice)."""
    from server import chatsync_steer
    from server.chatsync import TurnGate
    chat = steer._new_chat(env, "n5.json")
    steer._hold(chat)
    steer._post(chat, "one", "st-n5a", device="Phone")
    steer._post(chat, "two", "st-n5b", device="Phone")
    token = chatsync_steer.claim(chat)["claim"]
    steer._post(chat, "three", "st-n5c")
    TurnGate.get_instance().end_if(chat, "a1")               # no answer running now
    queued_before = steer._event_types(chat).count("steer_queued")
    status, body = steer._route_post("/api/chatsync/steer/release", {"chat": chat, "claim": token})
    assert status == 200 and body["ok"] is True and body["ids"] == ["st-n5a", "st-n5b"], body
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-n5a", "st-n5b", "st-n5c"]
    assert [p["device_name"] for p in chatsync_steer.pending(chat)][:2] == ["Phone", "Phone"]
    assert steer._event_types(chat).count("steer_queued") == queued_before + 2, (
        "every page shows the words waiting again")
    status, body = steer._route_post("/api/chatsync/steer/release", {"chat": chat, "claim": token})
    assert body["ids"] == [] and len(chatsync_steer.pending(chat)) == 3, "a second release adds no copy"
    status, _ = steer._route_post("/api/chatsync/steer/release", {"chat": chat})
    assert status == 400


# ================================================================ browser

def _composer(page):
    return page.evaluate("window.getComposerText ? window.getComposerText().trim() : ''")


def _server_event_types(page, chat):
    return page.evaluate(
        "async (c) => (await (await fetch('/api/chatsync/events?chat=' + encodeURIComponent(c)"
        " + '&after=0')).json()).events.map(function (e) { return e.type; })", chat)


def _server_pending(page, chat):
    return page.evaluate(
        "async (c) => (await (await fetch('/api/chatsync/steer?chat=' + encodeURIComponent(c))).json())"
        ".pending.map(function (p) { return p.text; })", chat)


@pytest.mark.parametrize("failure,viewport", [
    pytest.param(409, steer.WIDTHS[0].values[0], id="refused-phone"),
    pytest.param(500, steer.WIDTHS[1].values[0], id="failed-desktop"),
])
def test_n5_a_follow_up_that_cannot_go_out_puts_the_words_back(chromium, server, model, failure, viewport):
    """The device that sent the message has gone (a phone that slept); the
    answering page claims it for the follow-up and its send fails."""
    edges = _edges()
    chat = edges.new_chat(server)
    answering = edges.open_page(chromium, server.url, viewport, chat, "Answering Device")
    sending = edges.open_page(chromium, server.url, viewport, chat, "Sending Device")
    try:
        model.mode = "drip"
        edges.type_and_send(answering, "tell me something long", viewport)
        edges.wait_stream(answering, 0, "arriving")
        edges.wait_state(sending, lambda s: "Answering Device" in s["badge"], 5.0)
        edges.type_and_send(sending, STEER, viewport)
        assert wait_for(lambda: [b for b in steer_bubbles(answering, STEER) if b["mark"]], 5.0)
        edges.close_page(sending)
        tried = []

        def refuse(route):
            tried.append(route.request.post_data or "")
            route.fulfill(status=failure, content_type="application/json", body=json.dumps(
                {"error": "turn_in_flight" if failure == 409 else "server_error"}))
        answering.route("**/api/send", refuse)
        model.release.set()
        edges.wait_stream(answering, 0)
        # the page's calls run the route handler (Playwright answers routes only then)
        assert wait_for(lambda: answering.evaluate("1") and tried, 10.0), (
            "the answering page never tried the follow-up")
        assert STEER in tried[0], tried
        claimed = wait_for(lambda: "steer_claimed" in _server_event_types(answering, chat), 5.0)
        assert claimed, "the words were never handed over for the follow-up"
        back = wait_for(lambda: _server_pending(answering, chat) == [STEER], 10.0)
        assert back, "the words are gone from the server: %s" % (steer_diag(answering, chat),)
        assert _composer(answering) == "", "written into another device's text box"
        shown = wait_for(lambda: [b for b in steer_bubbles(answering, STEER)
                                  if b["state"] == "pending" and b["mark"] == PENDING_MARK], 5.0)
        assert shown and len(steer_bubbles(answering, STEER)) == 1, steer_bubbles(answering, STEER)
        assert len(model.bodies) == 1, "the model saw %d requests, not the one answer: %s" % (
            len(model.bodies), describe_bodies(model))
        assert not answering.__errors, answering.__errors
    finally:
        model.release.set()
        edges.close_page(answering)


_PROBE_JS = r"""
async (chat) => {
    var body = await (await fetch('/api/chatsync/events?chat=' + encodeURIComponent(chat) + '&after=0')).json();
    var events = body.events || [];
    var last = events.length ? events[events.length - 1].seq : 0;
    window.ChatSync.applyEvent({chat_id: chat, seq: last + 1, type: 'feed_probe', payload: {}});
    return events.map(function (e) { return e.type; });
}
"""


def _server_has_turn_ended(page, chat):
    return page.evaluate(
        "async (c) => (await (await fetch('/api/chatsync/events?chat=' + encodeURIComponent(c)"
        " + '&after=0')).json()).events.some(function (e) { return e.type === 'turn_ended'; })", chat)


def test_n8_a_steering_page_that_missed_the_end_catches_up_and_starts_the_follow_up(
        chromium, server, model):
    """Desktop answers, the phone steers and misses the answer's end; the
    desktop closes right after its answer (before its own short wait is up).
    The phone's feed then delivers a later event: the catch-up fills the gap
    with turn_ended, and the phone starts the follow-up."""
    phone_vp, desk_vp = steer.WIDTHS[0].values[0], steer.WIDTHS[1].values[0]
    edges = _edges()
    chat = edges.new_chat(server)
    desk = edges.open_page(chromium, server.url, desk_vp, chat, "Answering Device")
    phone = edges.open_page(chromium, server.url, phone_vp, chat, "Steering Device")
    watch_steer(phone)
    drop_turn_ended(phone)
    desk_open = True
    try:
        model.mode = "drip"
        edges.type_and_send(desk, "tell me something long", desk_vp)
        edges.wait_stream(desk, 0, "arriving")
        edges.wait_state(phone, lambda s: "Answering Device" in s["badge"], 5.0)
        edges.type_and_send(phone, STEER, phone_vp)
        assert wait_for(lambda: [b for b in steer_bubbles(phone, STEER) if b["mark"]], 5.0)
        model.mode = "short"
        model.release.set()
        edges.wait_stream(desk, 0)
        edges.close_page(desk)
        desk_open = False
        assert wait_for(lambda: _server_has_turn_ended(phone, chat), 10.0)
        assert phone.evaluate("window.__ps.streams.length") == 0
        seen = phone.evaluate(_PROBE_JS, chat)
        started = wait_for(lambda: phone.evaluate("window.__ps.streams.length") >= 1, steer.READY_S * 2)
        assert started, "the caught-up page did not start the follow-up: %s %s" % (
            seen, steer_diag(phone, chat))
        edges.wait_stream(phone, 0)
        assert len(bodies_with(model, STEER)) == 1, "the follow-up carries it, once: %s %s" % (
            bodies_with(model, STEER), steer_diag(phone, chat))
        time.sleep(1.0)
        assert phone.evaluate("window.__ps.streams.length") == 1, "one follow-up, no second one"
        assert not phone.__errors, phone.__errors
    finally:
        model.release.set()
        if desk_open:
            edges.close_page(desk)
        edges.close_page(phone)
