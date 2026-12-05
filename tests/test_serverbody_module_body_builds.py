"""THE MODULE BODY BUILDS. ``main()`` STARTS.  Both polarities (ADR-126).

``serverport`` (2026-09-16) put a ``__main__`` guard on ``server.py``, so
reading the file stopped BINDING.  It did not stop the file doing the work:
a reader still ran every engine import, started the outbound-stats thread and
the chat-history recovery scan, started the skill watcher, ran MCP auto-start
-- **and evaluated ``USER_DATA_PATH = os.getcwd()`` in the module body, so it
created ``relay/`` and ``.pinpals/`` in whatever directory it was standing
in.**  Measured on the night of 2026-09-16, in a fresh empty directory:
**8.00 s, two threads, two directories created.**  Run from the human's own
checkout, a tool that merely READ this file wrote into their own ``relay/``.

This file keeps both halves of the fix honest, and it is deliberately
symmetrical -- one of these two is much worse to break than the other:

* POLARITY 1 -- READING IT IS FREE.  Loaded by path, in a process whose CWD is
  a fresh empty directory: it must return in well under a second, start no
  thread, and leave that directory EMPTY.
* POLARITY 2 -- **STARTING IT STILL WORKS.**  A real child process on an
  ephemeral port, a real request, a real response.  An IDE that will not start
  is a far worse defect than eight seconds of import cost, so this is the one
  that outranks.
* THE CONTROL.  The same reader against the same file with the build call put
  BACK into the module body.  It must be slow, thread-starting and littering
  -- otherwise polarity 1 is measuring the weather rather than the change.

>>> PORT 8080 IS NEVER USED HERE. Every port is one the OS handed out seconds
    earlier, and the human's IDE is never touched. <<<
"""
import ast
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PY = REPO_ROOT / "server.py"

#: The bar the plan set for reading the file: "well under a second".
QUIET_BUDGET_SECS = 1.0

#: How long a reader is given before it is called hung.  Generous: the CONTROL
#: is supposed to take seconds, and this machine is often busy.
READ_LIMIT_SECS = 180.0

#: How long the real server is given to bind and answer.
START_LIMIT_SECS = 180.0

#: The line the control mutates, written once here so it mutates the REAL text.
GUARD_LINE = 'if __name__ == "__main__":'

#: What a reader does.  Loads server.py BY PATH -- ``import server`` resolves
#: the *package* ``server/`` and has never loaded this file at all -- under a
#: module name that is not ``__main__``, and reports what the load cost.
READER_SOURCE = r'''
import json, os, pathlib, re, sys, threading, time, types, webbrowser
repo, port, mode, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
sys.path.insert(0, repo)
# server.py opens a browser 1.5s after it binds. A suite that popped browser
# windows would be trash; nothing on the path under test is touched by this.
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
before_threads = {t.name for t in threading.enumerate()}
src = pathlib.Path(repo, "server.py").read_text(encoding="utf-8", errors="replace")
if mode == "mutant":
    # THE CONTROL: the runtime build put BACK into the module body, right
    # above the guard -- which is where this work used to happen.
    #
    # ANCHORED AT COLUMN 0. The same text appears inside main()'s own
    # docstring, and an unanchored replace edits that prose instead: a control
    # that goes green because it changed nothing at all.
    src, hits = re.subn(r"(?m)^" + re.escape(GUARD), "_build_runtime()\n" + GUARD,
                        src, count=1)
    assert hits == 1, "the control could not find the guard, so it proves nothing"
    assert re.search(r"(?m)^_build_runtime\(\)$", src), \
        "the control's edit did not land at module level, so it proves nothing"
sys.argv = ["server.py", "--host", "127.0.0.1", "--port", port]
mod = types.ModuleType("server_read_not_launched")
mod.__file__ = str(pathlib.Path(repo, "server.py"))
started = time.time()
failure = ""
try:
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
except BaseException as exc:            # a reader must not be killed by a read
    failure = "%s: %s" % (type(exc).__name__, exc)
elapsed = time.time() - started
pathlib.Path(out).write_text(json.dumps({
    "elapsed": elapsed,
    "threads": sorted({t.name for t in threading.enumerate()} - before_threads),
    "cwd_entries": sorted(os.listdir(os.getcwd())),
    "failure": failure,
}), encoding="ascii")
'''


def _free_port():
    """A port the OS has just handed out. Never 8080, and asserted so."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert port != 8080, "the OS handed out the IDE's own port; refusing to use it"
    return port


def _stop(proc):
    """Stop the child BY THE PID WE STARTED. Never by image name: this machine
    runs the human's own IDE and the loop that started this suite."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)


# --------------------------------------------------------------------------
# POLARITY 1 + THE CONTROL.  Both readers are started together, so the file
# costs one wait rather than two.
# --------------------------------------------------------------------------
@pytest.fixture(scope="module")
def readings(tmp_path_factory):
    work = tmp_path_factory.mktemp("serverbody")
    reader_py = work / "reader.py"
    reader_py.write_text("GUARD = %r\n" % GUARD_LINE + READER_SOURCE, encoding="ascii")

    started = {}
    for name, mode in (("quiet", "asis"), ("mutant", "mutant")):
        # THE EMPTY ROOM: the reader's working directory, and the whole point.
        # USER_DATA_PATH was os.getcwd(), so this is where the damage landed.
        room = work / ("room-%s" % name)
        room.mkdir()
        assert not os.listdir(room), "the room must start EMPTY or it measures nothing"
        out = work / ("%s.json" % name)
        log = open(work / ("%s.log" % name), "wb")
        proc = subprocess.Popen(
            [sys.executable, str(reader_py), str(REPO_ROOT), str(_free_port()),
             mode, str(out)],
            cwd=str(room), stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        started[name] = {"proc": proc, "out": out, "log": log, "room": room,
                         "logpath": work / ("%s.log" % name)}

    deadline = time.time() + READ_LIMIT_SECS
    try:
        while time.time() < deadline and any(
                c["proc"].poll() is None for c in started.values()):
            time.sleep(0.25)
    finally:
        for case in started.values():
            _stop(case["proc"])
            case["log"].close()

    out = {}
    for name, case in started.items():
        if case["out"].exists():
            out[name] = json.loads(case["out"].read_text(encoding="ascii"))
        else:
            out[name] = {
                "elapsed": None, "threads": ["<the reader never came back>"],
                "cwd_entries": sorted(os.listdir(case["room"])),
                "failure": case["logpath"].read_bytes().decode("utf-8", "replace")[-2000:],
            }
    return out


def test_reading_server_py_returns_in_well_under_a_second(readings):
    """8.00s on 2026-09-16, before the build moved behind the entry point."""
    quiet = readings["quiet"]
    assert quiet["failure"] == "", (
        "reading server.py raised. A reader is not a launcher and must not be "
        "punished for reading:\n%s" % quiet["failure"]
    )
    assert quiet["elapsed"] is not None, "reading server.py never returned"
    assert quiet["elapsed"] < QUIET_BUDGET_SECS, (
        "reading server.py took %.2fs. The module body is doing work again -- "
        "it may only DEFINE things; main() starts them."
        % quiet["elapsed"]
    )


def test_reading_server_py_starts_no_thread(readings):
    """It used to start two: the stats persist loop and the boot recovery scan."""
    assert readings["quiet"]["threads"] == [], (
        "reading server.py started %r. Nothing may run until main() is called."
        % (readings["quiet"]["threads"],)
    )


def test_reading_server_py_writes_nothing_into_the_directory_it_stands_in(readings):
    """THE HAZARD A READER ACTUALLY SUFFERED.

    ``USER_DATA_PATH = os.getcwd()`` in the module body meant the provisioning
    ran against whatever directory the reader happened to be in. In a worktree
    that is litter; run from the human's own checkout it is their ``relay/``.
    """
    assert readings["quiet"]["cwd_entries"] == [], (
        "reading server.py created %r in the directory it was standing in. "
        "USER_DATA_PATH is being resolved at import again."
        % (readings["quiet"]["cwd_entries"],)
    )


def test_the_control_with_the_build_in_the_module_body_is_slow_noisy_and_littering(readings):
    """THE CONTROL (ADR-126).

    The same reader, the same file, one line different: ``_build_runtime()``
    back at module level. If this went green too, the three tests above would
    be measuring the machine rather than the change.
    """
    mutant = readings["mutant"]
    assert mutant["elapsed"] is None or mutant["elapsed"] > QUIET_BUDGET_SECS, (
        "with the build back in the module body the read still took only %.2fs "
        "-- so the tests above are not measuring the build" % mutant["elapsed"]
    )
    assert mutant["threads"], (
        "with the build back in the module body NO thread started, so the "
        "thread test above proves nothing"
    )
    assert mutant["cwd_entries"], (
        "with the build back in the module body NOTHING was written, so the "
        "empty-directory test above proves nothing"
    )


# --------------------------------------------------------------------------
# POLARITY 2 -- THE ONE THAT OUTRANKS: it still starts, and it still serves.
# --------------------------------------------------------------------------
@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    """The real server.py, as a real child, on a port the OS just handed out."""
    work = tmp_path_factory.mktemp("serverbody-live")
    port = _free_port()
    logpath = work / "server.log"
    log = open(logpath, "wb")
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(REPO_ROOT), stdout=log, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    served = ""
    deadline = time.time() + START_LIMIT_SECS
    try:
        while time.time() < deadline and proc.poll() is None:
            sock = socket.socket()
            sock.settimeout(1.5)
            try:
                sock.connect(("127.0.0.1", port))
            except OSError:
                sock.close()
                time.sleep(0.5)
                continue
            try:
                sock.sendall((
                    "GET /api/config HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                    "Connection: close\r\n\r\n" % port).encode("ascii"))
                chunks = []
                while True:
                    block = sock.recv(65536)
                    if not block:
                        break
                    chunks.append(block)
                served = b"".join(chunks).decode("utf-8", "replace")
            finally:
                sock.close()
            break
        yield {"port": port, "served": served,
               "output": logpath.read_text(encoding="utf-8", errors="replace")}
    finally:
        _stop(proc)
        log.close()


def test_the_server_still_starts_and_serves(live_server):
    """POLARITY 2, AND IT OUTRANKS EVERYTHING ABOVE.

    The human cannot restart their IDE to find out. Moving the startup behind
    an entry point is worth nothing if the entry point does not start it.
    """
    served = live_server["served"]
    assert served.startswith(("HTTP/1.0 200", "HTTP/1.1 200")), (
        "server.py did not serve on port %d. Its own output was:\n%s"
        % (live_server["port"], live_server["output"][-3000:])
    )
    assert json.loads(served.split("\r\n\r\n", 1)[1]), (
        "the server answered /api/config with something that is not JSON"
    )
    assert ":%d" % live_server["port"] in live_server["output"], (
        "the server never named the port it bound, so nobody is told where it is"
    )


# --------------------------------------------------------------------------
# The cheap reads.  These fail at the edit rather than seconds into a child.
# --------------------------------------------------------------------------
def _server_py_ast():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8", errors="replace"))


#: What the module body is still allowed to CALL while it defines things:
#: in-memory containers and one pure path helper. Anything else is the world.
PURE_AT_IMPORT = {"get_asset_path", "Lock", "deque", "defaultdict"}


def test_the_module_body_calls_nothing_that_touches_the_world():
    """Named enforcer for the rule, read straight off the file.

    A new ``foo()`` at module level is exactly how this regresses, and it
    regresses silently: the file still imports, it just costs the reader
    again. This names the offender and its line.
    """
    offenders = []
    for stmt in _server_py_ast().body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        # The ``__main__`` guard is the entry point, not a side effect: it is
        # the one place in the module body allowed to call something, and it
        # only runs for a launcher. test_main_builds_the_runtime_before_it_binds
        # is what keeps its contents honest.
        if (isinstance(stmt, ast.If)
                and isinstance(stmt.test, ast.Compare)
                and isinstance(stmt.test.left, ast.Name)
                and stmt.test.left.id == "__name__"):
            continue
        for node in ast.walk(stmt):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in PURE_AT_IMPORT:
                offenders.append((name, node.lineno))
    assert offenders == [], (
        "server.py's module body calls %s. The module body BUILDS -- it may "
        "define things and construct in-memory objects, and nothing else. "
        "Move it into _build_runtime()."
        % ", ".join("%s() at line %d" % (n, l) for n, l in offenders)
    )


def test_main_builds_the_runtime_before_it_binds():
    """The other half: the work must still HAPPEN, and happen before the bind.

    Deleting the ``_build_runtime()`` call would make every test above green
    and the IDE dead.
    """
    tree = _server_py_ast()
    mains = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "main"]
    assert len(mains) == 1, "expected one main() in server.py, found %d" % len(mains)

    builds = [n.lineno for n in ast.walk(mains[0])
              if isinstance(n, ast.Call)
              and getattr(n.func, "id", None) == "_build_runtime"]
    binds = [n.lineno for n in ast.walk(mains[0])
             if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "ThreadingHTTPServer"]
    assert len(builds) == 1, (
        "main() calls _build_runtime() %d times. Once, or the IDE starts "
        "without its engines." % len(builds)
    )
    assert len(binds) == 1, "expected one bind site in main(), found %d" % len(binds)
    assert builds[0] < binds[0], (
        "main() binds the socket at line %d BEFORE it builds the runtime at "
        "line %d -- it would serve requests against names that do not exist yet"
        % (binds[0], builds[0])
    )

    defined = [n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "_build_runtime"]
    assert len(defined) == 1, (
        "expected exactly one _build_runtime() definition, found %d" % len(defined)
    )


def test_the_runtime_declares_what_it_adds_to_the_module():
    """The ``global`` statement is the inventory a reader is promised.

    Every name ``_build_runtime()`` publishes has to be declared there, or it
    becomes a local and the handler that reads it dies at request time rather
    than at startup -- the worst place to find out.
    """
    tree = _server_py_ast()
    build = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "_build_runtime"][0]

    # The build is a short list of named steps (sec-9: a function is ~120
    # lines), so the declarations live in the steps. Collect them from
    # _build_runtime and from every module-level function it calls.
    steps = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    called = {getattr(n.func, "id", None) for n in ast.walk(build)
              if isinstance(n, ast.Call)}
    declared = {}
    for name in ["_build_runtime"] + sorted(called & set(steps)):
        for node in ast.walk(steps[name]):
            if isinstance(node, ast.Global):
                for published in node.names:
                    declared[published] = name

    # The names other code in this file reads off the module at runtime.
    for required in ("PORT", "BIND_HOST", "PHONE_GATE", "PHONE_MODE", "RELAY_DIR",
                     "USER_DATA_PATH", "session_memory", "RAG_AVAILABLE",
                     "FileLockManager", "create_route_handler"):
        assert required in declared, (
            "nothing in the startup declares %r global, so it is built as a "
            "local and everything that reads %r off this module fails later, "
            "at request time -- the worst place to find out. Declared: %r"
            % (required, required, sorted(declared))
        )
