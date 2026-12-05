"""phonesend PS-1 -- the phone sends one message, then says "streaming" forever.

Plan: docs/PLANS/ide-phone/2026-09-23-phonesend-the-phone-sends-once-then-says-streaming-forever.md
Handback (the cause, the event logs, the recommended fix):
docs/superpowers/handbacks/2026-09-24-phonesend-1-handback.md

WHAT THIS MEASURES. Three messages sent in a row from the IDE at phone width
(390 x 844, touch on), through the path the server treats as the phone. After
each answer has ENDED (the page received the Rebuild stream's turn_complete
and stream_end -- what the Stable stream calls `done`), the composer
must be ready again: the send button shown and enabled, the text box editable.

WHAT IS REAL. The actual HyperRelay server (every route, the real /api/send
turn gate, the real Rebuild stream route, the real broker feed the page
listens on), the actual index.html, a real Chromium driven through real taps
and real typing. The answer comes from the Rebuild engine talking to a model
on the OpenAI-compatible wire -- the same wire a local Ollama model uses.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * the model is a tiny fake served from this process on 127.0.0.1 (keyless
    "ollama" agent pointed at it). It streams a short fixed answer and ends it
    properly. No paid model is called, no key is read; provider key variables
    are removed from the server's environment so nothing can reach one.
  * the server's data folder (relay/, chats, config) is a fresh temp folder,
    so this test never writes into a real roster or config.
  * one computer cannot be a phone, so the "phone" server rewrites the peer
    address at the socket to 203.0.113.7 (TEST-NET-3, never this PC). This is
    the same rewrite tests/test_droppath.py uses; everything above the socket
    is the real code.
  * window.fetch and window.ChatSync.applyEvent are wrapped to RECORD what the
    page received (stream event names, chat-sync events) while calling
    through unchanged. Recording is observation, not interaction.

PS-1 carried this test as xfail(strict=True) while the bug was real. PS-2
fixed the cause (the Rebuild stream route now releases the hold in a finally,
server/routes/engine_rebuild_turn.py) and removed the mark: it must pass. The
wider edge cases (Stop, error, dropped connection, two pages, long answer,
reload) are in tests/test_phonesend_edges.py.

Run: py -m pytest tests/test_phonesend_repro.py -q
"""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import lib_phone_shell_harness as harness  # noqa: E402

PHONE_PEER = "203.0.113.7"          # TEST-NET-3: never an address of this PC
PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1280, "height": 800}
AGENT_ID = "phonesend-fake"
ANSWER_WORDS = ["The", " answer", " is", " here", "."]
SENDS = ("first message", "second message", "third message")
# The answer's end as the Rebuild stream names it: turn_complete is what the
# page's stream client maps to onDone (js/services/rebuild_stream_client.js
# header); stream_end closes the connection. "done" is the Stable name.
END_EVENTS = ("turn_complete", "stream_end", "done")
# How long after the page has the stream's `done` the composer may take to be
# ready. The done handler runs synchronously on that event; 8 s is generous
# headroom for the post-stream history poll on a loaded machine.
READY_AFTER_DONE_S = 8.0


# ---------------------------------------------------------------- fake model

class _FakeModel(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _FakeModelHandler)
        self.calls = 0

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.server_address[1]


class _FakeModelHandler(http.server.BaseHTTPRequestHandler):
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
        self.rfile.read(length)
        self.server.calls += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        base = {"id": "fake-1", "object": "chat.completion.chunk", "created": 0, "model": "fake-model"}

        def frame(obj):
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        frame(dict(base, choices=[{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]))
        for word in ANSWER_WORDS:
            frame(dict(base, choices=[{"index": 0, "delta": {"content": word}, "finish_reason": None}]))
            time.sleep(0.05)
        frame(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]))
        frame(dict(base, choices=[], usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


# ---------------------------------------------------------------- the server

_LAUNCHER = '''
import os, sys, webbrowser, runpy, socketserver
REPO = %(repo)r
sys.path.insert(0, REPO)
os.chdir(%(data)r)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
PEER = %(peer)r
if PEER:
    _orig = socketserver.BaseRequestHandler.__init__
    def _as_phone(self, request, client_address, server):
        _orig(self, request, (PEER, client_address[1]), server)
    socketserver.BaseRequestHandler.__init__ = _as_phone
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(REPO, "server.py"), run_name="__main__")
'''

_KEY_VARS = ("API_KEY", "APIKEY", "_TOKEN", "CREDENTIALS")


class _Server(harness.Server):
    """The real server, its data in `data_dir`, optionally seen as the phone."""

    def __init__(self, project_root, data_dir, peer=None):
        super().__init__(project_root)
        self.data_dir = data_dir
        self.peer = peer

    def start(self, timeout=180.0):
        env = {k: v for k, v in os.environ.items()
               if not any(tag in k.upper() for tag in _KEY_VARS)}
        launcher = _LAUNCHER % {"repo": REPO, "data": self.data_dir, "peer": self.peer}
        return self._launch("hr-phonesend-srv-", launcher, env=env, timeout=timeout)


def make_data_dir(project_root, model_base_url):
    """A fresh data folder: one keyless agent on the fake model, Rebuild on."""
    data = tempfile.mkdtemp(prefix="hr-phonesend-data-")
    relay = os.path.join(data, "relay")
    os.makedirs(os.path.join(relay, "chats"))
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as handle:
        json.dump({"last_project": project_root}, handle)
    with open(os.path.join(relay, "config.json"), "w", encoding="utf-8") as handle:
        json.dump({"providers": {}, "active_provider": None,
                   "feature_flags": {"engine_mode": "rebuild"}}, handle)
    with open(os.path.join(relay, "roster.json"), "w", encoding="utf-8") as handle:
        json.dump({"agents": [{
            "id": AGENT_ID, "name": "Phonesend Fake", "provider": "ollama",
            "model": "fake-model", "api_key": "", "base_url": model_base_url,
            "enabled": True, "identity_profile_id": "shared-default",
        }], "active_agent_id": AGENT_ID, "active_role_id": None}, handle)
    return data


# ---------------------------------------------------------------- the page

_RECORD_JS = r"""
(function () {
    if (window.__ps) return;
    window.__ps = { streams: [], chatsync: [] };
    var realFetch = window.fetch;
    window.fetch = function (input, init) {
        var url = (typeof input === 'string') ? input : (input && input.url) || '';
        var p = realFetch.apply(this, arguments);
        if (url.indexOf('/api/engine-rebuild/chat') !== -1 || url.indexOf('/api/agent/v1/chat') !== -1) {
            var rec = { url: url, status: null, events: [], closed: false, t0: Date.now() };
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
                                var name = m ? m[1].trim() : null;
                                if (!name) {
                                    var d = /^data:\s*(.+)$/m.exec(blk);
                                    try { name = d ? (JSON.parse(d[1]).type || 'data') : null; } catch (e) { name = 'data'; }
                                }
                                if (name) rec.events.push(name);
                            });
                            pump();
                        }, function () { rec.closed = true; });
                    })();
                } catch (e) { rec.closed = true; }
            }, function () { rec.status = 'failed'; rec.closed = true; });
        }
        if (url.indexOf('/api/send') !== -1) {
            p.then(function (resp) { window.__ps.chatsync.push({ send_status: resp.status }); });
        }
        return p;
    };
    if (window.ChatSync && typeof window.ChatSync.applyEvent === 'function') {
        var realApply = window.ChatSync.applyEvent;
        window.ChatSync.applyEvent = function (event) {
            try { window.__ps.chatsync.push({ type: event && event.type, seq: event && event.seq }); } catch (e) {}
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
    var st = (window.HyperRelay && window.HyperRelay.state) || {};
    function shown(el) { return !!el && !el.classList.contains('hidden') && el.offsetParent !== null; }
    return {
        send_shown: shown(send),
        send_disabled: !!(send && send.disabled),
        stop_shown: shown(stop),
        input_editable: !!input && input.getAttribute('contenteditable') !== 'false' && !input.disabled,
        badge: badge && !badge.hidden ? badge.textContent : '',
        isSending: !!st.isSending,
        isStreaming: !!st.isStreaming,
    };
}
"""


def composer_ready(state):
    return (state["send_shown"] and not state["send_disabled"]
            and not state["stop_shown"] and state["input_editable"])


def open_page(browser, srv, viewport):
    phone = viewport["width"] <= 600
    ctx = browser.new_context(viewport=viewport, has_touch=phone, is_mobile=phone)
    page = ctx.new_page()
    page.__errors = []
    page.on("pageerror", lambda exc: page.__errors.append(str(exc)))
    page.goto(srv.url)
    page.wait_for_function(
        "document.getElementById('prompt-input') !== null"
        " && typeof window.setComposerText === 'function'"
        " && window.ChatSync && window._externalStreamHandler"
        " && window._externalStreamHandler.isConnected && window._externalStreamHandler.isConnected()",
        timeout=90000,
    )
    if phone:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
    page.wait_for_function(
        "n => { var s = document.getElementById('target-selector'); return s && s.value === n; }",
        arg=AGENT_ID, timeout=30000)
    page.wait_for_function("window.engineMode === 'rebuild'", timeout=30000)
    page.evaluate(_RECORD_JS)
    return page


def close_page(page):
    ctx = page.context
    page.close()
    ctx.close()


def send_one(page, text, phone):
    """Type into the composer and press the real send control; then wait for
    the answer's end. Returns the observation for this send."""
    before = page.evaluate("window.__ps.streams.length")
    state_before = page.evaluate(_STATE_JS)
    obs = {"text": text, "state_before": state_before, "sent": False}
    if not composer_ready(state_before):
        obs["refused"] = "composer not ready before the send"
        return obs
    box = page.locator("#prompt-input")
    (box.tap if phone else box.click)()
    page.keyboard.type(text)
    button = page.locator("#send-btn")
    (button.tap if phone else button.click)(timeout=5000)
    obs["sent"] = True
    try:
        page.wait_for_function(
            "n => window.__ps.streams.length > n && window.__ps.streams[n].closed",
            arg=before, timeout=60000)
    except Exception as exc:  # the stream never started or never closed
        obs["stream_wait_error"] = str(exc).splitlines()[0]
    rec = page.evaluate("n => window.__ps.streams[n] || null", before)
    obs["stream"] = rec
    got_done = bool(rec and any(e in END_EVENTS for e in (rec.get("events") or [])))
    obs["got_done"] = got_done
    deadline = time.time() + READY_AFTER_DONE_S
    state = page.evaluate(_STATE_JS)
    while not composer_ready(state) and time.time() < deadline:
        time.sleep(0.2)
        state = page.evaluate(_STATE_JS)
    obs["state_after"] = state
    obs["ready_after"] = composer_ready(state)
    return obs


def run_three(browser, srv, viewport):
    page = open_page(browser, srv, viewport)
    phone = viewport["width"] <= 600
    try:
        results = [send_one(page, text, phone) for text in SENDS]
        chatsync = page.evaluate("window.__ps.chatsync")
        errors = list(page.__errors)
    finally:
        close_page(page)
    return {"sends": results, "chatsync": chatsync, "page_errors": errors}


# ---------------------------------------------------------------- fixtures

def _playwright():
    return pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def fake_model():
    model = _FakeModel()
    thread = threading.Thread(target=model.serve_forever, daemon=True)
    thread.start()
    try:
        yield model
    finally:
        model.shutdown()
        model.server_close()


@pytest.fixture(scope="module")
def chromium():
    api = _playwright()
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


@pytest.fixture(scope="module")
def phone_server(fake_model):
    project = harness.make_project()
    data = make_data_dir(project, fake_model.base_url)
    srv = _Server(project, data, peer=PHONE_PEER)
    try:
        srv.start()
        yield srv
    finally:
        srv.stop()
        harness.cleanup_project(project)
        shutil.rmtree(data, ignore_errors=True)


# ---------------------------------------------------------------- the test

def test_phone_three_sends_in_a_row_the_composer_is_ready_after_each_answer(chromium, phone_server, fake_model):
    run = run_three(chromium, phone_server, PHONE)
    for index, obs in enumerate(run["sends"], start=1):
        assert obs["sent"], "send %d could not be made: %s; state %s" % (
            index, obs.get("refused"), obs["state_before"])
        assert obs["got_done"], "send %d: the page never received the answer's end: %s" % (
            index, obs.get("stream"))
        assert obs["ready_after"], (
            "send %d: the answer ended (done received) but the composer is still busy "
            "%.0f s later: %s; chat-sync events seen: %s" % (
                index, READY_AFTER_DONE_S, obs["state_after"], run["chatsync"]))
    assert fake_model.calls >= len(SENDS)
