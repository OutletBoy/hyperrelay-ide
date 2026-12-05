"""phonesend-3 attempt 4, in the browser: the note follows what the answering
model can do (addendum 3, F3), Cancel (addendum 4, C1-C4), a page that missed
events (addendum 5, G1), a claim whose page went away (G2) and a steer send
that fails (G3). Imported at the end of tests/test_phonesend3_steer.py so the
dispatch's check line runs it; it reuses that file's fixtures (a real server,
the real index.html in Chromium, the fake model of lib_phonesend3_browser.py).

Capabilities come from RESOLVED profiles: the fake agent's model id is one no
list names, with the person's override tool_calling true (it steers); the
"plain" agent is another unlisted id with no override, so the floor decides
(its messages wait for the reply to end).

Run: py -m pytest tests/test_phonesend3_steer.py -q -k "f3_ or c1_cancel_on or c2_ or c3_ or c4_offline or c4_reload or g1_ or g2_a_page or g3_"
"""
from __future__ import annotations

import json
import time

import pytest

import test_phonesend3_steer as steer  # noqa: E402 -- imported at its end, helpers defined
from lib_phonesend3_browser import (  # noqa: E402
    LEASE_S, PLAIN_AGENT_ID, _SHOWN_JS, _edges, bodies_with, cancel_button, composer_text,
    drop_events, feed_down, shot, shown_as_ordinary, steer_bubbles, steer_diag, use_agent,
    wait_for, watch_steer,
)

STEER = steer.STEER
STEER_2 = steer.STEER_2
DRAFT = "draft-7e13 not sent yet"
PHONE = steer.WIDTHS[0].values[0]
DESKTOP = steer.WIDTHS[1].values[0]
WAIT_MARK = "The AI will read this right after this reply"
NOT_CANCELLED = "Not cancelled yet. Trying again..."
NOT_SENT = "Could not send it. Your message is back in the box."

__all__ = [
    "test_f3_a_model_that_cannot_take_a_step_says_it_reads_it_when_its_reply_ends",
    "test_c1_cancel_on_one_device_removes_it_everywhere_and_the_words_go_back_there",
    "test_c2_cancel_with_a_draft_puts_the_words_above_it_by_keyboard",
    "test_c3_a_cancel_that_loses_to_delivery_shows_it_read",
    "test_c4_offline_the_bubble_says_not_cancelled_yet_and_keeps_trying",
    "test_c4_after_a_reload_the_waiting_message_can_still_be_cancelled",
    "test_g1_a_page_that_missed_the_delivery_shows_it_after_its_feed_reconnects",
    "test_g2_a_page_that_claims_and_goes_quiet_hands_the_words_to_another_page",
    "test_g3_a_steer_send_is_tried_again_and_kept_in_the_box_if_it_never_lands",
    "test_c4_words_of_a_cancel_that_lands_in_another_chat_wait_for_that_chat",
    "test_g1_the_answering_page_that_missed_the_read_event_clears_the_note_when_its_answer_ends",
]


def _pending_on_server(server, chat):
    return _edges()._call(server.url, "api/chatsync/steer?chat=" + chat)["pending"]


def _waiting(page, text, mark=None):
    """The bubble of *text* shows waiting (with *mark*, if given)."""
    return wait_for(lambda: [b for b in steer_bubbles(page, text)
                             if b["state"] == "pending" and b["mark"]
                             and (mark is None or b["mark"] == mark)], 5.0)


def _gone(page, text):
    return not page.locator("#chat-history [data-steer-id]", has_text=text).count()


def _notice(page):
    return page.evaluate("(document.getElementById('hr-chatsync-notice') || {}).textContent || ''")


def _answering(chromium, server, model, viewport, mode="drip", device="Test Device"):
    """A page of a new chat whose answer is arriving now."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, device)
    watch_steer(page)
    model.mode = mode
    edges.type_and_send(page, "tell me something long", viewport)
    if mode == "drip":
        edges.wait_stream(page, 0, "arriving")
    else:
        assert model.first_seen.wait(30), "the model was never asked"
    return edges, chat, page


def _type(page, text, viewport):
    box = page.locator("#prompt-input")
    (box.tap if _edges().is_phone(viewport) else box.click)()
    page.keyboard.type(text)


# ---------------------------------------------------------------- F3

def test_f3_a_model_that_cannot_take_a_step_says_it_reads_it_when_its_reply_ends(
        chromium, server, model):
    """The plain agent resolves to the floor (no tool calling). Its answer
    still runs one tool step here (the fake model asks for one), and the
    steer message is NOT put into that answer's next request: it says it
    waits for the reply to end, and opens the follow-up. The capable agent's
    note ("at its next step", read inside the same answer) is measured by
    test_a_steer_from_another_device_is_delivered_inside_the_same_answer."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, DESKTOP, chat, "Test Device")
    watch_steer(page)
    try:
        use_agent(page, PLAIN_AGENT_ID)
        model.mode = "tool"
        edges.type_and_send(page, "list the markdown files", DESKTOP)
        assert model.first_seen.wait(30), "the model was never asked"
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER, WAIT_MARK), (steer_bubbles(page, STEER), steer_diag(page, chat))
        held = _pending_on_server(server, chat)
        assert [i["mode"] for i in held] == ["wait"], held
        shot(page, "desktop-pending-wait-note", DESKTOP)
        model.mode = "short"                      # the follow-up is a plain reply
        model.release.set()
        edges.wait_stream(page, 0)
        assert len(model.bodies) == 2, "one answer, a tool step, two requests: %d" % len(model.bodies)
        assert not bodies_with(model, STEER), "the running answer took the words at its step"
        assert wait_for(lambda: page.evaluate("window.__ps.streams.length") >= 2, 5.0), (
            steer_diag(page, chat))
        edges.wait_stream(page, 1)
        assert bodies_with(model, STEER) == [2], "the follow-up, and only it, carries the words"
        assert wait_for(lambda: shown_as_ordinary(page, STEER), 5.0), page.evaluate(_SHOWN_JS, STEER)
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        _back_to_the_default_agent(page, server)
        edges.close_page(page)


def _back_to_the_default_agent(page, server):
    """The agent chosen is saved for the next page: make the default the
    active agent again (the route the agent picker posts to)."""
    edges = _edges()
    out = edges._call(server.url, "api/agents/active", {"agent_id": edges.AGENT_ID})
    assert out.get("active_agent_id") == edges.AGENT_ID, out


# ---------------------------------------------------------------- C1 / C2

def test_c1_cancel_on_one_device_removes_it_everywhere_and_the_words_go_back_there(
        chromium, server, model):
    """The phone sends and cancels; the desktop is answering. The bubble goes
    on both, the words go back ONLY into the phone's (empty) box, the server
    holds nothing, and the model never reads them (no follow-up either)."""
    edges, chat, desk = _answering(chromium, server, model, DESKTOP, device="Answering Device")
    phone = edges.open_page(chromium, server.url, PHONE, chat, "Steering Device")
    try:
        edges.wait_state(phone, lambda s: "Answering Device" in s["badge"], 5.0)
        edges.type_and_send(phone, STEER, PHONE)
        for page in (phone, desk):
            assert _waiting(page, STEER), steer_bubbles(page, STEER)
        shot(phone, "phone-pending-with-cancel", PHONE)
        cancel_button(phone, STEER).tap(timeout=5000)
        assert wait_for(lambda: _gone(phone, STEER) and _gone(desk, STEER), 5.0), (
            steer_bubbles(phone, STEER), steer_bubbles(desk, STEER))
        assert composer_text(phone) == STEER
        assert composer_text(desk) == "", "the words go back only where Cancel was pressed"
        assert _pending_on_server(server, chat) == []
        shot(phone, "phone-cancelled-words-back", PHONE)
        model.mode = "short"
        model.release.set()
        edges.wait_stream(desk, 0)
        time.sleep(steer.READY_S)
        assert desk.evaluate("window.__ps.streams.length") == 1, "no follow-up for a cancelled message"
        assert phone.evaluate("window.__ps.streams.length") == 0
        assert not bodies_with(model, STEER)
        assert not phone.__errors and not desk.__errors, (phone.__errors, desk.__errors)
    finally:
        model.release.set()
        edges.close_page(phone)
        edges.close_page(desk)


def test_c2_cancel_with_a_draft_puts_the_words_above_it_by_keyboard(chromium, server, model):
    """Keyboard and screen reader: Cancel is a real button with a name, it
    takes focus and Enter presses it; the note is a status. A draft typed
    meanwhile stays, under the words and a blank line; the cursor ends up at
    the end of the box."""
    edges, chat, page = _answering(chromium, server, model, DESKTOP)
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER)
        _type(page, DRAFT, DESKTOP)
        button = cancel_button(page, STEER)
        facts = button.evaluate(
            "b => ({tag: b.tagName, type: b.type, name: b.getAttribute('aria-label'),"
            " tab: b.tabIndex, text: b.textContent,"
            " note: b.parentNode.querySelector('.steer-mark').getAttribute('role')})")
        assert facts == {"tag": "BUTTON", "type": "button", "name": "Cancel this waiting message",
                         "tab": 0, "text": "Cancel", "note": "status"}, facts
        button.focus()
        assert page.evaluate("document.activeElement.classList.contains('steer-cancel')")
        page.keyboard.press("Enter")
        assert wait_for(lambda: _gone(page, STEER), 5.0), steer_bubbles(page, STEER)
        assert composer_text(page) == STEER + "\n\n" + DRAFT
        at_end = page.evaluate(
            "() => { var el = document.getElementById('prompt-input'), s = window.getSelection();"
            " if (!s.rangeCount || document.activeElement !== el) return false;"
            " var r = document.createRange(); r.selectNodeContents(el);"
            " r.setEnd(s.focusNode, s.focusOffset); return s.isCollapsed"
            " && r.toString().length === el.textContent.length; }")
        assert at_end, "the cursor is at the end of the box"
        shot(page, "desktop-cancelled-above-draft", DESKTOP)
        assert _pending_on_server(server, chat) == []
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


# ---------------------------------------------------------------- C3 (losing race)

def test_c3_a_cancel_that_loses_to_delivery_shows_it_read(chromium, server, model):
    """The AI takes the words at a step while this page has not heard it yet
    (its read events are held back); Cancel then loses: the bubble shows it
    read, the box stays as it is, and the model got the words once."""
    model.after_tool = "drip"
    edges, chat, page = _answering(chromium, server, model, DESKTOP, mode="tool")
    try:
        drop_events(page, ["steer_delivered", "steer_claimed"])
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER, steer.PENDING_MARK), steer_bubbles(page, STEER)
        model.release.set()                       # the tool step ends; the next request reads it
        assert wait_for(lambda: bodies_with(model, STEER), 10.0), "the AI never took it"
        assert _waiting(page, STEER), "the page has not heard of the delivery yet"
        cancel_button(page, STEER).click(timeout=5000)
        read = wait_for(lambda: [b for b in steer_bubbles(page, STEER)
                                 if b["state"] == "delivered" and not b["mark"]], 5.0)
        assert read, steer_bubbles(page, STEER)
        assert composer_text(page) == "", "a lost Cancel gives nothing back"
        model.release_after.set()
        edges.wait_stream(page, 0)
        time.sleep(steer.READY_S)
        assert len(bodies_with(model, STEER)) == 1
        assert page.evaluate("window.__ps.streams.length") == 1, "no follow-up: it was read"
        assert wait_for(lambda: shown_as_ordinary(page, STEER), 5.0), page.evaluate(_SHOWN_JS, STEER)
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        model.release_after.set()
        edges.close_page(page)


# ---------------------------------------------------------------- C4

def test_c4_offline_the_bubble_says_not_cancelled_yet_and_keeps_trying(chromium, server, model):
    edges, chat, page = _answering(chromium, server, model, PHONE)
    blocked = {"n": 0}

    def refuse(route):
        blocked["n"] += 1
        route.abort()
    try:
        edges.type_and_send(page, STEER, PHONE)
        assert _waiting(page, STEER)
        page.route("**/api/chatsync/steer/cancel", refuse)
        cancel_button(page, STEER).tap(timeout=5000)
        retry = page.locator("#chat-history [data-steer-id]", has_text=STEER).locator(".steer-retry")
        assert wait_for(lambda: retry.is_visible() and retry.text_content() == NOT_CANCELLED, 5.0)
        assert composer_text(page) == "", "nothing comes back before the server agrees"
        assert [i["id"] for i in _pending_on_server(server, chat)], "still waiting on the server"
        shot(page, "phone-not-cancelled-yet", PHONE)
        page.unroute("**/api/chatsync/steer/cancel")
        assert wait_for(lambda: _gone(page, STEER), 15.0), steer_bubbles(page, STEER)
        assert blocked["n"] >= 1
        assert composer_text(page) == STEER
        assert _pending_on_server(server, chat) == []
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


def test_c4_after_a_reload_the_waiting_message_can_still_be_cancelled(chromium, server, model):
    edges, chat, page = _answering(chromium, server, model, DESKTOP)
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER)
        page.reload()
        page.wait_for_function("c => window.currentChat === c && window.ChatSteer", arg=chat,
                               timeout=60000)
        assert _waiting(page, STEER), (steer_bubbles(page, STEER), steer_diag(page, chat))
        cancel_button(page, STEER).click(timeout=5000)
        assert wait_for(lambda: _gone(page, STEER), 5.0), steer_bubbles(page, STEER)
        assert composer_text(page) == STEER
        assert _pending_on_server(server, chat) == []
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


# ---------------------------------------------------------------- G1

def test_g1_a_page_that_missed_the_delivery_shows_it_after_its_feed_reconnects(
        chromium, server, model):
    """The phone sent the message, then its feed went quiet while the desktop's
    answer read it and ended. Until the feed is back the phone still shows it
    waiting (the stale state this guards); when the feed reconnects, the phone
    takes in what it missed: the note and the answering badge go."""
    edges, chat, desk = _answering(chromium, server, model, DESKTOP, mode="tool",
                                   device="Answering Device")
    phone = edges.open_page(chromium, server.url, PHONE, chat, "Steering Device")
    try:
        ok, state, _ = edges.wait_state(phone, lambda s: "Answering Device" in s["badge"], 5.0)
        assert ok, state
        edges.type_and_send(phone, STEER, PHONE)
        assert _waiting(phone, STEER, steer.PENDING_MARK)
        feed_down(phone, True)
        model.release.set()
        edges.wait_stream(desk, 0)
        assert bodies_with(model, STEER), "the answer read it"
        time.sleep(1.0)
        assert _waiting(phone, STEER), "with its feed down the phone cannot know yet"
        feed_down(phone, False)
        phone.evaluate("document.dispatchEvent(new CustomEvent('hyperrelay:stream-reconnected'))")
        assert wait_for(lambda: phone.evaluate(_SHOWN_JS, STEER)["marked"] == 0, 5.0), (
            steer_bubbles(phone, STEER), steer_diag(phone, chat))
        ok, state, _ = edges.wait_state(phone, lambda s: "Answering Device" not in s["badge"], 5.0)
        assert ok, "the answering badge is left stale: %s" % state
        assert phone.evaluate("window.__ps.streams.length") == 0, "nothing re-sent"
        assert len(bodies_with(model, STEER)) == 1
        assert not phone.__errors and not desk.__errors, (phone.__errors, desk.__errors)
    finally:
        model.release.set()
        edges.close_page(phone)
        edges.close_page(desk)


# ---------------------------------------------------------------- G2

def test_g2_a_page_that_claims_and_goes_quiet_hands_the_words_to_another_page(
        chromium, server, model):
    """The desktop sent the message and claims it when its answer ends, then
    goes quiet (its follow-up send never goes out). The claim's lease runs out
    on the server; the phone sends the follow-up. The model reads the words
    exactly once."""
    edges, chat, desk = _answering(chromium, server, model, DESKTOP, device="Answering Device")
    phone = edges.open_page(chromium, server.url, PHONE, chat, "Other Device")
    try:
        edges.type_and_send(desk, STEER, DESKTOP)
        assert _waiting(phone, STEER), steer_bubbles(phone, STEER)
        # (a body, not an expression: a string that looks like a function is called)
        desk.evaluate("() => { window.HyperRelaySendFollowUp = function () {"
                      " window.__hung = (window.__hung || 0) + 1; return new Promise(function () {}); }; }")
        model.mode = "short"
        model.release.set()
        edges.wait_stream(desk, 0)
        assert wait_for(lambda: desk.evaluate("window.__hung || 0") == 1, 10.0), steer_diag(desk, chat)
        started = wait_for(lambda: phone.evaluate("window.__ps.streams.length") >= 1, LEASE_S + 10.0)
        assert started, "no page sent the follow-up after the lease ran out: %s" % (
            steer_diag(phone, chat),)
        edges.wait_stream(phone, 0)
        time.sleep(1.0)
        assert len(bodies_with(model, STEER)) == 1, "read exactly once"
        assert desk.evaluate("window.__ps.streams.length") == 1
        assert _pending_on_server(server, chat) == []
        assert wait_for(lambda: shown_as_ordinary(phone, STEER), 5.0), phone.evaluate(_SHOWN_JS, STEER)
        assert not phone.__errors and not desk.__errors, (phone.__errors, desk.__errors)
    finally:
        model.release.set()
        edges.close_page(phone)
        edges.close_page(desk)


# ---------------------------------------------------------------- G3

def test_g3_a_steer_send_is_tried_again_and_kept_in_the_box_if_it_never_lands(
        chromium, server, model):
    """Two failed tries then one that lands: the server holds it once. A send
    that never lands: the words go back into the box above what was typed
    meanwhile, a notice says so, and nothing is held."""
    edges, chat, page = _answering(chromium, server, model, DESKTOP)
    tries = {"n": 0, "refuse": 2}

    def flaky(route):
        tries["n"] += 1
        if tries["n"] <= tries["refuse"]:
            route.abort()
        else:
            route.continue_()
    try:
        page.route("**/api/chatsync/steer", flaky)
        edges.type_and_send(page, STEER, DESKTOP)
        assert wait_for(lambda: [b for b in steer_bubbles(page, STEER)
                                 if b["state"] == "pending" and b["mark"] == steer.PENDING_MARK],
                        10.0), steer_bubbles(page, STEER)
        held = _pending_on_server(server, chat)
        assert [i["text"] for i in held] == [STEER], held
        assert tries["n"] == 3
        tries.update(n=0, refuse=99)
        edges.type_and_send(page, STEER_2, DESKTOP)
        _type(page, DRAFT, DESKTOP)
        assert wait_for(lambda: _gone(page, STEER_2), 15.0), steer_bubbles(page, STEER_2)
        assert tries["n"] == 4, tries
        assert composer_text(page) == STEER_2 + "\n\n" + DRAFT
        assert _notice(page) == NOT_SENT
        assert [i["text"] for i in _pending_on_server(server, chat)] == [STEER]
        page.unroute("**/api/chatsync/steer")
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


# ---------------------------------------------------------------- found by the hunt

WORDS_LATER = ("A message in another chat was taken back. "
               "Its words go back in the box when you open that chat again.")


@pytest.mark.parametrize("way_back", ["switch-back", "reload"])
def test_c4_words_of_a_cancel_that_lands_in_another_chat_wait_for_that_chat(
        chromium, server, model, way_back):
    """Cancel is pressed offline, the person opens another chat, then the
    Cancel gets through. The words must not land in the other chat's box
    (they would be sent to the wrong chat); they go back into the box when
    their own chat opens again -- after a reload too."""
    edges = _edges()
    other = edges.new_chat(server)
    _, chat, page = _answering(chromium, server, model, DESKTOP)
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER)
        page.route("**/api/chatsync/steer/cancel", lambda route: route.abort())
        cancel_button(page, STEER).click(timeout=5000)
        retry = page.locator("#chat-history [data-steer-id]", has_text=STEER).locator(".steer-retry")
        assert wait_for(lambda: retry.is_visible(), 5.0)
        edges.switch_chat(page, DESKTOP, other)
        page.wait_for_function("c => window.currentChat === c", arg=other, timeout=10000)
        page.unroute("**/api/chatsync/steer/cancel")
        assert wait_for(lambda: _pending_on_server(server, chat) == [], 15.0), "the Cancel never landed"
        time.sleep(0.5)
        assert composer_text(page) == "", "the words went into another chat's box"
        assert _notice(page) == WORDS_LATER
        if way_back == "reload":
            page.reload()                        # the page opens the first chat again
            page.wait_for_function("c => window.currentChat === c && window.ChatSteer", arg=chat,
                                   timeout=60000)
        else:
            edges.switch_chat(page, DESKTOP, chat)
            page.wait_for_function("c => window.currentChat === c", arg=chat, timeout=10000)
        assert wait_for(lambda: composer_text(page) == STEER, 5.0), composer_text(page)
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


def test_g1_the_answering_page_that_missed_the_read_event_clears_the_note_when_its_answer_ends(
        chromium, server, model):
    """This page's own answer read the words at a step, but the page's event
    feed was down from then on (only its own answer's stream kept arriving),
    so it heard neither "read" nor any later event that would show the gap,
    and nothing reconnects. When its answer ends it must not keep a waiting
    note on words the AI has. (Dropping only the "read" event is not enough:
    the next event shows the gap and the catch-up fills it.)"""
    edges, chat, page = _answering(chromium, server, model, DESKTOP, mode="tool")
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER, steer.PENDING_MARK)
        feed_down(page, True)
        model.release.set()
        edges.wait_stream(page, 0)
        assert bodies_with(model, STEER) == [1], "the answer's second request read it"
        gone = wait_for(lambda: shown_as_ordinary(page, STEER), 5.0)
        assert gone, (page.evaluate(_SHOWN_JS, STEER), steer_bubbles(page, STEER))
        time.sleep(1.0)
        assert page.evaluate("window.__ps.streams.length") == 1, "no follow-up: it was read"
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)
