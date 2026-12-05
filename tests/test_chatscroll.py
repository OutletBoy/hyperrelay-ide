"""chatscroll done-tests: the chat follows new content from every source.

Plan: docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md
(slice B). The LA's report: "the desktop version needs to scroll down while new
msg land from the phone and the desktop. it stays fixed in the middle."

Every source is driven through the page's own code, in a real browser:
  - the other device's stream as chat-sync events (ChatSync.applyEvent);
  - the other device's stream as the broadcast stream (external-stream-handler
    routeEvent 'start' + 'text_delta');
  - this page's own stream (the real textHandler into the real renderer);
  - a relay or tool-continuation stream announced through the global
    window.scrollToBottom() helper;
  - a poll refresh (the real poller, fed a longer history).
Both polarities for each: parked at the bottom, the view follows to the
bottom; scrolled up, the view stays exactly where it was and the "new
messages" badge shows. Desktop and phone layouts both.

No AI provider is called: the history endpoint is answered in the page, and
stream events are handed to the handlers the page already has.
"""
from __future__ import annotations

import itertools
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

pytestmark = pytest.mark.skipif(
    find_chrome() is None, reason="no Chromium-family browser on this machine"
)

LAYOUTS = {
    "desktop": ((1280, 800), False),
    "phone": ((390, 844), True),
}

LONG = "lorem ipsum dolor sit amet " * 40
SETTLE_S = 1.2          # longer than a smooth scroll animation takes to land
FOLLOW_TOLERANCE_PX = 4  # "at the bottom" means at the bottom, not near it
STAY_TOLERANCE_PX = 2

GAP_JS = (
    "(function(){var c=document.getElementById('chat-history');"
    "return Math.round(c.scrollHeight-c.scrollTop-c.clientHeight);})()"
)
TOP_JS = "Math.round(document.getElementById('chat-history').scrollTop)"
BADGE_SHOWN_JS = (
    "(function(){var b=document.getElementById('scroll-new-messages-badge');"
    "return !!b && !b.classList.contains('sm-hidden');})()"
)

_ids = itertools.count(1)
_seqs = itertools.count(1000)


def _history(count):
    out = []
    for index in range(count):
        if index % 2 == 0:
            out.append({"id": "u%d" % index, "role": "user", "sender": "User",
                        "message": "question %d" % index})
        else:
            out.append({"id": "a%d" % index, "role": "assistant", "sender": "Claude",
                        "message": LONG})
    return out


# The page's history request is answered in the page, so a poll refresh runs
# the real poller over a chat long enough to scroll, without writing any chat
# file to disk.
_MOCK_HISTORY_JS = """
(function(){
  window.__csHist = %s;
  if (!window.__csFetch) window.__csFetch = window.fetch.bind(window);
  window.fetch = function(url, opts){
    if (String(url).indexOf('/api/history') !== -1) {
      return Promise.resolve(new Response(JSON.stringify(window.__csHist),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    return window.__csFetch(url, opts);
  };
  return true;
})()
"""


@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module", params=sorted(LAYOUTS))
def page(request, server):
    size, mobile = LAYOUTS[request.param]
    with Chrome() as browser:
        harness.load_at(browser, server.url, size, mobile=mobile)
        browser.wait_for(
            "window.ChatSync && window.ScrollManager && window.HyperRelayApp"
            " && document.getElementById('chat-history')",
            timeout=60,
        )
        browser.eval(_MOCK_HISTORY_JS % json.dumps(_history(30)))
        browser.eval("window.HyperRelayApp.pollHistory(true)")
        browser.wait_for(
            "document.querySelectorAll('#chat-history .chat-turn').length >= 30", timeout=20
        )
        overflow = browser.eval(
            "(function(){var c=document.getElementById('chat-history');"
            "return c.scrollHeight - c.clientHeight;})()"
        )
        assert overflow > 1500, "the chat must be long enough to scroll: %s" % overflow
        browser.layout = request.param
        yield browser


_CLEAR_LEFTOVERS_JS = """
(function(){
  var ids = new Set(window.__csHist.map(function(m){ return m.id; }));
  var c = document.getElementById('chat-history');
  Array.from(c.children).forEach(function(n){
    if (n.classList.contains('chat-empty')) return;
    var id = n.getAttribute('data-msg-id');
    if (id && ids.has(id)) return;
    n.remove();
  });
  return true;
})()
"""


def _clear_leftovers(page):
    """Each test starts from the chat the history holds: bubbles an earlier
    test streamed in are removed, so a poll swap that drops them cannot move
    the reading position of the test that follows."""
    page.eval(_CLEAR_LEFTOVERS_JS)


def _park_at_bottom(page):
    _clear_leftovers(page)
    page.eval("window.ScrollManager.scrollToBottom(true)")
    page.wait_until_near(GAP_JS, 0, tolerance=1, timeout=10)
    time.sleep(0.3)
    assert page.eval("window.ScrollManager.isUserScrolledUp()") is False


def _scroll_up(page):
    """The person scrolls up to read: an instant jump 800 px above the bottom."""
    page.eval(
        "(function(){var c=document.getElementById('chat-history');"
        "c.scrollTo({top: c.scrollHeight - c.clientHeight - 800, behavior: 'instant'});})()"
    )
    page.wait_for("window.ScrollManager.isUserScrolledUp() === true", timeout=5)
    time.sleep(0.3)
    return page.eval(TOP_JS)


def _chat():
    return "(window.currentChat || 'default.json')"


def _add_chatsync_stream(page):
    mid = "cs-%d" % next(_ids)
    for _ in range(4):
        page.eval(
            "window.ChatSync.applyEvent({chat_id: %s, seq: %d, type: 'message_chunk_streamed',"
            " device_name: 'Phone', payload: {message_id: %s, chunk: %s}})"
            % (_chat(), next(_seqs), json.dumps(mid), json.dumps(LONG))
        )
        time.sleep(0.1)


def _end_chatsync_turn(page):
    page.eval(
        "window.ChatSync.applyEvent({chat_id: %s, seq: %d, type: 'turn_ended', payload: {}})"
        % (_chat(), next(_seqs))
    )


def _add_broadcast_stream(page):
    page.eval(
        "(async function(){"
        " const m = await import('/js/components/external-stream-handler.js');"
        " window.__csExt = m;"
        " m.routeEvent('start', {agent_name: 'Claude', user_message: 'from the phone'});"
        " return !!document.querySelector('#chat-history .stream-content');"
        "})()"
    )
    for _ in range(4):
        page.eval("window.__csExt.routeEvent('text_delta', {chunk: %s})" % json.dumps(LONG + "\n\n"))
        time.sleep(0.1)


def _end_broadcast_stream(page):
    # 'done' is the stream's own end; it writes nothing to the server.
    page.eval("window.__csExt && window.__csExt.routeEvent('done', {})")
    time.sleep(0.8)  # onDone reconciles with a poll after a short delay


def _add_local_stream(page):
    bubble = "stream-bubble-cs-%d" % next(_ids)
    page.eval(
        "(async function(){"
        " const m = await import('/js/features/streaming/handlers/text-stream.js');"
        " const h = document.getElementById('chat-history');"
        " const art = document.createElement('article');"
        " art.className = 'chat-turn chat-message ai-msg'; art.id = %s;"
        " art.setAttribute('data-msg-id', 'streaming');"
        " const body = document.createElement('div'); art.appendChild(body); h.appendChild(art);"
        " window.__csState = {typingIndicatorDismissed: true, rawFullText: '', fullText: '',"
        "   contentDiv: body, streamRenderer: window.StreamingMarkdownRenderer.create(body)};"
        " window.__csText = m.textHandler;"
        " return true;"
        "})()" % json.dumps(bubble)
    )
    for _ in range(4):
        page.eval("window.__csText(window.__csState, %s)" % json.dumps(LONG + "\n\n"))
        time.sleep(0.1)


def _end_local_stream(page):
    page.eval("window.__csState && window.__csState.streamRenderer.finalize"
              " && window.__csState.streamRenderer.finalize()")


def _add_poll_refresh(page):
    new_id = "poll-%d" % next(_ids)
    page.eval(
        "window.__csHist.push({id: %s, role: 'assistant', sender: 'Claude', message: %s})"
        % (json.dumps(new_id), json.dumps(LONG + " " + LONG))
    )
    page.eval("window.HyperRelayApp.pollHistory(true)")
    page.wait_for(
        "document.querySelector('#chat-history [data-msg-id=\"%s\"]') !== null" % new_id,
        timeout=10,
    )


def _add_helper_stream(page):
    """A relay or tool-continuation stream: chunks land in a bubble and the
    code announces each through the global window.scrollToBottom(), as
    js/components/relay-orchestrator.js and tool-execution.js do."""
    bubble = "helper-bubble-cs-%d" % next(_ids)
    page.eval(
        "(function(){var h=document.getElementById('chat-history');"
        "var d=document.createElement('div');d.id=%s;d.className='chat-message ai-msg';"
        "d.appendChild(document.createElement('div'));h.appendChild(d);"
        "window.scrollToBottom();return true;})()" % json.dumps(bubble)
    )
    for _ in range(4):
        page.eval(
            "(function(){var t=document.getElementById(%s).firstChild;"
            "t.textContent+=%s;window.scrollToBottom();})()" % (json.dumps(bubble), json.dumps(LONG))
        )
        time.sleep(0.1)


def _noop(page):
    return None


SOURCES = {
    "other-device-chatsync": (_add_chatsync_stream, _end_chatsync_turn),
    "other-device-broadcast": (_add_broadcast_stream, _end_broadcast_stream),
    "local-stream": (_add_local_stream, _end_local_stream),
    "relay-or-tool-stream": (_add_helper_stream, _noop),
    "poll-refresh": (_add_poll_refresh, _noop),
}


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_at_the_bottom_the_view_follows_new_content(page, source):
    add, end = SOURCES[source]
    _park_at_bottom(page)
    try:
        add(page)
        time.sleep(SETTLE_S)
        gap = page.eval(GAP_JS)
        scrolled_up = page.eval("window.ScrollManager.isUserScrolledUp()")
        badge = page.eval(BADGE_SHOWN_JS)
    finally:
        end(page)
    assert gap <= FOLLOW_TOLERANCE_PX, (
        "%s/%s: the view stayed %s px above the bottom" % (page.layout, source, gap)
    )
    assert scrolled_up is False, "%s/%s: the manager thinks the person scrolled up" % (
        page.layout, source)
    assert badge is False, "%s/%s: a person at the bottom was shown the badge" % (
        page.layout, source)


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_scrolled_up_the_view_stays_put_and_the_badge_shows(page, source):
    add, end = SOURCES[source]
    _park_at_bottom(page)
    top = _scroll_up(page)
    try:
        add(page)
        time.sleep(SETTLE_S)
        after = page.eval(TOP_JS)
        badge = page.eval(BADGE_SHOWN_JS)
    finally:
        end(page)
    assert abs(after - top) <= STAY_TOLERANCE_PX, (
        "%s/%s: a person reading above was moved from %s to %s" % (page.layout, source, top, after)
    )
    assert badge is True, "%s/%s: new content arrived and no badge showed" % (page.layout, source)


def test_a_poll_keeps_a_reader_on_their_message_without_scroll_anchoring(page):
    """Each message's controls mount a moment after a poll re-renders the
    thread. Chromium's scroll anchoring hides the late growth above the
    reader; a browser without it (Safari has shipped without) does not. The
    scroll manager re-applies the reader's place for one frame, so the reader
    stays put either way."""
    page.eval("document.getElementById('chat-history').style.overflowAnchor = 'none'")
    try:
        _park_at_bottom(page)
        top = _scroll_up(page)
        _add_poll_refresh(page)
        time.sleep(SETTLE_S)
        after = page.eval(TOP_JS)
        badge = page.eval(BADGE_SHOWN_JS)
    finally:
        page.eval("document.getElementById('chat-history').style.overflowAnchor = ''")
    assert abs(after - top) <= STAY_TOLERANCE_PX, (
        "%s: without scroll anchoring a reader was moved from %s to %s" % (page.layout, top, after)
    )
    assert badge is True, "%s: the poll added a message and no badge showed" % page.layout
