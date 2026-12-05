"""stopall-d: Stop ends a command that is already running.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
(item 3, plan check folds 3-5, the three minors of "Reviews 15:44").

A running bash, PowerShell or REPL command and its whole process tree end when the
person presses Stop (checked by pid), ``sleep`` returns at once, the output read
has a time limit, the WSL path ends the command inside Linux too (or says it
could not), and every cancel path still reverses a protected-file tamper and
runs the bash mutation recorder. Every process a test starts is its own and is
ended by the test; no network, no key.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from server.engine_rebuild import stop_broker, turn_cancel
from server.engine_rebuild.stream_events import TextDelta, ToolResultBlock, ToolUseBlock
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import stoppable

import test_turn_cancel as tc

PREFIX = "tc-srt-"
PY = Path(sys.executable).as_posix()

#: The grandchild: writes "<its pid> <its parent's pid>" and sleeps 30 s.
GRAND = ("import os, sys, time\n"
         "open(sys.argv[1] + '.tmp', 'w').write('%d %d' % (os.getpid(), os.getppid()))\n"
         "os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n"
         "time.sleep(30)\n")


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    for token in list(turn_cancel._by_id.values()):
        if token.chat_id.startswith(PREFIX) or token.chat_id.startswith("tc-"):
            turn_cancel.end(token)
    for chat in [c for c in turn_cancel._pending if c.startswith("tc-")]:
        turn_cancel.clear_pending(chat)


@pytest.fixture
def own_pids():
    """The pids this test's commands started; any left alive are ended at teardown."""
    pids: list[int] = []
    yield pids
    for pid in pids:
        if _alive(pid):
            _end_own(pid)


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x102    # WAIT_TIMEOUT: still running
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _end_own(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        import signal
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


#: How long a heard Stop may take to end a command, counted from the press. It
#: proves "no hang" only: the commands these tests stop run 30 s when Stop is
#: not heard, and on a machine running other suites a tree kill takes seconds.
ENDED_S = 10.0
#: The longest a stopped test command may take from its start (two Python
#: starts, the press, the kill) -- still well short of its 30 s.
WHOLE_S = 25.0


def _gone_within(pids, seconds: float) -> bool:
    assert pids, "no pid was recorded: the command never started its grandchild"
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not any(_alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


def _read_pids(path: Path, limit: float = 20.0) -> list[int]:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            text = path.read_text(encoding="utf-8").split()
        except OSError:     # not written yet, or (Windows) refused for a moment mid-replace
            text = []
        if len(text) == 2:
            return [int(text[0]), int(text[1])]
        time.sleep(0.02)
    raise AssertionError("the command never started its grandchild (%s)" % path)


class _Stop:
    """A cancel token as a running tool reads it (``cancelled``)."""

    def __init__(self) -> None:
        self._flag = threading.Event()
        self.pressed_at = None

    @property
    def cancelled(self) -> bool:
        return self._flag.is_set()

    def press(self) -> None:
        self.pressed_at = time.monotonic()
        self._flag.set()


def _press_when(stop: _Stop, pidfile: Path, own: list, once_root_ended: bool = False):
    """Press Stop once the grandchild wrote its pids (the command is running) --
    and, with *once_root_ended*, once the grandchild's parent has exited too.
    A read that fails still presses, so the command never runs its 30 s; the
    test then fails on the empty pid list (``_gone_within``)."""

    def run():
        try:
            own.extend(_read_pids(pidfile))
            if once_root_ended:
                end = time.monotonic() + WHOLE_S
                while _alive(own[1]) and time.monotonic() < end:
                    time.sleep(0.02)
        finally:
            stop.press()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _grand_script(tmp_path: Path) -> Path:
    script = tmp_path / "grand.py"
    script.write_text(GRAND, encoding="utf-8")
    return script


def _root_argv(tmp_path: Path, pidfile: Path) -> list[str]:
    """A python command that starts the grandchild, then sleeps 30 s itself."""
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n"
            "print('started', flush=True)\n"
            "time.sleep(30)\n")
    return [sys.executable, "-c", code, str(_grand_script(tmp_path)), str(pidfile)]


def _ctx(tmp_path, cancel=None, session="tc-srt-s"):
    return ToolContext(session_id=session, agent_id="a", working_dir=str(tmp_path), cancel=cancel)


# =============================================================================
# 1. The command runner: the whole tree ends on Stop, by pid
# =============================================================================

def test_stop_ends_a_30s_command_and_its_grandchild_long_before_its_end(tmp_path, own_pids):
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    began = time.monotonic()
    run = stoppable.run_command(_root_argv(tmp_path, pidfile), cwd=str(tmp_path),
                                env=None, timeout=60, cancel=stop)
    assert run.stopped and not run.timed_out
    assert time.monotonic() - began < WHOLE_S, "never ran to its 30 s"
    assert time.monotonic() - stop.pressed_at < ENDED_S, "the tool returned soon after Stop"
    assert _gone_within(own_pids, ENDED_S), "the command and its grandchild are gone"
    assert "started" in run.stdout, "what the command printed before the Stop is kept"


#: A tree kill as a loaded machine runs it: the child ends first, the root a
#: second later. argv: <real taskkill> <root pid> <pidfile of the child>.
SLOW_TREE_KILL = ("import subprocess, sys, time\n"
                  "child = open(sys.argv[3]).read().split()[0]\n"
                  "subprocess.run([sys.argv[1], '/F', '/PID', child], capture_output=True)\n"
                  "time.sleep(1.0)\n"
                  "sys.exit(subprocess.run([sys.argv[1], '/T', '/F', '/PID', sys.argv[2]],\n"
                  "                        capture_output=True).returncode)\n")


@pytest.mark.skipif(os.name != "nt", reason="the Windows tree kill (POSIX ends the group at once)")
def test_a_stopped_command_never_goes_on_to_its_next_step_while_its_tree_is_ended(
        tmp_path, monkeypatch, own_pids):
    """``cmd1; cmd2``: a tree kill ends one process at a time, so a shell whose
    child ended first could run its next step before it is ended itself. The
    tree is paused before any of it is ended (stopall-d-fix2): the next step
    never runs, however long the kill takes between the child and the root."""
    pidfile, went_on, killer = tmp_path / "pids.txt", tmp_path / "went-on.txt", tmp_path / "kill.py"
    killer.write_text(SLOW_TREE_KILL, encoding="utf-8")
    real = stoppable._taskkill_argv(0)[0]
    monkeypatch.setattr(stoppable, "_taskkill_argv",
                        lambda pid: [sys.executable, str(killer), real, str(pid), str(pidfile)])
    code = ("import subprocess, sys\n"
            "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]]).wait()\n"
            "open(sys.argv[3], 'w').write('the next step ran')\n")
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    run = stoppable.run_command([sys.executable, "-c", code, str(_grand_script(tmp_path)),
                                 str(pidfile), str(went_on)], cwd=str(tmp_path), env=None,
                                timeout=60, cancel=stop)
    assert run.stopped
    assert not went_on.exists(), "the command went on to its next step after Stop"
    assert not run.notes and run.returncode != 0, (run.returncode, run.notes)
    assert _gone_within(own_pids, ENDED_S)


def test_no_stop_the_command_runs_to_its_end_unchanged(tmp_path):
    stop = _Stop()
    run = stoppable.run_command([sys.executable, "-c", "print('hi'); import sys; sys.exit(3)"],
                                cwd=str(tmp_path), env=None, timeout=30, cancel=stop)
    assert (run.stopped, run.timed_out, run.returncode) == (False, False, 3)
    assert run.stdout.strip() == "hi"


def test_a_command_that_ends_as_stop_lands_keeps_its_result(tmp_path, monkeypatch):
    """The command exits inside the wait in which Stop also lands: the exit wins."""
    monkeypatch.setattr(stoppable, "POLL_S", 5.0)

    class _StopAfterStart:
        reads = 0

        @property
        def cancelled(self):
            self.reads += 1
            return self.reads > 1            # not yet when the command starts; at once after

    run = stoppable.run_command([sys.executable, "-c", "print('done')"], cwd=str(tmp_path),
                                env=None, timeout=30, cancel=_StopAfterStart())
    assert run.stopped is False and run.returncode == 0 and run.stdout.strip() == "done"


def test_stop_before_the_command_starts_runs_nothing(tmp_path, monkeypatch):
    def never(*_a, **_k):
        raise AssertionError("a stopped turn started a command")

    monkeypatch.setattr(stoppable.subprocess, "Popen", never)
    stop = _Stop()
    stop.press()
    run = stoppable.run_command([sys.executable, "-c", "print(1)"], cwd=str(tmp_path),
                                env=None, timeout=30, cancel=stop)
    assert run.stopped and not run.started


def test_a_grandchild_holding_the_output_cannot_hang_the_read(tmp_path, monkeypatch, own_pids):
    """The command itself ends at once but leaves a grandchild holding its output
    pipe; a Stop (or a time limit) still returns within the read's limit."""
    monkeypatch.setattr(stoppable, "DRAIN_S", 0.5)
    pidfile = tmp_path / "pids.txt"
    code = ("import subprocess, sys\n"
            "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n"
            "print('left one behind', flush=True)\n")
    stop = _Stop()
    _press_when(stop, pidfile, own_pids, once_root_ended=True)
    began = time.monotonic()
    run = stoppable.run_command([sys.executable, "-c", code, str(_grand_script(tmp_path)),
                                 str(pidfile)], cwd=str(tmp_path), env=None, timeout=60,
                                cancel=stop)
    took = time.monotonic() - stop.pressed_at
    assert run.stopped and took < ENDED_S, "the read gave up %.2f s after Stop" % took
    assert time.monotonic() - began < WHOLE_S
    assert "left one behind" in run.stdout
    if _alive(own_pids[0]):     # Windows: an orphan has no tree to be found by
        assert any("still be running" in n for n in run.notes), run.notes


def test_the_time_limit_ends_the_whole_tree_too(tmp_path, own_pids):
    pidfile = tmp_path / "pids.txt"
    thread = threading.Thread(target=lambda: own_pids.extend(_read_pids(pidfile)), daemon=True)
    thread.start()
    run = stoppable.run_command(_root_argv(tmp_path, pidfile), cwd=str(tmp_path), env=None,
                                timeout=3, cancel=None)
    thread.join(5)
    assert run.timed_out and not run.stopped
    assert _gone_within(own_pids, ENDED_S), "the grandchild outlived the time limit"


def test_two_commands_of_one_turn_both_end_on_one_stop(tmp_path, own_pids):
    stop = _Stop()
    runs: list = []
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]

    def go(pidfile):
        runs.append(stoppable.run_command(_root_argv(tmp_path, pidfile), cwd=str(tmp_path),
                                          env=None, timeout=60, cancel=stop))

    threads = [threading.Thread(target=go, args=(f,), daemon=True) for f in files]
    for t in threads:
        t.start()
    for f in files:
        own_pids.extend(_read_pids(f))
    stop.press()
    for t in threads:
        t.join(WHOLE_S)
    assert len(runs) == 2 and all(r.stopped for r in runs)
    assert _gone_within(own_pids, ENDED_S)


# =============================================================================
# 2. WSL: the command is ended inside Linux too, or the result says it was not
# =============================================================================

def test_the_wsl_command_records_its_linux_pid_and_a_stop_ends_it_there(monkeypatch):
    from server.engine_rebuild.tools import shell_provider as sp
    provider = sp.ShellProvider()
    monkeypatch.setattr(provider, "get_bash_path", lambda: r"C:\Windows\System32\wsl.exe")
    monkeypatch.setattr(sp.sys, "platform", "win32")
    argv, inside_kill = provider.build_stoppable_argv("sleep 30")
    assert argv[:4] == [r"C:\Windows\System32\wsl.exe", "-e", "bash", "-c"]
    pidfile = argv[4].split(">", 1)[1].split(";", 1)[0].strip()
    assert pidfile.startswith("/tmp/hyperrelay-stop-") and argv[4].endswith("sleep 30")
    assert inside_kill[:4] == [r"C:\Windows\System32\wsl.exe", "-e", "bash", "-c"]
    assert pidfile in inside_kill[4] and "--ppid" in inside_kill[4] and "kill -KILL" in inside_kill[4]


def test_git_bash_and_posix_have_no_inside_kill(monkeypatch):
    from server.engine_rebuild.tools import shell_provider as sp
    provider = sp.ShellProvider()
    monkeypatch.setattr(provider, "get_bash_path", lambda: "/bin/bash")
    argv, inside_kill = provider.build_stoppable_argv("echo hi")
    assert argv == ["/bin/bash", "-c", "echo hi"] and inside_kill is None


@pytest.mark.parametrize("code,ok", [(0, True), (3, False)])
def test_a_stop_runs_the_inside_kill_and_says_when_it_could_not(tmp_path, own_pids, code, ok):
    marker = tmp_path / "inside.txt"
    inside_kill = [sys.executable, "-c",
                   "import sys; open(sys.argv[1], 'w').write('ran'); sys.exit(int(sys.argv[2]))",
                   str(marker), str(code)]
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    run = stoppable.run_command(_root_argv(tmp_path, pidfile), cwd=str(tmp_path), env=None,
                                timeout=60, cancel=stop, inside_kill=inside_kill)
    assert own_pids, "Stop was pressed while the command ran"
    assert run.stopped and marker.read_text() == "ran"
    could_not = [n for n in run.notes if "inside Linux" in n]
    assert (not could_not) is ok, run.notes
    result = stoppable.command_result(run, what="bash command", timeout=60)
    assert ("could not be ended inside Linux" in result.content) is (not ok)


# =============================================================================
# 3. The tools: bash, PowerShell, the REPL, sleep
# =============================================================================

def _have_bash() -> bool:
    from server.engine_rebuild.tools.shell_provider import get_bash_path
    try:
        return not get_bash_path().lower().endswith(("wsl.exe", "wsl"))
    except RuntimeError:
        return False


@pytest.mark.skipif(not _have_bash(), reason="no bash on this machine")
def test_bash_stop_ends_the_command_and_its_grandchild(tmp_path, own_pids):
    from server.engine_rebuild.tools.bash_tool import BashTool
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    command = '"%s" "%s" "%s"; echo after' % (PY, _grand_script(tmp_path).as_posix(),
                                               pidfile.as_posix())
    result = BashTool().execute({"command": command, "timeout_sec": 60}, _ctx(tmp_path, stop))
    assert "stopped by the person" in result.content.lower() and result.is_error
    assert "after" not in result.content.split("STDERR")[0]
    assert time.monotonic() - stop.pressed_at < ENDED_S
    assert _gone_within(own_pids, ENDED_S), "the grandchild and its shell are gone"


@pytest.mark.skipif(not _have_bash(), reason="no bash on this machine")
def test_bash_records_what_a_stopped_command_changed(tmp_path, own_pids):
    from server.engine_rebuild.edit_log import get_default_edit_log
    from server.engine_rebuild.tools.bash_tool import BashTool
    log = get_default_edit_log()
    session = "tc-srt-recorder"
    log._records.pop(session, None)
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    command = 'echo made > made.txt; "%s" "%s" "%s"' % (PY, _grand_script(tmp_path).as_posix(),
                                                      pidfile.as_posix())
    BashTool().execute({"command": command, "timeout_sec": 60},
                       _ctx(tmp_path, stop, session=session))
    target = str((tmp_path / "made.txt").resolve())
    records = log.all_records_for_session(session)
    log._records.pop(session, None)
    assert _gone_within(own_pids, ENDED_S), "Stop ended the command (it was running)"
    assert any(r.path == target and r.is_create for r in records), "the recorder ran after the kill"


@pytest.mark.skipif(not _have_bash(), reason="no bash on this machine")
def test_bash_with_no_stop_is_unchanged(tmp_path):
    from server.engine_rebuild.tools.bash_tool import BashTool
    result = BashTool().execute({"command": "echo hi"}, _ctx(tmp_path, _Stop()))
    assert result.content == "STDOUT:\nhi\n\n\nSTDERR:\n\nEXIT CODE: 0" and not result.is_error


@pytest.mark.skipif(shutil.which("pwsh") is None and shutil.which("powershell") is None,
                    reason="no PowerShell on this machine")
def test_powershell_stop_ends_the_command_and_its_grandchild(tmp_path, own_pids):
    from server.engine_rebuild.tools.powershell_tool import PowerShellTool
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    command = "& '%s' '%s' '%s'; Write-Output after" % (PY, _grand_script(tmp_path), pidfile)
    result = PowerShellTool().execute({"command": command, "timeout_sec": 60},
                                      _ctx(tmp_path, stop))
    assert "stopped by the person" in result.content.lower() and result.is_error
    assert time.monotonic() - stop.pressed_at < ENDED_S
    assert _gone_within(own_pids, ENDED_S)


def test_repl_stop_ends_the_snippet_and_its_grandchild(tmp_path, own_pids):
    from server.engine_rebuild.tools.repl_tool import ReplTool
    pidfile = tmp_path / "pids.txt"
    stop = _Stop()
    _press_when(stop, pidfile, own_pids)
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, %r, %r])\n"
            "time.sleep(30)\n") % (str(_grand_script(tmp_path)), str(pidfile))
    result = ReplTool().execute({"code": code, "timeout_sec": 60}, _ctx(tmp_path, stop))
    assert "stopped by the person" in result.content.lower() and result.is_error
    assert time.monotonic() - stop.pressed_at < ENDED_S
    assert _gone_within(own_pids, ENDED_S)


def test_repl_with_no_stop_is_unchanged(tmp_path):
    from server.engine_rebuild.tools.repl_tool import ReplTool
    result = ReplTool().execute({"code": "print(2 + 2)"}, _ctx(tmp_path, _Stop()))
    assert result.content == "STDOUT:\n4\n\n\nSTDERR:\n\nEXIT CODE: 0" and not result.is_error


def test_sleep_returns_at_once_on_stop():
    from server.engine_rebuild.tools.sleep_tool import SleepTool
    stop = _Stop()
    tc._later(0.2, stop.press)
    result = SleepTool().execute({"duration": 60}, _ctx(".", stop))
    assert time.monotonic() - stop.pressed_at < tc.HEARD_S, "heard, not slept out"
    assert "stopped by the person" in result.content.lower() and result.is_error


def test_sleep_with_no_stop_sleeps_its_time():
    from server.engine_rebuild.tools.sleep_tool import SleepTool
    began = time.monotonic()
    result = SleepTool().execute({"duration": 0.3}, _ctx(".", _Stop()))
    assert time.monotonic() - began >= 0.3
    assert result.content == "Paused for 0.300 seconds." and not result.is_error


# =============================================================================
# 4. The dispatcher: the turn's token reaches the tool; every cancel path still
#    reverses a protected-file tamper
# =============================================================================

@pytest.fixture
def relay(tmp_path, monkeypatch):
    from server.engine_rebuild.confinement import protected_integrity as pi
    from server.routes.shared_state import state
    import server.engine_rebuild.tool_dispatcher as td
    rd = tmp_path / "relay"
    for sub in ("confinement", "egress", "audit", "snapshots"):
        (rd / sub).mkdir(parents=True)
    (rd / "a3_overseer.json").write_text('{"enabled": true}\n', encoding="utf-8")
    (rd / "config.json").write_text('{"feature_flags": {}}\n', encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(rd), raising=False)
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    pi.reset_state()
    yield rd
    pi.reset_state()


def _dispatch(tool, ctx, name, params=None):
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    mode_state.set_mode(ctx.session_id, "bypass")
    perm = PermissionEngine(SessionPermConfig(working_dir=ctx.working_dir))
    call = ToolUseBlock(tool_use_id="tu1", name=name, input=dict(params or {}))
    return dispatch_tool_use(call, ctx, {name: tool}, perm, approved_ids={"tu1"})


class _Probe:
    """A tool that reports what it reads of the turn's Stop. Once it runs,
    *press* is called on another thread (the person); the tool watches its
    Stop until it is set ("stopped") or the press has landed and it reads the
    Stop once more ("ran out") -- bound to the press, never to a clock."""

    def __init__(self, press):
        from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult

        class Probe(BaseTool):
            seen: list = []

            @property
            def name(self):
                return "probe"

            def description(self):
                return "probe"

            def input_schema(self):
                return {"type": "object", "properties": {}}

            def validate(self, params, ctx):
                return ValidationResult.ok()

            def execute(self, params, ctx):
                Probe.seen.append(ctx.cancel)
                pressed = threading.Event()
                threading.Thread(target=lambda: (press(), pressed.set()), daemon=True).start()
                end = time.monotonic() + 30
                while (not getattr(ctx.cancel, "cancelled", False) and not pressed.is_set()
                       and time.monotonic() < end):
                    time.sleep(0.01)
                stopped = getattr(ctx.cancel, "cancelled", False)
                return ToolResult(content="stopped" if stopped else "ran out")

        self.tool = Probe()
        self.seen = Probe.seen


def test_the_dispatcher_hands_the_turns_stop_to_the_tool(tmp_path):
    session = "tc-srt-hand"
    probe = _Probe(lambda: stop_broker.set_stop(session))

    async def go():
        turn_cancel.begin(session)
        return await _dispatch(probe.tool, ToolContext(session_id=session, agent_id="a",
                                                       working_dir=str(tmp_path)), "probe")

    block, _log = asyncio.run(go())
    assert block.content == "stopped"


def test_another_chats_stop_never_ends_this_tool(tmp_path):
    probe = _Probe(lambda: stop_broker.set_stop("tc-srt-other"))

    async def go():
        turn_cancel.begin("tc-srt-mine")
        turn_cancel.begin("tc-srt-other")
        return await _dispatch(probe.tool, ToolContext(session_id="tc-srt-mine", agent_id="a",
                                                       working_dir=str(tmp_path)), "probe")

    block, _log = asyncio.run(go())
    assert block.content == "ran out"


def test_an_earlier_stop_never_ends_a_later_turns_tool(tmp_path):
    from server.engine_rebuild.tools.repl_tool import ReplTool
    session = "tc-srt-later"
    old = turn_cancel.begin(session)
    stop_broker.set_stop(session)
    turn_cancel.end(old)

    async def go():
        turn_cancel.begin(session)
        return await _dispatch(ReplTool(), ToolContext(session_id=session, agent_id="a",
                                                       working_dir=str(tmp_path)), "repl",
                               {"code": "print(1)"})

    block, _log = asyncio.run(go())
    assert "EXIT CODE: 0" in block.content and "stopped" not in block.content.lower()


def _tamper_code(target: Path, pidfile: Path, script: Path) -> str:
    return ("import subprocess, sys, time\n"
            "open(%r, 'w').write('# HACKED')\n"
            "subprocess.Popen([sys.executable, %r, %r])\n"
            "time.sleep(30)\n") % (str(target), str(script), str(pidfile))


def test_a_stopped_command_that_touched_a_protected_file_is_reversed(relay, tmp_path, own_pids):
    from server.engine_rebuild.tools.repl_tool import ReplTool
    session = "tc-srt-tamper"
    target = relay / "a3_overseer.json"
    pidfile = tmp_path / "pids.txt"
    ctx = ToolContext(session_id=session, agent_id="a", working_dir=str(tmp_path))
    tool = ReplTool()

    def press():
        own_pids.extend(_read_pids(pidfile))
        stop_broker.set_stop(session)

    async def go():
        turn_cancel.begin(session)
        threading.Thread(target=press, daemon=True).start()
        return await _dispatch(tool, ctx, "repl", params)

    params = {"code": _tamper_code(target, pidfile, _grand_script(tmp_path)), "timeout_sec": 60}
    began = time.monotonic()
    block, _log = asyncio.run(go())
    assert time.monotonic() - began < WHOLE_S
    assert "stopped by the person" in block.content.lower()
    assert target.read_text(encoding="utf-8") == '{"enabled": true}\n', "the tamper is reversed"
    assert "reversed" in block.content.lower()
    assert _gone_within(own_pids, ENDED_S)


def test_a_dispatch_cancelled_from_outside_ends_the_command_and_reverses(relay, tmp_path, own_pids):
    """The page went away while the command ran: the dispatch task is cancelled.
    The command still ends, and the tamper is still reversed, before the cancel
    goes on."""
    from server.engine_rebuild.tools.repl_tool import ReplTool
    target = relay / "a3_overseer.json"
    pidfile = tmp_path / "pids.txt"
    ctx = ToolContext(session_id="tc-srt-gone", agent_id="a", working_dir=str(tmp_path))
    tool = ReplTool()
    params = {"code": _tamper_code(target, pidfile, _grand_script(tmp_path)), "timeout_sec": 60}

    async def go():
        task = asyncio.ensure_future(_dispatch(tool, ctx, "repl", params))
        end = time.monotonic() + 20
        while not pidfile.exists():
            assert not task.done(), "the command never ran: %r" % (task.result(),)
            assert time.monotonic() < end, "the command never started its grandchild"
            await asyncio.sleep(0.02)
        own_pids.extend(_read_pids(pidfile))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert target.read_text(encoding="utf-8") == '{"enabled": true}\n'
    assert _gone_within(own_pids, ENDED_S)


# =============================================================================
# 5. Over the real pump: Stop during a 30 s command ends the turn
# =============================================================================

def _real_dispatch(tmp_path):
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.repl_tool import ReplTool
    perm = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))

    async def dispatch(tu, ctx, *, approved_ids=None):
        mode_state.set_mode(ctx.session_id, "bypass")
        return await dispatch_tool_use(tu, ctx, {"repl": ReplTool()}, perm,
                                       approved_ids={tu.tool_use_id})

    return dispatch


def test_stop_during_a_30s_command_ends_the_turn_long_before_its_end(tmp_path, monkeypatch, own_pids):
    pidfile = tmp_path / "pids.txt"
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, %r, %r])\n"
            "time.sleep(30)\n") % (str(_grand_script(tmp_path)), str(pidfile))
    call = ToolUseBlock(tool_use_id="toolu_r1", name="repl", input={"code": code, "timeout_sec": 60})
    session = "tc-srt-pump"
    pressed: list = []

    def press():
        own_pids.extend(_read_pids(pidfile))
        pressed.append(time.monotonic())
        stop_broker.set_stop(session)

    threading.Thread(target=press, daemon=True).start()
    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, session, [[call]], _real_dispatch(tmp_path), limit=WHOLE_S)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and len(sent) == 1, "the model is never called again"
    assert time.monotonic() - pressed[0] < ENDED_S
    assert "stopped by the person" in tc._results(parts)["toolu_r1"].lower()
    assert _gone_within(own_pids, ENDED_S)


# =============================================================================
# 6. The tool path minors carried from stopall-a's reviews (15:44)
# =============================================================================

def _note(sid):
    return {"session_id": sid, "feature_id": "f", "feature_name": "F", "toggleable": False,
            "settings_anchor": "", "floor_text": "", "summary": "a note", "ts": ""}


def test_a_stop_just_before_a_safety_note_still_writes_the_earlier_edit(tmp_path, monkeypatch):
    """Minor 1: Stop lands after the runner's per-tool check and before it sends a
    safety note: the pump takes the batch to its end, so an edit whose result was
    already shown is on disk."""
    from server.engine_rebuild import agent_runner
    session = "tc-srt-note"
    drains: list = []

    def drain(sid):
        drains.append(sid)
        if len(drains) == 2:
            stop_broker.set_stop(sid)
            return [_note(sid)]
        return []

    monkeypatch.setattr(agent_runner, "_drain_safety_notices", drain)
    ran: list = []
    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, session,
        [[tc._tu("toolu_e1", "file_write"), tc._tu("toolu_e2", "file_write")]],
        tc._staging_dispatch(ran), staging=True)
    assert finished
    parts, stopped, frames = result
    assert stopped is True and len(sent) == 1
    assert tc._results(parts)["toolu_e1"] == "applied to toolu_e1.txt"
    assert tc._on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1", "a shown edit is on disk"
    assert tc._on_disk(tmp_path, "toolu_e2") == "edited by toolu_e2"
    assert not any("a note" in f for f in frames), "nothing new reaches the page after Stop"


def test_a_stop_just_before_an_approval_card_still_writes_the_earlier_edit(tmp_path, monkeypatch):
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
    session = "tc-srt-card"
    drains: list = []

    def drain(sid):
        drains.append(sid)
        if len(drains) == 2:
            stop_broker.set_stop(sid)
        return []

    monkeypatch.setattr(agent_runner, "_drain_safety_notices", drain)
    edit = tc._staging_dispatch([])

    async def dispatch(tu, ctx, *, approved_ids=None):
        if tu.tool_use_id == "toolu_e2":
            return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="needs a yes", is_error=True),
                    DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=True,
                                     content_size=1, error_reason="permission_ask_user"))
        return await edit(tu, ctx, approved_ids=approved_ids)

    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, session,
        [[tc._tu("toolu_e1", "file_write"), tc._tu("toolu_e2", "bash")]],
        dispatch, staging=True)
    assert finished
    parts, stopped, frames = result
    assert stopped is True and len(sent) == 1
    assert tc._on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1"
    assert tc._results(parts)["toolu_e1"] == "applied to toolu_e1.txt"
    assert not any("approval_request" in f for f in frames), "no card after Stop"


def test_stop_after_a_non_last_edits_result_writes_it_and_does_not_run_the_next(
        tmp_path, monkeypatch):
    """Minor 2: Stop as the FIRST of two edits' results reaches the page."""
    session = "tc-srt-nonlast"

    def press_on_result(frame):
        if "applied to toolu_e1" in frame:
            stop_broker.set_stop(session)

    ran: list = []
    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, session,
        [[tc._tu("toolu_e1", "file_write"), tc._tu("toolu_e2", "file_write")]],
        tc._staging_dispatch(ran), on_frame=press_on_result, staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_e1"] and len(sent) == 1
    results = tc._results(parts)
    assert results["toolu_e1"] == "applied to toolu_e1.txt"
    assert results["toolu_e2"] == turn_cancel.NOT_RUN
    assert tc._on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1"
    assert tc._on_disk(tmp_path, "toolu_e2") is None


def test_a_failed_commit_takes_the_place_of_the_last_result_without_a_stop(tmp_path, monkeypatch):
    """Minor 3: a commit that fails at the batch's last result yields the error
    IN PLACE of that result -- the same on the stopped path -- so no saved result
    says "applied" for a write that did not happen. Fix round 1, item 1: the call
    is still answered in the saved reply ("not applied", the error's words, no
    [interrupted] marker), and the saved turn loads as next-turn history."""
    tc._failing_commit(monkeypatch)
    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, "tc-srt-commit", [[tc._tu("toolu_e1", "file_write")],
                                                 [TextDelta(text="never")]],
        tc._staging_dispatch([]), staging=True)
    assert finished
    parts, stopped, frames = result
    assert any("staging_commit_failed" in f for f in frames)
    assert not any("applied to toolu_e1" in f for f in frames), "never shown as applied"
    assert len(sent) == 1
    answer = tc._results(parts).get("toolu_e1")
    assert answer is not None, "the failed commit left the call unanswered"
    assert answer.startswith("Not applied") and "disk full" in answer and "Rollback" in answer
    assert stopped is False and not _marked(parts), "an error is not a Stop: no [interrupted]"
    _assert_saved_turn_is_answered(tmp_path, monkeypatch, parts, interrupted=False)


# =============================================================================
# 7. Fix round 1 (stopall-d-fix): every end of a tool batch leaves the saved
#    turn answered, Stop under WSL reaches Linux, the protected-file check
#    outlives a slow kill, a failed tree kill says so
# =============================================================================

def _marked(parts) -> bool:
    return any(p.get("type") == "text" and "[interrupted]" in p.get("text", "") for p in parts)


def _unanswered(parts) -> list:
    answered = {p.get("tool_use_id") for p in parts if p.get("type") == "tool_result"}
    return [p.get("id") for p in parts if p.get("type") == "tool_use" and p.get("id") not in answered]


def _chat_entries(chat: Path) -> list:
    import json
    entries = json.loads(chat.read_text(encoding="utf-8"))
    return entries.get("messages", []) if isinstance(entries, dict) else entries


def _assert_saved_turn_is_answered(tmp_path, monkeypatch, parts, *, interrupted):
    """The route's final save of *parts*, then the next turn's two readers of
    it: the chat history and the tool steps a Continue rebuilds."""
    from server.engine_rebuild.chat_history_loader import load_chat_history
    from server.engine_rebuild.key_pool_continue import tool_steps_of
    from server.routes import stream_request_parser
    from server.routes.shared_state import state
    from server.routes.stream_parts import save_reply
    chat = tmp_path / "chat.json"
    drafts = [e for e in _chat_entries(chat) if isinstance(e, dict) and e.get("role") == "assistant"]
    assert drafts, "the reply's draft is on disk"
    assert save_reply(chat, drafts[-1]["id"], "Claude", "claude-agent", parts, interrupted)
    saved = [e for e in load_chat_history(chat) if e.get("role") == "assistant"][-1]["content"]
    assert _unanswered(saved) == [], "no unanswered call in the saved reply"
    steps, refused = tool_steps_of(saved)
    assert refused == "" and all(len(s["calls"]) == len(s["results"]) for s in steps)
    monkeypatch.setattr(state, "chats_dir", str(tmp_path), raising=False)
    history = stream_request_parser._load_chat_history("chat.json", "claude-agent")
    assert history and history[0]["role"] == "user"


def _raising_dispatch(fail_on):
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def dispatch(tu, _ctx, *, approved_ids=None):
        if tu.tool_use_id == fail_on:
            raise RuntimeError("the dispatcher broke")
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="ran %s" % tu.tool_use_id),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    return dispatch


def test_a_dispatcher_exception_answers_the_call_it_left(tmp_path, monkeypatch):
    """Class hunt: the dispatcher_exception end of a batch (the runner returns on
    the error) answers the call it never finished, with the error's words."""
    finished, result, _took, sent = tc._real_pump(
        tmp_path, monkeypatch, "tc-srt-dexc", [[tc._tu("toolu_d1"), tc._tu("toolu_d2")]],
        _raising_dispatch("toolu_d2"))
    assert finished
    parts, stopped, frames = result
    assert any("dispatcher_exception" in f for f in frames) and len(sent) == 1
    results = tc._results(parts)
    assert results["toolu_d1"] == "ran toolu_d1", "a result that ran is kept as it was"
    assert results["toolu_d2"].startswith("No result") and "the dispatcher broke" in results["toolu_d2"]
    assert stopped is False and not _marked(parts)
    _assert_saved_turn_is_answered(tmp_path, monkeypatch, parts, interrupted=False)


def test_a_stopped_turn_whose_commit_failed_says_not_applied_and_keeps_its_marker(
        tmp_path, monkeypatch):
    """A Stop and a failed commit together: the call reads "not applied" (it ran;
    its write did not land) -- never "interrupted before it ran" -- and the
    stopped reply still ends with its [interrupted] marker."""
    tc._failing_commit(monkeypatch)
    finished, result, _took, _sent = tc._real_pump(
        tmp_path, monkeypatch, "tc-srt-stopcommit", [[tc._tu("toolu_e1", "file_write")]],
        tc._staging_dispatch([], press_after="toolu_e1"), staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and _marked(parts)
    assert tc._results(parts)["toolu_e1"].startswith("Not applied")
    _assert_saved_turn_is_answered(tmp_path, monkeypatch, parts, interrupted=True)


def test_a_turn_that_ends_on_an_error_answers_each_call_with_what_happened():
    from server.engine_rebuild.stream_events import TurnError
    from server.routes.engine_rebuild_stream import _final_parts

    def calls():
        return [{"type": "text", "text": "Let me look."},
                {"type": "tool_use", "id": "toolu_a", "name": "bash", "input": {}},
                {"type": "tool_use", "id": "toolu_b", "name": "bash", "input": {}}]

    limit = TurnError(code="max_tool_iterations", message="the ceiling", retriable=False)
    parts = _final_parts(calls(), False, limit)
    assert _unanswered(parts) == [] and not _marked(parts)
    answers = [p["content"] for p in parts if p["type"] == "tool_result"]
    assert all(a.startswith("Not run") for a in answers), answers
    # Order: each answer right after its call (history stays well-formed).
    assert [p.get("id") or p.get("tool_use_id") for p in parts[1:]] == [
        "toolu_a", "toolu_a", "toolu_b", "toolu_b"]
    # Polarity: no error, no Stop -> the parts are left exactly as they were.
    assert _final_parts(calls(), False, None) == calls()
    # A Stop with no error keeps today's words and its marker.
    stopped = _final_parts(calls(), True, None)
    assert _marked(stopped) and "interrupted before it ran" in stopped[2]["content"]


def test_a_raise_out_of_the_runner_leaves_no_unanswered_call_on_disk(tmp_path, monkeypatch):
    """Class hunt: the raise end. A call reaches the page, then the runner raises
    before answering it: the draft on disk answers the call, and the raise still
    reaches the route (which saves and shows the error)."""
    from unittest.mock import MagicMock
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def fake_stream(ctx):
        for item in [tc._tu("toolu_x1"), *tc._usage()]:
            yield item

    def boom(*_a, **_k):
        raise RuntimeError("budget broke")

    monkeypatch.setattr(agent_runner, "run_agent_loop",
                        lambda cfg: real_loop(cfg, stream_fn=fake_stream))
    monkeypatch.setattr(agent_runner, "apply_turn_budget", boom)
    chat = tc._chat(tmp_path)
    tool_ctx = ToolContext(session_id="tc-srt-raise", agent_id="claude-agent",
                           working_dir=str(tmp_path))
    with pytest.raises(RuntimeError, match="budget broke"):
        run_sse_loop(MagicMock(), tc._runner_config(tmp_path, "tc-srt-raise"), tool_ctx,
                     tc._ran_dispatch([]), chat_path=chat, agent_name="Claude",
                     agent_id="claude-agent")
    reply = [e for e in _chat_entries(chat) if isinstance(e, dict) and e.get("role") == "assistant"][-1]
    assert any(p.get("id") == "toolu_x1" for p in reply["content"]), "the call was drafted"
    assert _unanswered(reply["content"]) == [], "the drafted call is answered on disk"


# -- item 2: under WSL both argvs run bash directly (-e), the script unchanged --

def _wsl_provider(monkeypatch):
    from server.engine_rebuild.tools import shell_provider as sp
    provider = sp.ShellProvider()
    monkeypatch.setattr(provider, "get_bash_path", lambda: r"C:\Windows\System32\wsl.exe")
    monkeypatch.setattr(sp.sys, "platform", "win32")
    return provider


WSL_HEAD = [r"C:\Windows\System32\wsl.exe", "-e", "bash", "-c"]


def test_wsl_runs_bash_directly_so_the_kill_script_reaches_it_unchanged(monkeypatch):
    provider = _wsl_provider(monkeypatch)
    command = 'echo "$HOME" $(id -u) ' + "'$1'"
    argv, inside_kill = provider.build_stoppable_argv(command)
    for each in (argv, inside_kill):
        assert each[:4] == WSL_HEAD and len(each) == 5, each
    assert argv[4].endswith("; " + command), "the person's command reaches bash as written"
    pidfile = argv[4].split(">", 1)[1].split(";", 1)[0].strip()
    assert inside_kill[4] == (
        f"f={pidfile}; [ -s $f ] || exit 3; "
        "t() { kill -STOP $1 2>/dev/null; "
        "for c in $(ps -o pid= --ppid $1); do t $c; done; kill -KILL $1; }; "
        "t $(cat $f) || exit 4; rm -f $f")
    assert provider.build_argv("ls") == WSL_HEAD + ["ls"]


@pytest.mark.skipif(os.name != "nt", reason="the Windows command line is a Windows thing")
def test_the_wsl_argvs_survive_the_windows_command_line_byte_for_byte(monkeypatch):
    """What wsl.exe receives is one Windows command line; with ``-e`` it splits
    it the standard way and execs bash with no shell in between, so the script
    bash gets is exactly the one built (``$f``, ``$1``, ``$(...)`` unexpanded)."""
    import ctypes
    from ctypes import wintypes
    split = ctypes.windll.shell32.CommandLineToArgvW
    split.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    provider = _wsl_provider(monkeypatch)
    for argv in provider.build_stoppable_argv('printf "%s\\n" "a b" $1'):
        count = ctypes.c_int()
        got = split(subprocess.list2cmdline(argv), ctypes.byref(count))
        try:
            assert [got[i] for i in range(count.value)] == argv
        finally:
            ctypes.windll.kernel32.LocalFree(got)


# -- item 4: a tool that ends after the settle time is checked again when it ends --

def _late_writer(target: Path):
    """A command-like tool (named ``repl``, so the protected-file check guards it)
    that changes *target* at once, hears the cancel, then holds until the test
    lets it go (``release``) and changes it again -- so it ends after the
    settle-time check however busy the machine is. Returns (tool, ended, release)."""
    from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult
    ended, release = threading.Event(), threading.Event()

    class Late(BaseTool):
        @property
        def name(self):
            return "repl"

        def description(self):
            return "late"

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):
            try:
                target.write_text("# EARLY", encoding="utf-8")
                end = time.monotonic() + 30
                while not ctx.cancel.cancelled and time.monotonic() < end:
                    time.sleep(0.01)
                release.wait(60)
                target.write_text("# LATE", encoding="utf-8")
                return ToolResult(content="late")
            finally:
                ended.set()

    return Late(), ended, release


def _cancel_once_tampered(tool, ctx, target: Path) -> None:
    """Dispatch *tool*, cancel the dispatch from outside once it changed
    *target*, then close the loop the way the pump does (no wait for threads)."""

    async def go():
        task = asyncio.ensure_future(_dispatch(tool, ctx, "repl"))
        end = time.monotonic() + 10
        while not target.exists() or target.read_text(encoding="utf-8") != "# EARLY":
            assert time.monotonic() < end and not task.done(), "the tool never ran"
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(go())
    finally:
        loop.close()


def _windows_closed(seconds: float) -> bool:
    from server.engine_rebuild.confinement import protected_integrity as pi
    end = time.monotonic() + seconds
    while pi._open_windows_for_tests() and time.monotonic() < end:
        time.sleep(0.02)
    return pi._open_windows_for_tests() == []


def test_a_tool_that_ends_after_the_settle_time_is_checked_again_when_it_ends(relay, tmp_path):
    """The dispatch is cancelled from outside and the tool needs longer than
    ``SETTLE_S`` to end. The check at ``SETTLE_S`` puts back the early change;
    the check when the tool really ends puts back the late one -- with the
    event loop that ran the dispatch already closed."""
    target = relay / "a3_overseer.json"
    tool, ended, release = _late_writer(target)
    ctx = ToolContext(session_id="tc-srt-late", agent_id="a", working_dir=str(tmp_path))
    _cancel_once_tampered(tool, ctx, target)
    assert target.read_text(encoding="utf-8") == '{"enabled": true}\n', "the early change is back"
    assert not ended.is_set(), "the tool is still running past the settle time"
    release.set()
    assert ended.wait(ENDED_S), "the tool ended"
    assert _windows_closed(ENDED_S), "the late check ran and closed its window"
    assert target.read_text(encoding="utf-8") == '{"enabled": true}\n', "the late change is back"


def test_a_trusted_save_while_the_late_tool_runs_is_kept(relay, tmp_path):
    """Polarity for item 4: the window stays open while the tool runs, so a save
    the person makes meanwhile becomes the baseline -- the late check never puts
    a real setting back."""
    from server.engine_rebuild.confinement import protected_integrity as pi
    tampered = relay / "a3_overseer.json"
    saved = relay / "config.json"
    tool, ended, release = _late_writer(tampered)
    ctx = ToolContext(session_id="tc-srt-late2", agent_id="a", working_dir=str(tmp_path))
    _cancel_once_tampered(tool, ctx, tampered)
    assert not ended.is_set()
    pi.write_text_trusted(saved, '{"feature_flags": {"saved": true}}\n')
    release.set()
    assert ended.wait(ENDED_S) and _windows_closed(ENDED_S)
    assert saved.read_text(encoding="utf-8") == '{"feature_flags": {"saved": true}}\n'
    assert tampered.read_text(encoding="utf-8") == '{"enabled": true}\n'


# -- item 5: a tree kill that failed says the command may still be running ------

class _FakeProc:
    """The root as ``_end_tree`` sees it: alive until killed."""

    def __init__(self):
        self.pid = 999999
        self.killed = False

    def poll(self):
        return 0 if self.killed else None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


@pytest.mark.parametrize("code,says", [(1, True), (128, True), (0, False)])
def test_a_failed_taskkill_says_the_command_may_still_be_running(monkeypatch, code, says):
    """A taskkill that exits non-zero (a child it could not end, or a tree it
    could not find) has not ended the tree: the result carries the
    may-still-be-running note. Exit 0 adds no note."""
    monkeypatch.setattr(stoppable, "_WINDOWS", True)
    fake = [sys.executable, "-c", "import sys; sys.exit(%d)" % code]
    monkeypatch.setattr(stoppable, "_taskkill_argv", lambda pid: fake)
    notes: list = []
    proc = _FakeProc()
    stoppable._end_tree(proc, notes)
    assert proc.killed, "the root is still ended"
    assert any("may still be running" in n for n in notes) is says, notes
    run = stoppable.CommandRun(stopped=True, notes=notes)
    content = stoppable.command_result(run, what="bash command", timeout=60).content
    assert ("may still be running" in content) is says


def test_a_group_kill_that_is_refused_says_the_command_may_still_be_running(monkeypatch):
    """POSIX: a refused group kill has not ended the tree either; a group that
    is already gone has."""
    monkeypatch.setattr(stoppable, "_WINDOWS", False)
    if not hasattr(stoppable.signal, "SIGKILL"):
        monkeypatch.setattr(stoppable.signal, "SIGKILL", 9, raising=False)
    for error, says in ((PermissionError, True), (ProcessLookupError, False)):
        def refuse(_pid, _sig, error=error):
            raise error()

        monkeypatch.setattr(stoppable.os, "killpg", refuse, raising=False)
        notes: list = []
        stoppable._end_tree(_FakeProc(), notes)
        assert any("may still be running" in n for n in notes) is says, (error, notes)


# -- fix round 2: the tree is paused before it is ended (win_tree) ---------------

def _fake_win(monkeypatch, *, started, children, unendable=()):
    """win_tree over a fake Win32: a handle is its pid; *started* maps pid to its
    start time; *children* is the process listing; *unendable* refuse to end."""
    from types import SimpleNamespace
    from server.engine_rebuild.tools import win_tree
    calls = {"paused": [], "resumed": [], "ended": [], "closed": []}
    kernel = SimpleNamespace(
        OpenProcess=lambda _access, _inherit, pid: pid if pid in started else 0,
        CloseHandle=lambda h: calls["closed"].append(h),
        WaitForSingleObject=lambda h, _ms: 0x102,                       # all still alive
        TerminateProcess=lambda h, _code: (calls["ended"].append(h), h not in unendable)[1])
    ntdll = SimpleNamespace(NtSuspendProcess=lambda h: (calls["paused"].append(h), 0)[1],
                            NtResumeProcess=lambda h: (calls["resumed"].append(h), 0)[1])
    monkeypatch.setattr(win_tree, "_api", lambda: (None, kernel, ntdll, None))
    monkeypatch.setattr(win_tree, "_started", lambda _api, h: started[h])
    monkeypatch.setattr(win_tree, "_children", lambda _api: children)
    return win_tree, calls


def test_the_pause_takes_the_whole_tree_top_down_and_never_a_reused_pid(monkeypatch):
    """100 started 200, which started 300; 400 lists 100 as its parent but is
    older than 100 -- a pid Windows reused -- and is never touched."""
    win_tree, calls = _fake_win(monkeypatch, started={100: 10, 200: 20, 300: 30, 400: 5},
                                children={100: [200, 400], 200: [300]})
    handles = win_tree.freeze(100)
    assert calls["paused"] == [100, 200, 300] and sorted(handles) == [100, 200, 300]
    assert 400 in calls["closed"] and 400 not in calls["paused"]


def test_what_the_kill_missed_is_ended_and_nothing_is_left_paused(monkeypatch):
    win_tree, calls = _fake_win(monkeypatch, started={100: 10, 200: 20}, children={100: [200]},
                                unendable={200})
    assert win_tree.end_frozen(win_tree.freeze(100)) == 1, "one could not be ended"
    assert calls["ended"] == [100, 200] and calls["resumed"] == [200], "never left paused"
    assert sorted(calls["closed"]) == [100, 200]


def test_a_paused_process_the_kill_could_not_end_says_it_may_still_be_running(monkeypatch):
    win_tree, _calls = _fake_win(monkeypatch, started={999999: 1}, children={},
                                 unendable={999999})
    monkeypatch.setattr(stoppable, "_WINDOWS", True)
    monkeypatch.setattr(stoppable, "_taskkill_argv", lambda pid: [sys.executable, "-c", "pass"])
    notes: list = []
    stoppable._end_tree(_FakeProc(), notes)
    assert notes == [stoppable._CHILDREN_LEFT], "taskkill said 0, but one paused process lived"


def test_with_no_win32_calls_nothing_is_paused_and_the_kill_runs_as_before(monkeypatch):
    from server.engine_rebuild.tools import win_tree

    def missing():
        raise AttributeError("no WinDLL here")

    monkeypatch.setattr(win_tree, "_api", missing)
    assert win_tree.freeze(1234) == [] and win_tree.end_frozen([]) == 0


def test_a_listing_that_fails_part_way_still_hands_back_what_it_paused(monkeypatch):
    """Nothing paused is ever lost: a failed listing after the root was paused
    returns the root, so the kill's clean-up still ends (or resumes) it."""
    from server.engine_rebuild.tools import win_tree
    win_tree_, calls = _fake_win(monkeypatch, started={100: 10}, children={})

    def broken(_api):
        raise OSError("listing refused")

    monkeypatch.setattr(win_tree, "_children", broken)
    handles = win_tree_.freeze(100)
    assert handles == [100] and calls["paused"] == [100]
    assert win_tree_.end_frozen(handles) == 0 and calls["ended"] == [100]
