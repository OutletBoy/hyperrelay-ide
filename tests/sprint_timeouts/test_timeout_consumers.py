"""Every Tier-1 consumer actually READS the resolver.

WHY THESE ARE BEHAVIORAL AND NOT SOURCE GREPS. A grep for `resolve_timeout` in
repl_tool.py passes the moment the name appears anywhere in the file -- including
in a comment, an unused import, or a branch that never runs. What the user cares
about is the number that reaches the syscall, so each test below sets a stored
value and then observes the ``timeout=`` argument at the boundary the consumer
hands to the operating system (``subprocess.run``) or to the event loop
(``asyncio.wait_for``). A consumer wired back to a hardcoded constant fails here
even with the import still sitting at the top of the file -- which is exactly
what mutation proof (a) exercises, per-consumer.

Each consumer is covered TWICE: once for a numeric override (the value threads
through) and once for the unbounded state (``None`` reaches the boundary, which
is what subprocess and asyncio already read as "no limit"). The second case is
the one that would break under any implementation that treated no-limit as a
magic large number instead of a state.
"""
import asyncio

import pytest

from server.engine_rebuild import timeout_config as tc
from server.engine_rebuild.timeout_config import NO_LIMIT, save_timeout_overrides
from server.engine_rebuild.tool_base import ToolContext


@pytest.fixture
def relay(tmp_path, monkeypatch):
    """Point the resolver's shared-state lookup at a scratch relay dir.

    The resolver reads the live relay dir from shared_state when no relay_dir is
    passed -- the pattern protected_paths/grant_singleton already use -- so the
    consumers under test need no new plumbing to be testable."""
    d = tmp_path / "relay"
    d.mkdir()

    class _FakeState:
        relay_dir = str(d)

    monkeypatch.setattr(tc, "_shared_state", lambda: _FakeState())
    return str(d)


class _Captured(Exception):
    """Raised from the patched boundary to stop the consumer before it does real
    work, carrying the timeout it was about to use."""

    def __init__(self, timeout):
        self.timeout = timeout
        super().__init__(repr(timeout))


def _capture_subprocess(monkeypatch, module):
    def _fake_run(*args, **kwargs):
        raise _Captured(kwargs.get("timeout", "MISSING"))

    # stopall-d: the shell tools hand their command to the OS through
    # tools/stoppable.run_command (it ends the command on Stop); that call is
    # the boundary the timeout reaches. A module still on subprocess.run is
    # patched there.
    if hasattr(module, "run_command"):
        monkeypatch.setattr(module, "run_command", _fake_run)
    else:
        monkeypatch.setattr(module.subprocess, "run", _fake_run)


def _timeout_reaching_subprocess(monkeypatch, module, run):
    _capture_subprocess(monkeypatch, module)
    try:
        run()
    except _Captured as c:
        return c.timeout
    pytest.fail("the consumer never reached the OS boundary (run_command / subprocess.run)")


# ---------------------------------------------------------------------------
# repl / bash / powershell -- subprocess consumers
# ---------------------------------------------------------------------------

def _ctx(tmp_path):
    return ToolContext(session_id="s", agent_id="a", working_dir=str(tmp_path))


@pytest.mark.parametrize("key,module_name,tool_name,params", [
    ("repl", "server.engine_rebuild.tools.repl_tool", "ReplTool", {"code": "pass"}),
    ("bash", "server.engine_rebuild.tools.bash_tool", "BashTool", {"command": "true"}),
    ("powershell", "server.engine_rebuild.tools.powershell_tool", "PowerShellTool",
     {"command": "echo hi"}),
])
def test_subprocess_tool_uses_the_stored_value(key, module_name, tool_name, params,
                                               relay, tmp_path, monkeypatch):
    import importlib
    module = importlib.import_module(module_name)
    if tool_name == "PowerShellTool":
        monkeypatch.setattr(module, "_pwsh_executable", lambda: "pwsh")
    save_timeout_overrides(relay, {key: 1234})
    tool = getattr(module, tool_name)()
    got = _timeout_reaching_subprocess(
        monkeypatch, module, lambda: tool.execute(dict(params), _ctx(tmp_path))
    )
    assert got == 1234, f"{key}: {got!r} reached subprocess, not the stored 1234"


@pytest.mark.parametrize("key,module_name,tool_name,params", [
    ("repl", "server.engine_rebuild.tools.repl_tool", "ReplTool", {"code": "pass"}),
    ("bash", "server.engine_rebuild.tools.bash_tool", "BashTool", {"command": "true"}),
    ("powershell", "server.engine_rebuild.tools.powershell_tool", "PowerShellTool",
     {"command": "echo hi"}),
])
def test_subprocess_tool_no_limit_reaches_the_boundary_as_none(
        key, module_name, tool_name, params, relay, tmp_path, monkeypatch):
    import importlib
    module = importlib.import_module(module_name)
    if tool_name == "PowerShellTool":
        monkeypatch.setattr(module, "_pwsh_executable", lambda: "pwsh")
    save_timeout_overrides(relay, {key: NO_LIMIT})
    tool = getattr(module, tool_name)()
    got = _timeout_reaching_subprocess(
        monkeypatch, module, lambda: tool.execute(dict(params), _ctx(tmp_path))
    )
    assert got is None, f"{key}: no-limit reached subprocess as {got!r}, not None"


@pytest.mark.parametrize("key,module_name,tool_name,params", [
    ("repl", "server.engine_rebuild.tools.repl_tool", "ReplTool", {"code": "pass"}),
    ("bash", "server.engine_rebuild.tools.bash_tool", "BashTool", {"command": "true"}),
])
def test_a_model_supplied_timeout_still_wins_over_the_resolved_default(
        key, module_name, tool_name, params, relay, tmp_path, monkeypatch):
    """The per-call ``timeout_sec`` parameter is unchanged by this slice: the
    resolver supplies the DEFAULT, not a ceiling on what a call may request."""
    import importlib
    module = importlib.import_module(module_name)
    save_timeout_overrides(relay, {key: 1234})
    tool = getattr(module, tool_name)()
    p = dict(params)
    p["timeout_sec"] = 7
    got = _timeout_reaching_subprocess(
        monkeypatch, module, lambda: tool.execute(p, _ctx(tmp_path))
    )
    assert got == 7


# ---------------------------------------------------------------------------
# terminal route -- the entry the first census missed because it looked in tools/
# ---------------------------------------------------------------------------

class _FakeHandler:
    """Minimal stand-in for the BaseHTTPRequestHandler the route writes to."""

    def __init__(self, body: bytes):
        import io
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()

    def send_response(self, *a, **k):
        pass

    def send_header(self, *a, **k):
        pass

    def end_headers(self, *a, **k):
        pass


def _drive_terminal(monkeypatch, tmp_path):
    import json as _json
    from server.routes import terminal as term
    from server.routes.shared_state import state

    monkeypatch.setattr(state, "active_terminal_cwd", str(tmp_path), raising=False)
    monkeypatch.setattr(state, "project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(state, "memory_available", False, raising=False)

    handler = _FakeHandler(_json.dumps({"command": "echo hi"}).encode())
    captured = {}

    def _fake_run(*args, **kwargs):
        captured["timeout"] = kwargs.get("timeout", "MISSING")
        raise _Captured(kwargs.get("timeout", "MISSING"))

    monkeypatch.setattr(term.subprocess, "run", _fake_run)
    try:
        term._post_terminal(handler)
    except _Captured:
        pass
    assert "timeout" in captured, "the route never reached subprocess.run"
    return captured["timeout"]


def test_terminal_route_uses_the_stored_value(relay, tmp_path, monkeypatch):
    save_timeout_overrides(relay, {"terminal": 4321})
    assert _drive_terminal(monkeypatch, tmp_path) == 4321


def test_terminal_route_no_limit_reaches_the_boundary_as_none(relay, tmp_path, monkeypatch):
    save_timeout_overrides(relay, {"terminal": NO_LIMIT})
    assert _drive_terminal(monkeypatch, tmp_path) is None


# ---------------------------------------------------------------------------
# question_broker -- an asyncio consumer, so the boundary is wait_for
# ---------------------------------------------------------------------------

def _timeout_reaching_wait_for(monkeypatch, relay, tmp_path):
    from server.engine_rebuild import question_broker as qb

    captured = {}

    async def _drive():
        qb.register_question("sess-t")

        real_wait_for = asyncio.wait_for

        async def _fake_wait_for(aw, timeout=None):
            captured["timeout"] = timeout
            aw.close() if hasattr(aw, "close") else None
            raise asyncio.TimeoutError()

        monkeypatch.setattr(qb.asyncio, "wait_for", _fake_wait_for)
        await qb.wait_for_answer("sess-t")

    asyncio.run(_drive())
    assert "timeout" in captured, "wait_for_answer never reached asyncio.wait_for"
    return captured["timeout"]


def test_question_broker_uses_the_stored_value(relay, tmp_path, monkeypatch):
    save_timeout_overrides(relay, {"question": 555})
    assert _timeout_reaching_wait_for(monkeypatch, relay, tmp_path) == 555


def test_question_broker_no_limit_reaches_wait_for_as_none(relay, tmp_path, monkeypatch):
    """asyncio.wait_for(timeout=None) waits forever -- so the unbounded state
    needs no special case here either. A question card stays open until it is
    answered or the server is stopped."""
    save_timeout_overrides(relay, {"question": NO_LIMIT})
    assert _timeout_reaching_wait_for(monkeypatch, relay, tmp_path) is None


def test_question_broker_default_is_not_frozen_at_import_time(relay, tmp_path, monkeypatch):
    """The old shape put the constant in a DEFAULT ARGUMENT, which Python
    evaluates once at import. A resolver behind a default argument would answer
    with whatever was stored when the module first loaded and never change
    again -- persisted-but-ignored, the worst failure this slice could ship."""
    save_timeout_overrides(relay, {"question": 111})
    assert _timeout_reaching_wait_for(monkeypatch, relay, tmp_path) == 111
    save_timeout_overrides(relay, {"question": 222})
    assert _timeout_reaching_wait_for(monkeypatch, relay, tmp_path) == 222
