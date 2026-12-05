"""toolsfirst S4 (workpanel) -- the person sees the AI's to-dos and every background
task of the open chat, live on desktop and phone, and can stop one.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S4 workpanel", "## S4 workpanel -- inputs" and its Inputs table: every test the table
names lives here). Guide: docs/Master-Project-Guide/rebuild/frontend/work-panel.md.

Three layers, each through its real entry:
* the pure model (js/components/work-panel/work-panel-model.js) and the note-split join
  (js/features/history-join.js), run under node -- a missing node is a FAILURE;
* the writer's continuation marker (server/routes/chat_history_writer._seal_answer_part);
* the real page against the real server at 1280x800 and 390x844. The server runs from a
  throwaway user-data folder (its own relay/), opens a throwaway project, and takes a few
  orders through a folder of request files: write a chat, write a to-do list, start a
  real background task (S3's bg_tasks on a short ``py -c`` child), record an event. Every
  route, event and drawing the page uses is production's.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MODEL = os.path.join(REPO, "js", "components", "work-panel", "work-panel-model.js")
JOIN = os.path.join(REPO, "js", "features", "history-join.js")


def _node():
    node = shutil.which("node")
    assert node, "node is not on PATH, so the panel's model is never run by anything"
    return node


def _model(expr):
    """Evaluate *expr* with ``M`` = the panel's model; its JSON value."""
    script = ("require(%s); const M = globalThis.WorkPanelModel;"
              "process.stdout.write(JSON.stringify((function(){ return %s; })()));"
              % (json.dumps(MODEL), expr))
    run = subprocess.run([_node(), "-e", script], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _join(history):
    """The join's answer for *history*: the drawn entries' ids and their part texts."""
    script = ("import { joinNoteSplits } from %s;"
              "const h = JSON.parse(process.argv[1]);"
              "const out = joinNoteSplits(h);"
              "process.stdout.write(JSON.stringify(out.map(m => ({id: m.id, role: m.role || m.sender,"
              " texts: Array.isArray(m.content) ? m.content.map(p => p.text || p.type) : null}))));"
              % json.dumps("file:///" + JOIN.replace("\\", "/")))
    run = subprocess.run([_node(), "--input-type=module", "-e", script, json.dumps(history)],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


# ---------------------------------------------------------------------- the model

def _task(**over):
    base = {"id": "bg_aaaaaaaaaaaa", "chat": "c.json", "command": "npm run dev", "description": "",
            "shell": "bash", "state": "running", "exit_code": None, "stopped_by": None,
            "pid": 1, "started_at": "2026-12-02T10:00:00+00:00", "ended_at": None,
            "run_seconds": 125, "output_bytes": 10, "dropped_bytes": 0, "notes": [],
            "last_lines": "ready\n"}
    base.update(over)
    return base


def test_wp_state_words():
    """Each state in plain words (the model's half; the page's half is the Stop tests)."""
    cases = [
        (_task(), "Running for 2 min"),
        (_task(run_seconds=20), "Running for 20 s"),
        (_task(run_seconds=3 * 3600 + 5 * 60), "Running for 3 h 5 min"),
        (_task(state="exited", exit_code=0), "Ended (exit 0)"),
        (_task(state="exited", exit_code=3), "Ended (exit 3)"),
        (_task(state="exited", exit_code=None), "Ended"),
        (_task(state="stopped", stopped_by="person"), "Stopped by you"),
        (_task(state="stopped", stopped_by="ai"), "Stopped by the AI"),
        (_task(state="stopped", stopped_by="server shutdown"), "Stopped at shutdown"),
        (_task(state="stopped", stopped_by="chat deleted"), "Stopped with the chat"),
        (_task(state="lost"), "Lost at restart"),
        (_task(state="checking"), "Checking after a restart..."),
    ]
    for task, words in cases:
        got = _model("M.taskRow(%s, 0).words" % json.dumps(task))
        assert got == words, (task["state"], task["stopped_by"], got)
    # time passes on the page between snapshots: the words follow it
    assert _model("M.taskRow(%s, 60).words" % json.dumps(_task(run_seconds=125))) == "Running for 3 min"
    # only a running task offers Stop
    assert _model("M.taskRow(%s, 0).canStop" % json.dumps(_task())) is True
    assert _model("M.taskRow(%s, 0).canStop" % json.dumps(_task(state="exited", exit_code=0))) is False
    assert _model("M.taskRow(%s, 0).canStop" % json.dumps(_task(state="checking"))) is False


def test_wp_unknown_status():
    rows = _model("M.readSnapshot({ok: true, chat: 'c.json', todos: ["
                  "{id: '1', content: 'a', status: 'blocked'},"
                  "{id: '2', content: 'b', status: 'in_progress'},"
                  "{id: '3', content: 'c', status: 'completed'},"
                  "{id: '4', content: 'd'}], tasks: []}).todos")
    assert [(r["status"], r["words"]) for r in rows] == [
        ("pending", "To do"), ("in_progress", "In progress"), ("completed", "Done"), ("pending", "To do")]


def test_wp_snapshot_shape_read():
    """The model's half of test_wp_snapshot_failed: a body that is not the snapshot is
    refused, never half-drawn."""
    for bad in ("null", "'x'", "{}", "{ok: false, todos: [], tasks: []}",
                "{ok: true, todos: 'x', tasks: []}", "{ok: true, todos: [], tasks: {}}"):
        assert _model("M.readSnapshot(%s).ok" % bad) is False, bad
    good = _model("M.readSnapshot({ok: true, chat: 'c.json', todos: [], tasks: [%s, 7, null, {}]})"
                  % json.dumps(_task()))
    assert good["ok"] is True
    assert [t["id"] for t in good["tasks"]] == ["bg_aaaaaaaaaaaa"]   # a row without an id is skipped
    assert good["empty"] is False
    assert _model("M.readSnapshot({ok: true, todos: [], tasks: []}).empty") is True


def test_wp_output_text_model():
    """The model's half of test_wp_output_as_text: colour codes and control bytes go,
    a carriage-return progress line keeps its last state, dropped bytes are said."""
    raw = "\u001b[31mred\u001b[0m and \u001b]0;title\u0007plain\nstep 1\rstep 2\rstep 3\n\u0000bell\u0007\n"
    assert _model("M.stripColour(%s)" % json.dumps(raw)) == "red and plain\nstep 3\nbell\n"
    assert _model("M.taskRow(%s, 0).noOutput" % json.dumps(_task(last_lines=""))) is True
    assert _model("M.taskRow(%s, 0).noOutput" % json.dumps(_task(last_lines="x"))) is False
    assert _model("M.taskRow(%s, 0).dropWords" % json.dumps(_task(dropped_bytes=5 * 1024))) == "5 KB not kept"
    assert _model("M.taskRow(%s, 0).dropWords" % json.dumps(_task(dropped_bytes=300))) == "1 KB not kept"
    assert _model("M.taskRow(%s, 0).dropWords" % json.dumps(
        _task(dropped_bytes=int(2.5 * 1024 * 1024)))) == "2.5 MB not kept"
    assert _model("M.taskRow(%s, 0).dropWords" % json.dumps(_task())) == ""


def test_wp_long_command_model():
    long_cmd = "python -m http.server 8000 --bind 127.0.0.1 " + "--flag-%d " * 20 % tuple(range(20))
    row = _model("M.taskRow(%s, 0)" % json.dumps(_task(command=long_cmd)))
    assert row["cut"] is True and row["shortCommand"].endswith("...")
    assert len(row["shortCommand"]) <= M_CUT + 3
    assert row["command"] == long_cmd
    two_lines = _model("M.taskRow(%s, 0)" % json.dumps(_task(command="cd web\nnpm run dev")))
    assert two_lines["cut"] is True and "\n" not in two_lines["shortCommand"]
    short = _model("M.taskRow(%s, 0)" % json.dumps(_task(command="npm run dev")))
    assert short["cut"] is False and short["shortCommand"] == "npm run dev"


M_CUT = 72


def test_wp_summary_words():
    snap = ("M.readSnapshot({ok: true, todos: [{id:'1',content:'a',status:'completed'},"
            "{id:'2',content:'b',status:'pending'}], tasks: [%s, %s]})"
            % (json.dumps(_task()), json.dumps(_task(id="bg_bbbbbbbbbbbb", state="exited", exit_code=0))))
    assert _model("M.summary(%s)" % snap) == "1 of 2 to-dos done, 1 running"
    assert _model("M.summary(M.readSnapshot({ok: true, todos: [], tasks: [%s]}))"
                  % json.dumps(_task(state="exited", exit_code=0))) == "1 task ended"
    assert _model("M.stopWords('already stopped')") == "Already stopped"
    assert _model("M.stopWords('already ended')") == "Already ended"
    assert _model("M.stopWords('stopped')") == ""


# ---------------------------------------------------------------------- the join

def _a(mid, text, **over):
    entry = {"id": mid, "role": "assistant", "sender": "Claude", "content": [{"type": "text", "text": text}],
             "completed": True}
    entry.update(over)
    return entry


NOTE_ROW = {"id": "n1", "role": "ide_event", "ide_event_type": "model_note", "notes": ["x"]}
PERSON = {"id": "u1", "sender": "User", "message": "hi"}


def test_wp_join_note_split():
    got = _join([PERSON, _a("a1", "one", continued_in="a2"), NOTE_ROW, _a("a2", "two")])
    drawn = [g for g in got if g["role"] != "ide_event"]
    assert [g["id"] for g in drawn] == ["u1", "a2"]
    assert drawn[1]["texts"] == ["one", "two"]
    # a chain: the continuation was itself split again
    got = _join([PERSON, _a("a1", "one", continued_in="a2"), NOTE_ROW, _a("a2", "two", continued_in="a3"),
                 dict(NOTE_ROW, id="n2"), _a("a3", "three")])
    drawn = [g for g in got if g["role"] != "ide_event"]
    assert [g["id"] for g in drawn] == ["u1", "a3"] and drawn[1]["texts"] == ["one", "two", "three"]


def test_wp_join_steer_kept():
    steer = dict(PERSON, id="u2", steer=True)
    got = _join([PERSON, _a("a1", "one", continued_in="a2"), steer, _a("a2", "two")])
    assert [g["id"] for g in got] == ["u1", "a1", "u2", "a2"]


def test_wp_join_two_answers_and_old_chat():
    # two answers with no marker (an old chat, or two separate answers) stay two
    got = _join([PERSON, _a("a1", "one"), NOTE_ROW, _a("a2", "two")])
    assert [g["id"] for g in got if g["role"] != "ide_event"] == ["u1", "a1", "a2"]
    # a marker naming another entry joins nothing
    got = _join([PERSON, _a("a1", "one", continued_in="zz"), NOTE_ROW, _a("a2", "two")])
    assert [g["id"] for g in got if g["role"] != "ide_event"] == ["u1", "a1", "a2"]
    # a visible row between (an error card) keeps two
    err = {"id": "e1", "role": "error", "message": "boom"}
    got = _join([PERSON, _a("a1", "one", continued_in="a2"), err, _a("a2", "two")])
    assert [g["id"] for g in got] == ["u1", "a1", "e1", "a2"]
    # another speaker never joins
    got = _join([PERSON, _a("a1", "one", continued_in="a2"), NOTE_ROW, _a("a2", "two", sender="Gemini")])
    assert [g["id"] for g in got if g["role"] != "ide_event"] == ["u1", "a1", "a2"]
    # not a list: handed back as it came
    assert _join([]) == []


# ---------------------------------------------------------------------- the writer's marker

def test_wp_seal_marks_continuation(tmp_path):
    from server.core.chat_io import load_chat_messages, save_chat_messages
    from server.routes import chat_history_writer as chw
    path = tmp_path / "c.json"
    save_chat_messages(path, "u-1", [{"id": "u1", "sender": "User", "message": "hi", "turn_id": 1},
                                     {"id": "a1", "role": "assistant", "content": [], "turn_id": 2}])
    new_id = chw._seal_answer_part(path, "a1", [{"type": "text", "text": "one"}], "Claude", "claude")
    assert new_id != "a1"
    _uuid, entries = load_chat_messages(path)
    sealed = [e for e in entries if e.get("id") == "a1"][0]
    assert sealed["continued_in"] == new_id
    assert sealed["completed"] is True
    # an answer with nothing saved yet keeps its id and marks nothing
    assert chw._seal_answer_part(path, "a9", [], "Claude", "claude") == "a9"
    # a revert removed the entry: no entry is re-created to carry the marker
    chw._seal_answer_part(path, "gone", [{"type": "text", "text": "x"}], "Claude", "claude")
    _uuid, entries = load_chat_messages(path)
    assert [e["id"] for e in entries] == ["u1", "a1"]


# ====================================================================== the page
# The real server from a throwaway user-data folder, taking orders through files.

from cdp.driver import CdpError, Chrome, find_chrome  # noqa: E402
from cdp.profile_keeper import remove_tree  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)
SHOTS = os.environ.get("WP_SHOTS_DIR", "")

_LAUNCHER = r'''
import json, os, sys, threading, time, traceback, tempfile, runpy, uuid, webbrowser
REPO = %(repo)r
CTL = %(ctl)r
sys.path.insert(0, REPO)
os.chdir(%(data)r)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
from server.localvoice import folder as _voice_folder
_no_voices = os.path.join(tempfile.gettempdir(), "hr-test-no-voices-%%d" %% os.getpid(), "kokoro")
_voice_folder.default_root = lambda: _no_voices


def _do(req):
    from pathlib import Path
    from server.routes.shared_state import state
    from server.engine_rebuild import bg_tasks, chat_ref, work_store
    from server.core.chat_io import save_chat_messages
    op = req["op"]
    if op == "chat":
        save_chat_messages(Path(state.chats_dir) / req["name"], str(uuid.uuid4()), req["messages"])
        return req["name"]
    if op == "todos":
        work_store.save_todos(state.chats_dir, req["chat"], req["todos"])
        return True
    if op == "start":
        ref = chat_ref.ref_of(state.chats_dir, req["chat"])
        tid, _ = bg_tasks.instance(state.relay_dir).start(
            chat=ref, argv=[sys.executable, "-c", req["code"]], command=req["command"],
            cwd=REPO, shell="bash", description="")
        return tid
    if op == "stop":
        return bg_tasks.instance(state.relay_dir).stop(req["task_id"], by=req["by"])
    if op == "event":
        for _ in range(int(req.get("times", 1))):
            work_store.notify(state.chats_dir, req["chat"], req["payload"])
        return True
    if op == "end_all":
        bg_tasks.shutdown_all()
        return True
    raise ValueError(op)


def _serve():
    while True:
        try:
            names = sorted(os.listdir(CTL))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".req"):
                continue
            path = os.path.join(CTL, name)
            try:
                with open(path, encoding="utf-8") as fh:
                    req = json.load(fh)
            except (OSError, ValueError):
                continue
            os.remove(path)
            try:
                out = {"ok": True, "result": _do(req)}
            except Exception:
                out = {"ok": False, "error": traceback.format_exc()}
            tmp = path[:-4] + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(out, fh)
            os.replace(tmp, path[:-4] + ".res")
        time.sleep(0.05)


threading.Thread(target=_serve, daemon=True, name="wp-test-orders").start()
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(REPO, "server.py"), run_name="__main__")
'''


@pytest.fixture(scope="module")
def server():
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    project = harness.make_project()
    data = tempfile.mkdtemp(prefix="hr-wp-data-")
    ctl = os.path.join(data, "orders")
    os.makedirs(ctl)
    os.makedirs(os.path.join(data, "relay"))
    with open(os.path.join(data, "relay", "last_opened.json"), "w", encoding="utf-8") as fh:
        json.dump({"last_project": project}, fh)
    srv = harness.Server(project)
    srv.ctl_dir = ctl
    try:
        srv._launch("hr-wp-srv-", _LAUNCHER % {"repo": REPO, "ctl": ctl, "data": data})
        yield srv
    finally:
        try:
            if srv.proc is not None and srv.proc.poll() is None:
                _ctl(srv, "end_all")          # every task these tests started ends here
        except Exception:
            pass
        srv.stop()
        harness.cleanup_project(project)
        remove_tree(data)


def _ctl(server, op, **kw):
    rid = uuid.uuid4().hex
    part = os.path.join(server.ctl_dir, rid + ".part")
    with open(part, "w", encoding="utf-8") as fh:
        json.dump(dict(kw, op=op), fh)
    os.replace(part, os.path.join(server.ctl_dir, rid + ".req"))
    res = os.path.join(server.ctl_dir, rid + ".res")
    deadline = time.time() + 40
    while time.time() < deadline:
        if os.path.exists(res):
            with open(res, encoding="utf-8") as fh:
                out = json.load(fh)
            os.remove(res)
            assert out["ok"], out.get("error")
            return out["result"]
        time.sleep(0.05)
    raise AssertionError("the server never answered %r\n%s" % (op, server.tail()))


@pytest.fixture(scope="module")
def browser(server):
    with Chrome() as chrome:
        chrome.__dict__["_wp_size"] = None
        yield chrome


@pytest.fixture(scope="module")
def browser2(server):
    with Chrome() as chrome:
        chrome.__dict__["_wp_size"] = None
        yield chrome


# The page's own fetch, counted; a test may hold, fail or answer one route for a moment.
_SPY = r"""
(function () {
  if (window.__wp) return true;
  var real = window.fetch.bind(window);
  var w = window.__wp = {snap: 0, stop: 0, hold: false, held: [], snapBody: null, snapStatus: 0,
                         snapFail: false, stopFail: false, stopStatus: 0, stopHang: false, errors: 0, events: []};
  window.addEventListener('error', function () { w.errors++; });
  window.addEventListener('unhandledrejection', function () { w.errors++; });
  if (window.ChatSync) window.ChatSync.listen(function (e) { if (e && e.type === 'work_changed') w.events.push(e); });
  function answer(status, body) {
    return Promise.resolve(new Response(body, {status: status, headers: {'Content-Type': 'application/json'}}));
  }
  window.fetch = function (url, opts) {
    var u = String((url && url.url) || url);
    if (u.indexOf('/api/work/snapshot') >= 0) {
      w.snap++;
      if (w.snapFail) return Promise.reject(new TypeError('Failed to fetch'));
      if (w.snapStatus) return answer(w.snapStatus, JSON.stringify({ok: false, error: 'x'}));
      if (w.snapBody !== null) return answer(200, w.snapBody);
      if (w.hold) return new Promise(function (res, rej) { w.held.push(function () { real(url, opts).then(res, rej); }); });
    }
    if (u.indexOf('/api/work/stop') >= 0) {
      w.stop++;
      if (w.stopFail) return Promise.reject(new TypeError('Failed to fetch'));
      if (w.stopStatus) return answer(w.stopStatus, JSON.stringify({ok: false, error: 'No background task.'}));
      if (w.stopHang) return new Promise(function (res, rej) {   // never settles unless aborted
        if (opts && opts.signal) opts.signal.addEventListener('abort', function () {
          rej(new DOMException('aborted', 'AbortError')); });
      });
    }
    return real(url, opts);
  };
  window.__wpRelease = function () { var h = w.held.splice(0); h.forEach(function (f) { f(); }); return h.length; };
  return true;
})()
"""


def _page(b, server, size=DESKTOP):
    if b.__dict__.get("_wp_size") != size:
        harness.load_at(b, server.url, size, mobile=size[0] <= 600)
        b.wait_for("window.WorkPanel && window.WorkPanelModel && window.ChatSync"
                   " && typeof window.switchChat === 'function'"
                   " && document.getElementById('chat-history')", timeout=90)
        if size[0] <= 600:
            b.wait_for("window.PhoneShell && window.PhoneShell.isPhone()", timeout=45)
        b.__dict__["_wp_size"] = size
        b.eval(_SPY)
        _feed_ready(b, server)
    b.eval(_SPY)
    b.eval("Object.assign(window.__wp, {hold: false, snapBody: null, snapStatus: 0, snapFail: false,"
           " stopFail: false, stopStatus: 0, stopHang: false}); window.__wpFetchMs = 0; window.__wpRelease(); true")
    return b


def _feed_ready(b, server):
    """The page's event feed opens a moment after load (external-stream-handler.js):
    an event for a chat nobody has open is sent until the page hears one."""
    deadline = time.time() + 45
    while time.time() < deadline:
        _ctl(server, "event", chat="wp-feed-probe.json", payload={"what": "todos"})
        try:
            b.wait_for("window.__wp.events.length > 0", timeout=1.5)
            return
        except CdpError:
            continue
    raise AssertionError("the page never heard the server's events")


def _reload(b, server, size=DESKTOP):
    b.__dict__["_wp_size"] = None
    return _page(b, server, size)


def _chat(server, messages=None):
    return _ctl(server, "chat", name="wp-%s.json" % uuid.uuid4().hex[:10], messages=messages or [])


def _open(b, name):
    b.eval("window.switchChat(%s).then(function () { return true; })" % json.dumps(name))
    b.wait_for("window.currentChat === %s" % json.dumps(name), timeout=20)


def _todos(server, chat, items):
    _ctl(server, "todos", chat=chat, todos=items)


def _start(server, chat, code, command=None):
    return _ctl(server, "start", chat=chat, code=code, command=command or "py -c " + json.dumps(code))


def _items(n, status="pending"):
    return [{"id": "%s-%d" % (status, i), "content": "step %d" % i, "status": status} for i in range(n)]


def _shown(b):
    return b.eval("(function(){var p=document.getElementById('work-panel');"
                  "return !!p && !p.hidden && p.getBoundingClientRect().height > 0;})()")


def _q(b, selector, expr="n.textContent"):
    return b.eval("(function(){var n=document.querySelector(%s); return n ? (%s) : null;})()"
                  % (json.dumps(selector), expr))


def _row(task_id, inner="", host="#work-panel"):
    return '%s .wp-task[data-task-id="%s"] %s' % (host, task_id, inner)


def _wait_text(b, selector, words, timeout=20):
    b.wait_for("(function(){var n=document.querySelector(%s); return !!n && n.textContent === %s;})()"
               % (json.dumps(selector), json.dumps(words)), timeout=timeout)


def _wait_words(b, task_id, words, timeout=20, host="#work-panel"):
    _wait_text(b, _row(task_id, ".wp-state", host), words, timeout)


def _wait_running(b, task_id, host="#work-panel"):
    b.wait_for("(function(){var n=document.querySelector(%s); return !!n && /^Running for/.test(n.textContent);})()"
               % json.dumps(_row(task_id, ".wp-state", host)), timeout=20)


def _click(b, selector):
    b.eval("document.querySelector(%s).click(); true" % json.dumps(selector))


def _count(b, selector):
    return b.eval("document.querySelectorAll(%s).length" % json.dumps(selector))


def _wait_count(b, selector, n, timeout=20):
    b.wait_for("document.querySelectorAll(%s).length === %d" % (json.dumps(selector), n), timeout=timeout)


def _shot(b, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        b.screenshot(os.path.join(SHOTS, name + ".png"))


SLEEP = "import time; time.sleep(%d)"
TODO = "#work-panel .wp-todo"
TASK = "#work-panel .wp-task"
ERR_SHOWN = "#work-panel .wp-error:not([hidden])"


# ---------------------------------------------------------------------- the snapshot

def test_wp_empty_hidden(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _open(b, chat)
    b.wait_for("window.__wp.snap > 0", timeout=20)
    time.sleep(0.5)
    assert not _shown(b), "a chat with no to-dos and no tasks shows the panel"
    _todos(server, chat, _items(2))                     # live: the panel appears
    _wait_count(b, TODO, 2)
    assert _shown(b)
    _todos(server, chat, [])                            # and hides again when the list empties
    b.wait_for("document.getElementById('work-panel').hidden", timeout=20)


def test_wp_unknown_chat_hidden(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, _items(1))
    _open(b, chat)
    _wait_count(b, TODO, 1)
    # a chat the server does not know (404): hidden quietly, no error words
    b.eval("window.currentChat = 'wp-missing-chat.json'; document.dispatchEvent(new CustomEvent("
           "'hyperrelay:chat-changed', {detail: {chat: 'wp-missing-chat.json'}})); true")
    b.wait_for("document.getElementById('work-panel').hidden", timeout=20)
    assert _q(b, ERR_SHOWN) is None
    # no project open (503): hidden quietly too
    _open(b, chat)
    b.wait_for("!document.getElementById('work-panel').hidden", timeout=20)
    b.eval("window.__wp.snapStatus = 503; window.WorkPanel.refresh(); true")
    b.wait_for("document.getElementById('work-panel').hidden", timeout=20)
    assert _q(b, ERR_SHOWN) is None


def test_wp_snapshot_failed(server, browser):
    b = _page(browser, server)
    empty = _chat(server)
    b.eval("window.__wp.snapBody = '{\"ok\": true, \"todos\": \"x\"}'; true")
    _open(b, empty)
    b.wait_for("!!document.querySelector(%s)" % json.dumps(ERR_SHOWN), timeout=20)
    assert _shown(b)
    assert _q(b, "#work-panel .wp-error-text") == "Could not read this chat's work."
    b.eval("window.__wp.snapBody = null; true")
    _click(b, "#work-panel .wp-retry")
    b.wait_for("document.getElementById('work-panel').hidden", timeout=20)   # the truth: nothing
    # a failed refresh keeps the last good panel and says so
    chat = _chat(server)
    _todos(server, chat, _items(2))
    _open(b, chat)
    _wait_count(b, TODO, 2)
    b.eval("window.__wp.snapFail = true; true")
    _todos(server, chat, _items(3))
    b.wait_for("!!document.querySelector(%s)" % json.dumps(ERR_SHOWN), timeout=20)
    assert _q(b, "#work-panel .wp-error-text") == "Could not refresh this chat's work."
    assert _count(b, TODO) == 2
    b.eval("window.__wp.snapFail = false; true")
    _click(b, "#work-panel .wp-retry")
    _wait_count(b, TODO, 3)
    assert _q(b, ERR_SHOWN) is None
    assert b.eval("window.__wp.errors") == 0


def test_wp_many_items(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, _items(30) + _items(10, "completed"))
    tids = [_start(server, chat, SLEEP % 25) for _ in range(3)]
    _open(b, chat)
    _wait_count(b, TODO, 40)
    _wait_count(b, TASK, 3)
    for tid in tids:
        _wait_running(b, tid)
    assert _q(b, "#work-panel .wp-summary") == "10 of 40 to-dos done, 3 running"
    assert b.eval("(function(){var n=document.querySelector('#work-panel .wp-body');"
                  "return n.scrollHeight > n.clientHeight + 10;})()"), "many items do not scroll inside the panel"
    # never over the chat or the composer: siblings in the column, no overlap
    panel, hist, comp = (_rect(b, s) for s in ("#work-panel", "#chat-history", ".composer"))
    assert panel["top"] >= hist["bottom"] - 1 and panel["bottom"] <= comp["top"] + 1, (panel, hist, comp)
    assert panel["height"] <= DESKTOP[1] * 0.45, panel
    assert hist["height"] >= 200, "the panel squeezed the chat away: %s" % hist
    _shot(b, "desktop-open")


def test_wp_reload_restores(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, [{"id": "1", "content": "write the parser", "status": "in_progress"}])
    tid = _start(server, chat, SLEEP % 25)
    _open(b, chat)
    _wait_running(b, tid)
    # shut it: one line with the counts, the choice kept by this browser
    _click(b, "#work-panel .wp-head")
    b.wait_for("document.getElementById('work-panel').dataset.open === '0'", timeout=10)
    assert _q(b, "#work-panel .wp-body", "getComputedStyle(n).display") == "none"
    assert _q(b, "#work-panel .wp-head", "n.getAttribute('aria-expanded')") == "false"
    assert _q(b, "#work-panel .wp-summary") == "0 of 1 to-dos done, 1 running"
    _shot(b, "desktop-shut")
    b = _reload(b, server)
    _open(b, chat)
    _wait_count(b, TASK, 1)
    assert _q(b, "#work-panel", "n.dataset.open") == "0", "the shut choice was not kept"
    _click(b, "#work-panel .wp-head")
    b.wait_for("document.getElementById('work-panel').dataset.open === '1'", timeout=10)
    assert _q(b, "#work-panel .wp-todo .wp-todo-text") == "write the parser"
    assert _q(b, TODO, "n.dataset.status") == "in_progress"
    _wait_running(b, tid)


def test_wp_two_devices_live(server, browser, browser2):
    one = _page(browser, server)
    two = _page(browser2, server)
    chat = _chat(server)
    _open(one, chat)
    _open(two, chat)
    _todos(server, chat, _items(3))
    for b in (one, two):
        _wait_count(b, TODO, 3)
    tid = _start(server, chat, SLEEP % 25)
    for b in (one, two):
        _wait_running(b, tid)


# ---------------------------------------------------------------------- work_changed

def _settled(b, chat, todos):
    _open(b, chat)
    _wait_count(b, TODO, todos)
    time.sleep(0.8)
    return b.eval("window.__wp.snap")


def test_wp_other_chat_ignored(server, browser):
    b = _page(browser, server)
    chat, other = _chat(server), _chat(server)
    _todos(server, chat, _items(1))
    before = _settled(b, chat, 1)
    _ctl(server, "event", chat=other, payload={"what": "todos"})
    time.sleep(1.2)
    assert b.eval("window.__wp.snap") == before, "an event for another chat refetched this one"
    _ctl(server, "event", chat=chat, payload={"what": "todos"})          # the positive control
    b.wait_for("window.__wp.snap === %d" % (before + 1), timeout=10)


def test_wp_bad_event_refetch(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, _items(1))
    before = _settled(b, chat, 1)
    _ctl(server, "event", chat=chat, payload={"what": 42, "junk": [1, {"x": None}]})
    b.wait_for("window.__wp.snap === %d" % (before + 1), timeout=10)
    time.sleep(0.5)
    # no payload at all, handed straight to chat sync: no throw, a refetch
    b.eval("window.ChatSync.applyEvent({chat_id: window.currentChat, type: 'work_changed',"
           " seq: 0, payload: null}); true")
    b.wait_for("window.__wp.snap === %d" % (before + 2), timeout=10)
    assert b.eval("window.__wp.errors") == 0


def test_wp_event_burst_one_fetch(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, _items(1))
    before = _settled(b, chat, 1)
    _ctl(server, "event", chat=chat, payload={"what": "todos"}, times=10)
    b.wait_for("window.__wp.snap > %d" % before, timeout=10)
    time.sleep(1.5)
    assert b.eval("window.__wp.snap") == before + 1, "a burst of 10 events made more than one fetch"
    # the same event again (a replay after a reconnect): the same truth, no second read
    b.eval("var e = window.__wp.events[window.__wp.events.length - 1];"
           " window.ChatSync.applyEvent(Object.assign({}, e)); true")
    time.sleep(1.0)
    assert b.eval("window.__wp.snap") == before + 1
    assert _count(b, TODO) == 1


def test_wp_event_during_fetch(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    _todos(server, chat, _items(1))
    before = _settled(b, chat, 1)
    b.eval("window.__wp.hold = true; true")
    _todos(server, chat, _items(2))                     # fetch 1 starts and is held
    b.wait_for("window.__wp.held.length === 1", timeout=10)
    _todos(server, chat, _items(4))                     # an event during that fetch
    time.sleep(1.0)
    assert b.eval("window.__wp.snap") == before + 1, "a second fetch started while one was running"
    b.eval("window.__wp.hold = false; window.__wpRelease(); true")
    b.wait_for("window.__wp.snap === %d" % (before + 2), timeout=10)   # exactly one more
    _wait_count(b, TODO, 4, timeout=10)
    time.sleep(1.0)
    assert b.eval("window.__wp.snap") == before + 2


# ---------------------------------------------------------------------- Stop

def test_wp_stop_double_tap(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    tid = _start(server, chat, SLEEP % 30)
    _open(b, chat)
    _wait_running(b, tid)
    before = b.eval("window.__wp.stop")
    # two taps on the button as it is drawn after each (the first redraws it as Stopping...)
    stopping = b.eval("(function(){var q=%s; document.querySelector(q).click();"
                      " var s=document.querySelector(q); var seen=[s.textContent, s.getAttribute('aria-disabled')];"
                      " s.click(); return seen;})()" % json.dumps(_row(tid, ".wp-stop")))
    assert stopping == ["Stopping...", "true"], stopping
    _wait_words(b, tid, "Stopped by you")
    _shot(b, "desktop-stop-pressed")
    assert b.eval("window.__wp.stop") == before + 1, "a double tap sent two Stops"
    assert _q(b, _row(tid, ".wp-stop")) is None, "an ended task still offers Stop"


def test_wp_stop_gone(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    tid = _start(server, chat, SLEEP % 30)
    _open(b, chat)
    _wait_running(b, tid)
    # the task is gone (404): said, and the panel reads the truth again
    b.eval("window.__wp.stopStatus = 404; true")
    before = b.eval("window.__wp.snap")
    _click(b, _row(tid, ".wp-stop"))
    _wait_text(b, _row(tid, ".wp-note"), "This task is gone.", timeout=10)
    b.wait_for("window.__wp.snap > %d" % before, timeout=10)
    b.eval("window.__wp.stopStatus = 0; true")
    # a task that ended while the page still showed it running
    quick = _start(server, chat, SLEEP % 1)
    _wait_running(b, quick)
    b.eval("window.__wp.hold = true; true")
    time.sleep(3.0)
    _click(b, _row(quick, ".wp-stop"))
    _wait_text(b, _row(quick, ".wp-note"), "Already ended", timeout=15)
    b.eval("window.__wp.hold = false; window.__wpRelease(); true")
    _wait_words(b, quick, "Ended (exit 0)")
    _ctl(server, "stop", task_id=tid, by="ai")
    _wait_words(b, tid, "Stopped by the AI")


def test_wp_stop_two_devices(server, browser, browser2):
    one = _page(browser, server)
    two = _page(browser2, server)
    chat = _chat(server)
    tid = _start(server, chat, SLEEP % 30)
    for b in (one, two):
        _open(b, chat)
        _wait_running(b, tid)
    one.eval("document.querySelector(%s).click(); true" % json.dumps(_row(tid, ".wp-stop")))
    two.eval("document.querySelector(%s).click(); true" % json.dumps(_row(tid, ".wp-stop")))
    for b in (one, two):
        _wait_words(b, tid, "Stopped by you")
    notes = [b.eval("(function(){var n=document.querySelector(%s); return n ? n.textContent : '';})()"
                    % json.dumps(_row(tid, ".wp-note"))) for b in (one, two)]
    assert sorted(notes) == ["", "Already stopped"], notes


def test_wp_stop_failed(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    tid = _start(server, chat, SLEEP % 30)
    _open(b, chat)
    _wait_running(b, tid)
    b.eval("window.__wp.stopFail = true; true")
    _click(b, _row(tid, ".wp-stop"))
    _wait_text(b, _row(tid, ".wp-note"), "Could not stop it. Try again.", timeout=10)
    assert _q(b, _row(tid, ".wp-stop"), "[n.textContent, n.getAttribute('aria-disabled')]") == ["Stop", None]
    assert _q(b, "#work-panel .wp-live") == "Could not stop it. Try again."
    b.eval("window.__wp.stopFail = false; true")
    _click(b, _row(tid, ".wp-stop"))
    _wait_words(b, tid, "Stopped by you")
    assert _q(b, _row(tid, ".wp-note")) in ("", None)


def test_wp_stop_that_never_answers_gives_the_button_back(server, browser):
    # cq review fold: a Stop that never settles must not leave "Stopping..." forever
    b = _page(browser, server)
    chat = _chat(server)
    tid = _start(server, chat, SLEEP % 30)
    _open(b, chat)
    _wait_running(b, tid)
    b.eval("window.__wpFetchMs = 800; window.__wp.stopHang = true; true")
    _click(b, _row(tid, ".wp-stop"))
    _wait_text(b, _row(tid, ".wp-note"), "Could not stop it. Try again.", timeout=10)
    assert _q(b, _row(tid, ".wp-stop"), "[n.textContent, n.getAttribute('aria-disabled')]") == ["Stop", None]
    b.eval("window.__wp.stopHang = false; window.__wpFetchMs = 0; true")
    _click(b, _row(tid, ".wp-stop"))
    _wait_words(b, tid, "Stopped by you")


# ---------------------------------------------------------------------- output and commands

def test_wp_output_as_text(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    code = ("import sys, time; sys.stdout.write('<img src=x onerror=\"window.__xss=1\">\\n'"
            " + chr(27) + '[31mred' + chr(27) + '[0m\\n'); sys.stdout.flush(); time.sleep(30)")
    tid = _start(server, chat, code)
    silent = _start(server, chat, SLEEP % 30)
    flood = _start(server, chat, "import sys\nfor i in range(2200): sys.stdout.write('x' * 999 + '\\n')")
    _open(b, chat)
    _wait_running(b, tid)
    _click(b, _row(tid, ".wp-task-toggle"))
    b.wait_for("(function(){var n=document.querySelector(%s); return !!n && /red/.test(n.textContent);})()"
               % json.dumps(_row(tid, ".wp-lines")), timeout=20)
    lines = _q(b, _row(tid, ".wp-lines"))
    assert lines == '<img src=x onerror="window.__xss=1">\nred', repr(lines)
    assert _q(b, _row(tid, ".wp-lines"), "n.children.length") == 0, "output was drawn as HTML"
    assert b.eval("window.__xss === undefined")
    _shot(b, "desktop-running-expanded")
    _click(b, _row(silent, ".wp-task-toggle"))
    _wait_text(b, _row(silent, ".wp-empty-out"), "No output yet", timeout=10)
    _wait_words(b, flood, "Ended (exit 0)", timeout=40)
    _click(b, _row(flood, ".wp-task-toggle"))
    b.wait_for("!!document.querySelector(%s)" % json.dumps(_row(flood, ".wp-drop")), timeout=10)
    drop = _q(b, _row(flood, ".wp-drop"))
    assert re.fullmatch(r"\d+ KB not kept|\d+(\.\d)? MB not kept", drop), drop


def test_wp_long_command(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    long_cmd = "py -m http.server 8000 --bind 127.0.0.1 " + " ".join("--opt-%d=value" % i for i in range(16))
    tid = _start(server, chat, SLEEP % 25, command=long_cmd)
    _open(b, chat)
    _wait_running(b, tid)
    short = _q(b, _row(tid, ".wp-cmd"))
    assert short.endswith("...") and len(short) < len(long_cmd), short
    # the row never runs past the panel: the command gives way, the words and Stop stay whole
    panel = _rect(b, "#work-panel")
    for part in (".wp-state", ".wp-stop"):
        r = _rect(b, _row(tid, part))
        assert r["right"] <= panel["right"] + 1 and r["width"] > 0, (part, r, panel)
    assert _q(b, _row(tid, ".wp-state"), "n.scrollWidth <= n.clientWidth + 1")
    _click(b, _row(tid, ".wp-task-toggle"))
    _wait_text(b, _row(tid, ".wp-cmd-full"), long_cmd, timeout=10)
    assert _q(b, _row(tid, ".wp-task-toggle"), "n.getAttribute('aria-expanded')") == "true"
    _click(b, _row(tid, ".wp-task-toggle"))                # and shut again
    b.wait_for("!document.querySelector(%s)" % json.dumps(_row(tid, ".wp-cmd-full")), timeout=10)


def test_wp_state_words_on_page(server, browser):
    b = _page(browser, server)
    chat = _chat(server)
    bad = _start(server, chat, "import sys; sys.exit(3)")
    _open(b, chat)
    _wait_words(b, bad, "Ended (exit 3)")
    assert _q(b, _row(bad, ".wp-stop")) is None
    assert _q(b, "#work-panel .wp-summary") == "1 task ended"


# ---------------------------------------------------------------------- the phone

def _rect(b, selector):
    raw = b.eval("(function(){var n=document.querySelector(%s);"
                 "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()" % json.dumps(selector))
    return json.loads(raw) if raw else None


SHEET = "#wp-sheet"


def test_wp_phone_layout(server, browser):
    b = _page(browser, server, PHONE)
    chat = _chat(server)
    _todos(server, chat, _items(25) + _items(5, "completed"))
    tid = _start(server, chat, SLEEP % 25, command="npm run dev -- --port 5173 --host 0.0.0.0 --strictPort")
    _open(b, chat)
    b.wait_for("!document.getElementById('work-panel').hidden", timeout=20)
    chip = _rect(b, "#work-panel .wp-head")
    assert chip and chip["height"] >= 44 and chip["width"] >= 44, chip
    assert _q(b, "#work-panel .wp-body", "getComputedStyle(n).display") == "none", \
        "the phone draws the panel's list over the chat instead of a sheet"
    assert b.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    _shot(b, "phone-shut")
    _click(b, "#work-panel .wp-head")
    b.wait_for("(function(){var s=document.getElementById('wp-sheet'); return !!s && !s.hidden;})()", timeout=10)
    assert _q(b, SHEET + " .wp-sheet-title") == "Work in this chat"
    assert _q(b, SHEET, "n.getAttribute('role')") == "dialog"
    assert _count(b, SHEET + " .wp-sheet-close") == 1
    close = _rect(b, SHEET + " .wp-sheet-close")
    assert close["height"] >= 44 and close["width"] >= 44, close
    _wait_count(b, SHEET + " .wp-todo", 30, timeout=10)
    _wait_running(b, tid, host=SHEET)
    for part in (".wp-stop", ".wp-task-toggle"):
        r = _rect(b, _row(tid, part, SHEET))
        assert r["height"] >= 44 and r["width"] >= 44, (part, r)
    assert b.eval("(function(){var n=document.querySelector('#wp-sheet .wp-body');"
                  "return n.scrollHeight > n.clientHeight + 10;})()"), "the sheet's list does not scroll inside it"
    assert b.eval("document.documentElement.scrollWidth <= window.innerWidth + 1"), "the page scrolls sideways"
    sheet = _rect(b, SHEET)
    assert sheet["right"] <= PHONE[0] + 1 and sheet["left"] >= -1, sheet
    _shot(b, "phone-open")
    _click(b, _row(tid, ".wp-task-toggle", SHEET))
    b.wait_for("!!document.querySelector(%s)" % json.dumps(_row(tid, ".wp-cmd-full", SHEET)), timeout=10)
    # a person taps a row they can see: bring it into view the way their scroll would
    b.eval("document.querySelector(%s).scrollIntoView({block: 'start'}); true" % json.dumps(_row(tid, "", SHEET)))
    _shot(b, "phone-running-expanded")
    _click(b, _row(tid, ".wp-stop", SHEET))
    _wait_words(b, tid, "Stopped by you", host=SHEET)
    _shot(b, "phone-stop-pressed")
    _click(b, SHEET + " .wp-sheet-close")
    b.wait_for("document.getElementById('wp-sheet').hidden", timeout=10)
    assert b.eval("document.activeElement === document.querySelector('#work-panel .wp-head')"), \
        "closing the sheet lost the person's place"
    # Escape closes it too
    _click(b, "#work-panel .wp-head")
    b.wait_for("!document.getElementById('wp-sheet').hidden", timeout=10)
    b.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); true")
    b.wait_for("document.getElementById('wp-sheet').hidden", timeout=10)
    # the keyboard up, the panel shut: the box the person types in stays on screen
    b.eval("(function(){Object.defineProperty(window,'visualViewport',{configurable:true,"
           "value:{height: window.innerHeight - 300, offsetTop: 0, scale: 1,"
           "addEventListener:function(){},removeEventListener:function(){}}});"
           "window.PhoneShell.__syncKeyboardInset(); return true;})()")
    b.__dict__["_wp_size"] = None      # the faked keyboard goes with the next fresh load
    b.wait_for("parseFloat(getComputedStyle(document.querySelector('.composer')).paddingBottom) >= 300",
               timeout=10)
    time.sleep(0.3)
    box = _rect(b, "#prompt-input")
    chip = _rect(b, "#work-panel .wp-head")
    assert box["top"] >= 0 and box["bottom"] <= PHONE[1] - 300 + 2, box
    assert chip["bottom"] <= box["top"] + 1, "the chip covers the composer: %s %s" % (chip, box)


# ---------------------------------------------------------------------- the note-split join

def _turns(b):
    return b.eval("Array.from(document.querySelectorAll('#chat-history .chat-turn')).map(function(n){"
                  "return [n.dataset.role, n.querySelector('.msg-body').textContent.replace(/\\s+/g,' ').trim()];})")


def _wait_turns(b, n):
    _wait_count(b, "#chat-history .chat-turn", n)
    time.sleep(0.5)
    return _turns(b)


def _ai(mid, text, **over):
    entry = {"id": mid, "role": "assistant", "sender": "Claude", "author": "Claude", "agent_id": "claude",
             "content": [{"type": "text", "text": text}], "completed": True, "turn_id": 2}
    entry.update(over)
    return entry


def _you(mid, text, **over):
    entry = {"id": mid, "sender": "User", "message": text, "turn_id": 1}
    entry.update(over)
    return entry


_NOTE = {"id": "note1", "role": "ide_event", "ide_event_type": "model_note", "note_ids": ["x"],
         "text": "[HyperRelay -- IDE event]: the task ended"}


def test_wp_note_split_joined(server, browser):
    b = _page(browser, server)
    chat = _chat(server, [_you("u1", "start the server"),
                          _ai("a1", "Starting it now.", continued_in="a2"), _NOTE,
                          _ai("a2", "It is up on port 8000.")])
    _open(b, chat)
    turns = _wait_turns(b, 2)
    assert turns[1][0] == "assistant"
    assert "Starting it now." in turns[1][1] and "It is up on port 8000." in turns[1][1], turns
    assert turns[1][1].index("Starting") < turns[1][1].index("It is up"), turns
    assert _q(b, "#chat-history .chat-turn[data-role='assistant']", "n.dataset.msgId") == "a2"


def test_wp_steer_split_kept(server, browser):
    b = _page(browser, server)
    chat = _chat(server, [_you("u1", "start the server"),
                          _ai("a1", "Starting it now.", continued_in="a2"),
                          _you("u2", "use port 9000", steer=True),
                          _ai("a2", "Moved to port 9000.")])
    _open(b, chat)
    turns = _wait_turns(b, 4)
    assert [t[0] for t in turns] == ["user", "assistant", "user", "assistant"], turns


def test_wp_two_answers_kept(server, browser):
    b = _page(browser, server)
    chat = _chat(server, [_you("u1", "hello"), _ai("a1", "First answer.", continued_in="a2"), _NOTE,
                          _ai("a2", "Second answer.", sender="Gemini", author="Gemini", agent_id="gemini")])
    _open(b, chat)
    turns = _wait_turns(b, 3)
    assert [t[0] for t in turns] == ["user", "assistant", "assistant"], turns


def test_wp_old_chat_unchanged(server, browser):
    b = _page(browser, server)
    chat = _chat(server, [_you("u1", "start the server"), _ai("a1", "Starting it now."), _NOTE,
                          _ai("a2", "It is up on port 8000.")])
    _open(b, chat)
    turns = _wait_turns(b, 3)
    assert [t[0] for t in turns] == ["user", "assistant", "assistant"], turns
