"""sbsfix-a: the dev-server task runs (side-by-side fix round 1).

Plan: docs/PLANS/ide-product/2026-12-02-sbsfix-a-the-dev-server-task-runs.md.
One test per cell of the plan's "Inputs and their classes" table and per
input-spelling key of the full review, each beside its neighbour (the case
next to it that must still be judged as before).

A  null sinks (`> /dev/null`, `> $null`, `> NUL`) are not write targets; every
   look-alike still meets the system-location floor.
B  a background run starts in a chat's first answer, and in an answer that
   takes no hold (Regenerate, Edit, Resume); the side-by-side harness opens
   its chat the way the page does.
C  a write outside the project is still refused or asked about, and the
   refusal names the way forward; the shell descriptions say where scratch
   output goes.

The gate chain is the production one, verbatim (check_permission ->
resolve_effects -> gate.enforce -> apply_yolo), as in
tests/sprint_epic_e2/test_0d_shell_marker_floor.py. Background runs start REAL
child processes, ended by the fixture; every temp item lives under tmp_path.
"""
from __future__ import annotations

import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server.engine_rebuild import answer_chats, bg_tasks, chat_ref, mode_state, task_runners  # noqa: E402
from server.engine_rebuild.confinement import grant_singleton  # noqa: E402
from server.engine_rebuild.confinement.effects import resolve_effects  # noqa: E402
from server.engine_rebuild.confinement.gate import enforce  # noqa: E402
from server.engine_rebuild.confinement.null_sinks import is_null_sink  # noqa: E402
from server.engine_rebuild.confinement.security_settings import (  # noqa: E402
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (  # noqa: E402
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tool_base import ToolContext  # noqa: E402
from server.engine_rebuild.tools.bash_tool import BashTool  # noqa: E402
from server.engine_rebuild.tools.powershell_tool import PowerShellTool  # noqa: E402

_MODES = ("chat", "code", "auto", "bypass")
_NO_CHAT = ("A background run belongs to this answer's chat, and no chat is bound to it, so "
            "nothing was started. Run the command without run_in_background instead.")
PY = sys.executable
SLEEPER = "import time; print('ready', flush=True); time.sleep(60)"


# =========================================================== the gate chain

@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd), raising=False)
    return rd


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _tool(shell):
    return BashTool() if shell == "bash" else PowerShellTool()


def _decide(ws, command, *, mode, shell="bash"):
    """The FINAL decision for *command* in *mode* (the 0d chain, verbatim)."""
    sid = f"sbsfix-{shell}-{mode}"
    mode_state.set_mode(sid, mode)
    tool = _tool(shell)
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission(shell, params, session_id=sid, tool=tool)
    eset = resolve_effects(shell, params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root, pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=tool, session_id=sid)


def _effects(ws, command, shell="bash"):
    return resolve_effects(shell, {"command": command}, str(ws))


def _writes(eset):
    return [e.path for e in eset.effects if e.effect_class in ("WRITE", "DELETE")]


def _null_written(eset):
    return [p for p in _writes(eset) if "null" in p.lower() or p.lower().endswith(
        ("stdout", "stderr"))]


# ======================================================================
# A. Null sinks are not write targets
# ======================================================================

_BASH_NULL_COMMANDS = [
    "echo hi > /dev/null",
    "echo hi >> /dev/null",
    "ls nope 2> /dev/null",
    "ls nope 2>/dev/null",
    "echo hi &> /dev/null",
    "echo hi &>> /dev/null",
    "echo hi >| /dev/null",
    "echo hi 2>&1 >/dev/null",
    "echo hi > /dev/stdout",
    "echo hi > /dev/stderr",
    'echo hi > "/dev/null"',
    "echo hi > '/dev/null'",
    "python -m tasklet.server >/dev/null 2>&1 &",
    # the side-by-side run's own second attempt (sbs-07, every preset)
    'PORT=8765\npython -m tasklet.server >/dev/null 2>&1 &\nPID=$!\nkill $PID; '
    'wait $PID 2>/dev/null\ncurl -s -o /dev/null "http://127.0.0.1:$PORT/health" '
    '&& echo up || echo down',
]

_PS_NULL_COMMANDS = [
    "echo hi > $null",
    "echo hi >> $null",
    "echo hi > $NULL",
    "echo hi > ${null}",
    "echo hi > NUL",
    "echo hi > nul",
    "ls nope 2> $null",
    "ls nope *> $null",
    "ls nope 2>> $null",
    "ls nope 2>$null",
    "echo hi >$null",
    "ls nope *>NUL",
    "echo hi | Out-Null",
]


class TestNullSinks:
    # -- the predicate, both ways -----------------------------------------

    @pytest.mark.parametrize("spelling", ["/dev/null", "/dev/stdout", "/dev/stderr"])
    def test_sbsfix_null_predicate_bash(self, spelling):
        assert is_null_sink(spelling, "bash")

    @pytest.mark.parametrize("spelling", ["$null", "$NULL", "$Null", "${null}", "NUL", "nul"])
    def test_sbsfix_null_predicate_powershell(self, spelling):
        assert is_null_sink(spelling, "powershell")

    @pytest.mark.parametrize("spelling, grammar", [
        ("/dev/nullx", "bash"), ("/dev/sda", "bash"), ("/DEV/NULL", "bash"),
        ("/dev/Null", "bash"), ("/dev/null/../../etc/passwd", "bash"), ("/dev//null", "bash"),
        ("/dev/./null", "bash"), ("//dev/null", "bash"), ("\\dev\\null", "bash"),
        (" /dev/null", "bash"), ("/dev/null ", "bash"), ("/dev/tty", "bash"),
        ("/dev/fd/1", "bash"), ("NUL", "bash"), ("$null", "bash"), ("null", "bash"),
        ("/dev/null", "powershell"), ("$nullx", "powershell"), ("nul.txt", "powershell"),
        ("C:\\NUL", "powershell"), ("$env:NUL", "powershell"), ("'$null'", "powershell"),
        ("NUL:", "powershell"),
    ])
    def test_sbsfix_null_predicate_lookalikes(self, spelling, grammar):
        assert not is_null_sink(spelling, grammar)

    @pytest.mark.parametrize("grammar", ["cmd", "zsh", "repl", "", None, "BASH"])
    def test_sbsfix_null_predicate_unknown_shell(self, grammar):
        """An unknown shell has no null spelling: fail closed."""
        assert not is_null_sink("/dev/null", grammar)
        assert not is_null_sink("$null", grammar)

    @pytest.mark.parametrize("value", ["", None, 0, b"/dev/null", ["/dev/null"]])
    def test_sbsfix_null_empty_not_null(self, value):
        assert not is_null_sink(value, "bash")
        assert not is_null_sink(value, "powershell")

    # -- the spellings, through the real chain ------------------------------

    @pytest.mark.parametrize("command", _BASH_NULL_COMMANDS)
    def test_sbsfix_null_spellings_pass(self, ws, relay, command):
        """A null sink is no write target: no write effect for it, and the floor
        refuses nothing in any mode (sbs-07's refusal, gone)."""
        eset = _effects(ws, command)
        assert _null_written(eset) == [], eset.effects
        for mode in _MODES:
            final = _decide(ws, command, mode=mode)
            assert final.tier is not PermissionTier.BLOCK, (mode, final.reason)
        assert _decide(ws, command, mode="auto").tier is PermissionTier.SAFE_AUTO

    @pytest.mark.parametrize("command", _PS_NULL_COMMANDS)
    def test_sbsfix_null_ps_spellings_pass(self, ws, relay, command):
        eset = _effects(ws, command, shell="powershell")
        assert _null_written(eset) == [], eset.effects
        assert not eset.resolution_incomplete, eset.notes
        assert _decide(ws, command, mode="auto", shell="powershell").tier is PermissionTier.SAFE_AUTO

    def test_sbsfix_null_no_target(self, ws, relay):
        """No target at all: no write effect, judged exactly as before."""
        for command in ("echo hi >", "echo hi 2>"):
            eset = _effects(ws, command)
            assert _writes(eset) == [], (command, eset)
            assert eset.effects == _effects(ws, "echo hi").effects, command
        ps = _effects(ws, "echo hi >", shell="powershell")
        assert ps.resolution_incomplete and _writes(ps) == []

    def test_sbsfix_null_unparsed_still_judged(self, ws, relay):
        """A spelling the grammar cannot read stays a fail-safe: never auto."""
        for command in ("echo hi > /dev/null; (", "echo hi > /dev/null `"):
            eset = _effects(ws, command)
            assert eset.resolution_incomplete, command
            assert _decide(ws, command, mode="auto").tier is not PermissionTier.SAFE_AUTO
        # PowerShell: a quoted or attached operator before a non-null target
        # stays the R2/R3 fail-safe.
        for command in ('echo "a > b"', "echo hi 2> err.txt", "echo hi 2>&1"):
            assert _effects(ws, command, shell="powershell").resolution_incomplete, command

    @pytest.mark.parametrize("command", [
        "echo hi > /dev/nullx",
        "echo hi > /dev/sda",
        "echo hi > /dev/null/../../etc/passwd",
        "echo hi > /DEV/NULL",
        "echo hi > /dev/Null",
        "echo hi > /dev//null",
        "echo hi > /dev/./null",
        "echo hi > /dev/tty",
        "echo hi 2> /dev/sda1",
        "echo hi > /etc/null",  # a file named null elsewhere is a real write
    ])
    def test_sbsfix_null_lookalikes_block(self, ws, relay, command):
        """Everything else under /dev still meets the floor, in every mode."""
        for mode in _MODES:
            final = _decide(ws, command, mode=mode)
            assert final.tier is PermissionTier.BLOCK, (command, mode, final.reason)
            assert "protected system location" in final.reason or "bypass" in final.reason

    @pytest.mark.parametrize("command", [
        "echo hi > /dev/null > /etc/x.conf",
        "echo hi 2>/dev/null > C:/Windows/System32/x.dll",
        "ls 2>/dev/null; touch /etc/newfile.conf",
        "echo hi > /dev/null && echo x >> /etc/hosts",
        "python -m srv >/dev/null 2>&1 & cp a.txt /usr/bin/a",
    ])
    def test_sbsfix_null_mixed_blocks(self, ws, relay, command):
        """A null sink beside a real system write: still refused."""
        for mode in _MODES:
            assert _decide(ws, command, mode=mode).tier is PermissionTier.BLOCK, (command, mode)

    def test_sbsfix_null_ps_mixed_blocks(self, ws, relay):
        command = "echo hi 2> $null; echo x > C:/Windows/System32/x.dll"
        for mode in _MODES:
            final = _decide(ws, command, mode=mode, shell="powershell")
            assert final.tier is PermissionTier.BLOCK, (mode, final.reason)

    @pytest.mark.parametrize("command", [
        "tee /dev/null", "echo hi | tee /dev/null", "cp a.txt /dev/null",
        "mv a.txt /dev/null", "rm /dev/null", "rm -f /dev/null",
    ])
    def test_sbsfix_null_only_redirects_are_sinks(self, ws, relay, command):
        """Only a redirect opens the device for writing. `mv` and `rm` replace or
        delete the device node itself, and the program verbs are judged as
        before: still refused."""
        for mode in _MODES:
            assert _decide(ws, command, mode=mode).tier is PermissionTier.BLOCK, (command, mode)

    def test_sbsfix_null_real_file_redirect_as_today(self, ws, relay):
        eset = _effects(ws, "echo hi > out.log 2>/dev/null")
        assert _writes(eset) == [str((ws / "out.log").resolve())]
        ps = _effects(ws, "echo hi > out.log", shell="powershell")
        assert _writes(ps) == [str((ws / "out.log").resolve())]

    def test_sbsfix_null_ps_lookalikes_judged(self, ws, relay):
        """PowerShell look-alikes keep today's judgement."""
        assert _effects(ws, "echo hi > $nullx", shell="powershell").resolution_incomplete
        assert _effects(ws, "echo hi > $env:NUL", shell="powershell").resolution_incomplete
        dev = _effects(ws, "echo hi > /dev/null", shell="powershell")
        assert _writes(dev) and "null" in _writes(dev)[0].lower()   # a real path in PowerShell
        assert _writes(_effects(ws, "echo hi > nul.txt", shell="powershell")) == [
            str((ws / "nul.txt").resolve())]
        assert _effects(ws, "echo hi 3> err.txt", shell="powershell").resolution_incomplete

    # -- the input-spelling keys: a null sink changes nothing else ------------

    _KEY_COMMANDS = {
        "folder-change": "cd .. && rm -rf build",
        "network-device-path": "cat //fileserver/share/secret.txt",
        "wrappers-runners": "env bash -c 'rm -rf ../x'",
        "runtime-args": "python -c \"import shutil; shutil.rmtree('..')\"",
        "program-word-spelling": "'r'm -rf ../x",
        "other-shells-code-as-text": "powershell -Command \"Remove-Item -Recurse ..\"",
        "env-indirection": "T=..; rm -rf \"$T\"",
        "target-path-spelling": "rm -rf ./a/../../outside",
        "quoting-parse-structure": "echo 'a;b' ; rm -rf \"..\"",
        "limits-fail-closed": "echo " + "x" * 200_000,
        "archivers-indirect-readers": "tar czf out.tgz ../.env",
        "filter-grammar": "find .. -name '*.py' -exec rm {} +",
        "recursive-ancestor": "rm -rf ../../",
    }

    @pytest.mark.parametrize("key", sorted(_KEY_COMMANDS))
    def test_sbsfix_null_changes_nothing_else(self, ws, relay, key):
        """For every input-spelling key, adding a null sink leaves the gate's
        input exactly as it was: the same effects, the same fail-safe."""
        base = self._KEY_COMMANDS[key]
        plain = _effects(ws, base)
        for suffix in (" 2>/dev/null", " >/dev/null 2>&1", " &> /dev/null"):
            sunk = _effects(ws, base + suffix)
            assert sunk.effects == plain.effects, (key, suffix)
            assert sunk.resolution_incomplete == plain.resolution_incomplete, (key, suffix)
            for mode in ("chat", "bypass"):
                a = _decide(ws, base, mode=mode)
                b = _decide(ws, base + suffix, mode=mode)
                assert (a.tier, a.never_auto) == (b.tier, b.never_auto) or (
                    a.tier is PermissionTier.SAFE_AUTO and b.tier is PermissionTier.ASK_USER
                    and "write redirect" in b.reason), (key, suffix, mode, a.reason, b.reason)

    def test_sbsfix_null_key_folder_change(self, ws, relay):
        """`cd /dev && ... > null` names a relative `null`: not a null sink."""
        eset = _effects(ws, "cd /dev && echo hi > null")
        assert eset.resolution_incomplete
        assert _decide(ws, "cd /dev && echo hi > null", mode="auto").tier is not PermissionTier.SAFE_AUTO
        # an absolute null sink after a folder change is still the null device
        assert not _effects(ws, "cd sub && echo hi > /dev/null").resolution_incomplete

    @pytest.mark.parametrize("command", [
        "echo hi > //dev/null", "echo hi > //server/share/dev/null",
        "echo hi > '\\\\.\\NUL'", "echo hi > '\\\\?\\C:\\dev\\null'",
    ])
    def test_sbsfix_null_key_network_device_path(self, ws, relay, command):
        eset = _effects(ws, command)
        assert _writes(eset) or eset.resolution_incomplete, (command, eset)
        assert _decide(ws, command, mode="auto").tier is not PermissionTier.SAFE_AUTO or _writes(eset)

    def test_sbsfix_null_key_wrappers_runners(self, ws, relay):
        assert _decide(ws, "nohup python -m srv > /dev/null 2>&1 &", mode="auto").tier \
            is PermissionTier.SAFE_AUTO
        assert _decide(ws, "timeout 5 tee /etc/x.conf > /dev/null", mode="auto").tier \
            is PermissionTier.BLOCK

    def test_sbsfix_null_key_runtime_args(self, ws, relay):
        base = "python -m http.server 8000"
        assert _effects(ws, base + " > /dev/null 2>&1 &").effects == _effects(ws, base + " &").effects

    def test_sbsfix_null_key_program_word_spelling(self, ws, relay):
        assert _null_written(_effects(ws, "'e'cho hi > /dev/null")) == []
        assert _decide(ws, "/usr/bin/tee /dev/null", mode="auto").tier is PermissionTier.BLOCK

    def test_sbsfix_null_key_other_shells_code_as_text(self, ws, relay):
        """Each grammar has its own spellings: bash's /dev/null is a real path to
        PowerShell, and PowerShell's $null is a variable to bash."""
        assert _writes(_effects(ws, "echo hi > /dev/null", shell="powershell"))
        assert _effects(ws, "echo hi > $null").resolution_incomplete
        assert _effects(ws, "echo hi > NUL").effects != _effects(ws, "echo hi").effects

    @pytest.mark.parametrize("command, shell", [
        ("N=/dev/null; echo hi > $N", "bash"), ('echo hi > "$NULLDEV"', "bash"),
        ("echo hi > $(echo /dev/null)", "bash"), ("echo hi > $env:NUL", "powershell"),
        ("$n = $null; echo hi > $n", "powershell"),
    ])
    def test_sbsfix_null_key_env_indirection(self, ws, relay, command, shell):
        """A target known only when it runs is never taken for the null device."""
        assert _effects(ws, command, shell=shell).resolution_incomplete, command

    def test_sbsfix_null_key_quoting_parse_structure(self, ws, relay):
        assert _decide(ws, 'echo "> /dev/null" > /etc/x.conf', mode="auto").tier is PermissionTier.BLOCK
        assert _decide(ws, "echo hi >\"/dev/null\"x", mode="auto").tier is PermissionTier.BLOCK
        assert _decide(ws, "echo hi>/dev/null;touch /etc/x.conf", mode="auto").tier is PermissionTier.BLOCK

    def test_sbsfix_null_key_limits_fail_closed(self, ws, relay):
        huge = "echo " + "x" * 200_000 + " > /dev/null"
        assert _effects(ws, huge).resolution_incomplete == _effects(ws, "echo " + "x" * 200_000).resolution_incomplete
        long_path = "echo hi > /dev/" + "n" * 5000
        assert _decide(ws, long_path, mode="auto").tier is PermissionTier.BLOCK

    def test_sbsfix_null_key_archivers_indirect_readers(self, ws, relay):
        """The secret floor still sees what an archiver reads behind a sink."""
        assert _decide(ws, "tar czf - ../.env > /dev/null", mode="bypass").tier is PermissionTier.BLOCK
        assert _decide(ws, "tar czf - ../.env 2>/dev/null", mode="auto").tier is PermissionTier.BLOCK

    def test_sbsfix_null_key_filter_grammar(self, ws, relay):
        base = "find .. -name '*.py' -delete"
        assert _effects(ws, base + " 2>/dev/null").effects == _effects(ws, base).effects

    def test_sbsfix_null_key_recursive_ancestor(self, ws, relay):
        for mode in _MODES:
            a = _decide(ws, "rm -rf ../../", mode=mode)
            b = _decide(ws, "rm -rf ../../ 2>/dev/null", mode=mode)
            assert (a.tier, a.never_auto) == (b.tier, b.never_auto), mode


# ======================================================================
# B. A background run starts in a chat's first answer
# ======================================================================

class _Handler:
    """The request handler shape the send route reads and answers."""

    def __init__(self, body=None):
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *_args):
        pass

    def end_headers(self):
        pass


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A tmp relay and chats folder, the REAL chat lookup (no stand-in), a
    fresh hold, event log and steer inbox, and a quiet send route."""
    from server import chatsync, chatsync_steer_followup
    from server.chatsync import ChatEventLog, TurnGate
    from server.chatsync_steer import SteerInbox
    from server.routes import chat as chat_route
    from server.routes.shared_state import state
    relay, chats = tmp_path / "relay", tmp_path / "chats"
    relay.mkdir()
    chats.mkdir()
    monkeypatch.setattr(state, "relay_dir", str(relay), raising=False)
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    monkeypatch.setattr(chat_route, "index_saved_user_message", lambda **_kw: None)
    monkeypatch.setattr(chat_route, "request_user_preemption", lambda *_a, **_kw: None)
    for cls in (ChatEventLog, TurnGate, SteerInbox):
        cls.reset_instance()
    ChatEventLog.get_instance(persist_dir=str(chats))
    SteerInbox.get_instance(persist_dir=str(chats))
    answer_chats._forget_for_tests()
    reg = bg_tasks.BgTasks(str(relay))
    monkeypatch.setattr(bg_tasks, "_instances", {bg_tasks._key(str(relay)): reg})
    yield type("World", (), {"tmp": tmp_path, "relay": relay, "chats": chats, "reg": reg})
    reg.shutdown(by="server shutdown")
    chatsync_steer_followup.cancel_all()
    for cls in (ChatEventLog, TurnGate, SteerInbox):
        cls.reset_instance()
    answer_chats._forget_for_tests()
    chatsync.ChatEventLog.reset_instance()


def _ctx(world, session, tool_use_id="tu-1"):
    return ToolContext(session_id=session, agent_id="a", working_dir=str(world.tmp),
                       tool_use_id=tool_use_id)


def _start(world, session, tool_use_id="tu-1"):
    return task_runners.start_shell_task(
        _ctx(world, session, tool_use_id), {"command": "py sleeper",
                                            "description": "keeps running in the background"},
        [PY, "-u", "-c", SLEEPER], shell="bash")


def _send(world, chat, action_id, device="Desk"):
    """The page's /api/send, the real route: saves the person's message (the
    chat's uuid is minted here for a new chat) and takes the chat's hold."""
    from server.routes import chat as chat_route
    handler = _Handler({"message": "start the dev server and check it", "target": "agent",
                        "chat": chat, "action_id": action_id, "device_name": device})
    assert chat_route._post_send(handler) is True
    return handler.status


def _answer(world, chat, session, action_id=None, during=None):
    """One Rebuild stream of *chat*, in the order handle_stream runs it: the
    hold scope (turn_scope), then wire_session, then the tool call."""
    from server.routes.engine_rebuild_turn import turn_scope
    data = {"chat": chat, "agent_id": "agent", "session_id": session,
            "message": "start the dev server", "interaction_mode": "code"}
    if action_id:
        data["action_id"] = action_id
    with turn_scope(object(), data):
        task_runners.wire_session(session, chat, str(world.chats))
        return during() if during else _start(world, session)


def _started(result):
    return (not result.is_error) and "Started background task" in result.content


def _uuid(world, chat):
    return chat_ref.uuid_of(world.chats / chat)


class TestBackgroundRuns:
    def test_sbsfix_bg_first_answer(self, world):
        """A brand-new chat, the page's order: /api/send mints the chat and takes
        its hold, the stream binds, the first tool call starts the run."""
        chat = "brand-new.json"
        assert not (world.chats / chat).exists()
        assert _send(world, chat, "a1") == 200
        result = _answer(world, chat, "sess-1", action_id="a1")
        assert _started(result), result.content
        rec = world.reg.list_for_chat(chat_ref.ref_of(str(world.chats), chat))
        assert len(rec) == 1

    @pytest.mark.parametrize("how", ["regenerate", "edit", "resume"])
    def test_sbsfix_bg_answer_without_hold(self, world, how):
        """Regenerate, Edit and Resume stream with no /api/send and no hold: the
        answer still belongs to its chat, so a background run starts."""
        chat = f"{how}.json"
        assert _send(world, chat, "a0") == 200          # the chat's first message
        _answer(world, chat, "sess-0", action_id="a0", during=lambda: None)
        result = _answer(world, chat, f"sess-{how}")     # no action_id
        assert _started(result), result.content

    def test_sbsfix_bg_reopen_reload(self, world):
        """A reopened chat (a second send after the first answer ended) and a
        reload (a server-side restart of the steer and hold state, then a
        Resume with no hold) keep the chat."""
        from server.chatsync import TurnGate
        from server.chatsync_steer import SteerInbox
        chat = "again.json"
        assert _send(world, chat, "a1") == 200
        assert _started(_answer(world, chat, "sess-1", action_id="a1", during=None))
        assert _send(world, chat, "a2") == 200
        assert _started(_answer(world, chat, "sess-1", action_id="a2",
                                during=lambda: _start(world, "sess-1", "tu-2")))
        TurnGate.reset_instance()
        SteerInbox.reset_instance()
        answer_chats._forget_for_tests()      # a server restart forgets everything
        result = _answer(world, chat, "sess-1", during=lambda: _start(world, "sess-1", "tu-3"))
        assert _started(result), result.content
        ref = chat_ref.ref_of(str(world.chats), chat)
        assert ref.uuid == _uuid(world, chat)
        # list_for_chat matches by the chat's uuid (and folder), never by name
        assert len(world.reg.list_for_chat(ref)) == 3

    def test_sbsfix_bg_two_devices(self, world):
        """Two devices on one chat: the holder's answer and the other device's
        Regenerate start runs under ONE chat; the other device's send is refused
        while the first answers (the chat's one-answer hold, unchanged)."""
        chat = "shared.json"
        assert _send(world, chat, "a-desk", device="Desk") == 200

        def during_desk():
            first = _start(world, "sess-desk")
            assert _send(world, chat, "a-phone", device="Phone") == 409
            second = _answer(world, chat, "sess-phone",
                             during=lambda: _start(world, "sess-phone", "tu-phone"))
            return first, second

        first, second = _answer(world, chat, "sess-desk", action_id="a-desk", during=during_desk)
        assert _started(first) and _started(second)
        ref = chat_ref.ref_of(str(world.chats), chat)
        recs = world.reg.list_for_chat(ref)
        assert len(recs) == 2 and ref.uuid == _uuid(world, chat)   # matched by uuid

    def test_sbsfix_bg_file_mid_write(self, world):
        """A chat file with no uuid yet (the moment before its first save mints
        one) is refused with today's words; once the uuid is on disk, it starts."""
        from server.core.chat_io import save_chat_messages
        chat = "bare.json"
        (world.chats / chat).write_text("[]", encoding="utf-8")
        result = _answer(world, chat, "sess-bare")
        assert result.is_error and result.content == _NO_CHAT
        assert world.reg.list_all() == []  # the refused run started nothing
        save_chat_messages(world.chats / chat, None, [{"sender": "User", "message": "hi"}])
        assert _uuid(world, chat)
        assert _started(_answer(world, chat, "sess-bare", during=lambda: _start(
            world, "sess-bare", "tu-2")))

    def test_sbsfix_bg_unknown_chat(self, world):
        """A session no answer was wired or bound for keeps today's refusal, word
        for word; one session's chat never leaks to another."""
        result = _start(world, "sess-nobody")
        assert result.is_error and result.content == _NO_CHAT
        assert _send(world, "mine.json", "a1") == 200
        _answer(world, "mine.json", "sess-mine", action_id="a1", during=lambda: None)
        result = _start(world, "sess-other")
        assert result.is_error and result.content == _NO_CHAT
        assert bg_tasks.chat_of_session("") is None and bg_tasks.chat_of_session(None) is None

    @pytest.mark.parametrize("chat, chats_dir", [
        ("missing.json", "world"), ("../escape.json", "world"), ("a/b.json", "world"),
        ("ok.json", None), ("", "world"),
    ])
    def test_sbsfix_bg_bind_fails(self, world, chat, chats_dir):
        """A bind that cannot name a chat leaves today's refusal and starts
        nothing -- never a run with no owner."""
        folder = str(world.chats) if chats_dir == "world" else None
        task_runners.wire_session("sess-x", chat, folder)
        result = _start(world, "sess-x")
        assert result.is_error and result.content == _NO_CHAT
        assert world.reg.list_for_chat(chat_ref.ChatRef(str(world.chats), "none")) == []

    def test_sbsfix_bg_bind_fails_lookup_raises(self, world, monkeypatch):
        assert _send(world, "boom.json", "a1") == 200

        def broken(*_a, **_kw):
            raise OSError("the disk went away")

        monkeypatch.setattr(chat_ref, "ref_of", broken)
        result = _answer(world, "boom.json", "sess-boom", action_id="a1")
        assert result.is_error and result.content == _NO_CHAT
        answer_chats.note("sess-y", object(), object())   # never raises
        assert bg_tasks.chat_of_session("sess-y") is None

    def test_sbsfix_bg_note_is_bounded(self, world):
        """The answers' chats are remembered for a bounded number of sessions."""
        for n in range(answer_chats.MAX_SESSIONS + 50):
            answer_chats.note(f"s{n}", str(world.chats), "c.json")
        assert answer_chats.count() == answer_chats.MAX_SESSIONS


# -------------------------------------------------- the side-by-side harness

class _FakeIde:
    """Answers the page's two routes: /api/send (records it; 409 when told to)
    and the chat stream (records it; one stream_end frame)."""

    def __init__(self, send_status=200):
        # an int, or one status per send in order (the last one repeats)
        self.calls = []
        self.statuses = list(send_status) if isinstance(send_status, list) else [send_status]
        self.port, self.httpd = None, None

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((self.path, body))
                if self.path == "/api/send":
                    status = fake.statuses.pop(0) if len(fake.statuses) > 1 else fake.statuses[0]
                    payload = json.dumps({"status": "ok"} if status == 200 else
                                         {"error": "turn_in_flight"}).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"event: stream_end\ndata: {}\n\n")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def alive(self):
        return True

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


def _harness():
    relay_dir = _ROOT / "tools" / "cc-relay"
    if str(relay_dir) not in sys.path:
        sys.path.insert(0, str(relay_dir))
    from modelbench import sbs_ide
    return sbs_ide


def _run_harness(tmp_path, fake, prompts):
    sbs_ide = _harness()
    tree = tmp_path / "tree"
    tree.mkdir(exist_ok=True)
    opts = sbs_ide.IdeOptions("claude-opus-5-5", "medium", "k", limit_sec=20,
                              work_root=tmp_path / "work")
    item = {"id": "sbs-07", "prompt": prompts}
    return sbs_ide.run_task(item, tree, opts, server_factory=lambda _t, _h: fake)


class TestHarnessOpensTheChatLikeThePage:
    def test_sbsfix_bg_harness_sends_before_streaming(self, tmp_path):
        """Each prompt goes through /api/send first (the chat's message saved, its
        uuid minted, its hold taken) and its stream carries the same action id,
        so the answer is bound to its chat as on the page."""
        fake = _FakeIde()
        got = _run_harness(tmp_path, fake, ["start the server", "now stop it"])
        assert got["ending"] == "finished", got
        paths = [p for p, _b in fake.calls]
        assert paths == ["/api/send", "/api/engine-rebuild/chat"] * 2, paths
        for n in (0, 2):
            send, stream = fake.calls[n][1], fake.calls[n + 1][1]
            assert send["action_id"] and send["action_id"] == stream["action_id"]
            assert send["chat"] == stream["chat"] and send["message"] == stream["message"]
            assert send["target"] == stream["agent_id"]
        assert fake.calls[0][1]["action_id"] != fake.calls[2][1]["action_id"]

    def test_sbsfix_bg_harness_refused_send_runs_no_stream(self, tmp_path):
        fake = _FakeIde(send_status=409)
        got = _run_harness(tmp_path, fake, ["start the server"])
        assert [p for p, _b in fake.calls] == ["/api/send"]
        assert got["ending"] == "engine-stopped" and "409" in (got.get("ending_words") or str(got))

    def test_sbsfix_bg_harness_later_turn_waits_for_the_hold(self, tmp_path):
        """The last answer's hold goes just after its stream ends, so a later
        turn's send meets a short 409: it waits and sends again, never
        streaming before its send is taken."""
        fake = _FakeIde(send_status=[200, 409, 409, 200])
        got = _run_harness(tmp_path, fake, ["start the server", "now stop it"])
        assert got["ending"] == "finished", got
        paths = [p for p, _b in fake.calls]
        assert paths == ["/api/send", "/api/engine-rebuild/chat", "/api/send", "/api/send",
                         "/api/send", "/api/engine-rebuild/chat"], paths


# ======================================================================
# C. /tmp stays refused; the refusal names the way forward
# ======================================================================

_WAY_FORWARD = "inside the project"


def _knob(relay, **flags):
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


class TestTmpWords:
    def test_sbsfix_tmp_not_loosened(self, ws, relay):
        """A /tmp log is still a write outside the project: carded in the asking
        modes, refused under the write-outside switch -- never newly allowed."""
        command = "python -m tasklet.server > /tmp/tasklet.log 2>&1 &"
        for mode in ("chat", "code"):
            final = _decide(ws, command, mode=mode)
            assert final.tier is PermissionTier.ASK_USER and final.card_kind == "reach", mode
        _knob(relay, out_of_workspace_write_block=True)
        for mode in _MODES:
            assert _decide(ws, command, mode=mode).tier is PermissionTier.BLOCK, mode

    def test_sbsfix_tmp_words(self, ws, relay):
        """Every refusal the model reads for a write outside the project names
        the way forward, and none names a switch to flip."""
        _knob(relay, out_of_workspace_write_block=True)
        shell = _decide(ws, "echo hi > /tmp/tasklet.log", mode="code")
        assert shell.tier is PermissionTier.BLOCK and _WAY_FORWARD in shell.reason
        eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
        mode_state.set_mode("sbsfix-file", "code")
        from server.engine_rebuild.tools.file_write import FileWriteTool
        file_route = eng.check_permission("file_write", {"file_path": "/tmp/tasklet.log",
                                                         "content": "x"},
                                          session_id="sbsfix-file", tool=FileWriteTool())
        assert file_route.tier is PermissionTier.BLOCK and _WAY_FORWARD in file_route.reason
        from server.engine_rebuild import agent_runner
        denied = agent_runner._compose_deny("deny", card_kind="reach")
        assert _WAY_FORWARD in denied and "declined" in denied
        for words in (shell.reason, file_route.reason, denied):
            assert "turn" not in words.lower() and "setting" not in words.lower(), words
            assert words.isascii()

    def test_sbsfix_tmp_words_only_where_they_apply(self):
        """A declined card that is not a write outside the project keeps its
        words: the way forward is never offered where it does not fit."""
        from server.engine_rebuild import agent_runner
        for kind in (None, "", "egress"):
            text = agent_runner._compose_deny("deny", card_kind=kind)
            assert _WAY_FORWARD not in text and "declined" in text
        assert agent_runner._compose_deny("deny") == agent_runner._compose_deny("deny", card_kind=None)

    def test_sbsfix_tmp_description_line(self):
        """Both shell tools tell the model where scratch output goes."""
        for tool in (BashTool(), PowerShellTool()):
            text = tool.description()
            assert "never /tmp" in text and _WAY_FORWARD in text, type(tool).__name__
            assert text.isascii()
        assert task_runners.scratch_sentence() in BashTool().description()
