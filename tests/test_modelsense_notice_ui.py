"""modelsense-floor attempt 2, addendum 1 item 5 -- the person SEES it when a
reasoning level they picked is not sent to the model, on the desktop layout
AND the phone layout (the temporary loop rule: desktop and phone change
together).

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md
("Astra review amendment"); dispatch
docs/superpowers/dispatch-queue/2026-09-27-modelsense-floor-implement.md, addendum 1.

WHAT THIS MEASURES. A keyless agent on a model HyperRelay has no row for
("fake-model" -- it runs at the safe floor, which takes no reasoning level)
has a saved reasoning level of "high". The person types a message and presses
send with a real click (desktop, 1280 x 800) or a real tap (phone, 390 x 844,
touch on). A plain notice appears on screen, fully inside the window, and the
answer still arrives. It is still there after 10 seconds (attempt 3: long
enough to read, not a 3-second toast), holds only text (textContent), and its
close button removes it with a real click or tap. A second message in the same
chat does not repeat it.

Attempt 4 (addendum 3, fix 4): two notices never cover each other. They
stack, the newest below the last, each with its own close button, at most
three at a time; the lane they stack in takes no taps, so on the phone a tap
beside or between two notices reaches what is beneath them. The second notice
in that test is put up with window.showNotice (DISCLOSED: the server tells
once per chat, so a second real notice in one turn needs a provider refusal
the fake model cannot make); the first is the real one from the stream.

WHAT IS REAL: the server, index.html, the Rebuild stream route, Chromium.
DISCLOSED SUBSTITUTIONS: the fake OpenAI-compatible model and temp data folder
of tests/test_phonesend_edges.py (no paid model, no key); the server sees the
caller as the phone address as there. The page's toasts are OBSERVED with a
MutationObserver (recording, not interaction).

Run: py -m pytest tests/test_modelsense_notice_ui.py -q
"""
import json
import os
import shutil
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lib_phone_shell_harness as harness  # noqa: E402
import test_phonesend_edges as edges  # noqa: E402  (fake model, page opener)
import test_phonesend_repro as repro  # noqa: E402  (server launcher + data dir)

WIDTHS = edges.WIDTHS

_TOASTS_JS = r"""
(function () {
    if (window.__toasts) return;
    window.__toasts = [];
    new MutationObserver(function (records) {
        records.forEach(function (rec) {
            rec.addedNodes.forEach(function (node) {
                if (!node.getAttribute || !node.hasAttribute('data-model-notice')) return;
                var born = performance.now();
                setTimeout(function () {
                    var r = node.getBoundingClientRect();
                    window.__toasts.push({
                        text: node.textContent || '',
                        born: born,
                        left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                        width: window.innerWidth, height: window.innerHeight,
                        opacity: parseFloat(getComputedStyle(node).opacity),
                        attached: document.body.contains(node),
                    });
                }, 600);
            });
        });
    }).observe(document.body, { childList: true, subtree: true });
})();
"""


@pytest.fixture(scope="module")
def model():
    fake = edges._Model()
    thread = threading.Thread(target=fake.serve_forever, daemon=True)
    thread.start()
    fake.mode = "short"
    try:
        yield fake
    finally:
        fake.release.set()
        fake.shutdown()
        fake.server_close()


@pytest.fixture(scope="module")
def chromium():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


@pytest.fixture(scope="module")
def server(model):
    project = harness.make_project()
    data = repro.make_data_dir(project, model.base_url)
    roster_path = os.path.join(data, "relay", "roster.json")
    with open(roster_path, encoding="utf-8") as handle:
        roster = json.load(handle)
    roster["agents"][0]["parameters"] = {"reasoning_effort": "high"}
    with open(roster_path, "w", encoding="utf-8") as handle:
        json.dump(roster, handle)
    srv = repro._Server(project, data, peer=repro.PHONE_PEER)
    try:
        srv.start()
        yield srv
    finally:
        srv.stop()
        harness.cleanup_project(project)
        shutil.rmtree(data, ignore_errors=True)


def _level_toasts(page):
    return [t for t in page.evaluate("window.__toasts")
            if "reasoning level" in t["text"]]


_NOTICE = "[data-model-notice]"
_NOTICE_STATE = """(function(){var n=document.querySelector('[data-model-notice]');
 if(!n) return null; var r=n.getBoundingClientRect();
 return {elements: n.querySelectorAll('*').length, text: n.textContent,
         opacity: parseFloat(getComputedStyle(n).opacity), left: r.left, right: r.right,
         top: r.top, bottom: r.bottom, width: window.innerWidth, height: window.innerHeight};})()"""


def _wait_toasts(page, want, timeout=8.0):
    deadline = time.time() + timeout
    found = _level_toasts(page)
    while len(found) < want and time.time() < deadline:
        time.sleep(0.2)
        found = _level_toasts(page)
    return found


@pytest.mark.parametrize("viewport", WIDTHS)
def test_an_unsent_picked_level_is_shown_on_screen_once_per_chat(chromium, server, model, viewport):
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        page.evaluate(_TOASTS_JS)
        ok, state, _ = edges.wait_state(page, edges.ready, 5.0)
        assert ok, "composer not ready before sending: %s" % state
        edges.type_and_send(page, "first message", viewport)
        rec = edges.wait_stream(page, 0)
        assert any(e in edges.ANSWER_END for e in rec["events"]), rec
        assert "model_notice" in rec["events"], rec["events"]
        shown = _wait_toasts(page, 1)
        assert len(shown) == 1, page.evaluate("window.__toasts")
        toast = shown[0]
        assert toast["attached"] and toast["opacity"] > 0.5, toast
        assert 0 <= toast["left"] and toast["right"] <= toast["width"], toast
        assert 0 <= toast["top"] and toast["bottom"] <= toast["height"], toast
        assert "does not take a reasoning level" in toast["text"], toast
        assert "picked" not in toast["text"], toast

        # still readable 10 seconds after it APPEARED, text only, and dismissable
        wait_ms = toast["born"] + 10200 - page.evaluate("performance.now()")
        time.sleep(max(0.0, wait_ms / 1000.0))
        state = page.evaluate(_NOTICE_STATE)
        assert state is not None, "the notice was gone before 10 seconds"
        assert state["opacity"] > 0.5, state
        assert state["elements"] == 2, state        # the sentence and the close button
        assert 0 <= state["left"] and state["right"] <= state["width"], state
        close = page.locator(_NOTICE + " [data-model-notice-dismiss]")
        if viewport["width"] <= 600:
            close.tap()
        else:
            close.click()
        deadline = time.time() + 2.0
        while page.evaluate(_NOTICE_STATE) is not None and time.time() < deadline:
            time.sleep(0.1)
        assert page.evaluate(_NOTICE_STATE) is None, "the close button did not remove it"

        ok, state, _ = edges.wait_state(page, edges.ready, 8.0)
        assert ok, "composer not ready for the second message: %s" % state
        edges.type_and_send(page, "second message", viewport)
        rec = edges.wait_stream(page, 1)
        assert any(e in edges.ANSWER_END for e in rec["events"]), rec
        assert "model_notice" not in rec["events"], "told again in the same chat"
        time.sleep(1.0)
        assert len(_level_toasts(page)) == 1
        assert not page.__errors, page.__errors
    finally:
        edges.close_page(page)


_ALL_NOTICES = """(function(){return Array.prototype.map.call(
 document.querySelectorAll('[data-model-notice]'), function(n){
   var r=n.getBoundingClientRect();
   return {text: n.textContent, left: r.left, right: r.right, top: r.top, bottom: r.bottom,
           opacity: parseFloat(getComputedStyle(n).opacity),
           width: window.innerWidth, height: window.innerHeight};});})()"""

# What a tap at (x, y) lands on with the notices shown, and with them hidden:
# the same element both times means the notices' lane took no tap there.
_HIT = """(function(p){
 function who(){var e=document.elementFromPoint(p[0], p[1]); if(!e) return 'none';
   if(e.closest('[data-model-notice]')) return 'notice';
   return e.tagName + '#' + (e.id||'') + '.' + String(e.className||'').slice(0,60);}
 var shown=who(); var hidden=[];
 document.querySelectorAll('[data-model-notice]').forEach(function(n){
   var box=n.parentElement===document.body?n:n.parentElement;
   if(hidden.indexOf(box)<0){hidden.push(box);} });
 hidden.forEach(function(b){b.style.visibility='hidden';});
 var under=who();
 hidden.forEach(function(b){b.style.visibility='';});
 return {shown: shown, under: under};})(%s)"""

_SECOND = "The second notice: something else HyperRelay changed for this message."


def _wait_count(page, want, timeout=3.0):
    deadline = time.time() + timeout
    got = page.evaluate(_ALL_NOTICES)
    while len(got) != want and time.time() < deadline:
        time.sleep(0.1)
        got = page.evaluate(_ALL_NOTICES)
    return got


def _press(page, locator, viewport):
    if viewport["width"] <= 600:
        locator.tap()
    else:
        locator.click()


@pytest.mark.parametrize("viewport", WIDTHS)
def test_two_notices_stack_and_never_cover_each_other(chromium, server, model, viewport):
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        page.evaluate(_TOASTS_JS)
        ok, state, _ = edges.wait_state(page, edges.ready, 5.0)
        assert ok, "composer not ready before sending: %s" % state
        edges.type_and_send(page, "first message", viewport)
        rec = edges.wait_stream(page, 0)
        assert "model_notice" in rec["events"], rec["events"]
        assert len(_wait_toasts(page, 1)) == 1
        page.evaluate("window.showNotice(%s)" % json.dumps(_SECOND))
        time.sleep(0.6)                                   # past the fade-in
        two = _wait_count(page, 2)
        assert len(two) == 2, two
        first, second = two
        assert "reasoning level" in first["text"] and _SECOND in second["text"], two
        for n in two:
            assert n["opacity"] > 0.5, n
            assert 0 <= n["left"] and n["right"] <= n["width"], n
            assert 0 <= n["top"] and n["bottom"] <= n["height"], n
        # never covering: the newest sits wholly below the last one
        assert second["top"] >= first["bottom"], two

        # a tap between them, and one beside them, reaches what is beneath
        mid_x = (first["left"] + first["right"]) / 2.0
        gap_y = (first["bottom"] + second["top"]) / 2.0
        beside_x = max(1.0, first["left"] - 4.0)
        for point in ([mid_x, gap_y], [beside_x, (first["top"] + first["bottom"]) / 2.0]):
            hit = page.evaluate(_HIT % json.dumps(point))
            assert hit["shown"] == hit["under"], (point, hit)
        # ...while a tap on a notice is the notice's own
        inside = [mid_x, (second["top"] + second["bottom"]) / 2.0]
        assert page.evaluate(_HIT % json.dumps(inside))["shown"] == "notice"

        # each has its own close button: the older goes, the newer stays
        _press(page, page.locator("[data-model-notice] [data-model-notice-dismiss]").first, viewport)
        one = _wait_count(page, 1)
        assert len(one) == 1 and _SECOND in one[0]["text"], one
        assert 0 <= one[0]["top"] and one[0]["bottom"] <= one[0]["height"], one
        _press(page, page.locator("[data-model-notice] [data-model-notice-dismiss]").first, viewport)
        assert _wait_count(page, 0) == []

        # a burst never piles past three: the oldest makes room
        for i in range(4):
            page.evaluate("window.showNotice(%s)" % json.dumps("Burst notice %d." % i))
        time.sleep(0.6)
        burst = _wait_count(page, 3)
        assert [n["text"].replace("\u00d7", "").strip() for n in burst] == [
            "Burst notice 1.", "Burst notice 2.", "Burst notice 3."], burst
        for above, below in zip(burst, burst[1:]):
            assert below["top"] >= above["bottom"], burst
        for n in burst:
            assert 0 <= n["top"] and n["bottom"] <= n["height"], n
        assert not page.__errors, page.__errors
    finally:
        edges.close_page(page)
