"""phonesend PS-2 -- how an answer can end, and the composer after each one.

Plan: docs/PLANS/ide-phone/2026-09-23-phonesend-the-phone-sends-once-then-says-streaming-forever.md
(edge cases 1-6). PS-1 proved the cause: the Rebuild stream route never
released the chat's one-answer-at-a-time hold, so `turn_ended` never came and
every open page kept its composer locked.

WHAT THIS MEASURES, at phone width (390 x 844, touch) AND desktop width
(1280 x 800), each in its own chat so one test's hold can never leak into the
next:
  1. the answer ends normally          -> the composer is ready at once;
  2. the person presses Stop           -> ready at once;
  3. the model errors part-way         -> the error card shows, ready at once;
  4. the connection drops mid-answer   -> the composer recovers within a
     bounded time and says so in plain words; nothing is sent twice;
  5. two pages on one chat             -> an answer ending on one clears both;
  6. a long answer                     -> "streaming" only while text arrives;
  plus the reload case: a page loaded while another page's answer is still
  arriving shows the lock and its reason, then clears when the answer ends;
  plus (attempt 2) only the stream that owns the hold releases it: a second
  stream with no action id (what Regenerate / Edit / Resume send) ending
  mid-answer leaves the other page locked; and the safety-net notice shows
  only on the chat whose answer dropped (the other chat is freed silently).
"At once" is READY_S (3 s), deliberately shorter than the page's own
safety-net wait, so a pass here cannot come from the safety net.

The server-level tests at the bottom run without a browser: the real
handle_stream releases the hold however the OWNING stream (same action id
as /api/send) ends -- normal end, error, client gone, refused request -- and
keeps it fresh while frames are written; a stream that does not own it
(no id, empty id, another id, or an old stream after a stale takeover)
neither touches nor releases it; and the hold can be read back for the
reload case.

WHAT IS REAL: the actual server and every route, the real /api/send hold,
the real Rebuild stream route, the real broker feed, index.html in real
Chromium, real taps/clicks and real typing, the real Stop button.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * the model is a tiny fake on 127.0.0.1 (keyless "ollama" agent), with four
    behaviours: short answer, long answer, a word every 0.3 s until the test
    lets it finish, and three words followed by an error. No paid model, no
    key; provider key variables are removed from the server's environment.
  * the server's data folder is a fresh temp folder (PS-1's launcher).
  * the server sees every caller as a phone address (203.0.113.7), as PS-1's
    test does; PS-1 showed the path does not change the bug.
  * the dropped connection (case 4) is a small relay between the browser and
    the server that cuts every open connection and refuses new ones for a
    while -- what a phone locking or a wifi switch does. Playwright's offline
    switch does NOT cut an answer that is already arriving (measured
    2026-09-24 in PS-2's probe: the stream stayed open 20 s). Like any
    reverse proxy, the relay touches two request headers and nothing else:
    it asks the server to close each connection after its response (reused
    connections through a plain byte relay stalled the page's start-up), and
    it presents the server's own origin (the server rightly refuses an
    Origin naming another port).
  * each test makes its own chat through the IDE's own create route
    (POST /api/chats) and reads it back through /api/history.
  * window.fetch and ChatSync.applyEvent are wrapped to RECORD what the page
    received, calling through unchanged (observation, not interaction).
  * the device name and the chat to open are set in localStorage before the
    page loads -- the same keys the IDE itself reads and writes.

Run: py -m pytest tests/test_phonesend_edges.py -q
"""
import http.server
import io
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import uuid

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import lib_phone_shell_harness as harness  # noqa: E402
import test_phonesend_repro as repro  # noqa: E402  (server launcher + data dir)

PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1280, "height": 800}
WIDTHS = [pytest.param(PHONE, id="phone"), pytest.param(DESKTOP, id="desktop")]
AGENT_ID = repro.AGENT_ID
RECOVERY_NOTICE = "The answer stopped arriving. You can send again."
READY_S = 3.0          # "at once": shorter than the page's safety-net wait
RECOVER_MARGIN_S = 6.0  # room on top of the safety-net wait for a loaded machine
MAX_GRACE_S = 10.0      # "a few seconds": the longest safety-net wait accepted
ANSWER_END = ("turn_complete", "turn_error", "stream_end", "done")
QUICK_MARKER = "quick-no-hold-7f3a"


# ---------------------------------------------------------------- fake model

class _Model(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _ModelHandler)
        self.calls = 0
        self.mode = "short"
        self.release = threading.Event()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.server_address[1]


class _ModelHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            return self._json({"models": [{"name": "fake-model", "model": "fake-model"}]})
        if self.path.startswith("/v1/models"):
            return self._json({"data": [{"id": "fake-model", "object": "model"}]})
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.calls += 1
        # A request carrying QUICK_MARKER always gets the short answer, so a
        # second stream can finish while a drip answer is still arriving.
        mode = "short" if QUICK_MARKER.encode("ascii") in body else self.server.mode
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        base = {"id": "fake-1", "object": "chat.completion.chunk", "created": 0, "model": "fake-model"}

        def frame(obj):
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def word(text):
            frame(dict(base, choices=[{"index": 0, "delta": {"content": text}, "finish_reason": None}]))

        try:
            frame(dict(base, choices=[{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]))
            if mode == "short":
                for text in ("The", " answer", " is", " here", "."):
                    word(text)
                    time.sleep(0.05)
            elif mode == "long":
                for index in range(30):
                    word(" word%d" % index)
                    time.sleep(0.25)
            elif mode == "drip":
                deadline = time.time() + 60
                index = 0
                while not self.server.release.is_set() and time.time() < deadline:
                    word(" drip%d" % index)
                    index += 1
                    time.sleep(0.3)
            elif mode == "error":
                for text in ("Part", " of", " it"):
                    word(text)
                    time.sleep(0.05)
                frame({"error": {"message": "fake upstream overload", "type": "server_error", "code": 500}})
                return
            frame(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]))
            frame(dict(base, choices=[], usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


# ---------------------------------------------------------------- the relay that can drop

class _DropRelay:
    """Byte relay between the browser and the server. `cut()` closes every
    open connection and refuses new ones until `restore()`: a phone going
    dark mid-answer."""

    def __init__(self, upstream_port):
        self.upstream = ("127.0.0.1", upstream_port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.dark = threading.Event()
        self.live = []
        self.lock = threading.Lock()
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/" % self.port

    def _accept(self):
        while not self.closed:
            try:
                client, _addr = self.sock.accept()
            except OSError:
                return
            if self.dark.is_set():
                client.close()
                continue
            try:
                upstream = socket.create_connection(self.upstream)
            except OSError:
                client.close()
                continue
            with self.lock:
                self.live.append((client, upstream))
            threading.Thread(target=self._pump, args=(client, upstream, True), daemon=True).start()
            threading.Thread(target=self._pump, args=(upstream, client, False), daemon=True).start()

    def _rewrite_head(self, data):
        """What a reverse proxy does, and only to the request head: ask the
        server to close after this response, so the browser never reuses a
        relayed connection (reuse through a plain byte relay stalled the
        page's start-up, 2026-09-24); and present the server's own origin,
        because the server rightly refuses an Origin naming another port
        (server/origin_guard.py). The body is passed through untouched."""
        head, sep, body = data.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        if not sep or b"HTTP/1." not in lines[0]:
            return data
        own = ("http://127.0.0.1:%d" % self.port).encode("ascii")
        server = ("http://127.0.0.1:%d" % self.upstream[1]).encode("ascii")
        kept = []
        for line in lines[1:]:
            name = line.split(b":", 1)[0].strip().lower()
            if name == b"connection":
                continue
            if name == b"origin":
                line = line.replace(own, server)
            kept.append(line)
        return b"\r\n".join([lines[0], b"Connection: close"] + kept) + sep + body

    def _pump(self, src, dst, from_browser=False):
        first = from_browser
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                if first:
                    data = self._rewrite_head(data)
                    first = False
                dst.sendall(data)
        except OSError:
            pass
        for sock in (src, dst):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def cut(self):
        self.dark.set()
        with self.lock:
            pairs, self.live = self.live, []
        for pair in pairs:
            for sock in pair:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()

    def restore(self):
        self.dark.clear()

    def close(self):
        self.closed = True
        self.cut()
        self.sock.close()


# ---------------------------------------------------------------- the page

_RECORD_JS = r"""
(function () {
    if (window.__ps) return;
    window.__ps = { streams: [], chatsync: [], sends: [] };
    var realFetch = window.fetch;
    window.fetch = function (input, init) {
        var url = (typeof input === 'string') ? input : (input && input.url) || '';
        var p = realFetch.apply(this, arguments);
        if (url.indexOf('/api/engine-rebuild/chat') !== -1) {
            var rec = { status: null, events: [], closed: false, failed: false };
            window.__ps.streams.push(rec);
            p.then(function (resp) {
                rec.status = resp.status;
                try {
                    var reader = resp.clone().body.getReader();
                    var dec = new TextDecoder(), buf = '';
                    (function pump() {
                        reader.read().then(function (r) {
                            if (r.done) { rec.closed = true; return; }
                            buf += dec.decode(r.value, { stream: true });
                            var parts = buf.split('\n\n'); buf = parts.pop();
                            parts.forEach(function (blk) {
                                var m = /^event:\s*(.+)$/m.exec(blk);
                                if (m) rec.events.push(m[1].trim());
                            });
                            pump();
                        }, function () { rec.failed = true; rec.closed = true; });
                    })();
                } catch (e) { rec.closed = true; }
            }, function () { rec.status = 'failed'; rec.failed = true; rec.closed = true; });
        }
        if (url.indexOf('/api/send') !== -1) {
            p.then(function (resp) { window.__ps.sends.push(resp.status); },
                   function () { window.__ps.sends.push('failed'); });
        }
        return p;
    };
    if (window.ChatSync && typeof window.ChatSync.applyEvent === 'function') {
        var realApply = window.ChatSync.applyEvent;
        window.ChatSync.applyEvent = function (event) {
            try {
                window.__ps.chatsync.push({ type: event && event.type, chat: event && event.chat_id });
            } catch (e) {}
            return realApply.apply(this, arguments);
        };
    }
})()
"""

_STATE_JS = r"""
() => {
    var send = document.getElementById('send-btn');
    var stop = document.getElementById('stop-btn');
    var input = document.getElementById('prompt-input');
    var badge = document.getElementById('hr-chatsync-badge');
    var notice = document.getElementById('hr-chatsync-notice');
    function shown(el) { return !!el && !el.classList.contains('hidden') && el.offsetParent !== null; }
    return {
        send_shown: shown(send),
        send_disabled: !!(send && send.disabled),
        stop_shown: shown(stop),
        input_editable: !!input && input.getAttribute('contenteditable') !== 'false' && !input.disabled,
        badge: badge && !badge.hidden ? badge.textContent : '',
        notice: notice && !notice.hidden ? notice.textContent : '',
    };
}
"""


def ready(state):
    return (state["send_shown"] and not state["send_disabled"]
            and not state["stop_shown"] and state["input_editable"])


def is_phone(viewport):
    return viewport["width"] <= 600


def _call(url, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url + path, data=data, method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def new_chat(srv):
    """A chat of this test's own, made through the IDE's own create route."""
    return _call(srv.url, "api/chats", {"name": "ps2-" + uuid.uuid4().hex[:8]})["file"]


def open_page(browser, url, viewport, chat, device):
    phone = is_phone(viewport)
    ctx = browser.new_context(viewport=viewport, has_touch=phone, is_mobile=phone)
    ctx.add_init_script(
        "try { localStorage.setItem('hr.lastChat', %s);"
        " localStorage.setItem('hr-device-name', %s); } catch (e) {}"
        % (json.dumps(chat), json.dumps(device)))
    page = ctx.new_page()
    page.__errors = []
    page.on("pageerror", lambda exc: page.__errors.append(str(exc)))
    pending = {}
    page.on("request", lambda r: pending.__setitem__(r.url, time.time()))
    page.on("requestfinished", lambda r: pending.pop(r.url, None))
    page.on("requestfailed", lambda r: pending.pop(r.url, None))
    started = time.time()
    try:
        page.goto(url)
    except Exception as exc:
        waiting = sorted(pending.items(), key=lambda kv: kv[1])[:10]
        raise AssertionError("the page did not load in %.1f s (%s); still pending: %s" % (
            time.time() - started, exc.__class__.__name__,
            ["+%.1f s %s" % (at - started, u) for u, at in waiting])) from exc
    page.wait_for_function(
        "document.getElementById('prompt-input') !== null"
        " && typeof window.setComposerText === 'function'"
        " && window.ChatSync && window._externalStreamHandler"
        " && window._externalStreamHandler.isConnected && window._externalStreamHandler.isConnected()",
        timeout=90000)
    if phone:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
    page.wait_for_function(
        "n => { var s = document.getElementById('target-selector'); return s && s.value === n; }",
        arg=AGENT_ID, timeout=30000)
    page.wait_for_function("window.engineMode === 'rebuild'", timeout=30000)
    page.wait_for_function("c => window.currentChat === c", arg=chat, timeout=30000)
    page.evaluate(_RECORD_JS)
    return page


def close_page(page):
    ctx = page.context
    page.close()
    ctx.close()


def state_of(page):
    return page.evaluate(_STATE_JS)


def wait_state(page, predicate, timeout):
    """Poll the composer every 0.1 s until predicate(state) or timeout.
    Returns (ok, state, seconds_waited)."""
    start = time.time()
    state = state_of(page)
    while not predicate(state) and time.time() - start < timeout:
        time.sleep(0.1)
        state = state_of(page)
    return predicate(state), state, time.time() - start


def type_and_send(page, text, viewport):
    """The person's path: tap/click the text box, type, press Send."""
    phone = is_phone(viewport)
    box = page.locator("#prompt-input")
    (box.tap if phone else box.click)()
    page.keyboard.type(text)
    button = page.locator("#send-btn")
    (button.tap if phone else button.click)(timeout=5000)


def press_stop(page, viewport):
    button = page.locator("#stop-btn")
    (button.tap if is_phone(viewport) else button.click)(timeout=5000)


def wait_stream(page, index, condition="closed", timeout=60.0):
    js = {
        "closed": "n => window.__ps.streams.length > n && window.__ps.streams[n].closed",
        "arriving": ("n => window.__ps.streams.length > n && window.__ps.streams[n].events"
                     ".filter(function (e) { return e === 'text_delta'; }).length >= 2"),
    }[condition]
    page.wait_for_function(js, arg=index, timeout=timeout * 1000)
    return page.evaluate("n => window.__ps.streams[n]", index)


def turn_ended_count(page, chat):
    return page.evaluate(
        "c => window.__ps.chatsync.filter(function (e) { return e.type === 'turn_ended' && e.chat === c; }).length",
        chat)


def chat_entries_with(srv, chat, text):
    """How many saved entries of the chat carry `text` (read back through the
    same history route the page uses)."""
    body = _call(srv.url, "api/history?chat=" + chat)
    entries = body if isinstance(body, list) else (body.get("messages") or body.get("history") or [])
    return sum(1 for entry in entries if text in json.dumps(entry))


def read_hold(url, chat):
    return _call(url, "api/chatsync/turn?chat=" + chat)


def wait_hold_released(url, chat, timeout=15.0):
    deadline = time.time() + timeout
    body = read_hold(url, chat)
    while body.get("held") and time.time() < deadline:
        time.sleep(0.2)
        body = read_hold(url, chat)
    return body


def not_recovery(state):
    return state["notice"] != RECOVERY_NOTICE


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def model():
    fake = _Model()
    thread = threading.Thread(target=fake.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        fake.release.set()
        fake.shutdown()
        fake.server_close()


@pytest.fixture(autouse=False)
def fresh_model(model):
    model.mode = "short"
    model.release.clear()
    yield model
    model.release.set()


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
    srv = repro._Server(project, data, peer=repro.PHONE_PEER)
    try:
        srv.start()
        yield srv
    finally:
        srv.stop()
        harness.cleanup_project(project)
        shutil.rmtree(data, ignore_errors=True)


@pytest.fixture
def relay(server):
    proxy = _DropRelay(server.port)
    try:
        yield proxy
    finally:
        proxy.close()


# ---------------------------------------------------------------- 1. normal end

@pytest.mark.parametrize("viewport", WIDTHS)
def test_1_normal_end_the_composer_is_ready_at_once(chromium, server, fresh_model, viewport):
    chat = new_chat(server)
    page = open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        for index, text in enumerate(("normal one", "normal two", "normal three")):
            ok, state, _ = wait_state(page, ready, 5.0)
            assert ok, "send %d: composer not ready before sending: %s" % (index + 1, state)
            type_and_send(page, text, viewport)
            rec = wait_stream(page, index)
            assert any(e in ANSWER_END for e in rec["events"]), rec
            ok, state, waited = wait_state(page, ready, READY_S)
            assert ok, ("send %d: the answer ended but the composer is still busy %.1f s later: %s"
                        % (index + 1, waited, state))
            assert not_recovery(state), "normal end must not show the recovery notice: %s" % state
        assert turn_ended_count(page, chat) == 3
        assert page.evaluate("window.__ps.sends") == [200, 200, 200]
        assert not page.__errors, page.__errors
    finally:
        close_page(page)


# ---------------------------------------------------------------- 2. Stop

@pytest.mark.parametrize("viewport", WIDTHS)
def test_2_stop_the_composer_is_ready_at_once(chromium, server, fresh_model, viewport):
    chat = new_chat(server)
    page = open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        fresh_model.mode = "drip"
        type_and_send(page, "please stop me", viewport)
        wait_stream(page, 0, "arriving")
        press_stop(page, viewport)
        wait_stream(page, 0, "closed", timeout=15.0)
        ok, state, waited = wait_state(page, ready, READY_S)
        assert ok, "after Stop the composer is still busy %.1f s later: %s" % (waited, state)
        assert not_recovery(state), "Stop must not show the recovery notice: %s" % state
        assert turn_ended_count(page, chat) >= 1
        assert read_hold(server.url, chat)["held"] is False
        fresh_model.mode = "short"
        type_and_send(page, "after stop", viewport)
        wait_stream(page, 1)
        ok, state, _ = wait_state(page, ready, READY_S)
        assert ok, "the send after Stop did not finish ready: %s" % state
        assert page.evaluate("window.__ps.sends") == [200, 200]
    finally:
        close_page(page)


# ---------------------------------------------------------------- 3. error part-way

@pytest.mark.parametrize("viewport", WIDTHS)
def test_3_error_part_way_shows_the_error_and_the_composer_is_ready(chromium, server, fresh_model, viewport):
    chat = new_chat(server)
    page = open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        fresh_model.mode = "error"
        type_and_send(page, "this one fails", viewport)
        rec = wait_stream(page, 0)
        assert "turn_error" in rec["events"], rec
        page.wait_for_selector(".eh-error-card", state="visible", timeout=10000)
        ok, state, waited = wait_state(page, ready, READY_S)
        assert ok, "after the error the composer is still busy %.1f s later: %s" % (waited, state)
        assert not_recovery(state), state
        assert turn_ended_count(page, chat) >= 1
    finally:
        close_page(page)


# ---------------------------------------------------------------- 4. connection dropped

@pytest.mark.parametrize("viewport", WIDTHS)
def test_4_dropped_connection_recovers_says_so_and_sends_nothing_twice(
        chromium, server, relay, fresh_model, viewport):
    chat = new_chat(server)
    page = open_page(chromium, relay.url, viewport, chat, "Test Device")
    try:
        calls_before = fresh_model.calls
        fresh_model.mode = "drip"
        first = "dropped-" + uuid.uuid4().hex[:6]
        type_and_send(page, first, viewport)
        wait_stream(page, 0, "arriving")
        relay.cut()                                   # the phone goes dark
        wait_stream(page, 0, "closed", timeout=20.0)
        ok, state, waited = wait_state(
            page, lambda s: ready(s) and s["notice"] == RECOVERY_NOTICE,
            MAX_GRACE_S + RECOVER_MARGIN_S)
        assert ok, ("the connection dropped and the composer did not recover with the notice "
                    "within %.1f s: %s" % (waited, state))
        grace = page.evaluate("window.ChatSync.OWN_END_GRACE_MS")
        assert isinstance(grace, (int, float)) and 0 < grace <= MAX_GRACE_S * 1000, grace
        assert waited <= grace / 1000.0 + RECOVER_MARGIN_S, (waited, grace)
        fresh_model.release.set()                     # the answer finishes server-side
        relay.restore()                               # the phone comes back
        assert wait_hold_released(server.url, chat)["held"] is False
        # Send again at once, as a person would: the page's live feed may
        # still be reconnecting, and the send must not depend on it.
        fresh_model.mode = "short"
        fresh_model.release.clear()
        second = "after-drop-" + uuid.uuid4().hex[:6]
        type_and_send(page, second, viewport)
        wait_stream(page, 1)
        ok, state, _ = wait_state(page, ready, READY_S)
        assert ok, "the send after recovery did not finish ready: %s" % state
        assert state["notice"] == "", "the notice must clear once the person sends again: %s; events %s" % (
            state, page.evaluate("window.__ps.chatsync"))
        # nothing was sent twice: two sends, two model calls, one copy of each
        assert page.evaluate("window.__ps.sends") == [200, 200]
        assert fresh_model.calls - calls_before == 2
        assert chat_entries_with(server, chat, first) == 1
        assert chat_entries_with(server, chat, second) == 1
    finally:
        close_page(page)


# ---------------------------------------------------------------- 5. two pages, one chat

def test_5_two_pages_on_one_chat_an_answer_ending_on_one_clears_both(chromium, server, fresh_model):
    chat = new_chat(server)
    phone = open_page(chromium, server.url, PHONE, chat, "Test Phone")
    desk = open_page(chromium, server.url, DESKTOP, chat, "Test Desk")
    try:
        for sender, sender_vp, watcher, name in (
                (phone, PHONE, desk, "Test Phone"), (desk, DESKTOP, phone, "Test Desk")):
            index = sender.evaluate("window.__ps.streams.length")
            fresh_model.mode = "drip"
            fresh_model.release.clear()
            type_and_send(sender, "from " + name, sender_vp)
            wait_stream(sender, index, "arriving")
            ok, state, _ = wait_state(watcher, lambda s: not ready(s) and name in s["badge"], 5.0)
            assert ok, "the other page did not show '%s' answering: %s" % (name, state)
            fresh_model.release.set()
            wait_stream(sender, index)
            for page, label in ((sender, "sending page"), (watcher, "other page")):
                ok, state, waited = wait_state(page, ready, READY_S)
                assert ok, ("%s (%s sent): still busy %.1f s after the answer ended: %s"
                            % (label, name, waited, state))
                assert not_recovery(state), state
                assert state["badge"] == "", state
    finally:
        close_page(phone)
        close_page(desk)


# ---------------------------------------------------------------- 6. long answer

@pytest.mark.parametrize("viewport", WIDTHS)
def test_6_long_answer_streaming_only_while_text_arrives(chromium, server, fresh_model, viewport):
    chat = new_chat(server)
    page = open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        fresh_model.mode = "long"                    # 30 words over ~7.5 s
        type_and_send(page, "a long one please", viewport)
        wait_stream(page, 0, "arriving")
        samples = []
        while not page.evaluate("window.__ps.streams[0].closed"):
            samples.append(state_of(page))
            time.sleep(0.5)
        assert len(samples) >= 5, "the long answer ended too fast to sample: %d" % len(samples)
        busy = [s for s in samples if not ready(s)]
        assert len(busy) == len(samples), "the composer went ready while text was arriving: %s" % samples
        ok, state, waited = wait_state(page, ready, READY_S)
        assert ok, "the long answer ended but the composer is still busy %.1f s later: %s" % (waited, state)
        assert not_recovery(state), state
    finally:
        close_page(page)


# ---------------------------------------------------------------- reload mid-answer

@pytest.mark.parametrize("sender_vp,loader_vp", [
    pytest.param(PHONE, DESKTOP, id="phone-sends-desktop-loads"),
    pytest.param(DESKTOP, PHONE, id="desktop-sends-phone-loads"),
])
def test_page_loaded_mid_answer_shows_the_lock_and_why_then_clears(
        chromium, server, fresh_model, sender_vp, loader_vp):
    chat = new_chat(server)
    sender = open_page(chromium, server.url, sender_vp, chat, "Answering Device")
    loader = None
    try:
        fresh_model.mode = "drip"
        type_and_send(sender, "keep answering", sender_vp)
        wait_stream(sender, 0, "arriving")
        loader = open_page(chromium, server.url, loader_vp, chat, "Late Device")
        ok, state, _ = wait_state(
            loader, lambda s: not ready(s) and "Answering Device" in s["badge"], 5.0)
        assert ok, "a page loaded mid-answer does not show the lock and its reason: %s" % state
        fresh_model.release.set()
        wait_stream(sender, 0)
        ok, state, waited = wait_state(loader, ready, READY_S)
        assert ok, "the late page stayed locked %.1f s after the answer ended: %s" % (waited, state)
        assert state["badge"] == "", state
    finally:
        close_page(sender)
        if loader is not None:
            close_page(loader)


# ---------------------------------------------------------------- a stream that owns no hold

def stream_without_a_hold(url, chat):
    """The Rebuild stream request Regenerate / Edit / Resume make: they skip
    /api/send, so the request carries no action id. Sent over HTTP (disclosed:
    the page's own Regenerate needs a finished answer on screen, and the point
    here is the request's shape, not the button). Reads the whole answer and
    returns its event names."""
    body = json.dumps({
        "chat": chat, "agent_id": AGENT_ID, "message": "again " + QUICK_MARKER,
        "stream": True, "engine_mode": "rebuild", "interaction_mode": "code",
        "image_attachments": [],
    }).encode("utf-8")
    req = urllib.request.Request(url + "api/engine-rebuild/chat", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8", "replace")
    return [line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("event:")]


@pytest.mark.parametrize("sender_vp,watcher_vp", [
    pytest.param(PHONE, DESKTOP, id="phone-answers-desktop-watches"),
    pytest.param(DESKTOP, PHONE, id="desktop-answers-phone-watches"),
])
def test_a_stream_that_owns_no_hold_leaves_another_devices_lock(
        chromium, server, fresh_model, sender_vp, watcher_vp):
    chat = new_chat(server)
    sender = open_page(chromium, server.url, sender_vp, chat, "Answering Device")
    watcher = open_page(chromium, server.url, watcher_vp, chat, "Watching Device")
    try:
        fresh_model.mode = "drip"
        type_and_send(sender, "keep answering", sender_vp)
        wait_stream(sender, 0, "arriving")
        ok, state, _ = wait_state(
            watcher, lambda s: not ready(s) and "Answering Device" in s["badge"], 5.0)
        assert ok, "the watching page did not show the answer arriving: %s" % state
        events = stream_without_a_hold(server.url, chat)
        assert "turn_complete" in events, "the second stream did not answer: %s" % events
        # An absence over a window: for READY_S after the second stream ended,
        # the watching page must stay locked (the first answer is still arriving).
        ok, state, _ = wait_state(watcher, ready, READY_S)
        assert not ok and "Answering Device" in state["badge"], (
            "a stream that owns no hold unlocked the other page mid-answer: %s" % state)
        hold = read_hold(server.url, chat)
        assert hold["held"] is True and hold["device_name"] == "Answering Device", hold
        assert turn_ended_count(watcher, chat) == 0
        fresh_model.release.set()
        wait_stream(sender, 0)
        for page, label in ((sender, "answering page"), (watcher, "watching page")):
            ok, state, waited = wait_state(page, ready, READY_S)
            assert ok, "%s still busy %.1f s after the answer ended: %s" % (label, waited, state)
    finally:
        close_page(sender)
        close_page(watcher)


# ---------------------------------------------------------------- the safety net stays on its chat

def switch_chat(page, viewport, chat):
    """The person's path to another chat: the chip strip on a phone, the chat
    switcher on a desktop."""
    if is_phone(viewport):
        page.locator('#hr-chat-strip-list [data-chat-file="%s"]' % chat).tap(timeout=5000)
        return
    page.locator("#chat-switcher-host button[aria-expanded]").click(timeout=5000)
    label = chat[:-5] if chat.endswith(".json") else chat
    page.locator("#chat-switcher-host button[aria-current]").filter(has_text=label).click(timeout=5000)


@pytest.mark.parametrize("viewport", WIDTHS)
def test_the_recovery_notice_stays_with_the_chat_whose_answer_dropped(
        chromium, server, relay, fresh_model, viewport):
    chat = new_chat(server)
    other = new_chat(server)
    page = open_page(chromium, relay.url, viewport, chat, "Test Device")
    try:
        fresh_model.mode = "drip"
        type_and_send(page, "drop then leave", viewport)
        wait_stream(page, 0, "arriving")
        relay.cut()                                   # the phone goes dark
        wait_stream(page, 0, "closed", timeout=20.0)
        switch_chat(page, viewport, other)            # inside the safety-net wait
        page.wait_for_function("c => window.currentChat === c", arg=other, timeout=5000)
        grace = page.evaluate("window.ChatSync.OWN_END_GRACE_MS") / 1000.0
        # An absence over a window: past the whole safety-net wait, the notice
        # about the first chat's answer must not appear on the other chat.
        ok, state, _ = wait_state(page, lambda s: s["notice"] == RECOVERY_NOTICE,
                                  grace + RECOVER_MARGIN_S)
        assert not ok, "the notice about the dropped answer appeared on another chat: %s" % state
        assert ready(state), "the other chat is still locked by the dropped answer: %s" % state
    finally:
        fresh_model.release.set()
        relay.restore()
        close_page(page)


# ================================================================ server level (no browser)

class _FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class _Handler:
    def __init__(self):
        self.wfile = io.BytesIO()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Fresh gate and event log, the log persisted under tmp_path only."""
    from server.chatsync import ChatEventLog, TurnGate
    from server.routes.shared_state import state
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    monkeypatch.setattr(state, "chats_dir", str(tmp_path), raising=False)
    yield tmp_path
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()


def _events(chat):
    from server.chatsync import ChatEventLog
    return [e["type"] for e in ChatEventLog.get_instance().events_after(chat, 0)]


def _fake_stream(frames=2, error=None):
    """Stands in for the stream body (_stream): writes `frames` SSE frames
    through the handler's output, then returns or raises `error`."""
    def body(handler, data):
        for _ in range(frames):
            handler.wfile.write(b"event: text_delta\ndata: {}\n\n")
        if error is not None:
            raise error
        return True
    return body


class _GoneWriter:
    """The output of a client that has gone away: every write fails."""

    def write(self, data):
        raise ConnectionAbortedError("the client went away")


# -- the owning stream (it carries the action id /api/send took the hold with)

def test_the_owning_stream_releases_the_hold_on_a_normal_end(isolated, monkeypatch):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "_stream", _fake_stream())
    TurnGate.get_instance().try_begin("w1.json", action_id="a1", device_name="Phone")
    route.handle_stream(_Handler(), {"chat": "w1", "action_id": "a1"})   # named the way /api/send normalises
    assert TurnGate.get_instance().current("w1.json") is None
    assert _events("w1.json").count("turn_ended") == 1


def test_the_owning_stream_releases_the_hold_on_an_error(isolated, monkeypatch):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "_stream", _fake_stream(error=RuntimeError("model failed")))
    TurnGate.get_instance().try_begin("w2.json", action_id="a1", device_name="Phone")
    with pytest.raises(RuntimeError):
        route.handle_stream(_Handler(), {"chat": "sub/dir/w2.json", "action_id": "a1"})
    assert TurnGate.get_instance().current("w2.json") is None
    assert _events("w2.json").count("turn_ended") == 1


def test_the_owning_stream_releases_the_hold_when_the_client_is_gone(isolated, monkeypatch):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "_stream", _fake_stream())
    TurnGate.get_instance().try_begin("w7.json", action_id="a1", device_name="Phone")
    handler = _Handler()
    handler.wfile = _GoneWriter()
    with pytest.raises(ConnectionAbortedError):
        route.handle_stream(handler, {"chat": "w7.json", "action_id": "a1"})
    assert TurnGate.get_instance().current("w7.json") is None
    assert _events("w7.json").count("turn_ended") == 1


# -- streams that do NOT own the hold: Regenerate / Edit / Resume skip
#    /api/send, so they carry no action id; or they carry another one.

@pytest.mark.parametrize("sent", [{}, {"action_id": ""}, {"action_id": "someone-else"}],
                         ids=["no-id", "empty-id", "other-id"])
def test_a_stream_that_does_not_own_the_hold_leaves_it_and_says_nothing(isolated, monkeypatch, sent):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "_stream", _fake_stream())
    TurnGate.get_instance().try_begin("w8.json", action_id="b1", device_name="Desk")
    route.handle_stream(_Handler(), dict({"chat": "w8.json"}, **sent))
    held = TurnGate.get_instance().current("w8.json")
    assert held is not None and held["action_id"] == "b1", "another device's hold was released: %r" % held
    assert "turn_ended" not in _events("w8.json")


def test_frames_of_a_stream_that_does_not_own_the_hold_do_not_keep_it_fresh(isolated, monkeypatch):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w9.json", action_id="b1", device_name="Desk")
    seen = []

    def body(handler, data):
        for _ in range(3):                        # 3 x 50 s of frames from a stream b1 never saw
            clock.advance(50)
            handler.wfile.write(b"event: text_delta\ndata: {}\n\n")
        seen.append(gate.current("w9.json"))      # read while the stream is still open
        return True
    monkeypatch.setattr(route, "_stream", body)
    route.handle_stream(_Handler(), {"chat": "w9.json"})
    assert seen[0] is not None and seen[0]["last_seen"] == 0.0, (
        "frames from a stream that owns nothing touched the b1 hold: %r" % seen)


@pytest.mark.parametrize("sent", [{}, {"action_id": "someone-else"}], ids=["no-id", "other-id"])
def test_a_rejected_request_leaves_the_hold(isolated, monkeypatch, sent):
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "parse_stream_request", lambda data: (None, None, {"error": "bad"}))
    monkeypatch.setattr(route, "send_json_response", lambda *a, **k: None)
    TurnGate.get_instance().try_begin("default.json", action_id="b1", device_name="Desk")
    TurnGate.get_instance().try_begin("w10.json", action_id="b2", device_name="Desk")
    route.handle_stream(_Handler(), dict({"chat": "w10.json"}, **sent))
    route.handle_stream(_Handler(), dict(sent))            # names no chat -> default.json
    for chat, owner in (("w10.json", "b2"), ("default.json", "b1")):
        held = TurnGate.get_instance().current(chat)
        assert held is not None and held["action_id"] == owner, (
            "a rejected request released the %s hold: %r" % (chat, held))
    assert "turn_ended" not in _events("w10.json") + _events("default.json")


def test_the_owners_own_rejected_request_ends_its_turn(isolated, monkeypatch):
    """The owner's stream was refused (for example the agent has no key): its
    answer will never come, so its own hold goes at once instead of locking
    every page for the stale bound. Nobody else's hold can be touched."""
    from server.chatsync import TurnGate
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "parse_stream_request", lambda data: (None, None, {"error": "bad"}))
    monkeypatch.setattr(route, "send_json_response", lambda *a, **k: None)
    TurnGate.get_instance().try_begin("w11.json", action_id="a1", device_name="Phone")
    route.handle_stream(_Handler(), {"chat": "w11.json", "action_id": "a1"})
    assert TurnGate.get_instance().current("w11.json") is None
    assert _events("w11.json").count("turn_ended") == 1


def test_an_old_stream_after_a_stale_takeover_leaves_the_newer_hold(isolated):
    from server.chatsync import TurnGate
    from server.routes.engine_rebuild_turn import turn_scope
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w12.json", action_id="a1", device_name="Phone")
    handler = _Handler()
    with turn_scope(handler, {"chat": "w12.json", "action_id": "a1"}):
        clock.advance(200)                        # a1 went quiet past the stale bound
        ok, _held = gate.try_begin("w12.json", action_id="a2", device_name="Desk")
        assert ok is True
        clock.advance(100)
        handler.wfile.write(b"event: text_delta\ndata: {}\n\n")   # the old stream writes late
    held = gate.current("w12.json")
    assert held is not None and held["action_id"] == "a2", "the old stream released the newer hold"
    assert held["last_seen"] == 200.0, "the old stream's late frame touched the newer hold"
    assert _events("w12.json").count("turn_ended") == 1      # the stale takeover only


def test_the_gate_ends_and_touches_only_for_the_matching_action_id(isolated):
    from server.chatsync import TurnGate
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w13.json", action_id="a1", device_name="Phone")
    clock.advance(100)
    assert gate.touch_if("w13.json", "other") is False
    assert gate.touch_if("w13.json", None) is False
    assert gate.end_if("w13.json", "other") is None
    assert gate.end_if("w13.json", None) is None
    assert gate.current("w13.json")["last_seen"] == 0.0
    assert gate.touch_if("w13.json", "a1") is True
    assert gate.current("w13.json")["last_seen"] == 100.0
    ended = gate.end_if("w13.json", "a1")
    assert ended is not None and ended["action_id"] == "a1"
    assert gate.current("w13.json") is None
    assert gate.end_if("w13.json", "a1") is None


def test_a_stream_with_no_hold_invents_no_turn_ended(isolated, monkeypatch):
    import server.routes.engine_rebuild_stream as route
    monkeypatch.setattr(route, "parse_stream_request", lambda data: (None, None, {"error": "bad"}))
    monkeypatch.setattr(route, "send_json_response", lambda *a, **k: None)
    route.handle_stream(_Handler(), {"chat": "w3.json"})
    assert "turn_ended" not in _events("w3.json")


def test_frames_written_while_streaming_keep_the_hold_fresh(isolated):
    from server.chatsync import TurnGate
    from server.routes.engine_rebuild_turn import turn_scope
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w4.json", action_id="a1", device_name="Phone")
    handler = _Handler()
    original = handler.wfile
    with turn_scope(handler, {"chat": "w4.json", "action_id": "a1"}):
        for _ in range(4):                       # 4 x 100 s, a frame each time
            clock.advance(100)
            handler.wfile.write(b"event: text_delta\ndata: {}\n\n")
        ok, held = gate.try_begin("w4.json", action_id="other", device_name="Desk")
        assert ok is False and held["action_id"] == "a1", "a hold with frames arriving went stale"
    assert handler.wfile is original
    assert original.getvalue().count(b"text_delta") == 4


def test_control_without_frames_the_same_wait_goes_stale(isolated):
    """The control for the test above: same clock, no frames -> stale."""
    from server.chatsync import TurnGate
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w5.json", action_id="a1", device_name="Phone")
    clock.advance(200)
    ok, _held = gate.try_begin("w5.json", action_id="other", device_name="Desk")
    assert ok is True


def test_the_hold_can_be_read_back_for_a_page_that_loads_mid_answer(isolated, monkeypatch):
    from server.chatsync import TurnGate
    import server.routes.chatsync as route
    sent = []
    monkeypatch.setattr(route, "send_json_response", lambda handler, body, status=200: sent.append(body))
    clock = _FakeClock()
    gate = TurnGate.get_instance()
    gate._clock = clock
    gate.try_begin("w6.json", action_id="a1", device_name="Phone")
    assert route.handle_get(None, "/api/chatsync/turn", {"chat": ["w6"]}) is True
    assert sent[-1]["held"] is True and sent[-1]["device_name"] == "Phone"
    assert sent[-1]["chat"] == "w6.json"
    clock.advance(120)                            # stale: nobody is answering any more
    route.handle_get(None, "/api/chatsync/turn", {"chat": ["w6.json"]})
    assert sent[-1]["held"] is False
    route.handle_get(None, "/api/chatsync/turn", {"chat": ["never.json"]})
    assert sent[-1]["held"] is False
