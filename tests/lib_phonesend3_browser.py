"""Browser support for tests/test_phonesend3_steer.py (phonesend-3 slice A).

A tiny fake model on 127.0.0.1 (OpenAI-shaped streaming, three modes: a short
reply, a dripping reply held until released, one read-only `glob` tool call
held until released) that records every request body, and the page probes the
browser cases read: the steer bubble, the "shown once, unmarked" check after
delivery, and the screenshot helper (PHONESEND3_SHOTS=<folder>).
"""
import http.server
import json
import os
import shutil
import threading
import time

import pytest


class _SteerModel(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _SteerModelHandler)
        self.mode = "short"
        self.release = threading.Event()      # ends a drip answer / a held tool call
        # "tool" mode, the request after the tool result: "short", or "drip"
        # until release_after (a step boundary that stays open for a while).
        self.after_tool = "short"
        self.release_after = threading.Event()
        self.bodies = []
        self.other_posts = []                 # requests that were not a model turn
        self.first_seen = threading.Event()
        # Request number -> the event that ends ITS drip (a follow-up answer
        # held open while the first one has ended).
        self.releases = {}

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.server_address[1]


class _SteerModelHandler(http.server.BaseHTTPRequestHandler):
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
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        server = self.server
        if not isinstance(body, dict) or "messages" not in body:
            # Not a model turn: the server's capability read (Ollama's
            # POST /api/show {"model": ...}) arrives whenever the capability
            # cache refreshes -- at any moment of any test. Counted as a turn,
            # it made "one answer = N requests" fail at random (nightly
            # 2026-10-09). 404 gives the adapter the same floor it got before.
            server.other_posts.append(self.path)
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        server.bodies.append(body)
        number = len(server.bodies) - 1
        server.first_seen.set()
        has_tool_row = any(m.get("role") == "tool" for m in body.get("messages") or [])
        mode = server.mode
        if mode == "tool" and has_tool_row:
            mode = server.after_tool
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        base = {"id": "fake-1", "object": "chat.completion.chunk", "created": 0, "model": "fake-model"}

        def frame(obj):
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def delta(d, finish=None):
            frame(dict(base, choices=[{"index": 0, "delta": d, "finish_reason": finish}]))

        try:
            delta({"role": "assistant", "content": ""})
            if mode == "short":
                for text in ("The", " answer", " is", " here", "."):
                    delta({"content": text})
                    time.sleep(0.05)
                delta({}, "stop")
            elif mode == "drip":
                deadline = time.time() + 60
                index = 0
                done = server.releases.get(number) or (
                    server.release_after if has_tool_row else server.release)
                while not done.is_set() and time.time() < deadline:
                    delta({"content": " drip%d" % index})
                    index += 1
                    time.sleep(0.3)
                delta({}, "stop")
            elif mode == "tool":
                delta({"content": "Looking at the files."})
                delta({"tool_calls": [{"index": 0, "id": "call_glob_1", "type": "function",
                                       "function": {"name": "glob", "arguments": ""}}]})
                delta({"tool_calls": [{"index": 0, "function": {"arguments": "{\"pattern\": \"*.md\"}"}}]})
                server.release.wait(60)
                delta({}, "tool_calls")
            frame(dict(base, choices=[], usage={"prompt_tokens": 10, "completion_tokens": 5,
                                                "total_tokens": 15}))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


def _edges():
    import test_phonesend_edges as edges
    return edges


_STEER_JS = r"""
(text) => {
    var out = [];
    var nodes = document.querySelectorAll('#chat-history [data-steer-id]');
    for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if ((n.textContent || '').indexOf(text) === -1) continue;
        var mark = n.querySelector('.steer-mark');
        out.push({
            state: n.getAttribute('data-steer-state'),
            mark: mark && !mark.hidden && mark.offsetParent !== null ? mark.textContent : '',
            visible: n.offsetParent !== null,
        });
    }
    return out;
}
"""


def steer_bubbles(page, text):
    return page.evaluate(_STEER_JS, text)


# After delivery the message is an ordinary message of the chat: once the
# history is redrawn from the saved chat it no longer carries the steer tag,
# so "delivered" is read as: the words show exactly once, with no waiting mark.
_SHOWN_JS = r"""
(text) => {
    var count = 0, marked = 0;
    var bodies = document.querySelectorAll('#chat-history .msg-body');
    for (var i = 0; i < bodies.length; i++) {
        if ((bodies[i].textContent || '').indexOf(text) !== -1) count++;
    }
    var marks = document.querySelectorAll('#chat-history .steer-mark');
    for (var j = 0; j < marks.length; j++) {
        var m = marks[j];
        var owner = m.closest('[data-steer-id]') || m.parentNode;
        if (!m.hidden && m.offsetParent !== null && owner
            && (owner.textContent || '').indexOf(text) !== -1) marked++;
    }
    return {count: count, marked: marked};
}
"""


def shown_as_ordinary(page, text):
    seen = page.evaluate(_SHOWN_JS, text)
    return seen if seen == {"count": 1, "marked": 0} else None


def wait_for(fn, timeout, interval=0.1):
    start = time.time()
    value = fn()
    while not value and time.time() - start < timeout:
        time.sleep(interval)
        value = fn()
    return value


def shot(page, name, viewport):
    folder = os.environ.get("PHONESEND3_SHOTS")
    if not folder:
        return
    os.makedirs(folder, exist_ok=True)
    # The steer message is the newest thing in the chat: show the bottom.
    page.evaluate("() => { var h = document.getElementById('chat-history');"
                  " if (h) h.scrollTop = h.scrollHeight; }")
    time.sleep(0.3)
    if _edges().is_phone(viewport):
        page.screenshot(path=os.path.join(folder, name + ".png"))
        return
    box = page.evaluate(
        "() => { var h = document.getElementById('chat-history');"
        " var c = document.querySelector('.composer');"
        " if (!h || !c) return null;"
        " var a = h.getBoundingClientRect(), b = c.getBoundingClientRect();"
        " var x = Math.min(a.left, b.left), y = a.top;"
        " return {x: x, y: y, width: Math.max(a.right, b.right) - x, height: b.bottom - y}; }")
    page.screenshot(path=os.path.join(folder, name + ".png"), clip=box) if box else \
        page.screenshot(path=os.path.join(folder, name + ".png"))


def bodies_with(model, text):
    return [i for i, b in enumerate(model.bodies) if text in json.dumps(b)]


def describe_bodies(model):
    """Every request the fake model saw in this test, short enough for a
    failure message: which test's work an extra request was is read off it."""
    out = []
    for body in model.bodies:
        rows = []
        for m in body.get("messages") or []:
            content = m.get("content")
            text = content if isinstance(content, str) else json.dumps(content)
            rows.append("%s:%s" % (m.get("role"), (text or "")[-70:]))
        out.append({"n": len(rows), "tools": len(body.get("tools") or []), "last": rows[-3:]})
    return out


@pytest.fixture(scope="module")
def steer_model():
    fake = _SteerModel()
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    try:
        yield fake
    finally:
        fake.release.set()
        fake.release_after.set()
        fake.shutdown()
        fake.server_close()


@pytest.fixture
def model(steer_model, request):
    steer_model.mode = "short"
    steer_model.after_tool = "short"
    steer_model.release.clear()
    steer_model.release_after.clear()
    steer_model.first_seen.clear()
    steer_model.releases.clear()
    del steer_model.bodies[:]
    yield steer_model
    steer_model.release.set()
    steer_model.release_after.set()
    for event in list(steer_model.releases.values()):
        event.set()
    if "server" in request.fixturenames:
        settle_server(request.getfixturevalue("server"))


def settle_server(srv):
    """The shared test server carries nothing into the next test. Words a
    test left waiting (its pages are closed now) would be sent by the
    server's own follow-up a few seconds later (GRACE_S,
    server/chatsync_steer_followup.py) -- into the NEXT test's fake model,
    with the same text, which then counts a request it never made. So every
    waiting message is cancelled, and a claim a closed page held is waited
    out (its lease puts the words back, and they are cancelled then), until
    no chat holds an answer, a claim or a waiting message."""
    from urllib.parse import quote
    edges = _edges()
    deadline = time.time() + LEASE_S + 6.0
    left = {}
    while True:
        left = {}
        for chat in edges._call(srv.url, "api/chats").get("files", []):
            state = edges._call(srv.url, "api/chatsync/steer?chat=" + quote(chat))
            for item in state.get("pending", []):
                edges._call(srv.url, "api/chatsync/steer/cancel", {"chat": chat, "id": item["id"]})
            claimed = [i for i, o in state.get("outcomes", {}).items() if o == "claimed"]
            if state.get("pending") or claimed or state.get("held"):
                left[chat] = {"pending": len(state.get("pending", [])), "claimed": claimed,
                              "held": state.get("held")}
        if not left or time.time() > deadline:
            break
        time.sleep(0.25)
    assert not left, "the test server still holds work a test left behind: %s" % left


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
def server(steer_model):
    import lib_phone_shell_harness as harness
    import test_phonesend_repro as repro
    project = harness.make_project()
    with open(os.path.join(project, "notes.md"), "w", encoding="utf-8") as handle:
        handle.write("a file for the glob tool to find\n")
    data = repro.make_data_dir(project, steer_model.base_url)
    give_agents_capabilities(data, steer_model.base_url)
    srv = repro._Server(project, data, peer=repro.PHONE_PEER)
    settings = {"HR_STEER_CLAIM_LEASE_S": str(LEASE_S),
                "HR_STEER_SERVER_FOLLOWUP_S": str(SERVER_FOLLOWUP_S)}
    before = {name: os.environ.get(name) for name in settings}
    os.environ.update(settings)
    try:
        srv.start()
        yield srv
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        srv.stop()
        harness.cleanup_project(project)
        shutil.rmtree(data, ignore_errors=True)


# The claim lease of the test server: short, so a test can watch one run out.
LEASE_S = 6.0
# How long the test server waits for a page to take waiting words before it
# sends the follow-up itself (server/chatsync_steer_followup.py; 5 s by default).
SERVER_FOLLOWUP_S = 5.0
PLAIN_AGENT_ID = "phonesend3-plain"


def give_agents_capabilities(data, base_url):
    """The fake agent's model id is one nobody lists, so its capabilities are
    the person's own override (tool_calling true: it steers). A second agent on
    another unlisted id has no override: the floor decides (it waits)."""
    path = os.path.join(data, "relay", "roster.json")
    with open(path, encoding="utf-8") as handle:
        roster = json.load(handle)
    agent = roster["agents"][0]
    agent["capability_overrides"] = {"tool_calling": True}
    plain = dict(agent, id=PLAIN_AGENT_ID, name="Plain Fake", model="plain-model-never-listed")
    plain.pop("capability_overrides")
    roster["agents"].append(plain)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(roster, handle)


def use_agent(page, agent_id):
    page.wait_for_function(
        "n => { var s = document.getElementById('target-selector');"
        " return s && Array.prototype.some.call(s.options, function (o) { return o.value === n; }); }",
        arg=agent_id, timeout=30000)
    page.evaluate("n => { var s = document.getElementById('target-selector'); s.value = n;"
                  " s.dispatchEvent(new Event('change', {bubbles: true})); }", agent_id)


def drop_events(page, kinds):
    """The page never hears these chatsync event types (live)."""
    page.evaluate(
        "(kinds) => { var cs = window.ChatSync, before = cs.applyEvent;"
        " cs.applyEvent = function (e) { if (e && kinds.indexOf(e.type) !== -1) return;"
        " return before.apply(this, arguments); }; }", list(kinds))


def feed_down(page, down):
    """The page's event feed is down (it hears nothing) or back."""
    page.evaluate(
        "(down) => { var cs = window.ChatSync; if (!cs.__feedWrapped) {"
        " var before = cs.applyEvent; cs.applyEvent = function (e) {"
        " if (window.__feedDown) return; return before.apply(this, arguments); };"
        " cs.__feedWrapped = true; } window.__feedDown = down; }", down)


def composer_text(page):
    return page.evaluate("window.getComposerText ? window.getComposerText() : ''")


def cancel_button(page, text):
    """The Cancel button of the bubble holding *text*."""
    return page.locator("#chat-history [data-steer-id]", has_text=text).locator("button.steer-cancel")


def watch_steer(page):
    """Record, on the page, the chatsync event types it applies and its
    console lines, so a failed wait can say what the page saw."""
    page.__console = []
    page.on("console", lambda msg: page.__console.append(msg.text[:200]))
    page.evaluate(
        "() => { var cs = window.ChatSync; window.__steerSeen = [];"
        " if (!cs || cs.__diagWrapped) return; var before = cs.applyEvent;"
        " cs.applyEvent = function (e) { window.__steerSeen.push("
        "   (e && e.type) + '#' + (e && e.seq)); return before.apply(this, arguments); };"
        " cs.__diagWrapped = true; }")


def steer_diag(page, chat):
    """What the page and the server know about the chat's waiting messages."""
    return page.evaluate(
        "async (chat) => { var q = encodeURIComponent(chat);"
        " var steer = await (await fetch('/api/chatsync/steer?chat=' + q)).json();"
        " var turn = await (await fetch('/api/chatsync/turn?chat=' + q)).json();"
        " return {seen: window.__steerSeen, steer: steer, turn: turn,"
        "  busy: !!window._hyperRelayActiveStreamState, streams: window.__ps.streams.length}; }",
        chat), getattr(page, "__console", [])[-15:]


def drop_turn_ended(page):
    """The page never hears that the answer ended (its event feed missed it:
    a phone that slept, a feed still connecting after the server started)."""
    page.evaluate(
        "() => { var cs = window.ChatSync, before = cs.applyEvent;"
        " cs.applyEvent = function (e) { if (e && e.type === 'turn_ended') return;"
        " return before.apply(this, arguments); }; }")
