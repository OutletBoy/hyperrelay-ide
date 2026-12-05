"""fastboot -- the launchers start the IDE as fast as it can start.

The LA, 2026-09-22: "make the start up bat quicker, quick as posible."
Measured before this slice (handback: docs/superpowers/handbacks/
2026-09-22-fastboot.md), a warm start spent, on top of loading the IDE itself:

* 5.0 s in ``timeout /t 5`` in the phone launcher;
* 1.5 s in server.py's ``Timer(1.5, open_browser)``, after the socket was
  already listening;
* ~1.0 s in the stop helper's ``Get-NetTCPConnection`` when nothing held the
  port (PowerShell alone is ~0.3 s);
* 0.5 s per auto-start MCP server, and ~0.9 s importing the music engine,
  all BEFORE the IDE listened.

Each test below fails if one of those comes back. Test names carry
``launcher`` or ``background_services`` so the slice's check line selects
them. The live test starts the real server.py on a port this PC picks --
never 8080 -- and stops it by its own PID tree.
"""
import ast
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = REPO_ROOT / "server.py"
LOCAL_LAUNCHER = REPO_ROOT / "restart_server.bat"
EXPOSED_LAUNCHER = REPO_ROOT / "Start_IDE_For_Phone_EXPOSED.bat"
STOP_HELPER = REPO_ROOT / "tools" / "ide-restart" / "stop_ide.ps1"
IDE_PORT = 8080

# --------------------------------------------------- 1. no fixed waits (D2)

#: Every way a .bat (or the PowerShell it calls) can sit still for a guessed
#: number of seconds. ``timeout /t``, ``ping -n N 127.0.0.1`` (the old batch
#: sleep), ``choice /t``, ``Start-Sleep`` and ``waitfor /t``.
_FIXED_WAIT = re.compile(
    r"(^|[\s&|(])(timeout\s+/t\b|ping\s+(-n|/n)\s+\d+|choice\s+.*?/t\b|"
    r"start-sleep\b|waitfor\s+.*?/t\b)",
    re.IGNORECASE,
)


def _bat_code_lines(text):
    """The lines of a .bat that DO something -- ``::``/``rem`` comments and
    ``echo`` lines out, so a sentence ABOUT a wait is not a wait."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        low = line.lower()
        if not line or low.startswith(("::", "rem ", "echo ", "echo.", "title ")):
            continue
        out.append(line)
    return out


def fixed_waits_in(text):
    return [ln for ln in _bat_code_lines(text) if _FIXED_WAIT.search(ln)]


def test_neither_launcher_sits_on_a_fixed_wait():
    for path in (LOCAL_LAUNCHER, EXPOSED_LAUNCHER):
        found = fixed_waits_in(path.read_text(encoding="ascii"))
        assert not found, (
            "%s waits a guessed number of seconds before the IDE starts: %r. "
            "Start at once; the browser is opened by server.py once it listens."
            % (path.name, found)
        )


def test_the_launcher_wait_detector_catches_the_wait_that_shipped():
    """Mutant proof (both polarities): the detector flags the exact line the
    phone launcher carried until 2026-09-22 and the other classic batch sleeps,
    and does not flag a sentence that merely talks about waiting."""
    shipped = "echo [2/2] Starting in 5 seconds.\ntimeout /t 5\n"
    assert fixed_waits_in(shipped) == ["timeout /t 5"]
    for wait in ("ping -n 6 127.0.0.1 >nul", "choice /c y /t 3 /d y",
                 "powershell -Command Start-Sleep 2", "TIMEOUT /T 10 /NOBREAK >nul"):
        assert fixed_waits_in(wait), wait
    for talk in ("echo This window waits for nothing.", ":: timeout /t 5 used to be here",
                 "set TIMEOUT_SEC=5"):
        assert not fixed_waits_in(talk), talk


def _server_ast():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8"))


def _main_def(tree):
    return [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"][0]


def test_the_launcher_browser_opens_without_a_guessed_delay():
    """server.py opened the browser on ``Timer(1.5, ...)`` -- 1.5 s after the
    socket was already listening. A listening socket queues the browser's
    request, so there is nothing to wait for (the "Unable to connect" page came
    from a .bat opening the browser BEFORE the server bound)."""
    tree = _server_ast()
    timers = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and (getattr(n.func, "id", None) == "Timer"
                   or getattr(n.func, "attr", None) == "Timer")]
    assert not timers, "server.py schedules something on a Timer again: %s" % (
        [ast.dump(t.args[0]) for t in timers if t.args],)
    sleeps = [n for n in ast.walk(_main_def(tree)) if isinstance(n, ast.Call)
              and getattr(n.func, "attr", None) == "sleep"]
    assert not sleeps, "main() sleeps before it serves"


def test_the_launcher_serving_never_waits_on_the_browser():
    """``webbrowser.open`` hands the address to Windows, which starts the
    browser; how long that takes is the browser's business. main() must not
    wait on it before it serves -- attempt 1 of fastboot joined the opener for
    up to 2 s, a guessed ceiling in front of the first page. The open runs on
    its own thread and nothing in main() joins a thread."""
    tree = _server_ast()
    main = _main_def(tree)
    joins = [n for n in ast.walk(main) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", None) == "join"
             and isinstance(n.func.value, ast.Name) and n.func.value.id != "os"]
    assert not joins, "main() waits on a thread before it serves: line %s" % (
        [j.lineno for j in joins],)
    opener = [n for n in ast.walk(main)
              if isinstance(n, ast.FunctionDef) and n.name == "open_browser"]
    assert len(opener) == 1, "main() no longer defines open_browser()"
    def is_open(n):
        return (isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "open"
                and getattr(n.func.value, "id", None) == "webbrowser")
    opens = [n for n in ast.walk(opener[0]) if is_open(n)]
    assert len(opens) == 1, "open_browser() no longer calls webbrowser.open once"
    thread_targets = [kw.value for n in ast.walk(opener[0]) if isinstance(n, ast.Call)
                      for kw in n.keywords
                      if kw.arg == "target" and isinstance(kw.value, ast.Lambda)]
    assert any(opens[0] in list(ast.walk(t)) for t in thread_targets), (
        "open_browser() calls webbrowser.open on the serving thread, not on a thread")


# ------------------------------------ 2. the stop helper's fast path (D2)

def _ps_code(path):
    return "\n".join(ln for ln in path.read_text(encoding="ascii").splitlines()
                     if ln.strip() and not ln.strip().startswith("#"))


def test_the_launcher_stop_helper_asks_the_fast_question_first():
    """``Get-NetTCPConnection`` loads a CIM module that costs ~1 s on this PC
    before it answers. The listener table .NET keeps answers "is anything
    LISTENING on this port?" in a few milliseconds, so the helper asks it
    first and only pays for the PID lookup when something is there."""
    code = _ps_code(STOP_HELPER)
    fast = code.find("GetActiveTcpListeners")
    assert fast != -1, "the stop helper has no fast listener check"
    first_slow_call = code.find("Get-ListeningPids $Port")
    assert first_slow_call != -1, "the stop helper no longer looks up the PIDs"
    assert fast < first_slow_call, (
        "the fast check runs after the slow PID lookup, so it saves nothing")
    # The restartsafe rule is unchanged: the PID lookup still filters on
    # LISTENING and the LOCAL port (tests/test_phoneaccess_bind.py section 9).
    assert "Get-NetTCPConnection -State Listen -LocalPort" in code


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert port != IDE_PORT
    return port


def test_the_launcher_stop_helper_fast_path_still_finds_a_listener(tmp_path):
    """The fast check must not say "nothing here" when something IS listening:
    a throwaway listener that is not server.py is still found and refused."""
    src = tmp_path / "someone_else.py"
    src.write_text(
        "import pathlib, socket, sys, time\n"
        "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(5)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(s.getsockname()[1]))\n"
        "while True: time.sleep(1)\n", encoding="ascii")
    port_file = tmp_path / "port.txt"
    proc = subprocess.Popen([sys.executable, str(src), str(port_file)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 30
        while not (port_file.exists() and port_file.read_text().strip()):
            assert time.time() < deadline and proc.poll() is None
            time.sleep(0.05)
        port = int(port_file.read_text())
        assert port != IDE_PORT
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(STOP_HELPER), "-Port", str(port)],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        assert result.returncode == 2, result.stdout + result.stderr
        assert "PID %d" % proc.pid in result.stdout
        assert proc.poll() is None, "the helper stopped a program that is not the IDE"
    finally:
        proc.kill()
        proc.wait(timeout=30)


# -------------------------------------- 3. listen first, warm up after (D3)

def test_background_services_start_after_the_listen_not_before():
    tree = _server_ast()
    build = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "_build_runtime"][0]
    called_in_build = {getattr(n.func, "attr", None) for n in ast.walk(build)
                       if isinstance(n, ast.Call)}
    for pre_listen in ("start_search_and_music", "start_skill_ecosystem"):
        assert pre_listen not in called_in_build, (
            "_build_runtime() runs %s before the IDE listens" % pre_listen)

    main = _main_def(tree)
    bind_line = min(n.lineno for n in ast.walk(main) if isinstance(n, ast.Call)
                    and getattr(n.func, "id", None) == "ThreadingHTTPServer")
    warm = [n for n in ast.walk(main) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", None) == "start_after_listen"]
    assert len(warm) == 1, "main() must start the background services exactly once"
    assert warm[0].lineno > bind_line, "the background services start before the bind"


def test_background_services_music_engine_is_not_imported_before_the_listen():
    """~0.9 s of google.genai, for a feature no first page uses."""
    tree = _server_ast()
    engines = [n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "_import_engines"][0]
    imported = {n.module for n in ast.walk(engines) if isinstance(n, ast.ImportFrom)}
    assert "server.music_engine" not in imported


_NO_BROWSER = (
    "import webbrowser\n"
    "webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = "
    "lambda *a, **k: True\n"
)

_MCP_STUB = (
    "import json, sys\n"
    "for line in sys.stdin:\n"
    "    try:\n"
    "        msg = json.loads(line)\n"
    "    except ValueError:\n"
    "        continue\n"
    "    if 'id' not in msg:\n"
    "        continue\n"
    "    m = msg.get('method')\n"
    "    if m == 'initialize':\n"
    "        r = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}},\n"
    "             'serverInfo': {'name': 'fastboot-stub', 'version': '1'}}\n"
    "    elif m == 'tools/list':\n"
    "        r = {'tools': [{'name': 'noop', 'description': 'x',\n"
    "                        'inputSchema': {'type': 'object'}}]}\n"
    "    else:\n"
    "        r = {}\n"
    "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': r}) + chr(10))\n"
    "    sys.stdout.flush()\n"
)

_BOUND = re.compile(r"Hyper-Relay Server running on (\S+):(\d+)")

#: One line per background service, as each already reports itself. Each is
#: printed whatever the outcome, so "missing" means "never started".
_SERVICE_LINES = {
    "search engine": re.compile(r"Starting Deep Context RAG Engine|RAG Engine disabled"),
    "music": re.compile(r"\[Music\]"),
    "skill watcher": re.compile(r"\[Skill Watcher\]|\[Skill Ecosystem\]"),
    "MCP auto-start": re.compile(r"\[MCP\] Auto-started 1 MCP server"),
}


def _get(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def test_background_services_all_start_and_the_ide_listens_first(tmp_path):
    """THE START-UP SMOKE. The real server.py, the local launcher's host, one
    auto-start MCP server that answers its handshake. Every background service
    still reports started, the MCP server is running with its tool, and the IDE
    was answering BEFORE the MCP auto-start finished."""
    data = tmp_path / "data"
    (data / "relay").mkdir(parents=True)
    stub = tmp_path / "mcp_stub.py"
    stub.write_text(_MCP_STUB, encoding="ascii")
    (data / "relay" / "config.json").write_text(json.dumps({"mcp": {"servers": [
        {"name": "stub0", "command": sys.executable, "args": [str(stub)],
         "auto_start": True}]}}), encoding="utf-8")
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(_NO_BROWSER, encoding="ascii")
    env = dict(os.environ)
    env.update({"PYTHONPATH": str(site) + os.pathsep + env.get("PYTHONPATH", ""),
                "PYTHONUNBUFFERED": "1",
                "HYPERRELAY_STATE_DIR": str(tmp_path / "state")})
    log = tmp_path / "child.log"
    with open(log, "wb") as out:
        proc = subprocess.Popen(
            [sys.executable, str(SERVER_PY), "--host", "127.0.0.1", "--port", "0"],
            cwd=str(data), env=env, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT)
    try:
        def text():
            return log.read_text(encoding="utf-8", errors="replace")

        deadline = time.time() + 150
        port = None
        while port is None:
            assert proc.poll() is None, "server.py died:\n" + text()[-4000:]
            assert time.time() < deadline, "server.py never bound:\n" + text()[-4000:]
            m = _BOUND.search(text())
            port = int(m.group(2)) if m else None
            time.sleep(0.1)
        assert port != IDE_PORT

        deadline = time.time() + 60
        while True:
            missing = [k for k, rx in _SERVICE_LINES.items() if not rx.search(text())]
            if not missing:
                break
            assert proc.poll() is None, "server.py died:\n" + text()[-4000:]
            assert time.time() < deadline, (
                "these background services never reported: %s\n%s"
                % (missing, text()[-4000:]))
            time.sleep(0.1)

        screen = text()
        bound_at = _BOUND.search(screen).start()
        mcp_at = _SERVICE_LINES["MCP auto-start"].search(screen).start()
        assert bound_at < mcp_at, (
            "the MCP auto-start finished before the IDE listened -- it is on the "
            "start-up path again:\n" + screen[-4000:])

        status, _ = _get("http://127.0.0.1:%d/api/config" % port)
        assert status == 200
        status, body = _get("http://127.0.0.1:%d/api/mcp/servers" % port)
        servers = {s["name"]: s for s in json.loads(body)["servers"]}
        assert servers["stub0"]["status"] == "running", servers
        assert servers["stub0"]["tools"] == ["noop"], servers
    finally:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.wait(timeout=30)
