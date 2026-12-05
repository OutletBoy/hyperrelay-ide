"""phonesend-3 attempt 5 (addendum 6), in the browser: no words lost while
this page's own Regenerate/Edit/Resume answer runs (R1), a fallback send that
fails gives the words back (R4), the server starts the follow-up when no page
shows the chat (R5), the notes say what will happen (R6), words come back
through the text box's own function, chips and draft kept (R7), a second page
shows a claimed follow-up once, and a reload gives back words that waited on
the page. Imported at the end of tests/test_phonesend3_steer.py so the check
line runs it; it reuses that file's fixtures.

Run: py -m pytest tests/test_phonesend3_steer.py -q -k "r1_ or r4_ or r5_the or r7_ or second_page or reload_gives"
"""
from __future__ import annotations

import threading
import time

import test_phonesend3_steer as steer  # noqa: E402 -- imported at its end, helpers defined
from lib_phonesend3_browser import (  # noqa: E402
    SERVER_FOLLOWUP_S, _SHOWN_JS, _edges, bodies_with, cancel_button, composer_text, shot,
    shown_as_ordinary, steer_bubbles, steer_diag, wait_for, watch_steer,
)
from phonesend3_cancel_browser_cases import (  # noqa: E402
    DESKTOP, DRAFT, NOT_SENT, PHONE, STEER, WAIT_MARK, _answering, _notice, _pending_on_server,
    _type, _waiting,
)

_PAGE_JS = r"""
() => ({box: window.getComposerText ? window.getComposerText() : null, chat: window.currentChat,
        held: sessionStorage.getItem('hr.steerHeldHere'), later: localStorage.getItem('hr.steerWordsBack'),
        busy: !!window._hyperRelayActiveStreamState,
        turn: !!(window.ChatSync && window.ChatSync.isTurnInFlight())})
"""


def _pump(page):
    """A call into the page: the sync Playwright API runs route handlers only
    while it is inside a call, so a wait on a handler's effect must make one."""
    page.evaluate("1")
    return True


def _page(page):
    """What the page holds, for a failed wait."""
    return page.evaluate(_PAGE_JS), getattr(page, "__console", [])[-12:]


BACK_AFTER_RELOAD = "A message that was waiting on this page is back in the box."
MENTION_STEER = "steer-chip-4b7e look at @notes.md please"
MENTION_DRAFT = "draft-chip-2a90 and @notes.md too"

__all__ = [
    "test_r1_a_send_while_a_regenerate_runs_waits_on_the_page_and_goes_after_it",
    "test_reload_gives_back_words_that_waited_on_the_page",
    "test_r4_a_fallback_send_that_fails_puts_the_words_back_with_a_notice",
    "test_r5_the_server_starts_the_follow_up_when_the_page_shows_another_chat",
    "test_r7_cancelled_words_come_back_through_the_box_with_chips_and_the_draft_kept",
    "test_second_page_shows_a_claimed_follow_up_once",
]


def _regenerating(chromium, server, model, viewport):
    """A page whose own answer runs with no hold on the server: the path
    Regenerate, Edit and Resume take (sendMessageStreaming(text, null, true))."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    watch_steer(page)
    model.mode = "drip"
    page.evaluate("() => { window.sendMessageStreaming('say it again, differently', null, true); }")
    edges.wait_stream(page, 0, "arriving")
    assert not edges.read_hold(server.url, chat).get("held"), "this answer holds nothing"
    return edges, chat, page


# ---------------------------------------------------------------- R1 / R6

def test_r1_a_send_while_a_regenerate_runs_waits_on_the_page_and_goes_after_it(
        chromium, server, model):
    """Send while this page regenerates: the server holds nothing for that
    answer (409), so the words wait ON THE PAGE, as a waiting message with the
    "right after this reply" note -- never back in the box, never lost. A
    draft typed meanwhile is never touched. When the answer ends, the words go
    out at once as the next message, and the model gets them once."""
    edges, chat, page = _regenerating(chromium, server, model, DESKTOP)
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER, WAIT_MARK), (steer_bubbles(page, STEER), steer_diag(page, chat))
        assert composer_text(page) == "", "the words left the box"
        _type(page, DRAFT, DESKTOP)
        time.sleep(1.0)                           # the old code put the words back here
        assert composer_text(page) == DRAFT
        model.mode = "short"
        model.release.set()
        edges.wait_stream(page, 0)
        assert wait_for(lambda: page.evaluate("window.__ps.streams.length") >= 2, 10.0), (
            steer_diag(page, chat))
        edges.wait_stream(page, 1)
        assert bodies_with(model, STEER) == [1], "the follow-up, and only it, carries the words"
        assert composer_text(page) == DRAFT, "the draft typed meanwhile is untouched"
        assert wait_for(lambda: shown_as_ordinary(page, STEER), 5.0), page.evaluate(_SHOWN_JS, STEER)
        assert edges.chat_entries_with(server, chat, STEER) == 1
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


def test_reload_gives_back_words_that_waited_on_the_page(chromium, server, model):
    """Words waiting on the page for its own answer: the page reloads (the
    answer goes with it). The words come back in the box, with a notice, and
    the model never got them."""
    edges, chat, page = _regenerating(chromium, server, model, DESKTOP)
    try:
        edges.type_and_send(page, STEER, DESKTOP)
        assert _waiting(page, STEER, WAIT_MARK), steer_bubbles(page, STEER)
        saved = page.evaluate("sessionStorage.getItem('hr.steerHeldHere')")
        assert saved and STEER in saved, saved
        page.reload()
        page.wait_for_function("c => window.currentChat === c && typeof window.getComposerText"
                               " === 'function' && !!window.ChatSteer", arg=chat, timeout=90000)
        assert wait_for(lambda: composer_text(page) == STEER, 10.0), _page(page)
        assert wait_for(lambda: _notice(page) == BACK_AFTER_RELOAD, 5.0), _notice(page)
        assert not page.locator("#chat-history [data-steer-id]", has_text=STEER).count()
        assert not bodies_with(model, STEER)
        assert _pending_on_server(server, chat) == []
    finally:
        model.release.set()
        edges.close_page(page)


# ---------------------------------------------------------------- R4

def test_r4_a_fallback_send_that_fails_puts_the_words_back_with_a_notice(chromium, server, model):
    """An ordinary send is refused (an answer began meanwhile), the steer that
    follows finds nothing answering after all (409 no_turn), and the words go
    out as their own message -- which fails. The words are back in the box,
    with the notice; nothing waits anywhere."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, DESKTOP, chat, "Test Device")
    watch_steer(page)
    sends = []

    def on_send(route):
        sends.append(route.request.url)
        if len(sends) == 1:
            route.fulfill(status=409, content_type="application/json",
                          body='{"ok": false, "error": "turn_in_flight"}')
        else:
            route.abort()

    try:
        page.route("**/api/send", on_send)
        page.route("**/api/chatsync/steer", lambda route: route.fulfill(
            status=409, content_type="application/json", body='{"ok": false, "error": "no_turn"}'))
        edges.type_and_send(page, STEER, DESKTOP)
        assert wait_for(lambda: _pump(page) and len(sends) >= 2, 10.0), (sends, steer_bubbles(page, STEER), _page(page))
        assert wait_for(lambda: composer_text(page) == STEER, 10.0), (_page(page), sends)
        assert wait_for(lambda: _notice(page) == NOT_SENT, 5.0), _notice(page)
        assert not page.locator("#chat-history [data-steer-id]", has_text=STEER).count()
        assert not bodies_with(model, STEER)
        assert not page.__errors, page.__errors
    finally:
        edges.close_page(page)


# ---------------------------------------------------------------- R5

def test_r5_the_server_starts_the_follow_up_when_the_page_shows_another_chat(
        chromium, server, model):
    """The phone sends while the computer's answer arrives, then goes to
    sleep; the computer switches to another chat before the answer ends. No
    page shows the chat, so the server sends the words itself, a few seconds
    after the answer ends, on the SAME agent -- not whenever somebody next
    writes in that chat."""
    other = _edges().new_chat(server)             # made first: the switcher lists it
    edges, chat, desk = _answering(chromium, server, model, DESKTOP, device="Answering Device")
    phone = edges.open_page(chromium, server.url, PHONE, chat, "Steering Device")
    phone_open = True
    try:
        edges.wait_state(phone, lambda s: "Answering Device" in s["badge"], 5.0)
        edges.type_and_send(phone, STEER, PHONE)
        assert _waiting(phone, STEER), steer_bubbles(phone, STEER)
        assert len(_pending_on_server(server, chat)) == 1
        edges.close_page(phone)                   # the phone sleeps
        phone_open = False
        edges.switch_chat(desk, DESKTOP, other)
        desk.wait_for_function("c => window.currentChat === c", arg=other, timeout=5000)
        model.mode = "short"
        ended = time.time()
        model.release.set()
        assert wait_for(lambda: bodies_with(model, STEER), SERVER_FOLLOWUP_S + 25.0), (
            "no follow-up: %s" % _pending_on_server(server, chat))
        waited = time.time() - ended
        index = bodies_with(model, STEER)
        assert index == [1], "one follow-up, once: %s" % index
        assert model.bodies[1].get("model") == model.bodies[0].get("model"), "the same agent's model"
        assert waited < SERVER_FOLLOWUP_S + 20.0, waited
        assert not edges.wait_hold_released(server.url, chat, 30.0).get("held")
        assert edges.chat_entries_with(server, chat, STEER) == 1
        assert _pending_on_server(server, chat) == []
        assert not desk.__errors, desk.__errors
    finally:
        model.release.set()
        if phone_open:
            edges.close_page(phone)
        edges.close_page(desk)


# ---------------------------------------------------------------- R7

def _wait_project_file(page, name):
    page.wait_for_function(
        "n => Array.isArray(window.projectFiles) && window.projectFiles.indexOf(n) !== -1",
        arg=name, timeout=30000)


_BOX_JS = r"""
() => {
    var el = document.getElementById('prompt-input');
    var chips = el.querySelectorAll('.at-mention');
    return {text: window.getComposerText(),
            chips: Array.prototype.map.call(chips, function (c) { return c.getAttribute('data-file'); })};
}
"""


def test_r7_cancelled_words_come_back_through_the_box_with_chips_and_the_draft_kept(
        chromium, server, model):
    """Words with a file mention are sent while an answer arrives and then
    cancelled, over a draft that holds a mention chip of its own: they come
    back through the box's own function -- their mention a chip again, the
    draft's chip and text kept below them."""
    edges, chat, page = _answering(chromium, server, model, DESKTOP)
    try:
        _wait_project_file(page, "notes.md")
        page.evaluate("t => window.setComposerTextWithAtMentions(t)", MENTION_STEER)
        page.locator("#send-btn").click(timeout=5000)
        assert _waiting(page, "steer-chip-4b7e"), steer_bubbles(page, "steer-chip-4b7e")
        page.evaluate("t => window.setComposerTextWithAtMentions(t)", MENTION_DRAFT)
        cancel_button(page, "steer-chip-4b7e").click(timeout=5000)
        box = wait_for(lambda: (lambda b: b if b["text"].startswith("steer-chip") else None)(
            page.evaluate(_BOX_JS)), 5.0)
        assert box, page.evaluate(_BOX_JS)
        assert box["text"].replace(" ", " ").split() == (MENTION_STEER + " " + MENTION_DRAFT).split(), box
        assert "\n\n" in box["text"], box
        assert box["chips"] == ["notes.md", "notes.md"], box
        assert _pending_on_server(server, chat) == []
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


# ---------------------------------------------------------------- second page

def test_second_page_shows_a_claimed_follow_up_once(chromium, server, model):
    """Two pages show the chat; the phone's words wait. When the answer ends
    one page claims them and sends the follow-up: while the follow-up's answer
    is still arriving, BOTH pages show the words exactly once (the waiting
    bubble goes when they are claimed; the follow-up message takes its place)
    -- and still once after it ends."""
    edges, chat, desk = _answering(chromium, server, model, DESKTOP, device="Answering Device")
    phone = edges.open_page(chromium, server.url, PHONE, chat, "Steering Device")
    follow_up = model.releases[1] = threading.Event()       # its answer stays open
    try:
        edges.wait_state(phone, lambda s: "Answering Device" in s["badge"], 5.0)
        edges.type_and_send(phone, STEER, PHONE)
        for page in (phone, desk):
            assert _waiting(page, STEER), steer_bubbles(page, STEER)
        model.release.set()
        assert wait_for(lambda: bodies_with(model, STEER), 20.0), steer_diag(desk, chat)
        for page in (phone, desk):
            assert wait_for(lambda: page.evaluate(_SHOWN_JS, STEER)["count"] >= 1, 10.0)
        time.sleep(steer.READY_S)                  # the follow-up's answer is still arriving
        for page in (phone, desk):
            assert page.evaluate(_SHOWN_JS, STEER) == {"count": 1, "marked": 0}, (
                page.evaluate(_SHOWN_JS, STEER), steer_bubbles(page, STEER))
        shot(desk, "desktop-claimed-follow-up-once", DESKTOP)
        follow_up.set()
        for page in (phone, desk):
            assert wait_for(lambda: shown_as_ordinary(page, STEER), 10.0), (
                page.evaluate(_SHOWN_JS, STEER), steer_bubbles(page, STEER))
        assert bodies_with(model, STEER) == [1]
        assert not phone.__errors and not desk.__errors, (phone.__errors, desk.__errors)
    finally:
        model.release.set()
        follow_up.set()
        edges.close_page(phone)
        edges.close_page(desk)
