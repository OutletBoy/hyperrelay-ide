"""stopkill-b: Stop closes every call a turn makes, not only the reply stream.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Every call a turn makes").

A turn calls a provider for more than its reply: the confinement reviewer
(A3) before a tool runs, the web-search tool, and -- once they are wired --
compaction and microcompaction. Each is proved here against real TLS to a
local fake that reads the request and then says nothing (a model still
working on its answer): Stop must reach the call and its connection must be
gone within 1 s. The census below is the class: every provider client the
engine builds is a row, and a new one fails the census test until it is
proved and added.

Also here: the root conftest's no-network guard (lesson 140), proved both ways.
No test here reaches the network, uses a key, or bills anything.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import datetime
import ipaddress
import json
import os
import select
import socket
import ssl
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


# ===========================================================================
# Lesson 140: no test reaches the network (the guard lives in the root conftest)
# ===========================================================================

def _guard_module(request):
    path = (ROOT / "conftest.py").resolve()
    for plugin in request.config.pluginmanager.get_plugins():
        if Path(getattr(plugin, "__file__", "") or "x").resolve() == path:
            return plugin
    raise AssertionError("the root conftest is not loaded")


@pytest.mark.parametrize("host", [None, "", b"localhost", "localhost", "LOCALHOST.", "app.localhost",
                                  "127.0.0.1", "127.8.9.10", "::1", "[::1]", "0.0.0.0", "::"])
def test_a_lookup_that_stays_on_this_machine_is_allowed(request, host):
    assert _guard_module(request).is_this_machine(host) is True


def test_this_machines_own_name_and_addresses_are_allowed(request):
    """The phone tests serve on this PC's own Wi-Fi address: that is this machine."""
    guard = _guard_module(request)
    assert guard.is_this_machine(socket.gethostname()) is True
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))           # no packet is sent
        own = probe.getsockname()[0]
    assert guard.is_this_machine(own) is True


@pytest.mark.parametrize("host", ["api.anthropic.com", "generativelanguage.googleapis.com",
                                  "localhost.example.com", "8.8.8.8", "203.0.113.7", "2001:db8::1",
                                  b"api.openai.com"])
def test_a_lookup_that_leaves_this_machine_is_refused(request, host):
    guard = _guard_module(request)
    assert guard.is_this_machine(host) is False
    start = len(guard._net_tries)
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo(host, 443)
    with pytest.raises(socket.gaierror):
        socket.gethostbyname(host)
    assert len(guard._net_tries) == start + 2
    del guard._net_tries[start:]          # this test's own refusals: not a reach


def test_aiohttp_c_ares_resolver_is_refused_too(request):
    resolver = pytest.importorskip("aiohttp.resolver")
    guard = _guard_module(request)
    start = len(guard._net_tries)

    async def resolve():
        cls = getattr(resolver, "AsyncResolver")
        return await cls.resolve(object.__new__(cls), "api.anthropic.com", 443)

    with pytest.raises(OSError):
        asyncio.run(resolve())
    assert guard._net_tries[start:] == ["api.anthropic.com"]
    del guard._net_tries[start:]


def test_the_guard_fails_a_test_that_tried_even_when_the_error_was_caught(tmp_path):
    """End to end, in a pytest run of its own with the root conftest loaded
    as a plugin: a test that swallowed the refusal still fails, with the
    name; loopback passes; a ``live`` test is let through for its own run
    only (proved without any lookup leaving the machine)."""
    probe = tmp_path / "test_probe.py"
    probe.write_text(textwrap.dedent('''
        import socket
        import pytest
        import conftest

        def test_swallowed():
            try:
                socket.getaddrinfo("api.anthropic.com", 443)
            except OSError:
                pass

        def test_loopback():
            socket.getaddrinfo("localhost", 80)
            socket.getaddrinfo("127.0.0.1", 80)
            assert conftest._net_open["live"] is False

        @pytest.mark.live
        def test_live_is_let_through():
            assert conftest._net_open["live"] is True

        def test_after_live_the_guard_is_back():
            assert conftest._net_open["live"] is False
            with pytest.raises(OSError):
                socket.getaddrinfo("api.anthropic.com", 443)
            del conftest._net_tries[-1:]
    '''), encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(
        [sys.executable, "-m", "pytest", str(probe), "-p", "conftest", "-p", "no:cacheprovider",
         # The repo's own pytest.ini, so `live` must be registered there
         # (--strict-markers errors on an unknown mark); `-m ""` lifts its
         # default `not live` so the probe's live test is collected.
         "-c", str(ROOT / "pytest.ini"), "--strict-markers", "-m", "",
         "-q", "-rA", "--rootdir", str(tmp_path)],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120)
    out = run.stdout + run.stderr
    assert "ERROR test_probe.py::test_swallowed" in out, out
    assert "tried to reach the network (api.anthropic.com)" in out, out
    for name in ("test_loopback", "test_live_is_let_through", "test_after_live_the_guard_is_back"):
        assert "PASSED test_probe.py::%s" % name in out, out
    assert "1 error" in out and "4 passed" in out, out


def _default_mark_expression() -> str:
    import configparser
    import shlex
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(ROOT / "pytest.ini", encoding="utf-8")
    args = shlex.split(ini["pytest"]["addopts"])
    return args[args.index("-m") + 1]


def test_the_default_run_leaves_live_tests_out_and_registers_the_mark():
    """Fix round 2, item 2: the default run's ``-m`` (pytest.ini addopts)
    excludes ``live`` (and still ``slow``); a plain test is still run; the
    mark is registered, so --strict-markers accepts it."""
    from _pytest.mark.expression import Expression
    expr = Expression.compile(_default_mark_expression())

    def runs(*marks):
        return expr.evaluate(lambda name, **_kw: name in marks)

    assert runs() is True
    assert runs("gate") is True
    assert runs("live") is False
    assert runs("slow") is False
    assert runs("live", "gate") is False
    text = (ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert re.search(r"(?m)^\s+live:", text), "the `live` marker is not registered"
    assert "-p no:langsmith_plugin" in text


# ===========================================================================
# The class enforcer: every Gemini SDK client is built by google_connection
# ===========================================================================

def _genai_client_calls(path: Path) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "Client" and "genai" in ast.unparse(node.func.value):
            hits.append(node.lineno)
    return hits


def test_every_gemini_sdk_client_is_built_by_google_connection():
    """stopkill review note 3: a bare ``genai.Client(`` rides the SDK's
    aiohttp default, which a Stop does not close. Only google_connection
    builds one (``new_client``)."""
    engine = ROOT / "server" / "engine_rebuild"
    found = {str(p.relative_to(engine)).replace("\\", "/"): _genai_client_calls(p)
             for p in engine.rglob("*.py")}
    found = {k: v for k, v in found.items() if v}
    assert list(found) == ["google_connection.py"], found


def test_the_enforcer_sees_a_bare_client(tmp_path):
    """Negative: the scan finds a bare client in any spelling of the module."""
    probe = tmp_path / "probe.py"
    probe.write_text("from google import genai as _genai\nc = _genai.Client(api_key='k')\n",
                     encoding="utf-8")
    assert _genai_client_calls(probe) == [2]


# ===========================================================================
# Every side call Stop reaches: real sockets, connection gone within 1 s
# ===========================================================================
# A local server (tests/lib_silent_server.py) reads the request over real TLS
# and then says nothing -- a model still working on a one-shot answer. Stop is
# pressed from another thread (as the /stop request does) once the server has
# the request; the server records when the client's connection went.

import re  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from lib_silent_server import SilentServer, http_reply, tls_env  # noqa: E402
from server.engine_rebuild import turn_cancel  # noqa: E402
from server.engine_rebuild.confinement import a3_client  # noqa: E402
from server.engine_rebuild.model_router import Provider  # noqa: E402

_TU = SimpleNamespace(tool_use_id="toolu_side", name="bash")
_GEMINI = "gemini-3-flash-preview"


def _press_stop_once_requested(server, press, delay=0.1):
    """Call *press* *delay* after *server* has the request, from another
    thread; returns a dict that gets ``at`` (monotonic) when it was pressed."""
    out = {}

    def run():
        if server.got_request.wait(10):
            time.sleep(delay)
            out["at"] = time.monotonic()
            press()

    threading.Thread(target=run, name="press-stop", daemon=True).start()
    return out


def _assert_closed_within_1s(server, pressed):
    assert "at" in pressed, "the call never reached the server"
    waited = server.gone_within(pressed["at"])
    assert waited is not None, "the connection was still open 1 s after Stop"
    assert waited < 1.0, "the connection went %.3f s after Stop" % waited


def _reviewer(provider, model, base_url=""):
    return a3_client.ResolvedReviewer(agent_id="rev", model=model, api_key="k",
                                      provider=provider, base_url=base_url,
                                      display_name="Reviewer")


def _point_reviewer_at(monkeypatch, provider, server):
    """The reviewer for *provider*, its address moved to *server* the way a
    deployment can (SDK base-url variables, the record's base_url, Vertex's
    URL builder)."""
    if provider == Provider.GOOGLE:
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", server.base + "/")
        return _reviewer(provider, _GEMINI)
    if provider == Provider.ANTHROPIC:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", server.base)
        return _reviewer(provider, "claude-x")
    if provider == Provider.VERTEX:
        monkeypatch.setattr(a3_client, "_build_vertex_endpoint",
                            lambda model, project="": server.base + "/v1/m:generateContent")
        return _reviewer(provider, _GEMINI)
    return _reviewer(provider, "gpt-x", base_url=server.base + "/v1")


async def _review_in_turn(token, reviewer):
    """The A3 consult exactly as the dispatcher runs it: inside the tool
    guard, behind ``unless_stopped``."""
    async def dispatch(tu):
        return await turn_cancel.unless_stopped(
            a3_client.request_review(reviewer, "payload", timeout_s=30))
    return await turn_cancel.tool_guard(dispatch, token)(_TU)


def _was_not_run(result):
    return isinstance(result, tuple) and getattr(result[0], "content", None) == turn_cancel.NOT_RUN


_A3_ROWS = [Provider.GOOGLE, Provider.ANTHROPIC, Provider.OPENAI, Provider.VERTEX]


@pytest.mark.parametrize("provider", _A3_ROWS, ids=lambda p: p.value)
def test_stop_during_the_confinement_review_closes_its_connection(monkeypatch, provider):
    """Census rows: a3 _call_google / _call_anthropic / _call_openai_compatible
    / _call_vertex. Stop while the reviewer is thinking: the tool is not run
    and the reviewer's connection is gone within 1 s."""
    tls_env(monkeypatch)
    server = SilentServer()
    reviewer = _point_reviewer_at(monkeypatch, provider, server)
    token = turn_cancel.TurnToken("chat-side")
    pressed = _press_stop_once_requested(server, token.cancel)
    result = asyncio.run(_review_in_turn(token, reviewer))
    _assert_closed_within_1s(server, pressed)
    assert _was_not_run(result)


def _compaction(service, provider, model, base_url=""):
    if service == "compact":
        from server.engine_rebuild.compact_service import _dispatch_compaction_call as call
    else:
        from server.engine_rebuild.microcompact_service import _dispatch_microcompaction_call as call
    return call("summarise", model, provider, "k", agent_base_url=base_url)


def _point_compaction_at(monkeypatch, provider, server):
    if provider == Provider.GOOGLE:
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", server.base + "/")
        return _GEMINI, ""
    if provider == Provider.ANTHROPIC:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", server.base)
        return "claude-x", ""
    return "gpt-x", server.base + "/v1"


def _run_cancelled_by_stop(make_coro, server):
    """Run *make_coro()* as the turn's task and cancel it on Stop (the pump's
    cut); returns (pressed, outcome)."""
    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(make_coro())
        pressed = _press_stop_once_requested(
            server, lambda: loop.call_soon_threadsafe(task.cancel))
        try:
            outcome = loop.run_until_complete(task)
        except asyncio.CancelledError:
            outcome = "cancelled"
        return pressed, outcome
    finally:
        loop.close()


@pytest.mark.parametrize("service", ["compact", "microcompact"])
@pytest.mark.parametrize("provider", [Provider.GOOGLE, Provider.ANTHROPIC, Provider.OPENAI],
                         ids=lambda p: p.value)
def test_stop_during_compaction_closes_its_connection(monkeypatch, service, provider):
    """Census rows: compact / microcompact _call_google / _call_anthropic /
    _call_openai_compatible, called directly (no turn wires them yet): the
    pump's cancel of the call ends it and its connection within 1 s."""
    tls_env(monkeypatch)
    server = SilentServer()
    model, base = _point_compaction_at(monkeypatch, provider, server)
    pressed, outcome = _run_cancelled_by_stop(
        lambda: _compaction(service, provider, model, base), server)
    _assert_closed_within_1s(server, pressed)
    assert outcome == "cancelled"


def _search_ctx(model, token):
    from server.engine_rebuild.tool_base import ToolContext
    return ToolContext(session_id="sess-side", agent_id=model, working_dir=".",
                       api_key="k", model=model, cancel=token)


def _search_call(name, monkeypatch, server):
    """The web-search provider *name*, aimed at *server*; returns (model, fn)."""
    if name == "anthropic":
        from server.engine_rebuild.providers import anthropic_native_search as mod
        monkeypatch.setattr(mod, "_MESSAGES_ENDPOINT", server.base + "/v1/messages")
        return "claude-opus-4-7", mod.anthropic_native_search
    if name == "gemini":
        from server.engine_rebuild.providers import gemini_grounding as mod
        monkeypatch.setattr(mod, "_build_request",
                            lambda *a, **k: (server.base + "/v1beta/m:generateContent", {}))
        return _GEMINI, mod.gemini_grounding_handler
    from server.engine_rebuild.providers import responses_delegate_search as mod
    monkeypatch.setattr(mod, "_resolve_base_url", lambda provider: server.base + "/v1")
    monkeypatch.setattr(mod, "_native_search_tools", lambda model, provider: [{"type": "web_search"}])
    return "grok-4", mod.responses_delegate_search


_SEARCH_ROWS = ["anthropic", "gemini", "responses"]


@pytest.mark.parametrize("name", _SEARCH_ROWS)
def test_stop_during_a_web_search_closes_its_connection(monkeypatch, name):
    """Census rows: anthropic_native_search, gemini_grounding,
    responses_delegate_search. The search runs on the tool's thread with the
    turn's Stop on ``ctx.cancel``: Stop ends it, says so, and the connection
    is gone within 1 s."""
    from server.engine_rebuild.tools import stoppable_http
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    tls_env(monkeypatch)
    server = SilentServer()
    model, search = _search_call(name, monkeypatch, server)
    token = turn_cancel.TurnToken("chat-side")
    pressed = _press_stop_once_requested(server, token.cancel)
    with pytest.raises(WebSearchProviderError) as info:
        search("what is new", _search_ctx(model, token))
    _assert_closed_within_1s(server, pressed)
    assert stoppable_http.STOPPED_TEXT in str(info.value)


# ===========================================================================
# Edge cases
# ===========================================================================

@pytest.mark.parametrize("provider", _A3_ROWS, ids=lambda p: p.value)
def test_stop_before_the_review_starts_never_opens_a_connection(monkeypatch, provider):
    tls_env(monkeypatch)
    server = SilentServer()
    reviewer = _point_reviewer_at(monkeypatch, provider, server)
    token = turn_cancel.TurnToken("chat-side")
    token.cancel()
    try:
        assert _was_not_run(asyncio.run(_review_in_turn(token, reviewer)))
        assert not server.accepted.wait(0.5), "a stopped turn's review opened a connection"
    finally:
        server.close()


@pytest.mark.parametrize("name", _SEARCH_ROWS)
def test_stop_before_the_search_starts_never_opens_a_connection(monkeypatch, name):
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    tls_env(monkeypatch)
    server = SilentServer()
    model, search = _search_call(name, monkeypatch, server)
    token = turn_cancel.TurnToken("chat-side")
    token.cancel()
    try:
        with pytest.raises(WebSearchProviderError):
            search("what is new", _search_ctx(model, token))
        assert not server.accepted.wait(0.5), "a stopped search opened a connection"
    finally:
        server.close()


def test_stop_before_compaction_starts_never_opens_a_connection(monkeypatch):
    """A compaction task the pump cancels before it ran never connects."""
    tls_env(monkeypatch)
    server = SilentServer()
    model, base = _point_compaction_at(monkeypatch, Provider.GOOGLE, server)
    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(_compaction("compact", Provider.GOOGLE, model, base))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            loop.run_until_complete(task)
    finally:
        loop.close()
    assert not server.accepted.wait(0.5)
    server.close()


_VERDICT = json.dumps({"verdict": "allow", "reason": "fine", "confidence": 0.9})
_CHAT_REPLY = json.dumps({
    "id": "c1", "object": "chat.completion", "created": 0, "model": "gpt-x",
    "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": _VERDICT}}],
}).encode()
_GEMINI_REPLY = json.dumps({
    "candidates": [{"content": {"role": "model", "parts": [{"text": "the summary"}]},
                    "finishReason": "STOP"}],
}).encode()


def test_a_review_that_finished_keeps_its_verdict_and_a_later_stop_is_harmless(monkeypatch):
    tls_env(monkeypatch)
    server = SilentServer(reply=http_reply(_CHAT_REPLY))
    reviewer = _point_reviewer_at(monkeypatch, Provider.OPENAI, server)
    token = turn_cancel.TurnToken("chat-side")
    result = asyncio.run(_review_in_turn(token, reviewer))
    assert token.cancel() is True                 # Stop after the answer: nothing to close
    assert result == a3_client.A3Verdict(verdict="allow", reason="fine", confidence=0.9)


def test_a_compaction_that_finished_keeps_its_summary(monkeypatch):
    tls_env(monkeypatch)
    server = SilentServer(reply=http_reply(_GEMINI_REPLY))
    model, base = _point_compaction_at(monkeypatch, Provider.GOOGLE, server)
    assert asyncio.run(_compaction("compact", Provider.GOOGLE, model, base)) == "the summary"


def test_two_turns_one_stop_closes_only_its_own_turns_review(monkeypatch):
    """Two chats each consult the reviewer; Stop on the first ends only the
    first's connection -- the second's review keeps going."""
    tls_env(monkeypatch)
    first, second = SilentServer(), SilentServer()
    tok_a = turn_cancel.begin("chat-side-a")
    tok_b = turn_cancel.begin("chat-side-b")
    try:
        pressed = {}

        def press_first():
            if second.got_request.wait(10):
                pressed["at"] = time.monotonic()
                turn_cancel.cancel_chat("chat-side-a")

        _press_stop_once_requested(first, press_first, delay=0.05)

        async def both():
            a = asyncio.ensure_future(_review_in_turn(
                tok_a, _reviewer(Provider.OPENAI, "gpt-x", first.base + "/v1")))
            b = asyncio.ensure_future(_review_in_turn(
                tok_b, _reviewer(Provider.OPENAI, "gpt-x", second.base + "/v1")))
            result_a = await a
            await asyncio.sleep(1.2)
            b_open = second.still_open() and not b.done()
            tok_b.cancel()
            return result_a, b_open, await b

        result_a, b_open, result_b = asyncio.run(both())
        _assert_closed_within_1s(first, pressed)
        assert _was_not_run(result_a)
        assert b_open, "the first chat's Stop ended the second chat's review"
        assert _was_not_run(result_b)
    finally:
        turn_cancel.end(tok_a)
        turn_cancel.end(tok_b)


def test_an_unknown_provider_reviewer_fails_safe_and_a_stop_is_no_crash():
    """The safe floor: no transport is guessed, the review fails honestly
    (the caller asks the person), and a Stop on such a turn is a plain
    not-run -- never a crash."""
    reviewer = _reviewer(Provider.UNKNOWN, "mystery-model-9")
    token = turn_cancel.TurnToken("chat-side")
    result = asyncio.run(_review_in_turn(token, reviewer))
    assert isinstance(result, a3_client.A3Failure) and result.kind == "transport"
    assert "unsupported" in result.detail, result.detail      # no guessed transport
    token.cancel()
    assert _was_not_run(asyncio.run(_review_in_turn(token, reviewer)))


@pytest.mark.parametrize("service", ["compact", "microcompact"])
def test_an_unknown_provider_compaction_raises_plainly_and_connects_nowhere(service):
    with pytest.raises(RuntimeError, match="dispatch path"):
        asyncio.run(_compaction(service, Provider.UNKNOWN, "mystery-model-9"))


# ===========================================================================
# The census: every provider client the engine builds is a listed row
# ===========================================================================

_CLIENT_CTOR = re.compile(r"^(Async)?(Anthropic|AnthropicVertex|AnthropicBedrock|OpenAI|AzureOpenAI)$"
                          r"|Client$|^ClientSession$|^urlopen$|^create_connection$")
_HTTP_VERBS = {"get", "post", "put", "patch", "delete", "request", "stream"}

#: (file under server/engine_rebuild, constructor as written) -> (how many, census row).
#: A new client site fails test_every_provider_client_is_a_census_row until it
#: is proved to close on Stop (a row above with its negative test) or named
#: here as a call outside a turn.
CENSUS = {
    ("anthropic_stream.py", "anthropic.AsyncAnthropic"): (1, "reply stream: stopkill table"),
    ("deepseek_stream.py", "httpx.AsyncClient"): (1, "reply stream: stopkill table"),
    ("openai_stream.py", "httpx.AsyncClient"): (1, "reply stream: stopkill table"),
    ("responses_stream.py", "httpx.AsyncClient"): (1, "reply stream: stopkill table"),
    ("vertex_stream.py", "httpx.AsyncClient"): (1, "reply stream: stopkill table"),
    ("xai_stream.py", "httpx.AsyncClient"): (1, "reply stream: stopkill table"),
    ("google_connection.py", "httpx.AsyncClient"): (1, "every Gemini client's connection"),
    ("google_connection.py", "genai.Client"): (1, "every Gemini client (reply, A3, compaction)"),
    ("confinement/a3_client.py", "_sdk.AsyncAnthropic"): (1, "A3 review: stop row anthropic"),
    ("confinement/a3_client.py", "_sdk.AsyncOpenAI"): (1, "A3 review: stop row openai"),
    ("confinement/a3_client.py", "httpx.AsyncClient"): (1, "A3 review: stop row vertex"),
    ("compact_service.py", "_anthropic_sdk.AsyncAnthropic"): (1, "compaction: stop row"),
    ("compact_service.py", "_openai_sdk.AsyncOpenAI"): (1, "compaction: stop row"),
    ("microcompact_service.py", "_anthropic_sdk.AsyncAnthropic"): (1, "microcompaction: stop row"),
    ("microcompact_service.py", "_openai_sdk.AsyncOpenAI"): (1, "microcompaction: stop row"),
    ("providers/anthropic_native_search.py", "httpx.Client"): (1, "web search: stop row"),
    ("providers/gemini_grounding.py", "httpx.Client"): (1, "web search: stop row"),
    ("providers/responses_delegate_search.py", "httpx.Client"): (1, "web search: stop row"),
    # Not a turn's call: token counting has no live caller; capability probes
    # and the Vertex check run from Settings / startup; web_fetch is not a
    # provider (bounded by its own timeout; next size up).
    ("api_client.py", "anthropic.AsyncAnthropic"): (1, "no live caller"),
    ("capabilities/adapters/anthropic.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/adapters/azure_openai.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/adapters/bare.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/adapters/google.py", "httpx.AsyncClient"): (4, "settings probe"),
    ("capabilities/adapters/local.py", "httpx.AsyncClient"): (2, "settings probe"),
    ("capabilities/adapters/xai.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/detection.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/local_probe.py", "httpx.AsyncClient"): (1, "settings probe"),
    ("capabilities/vertex_verify.py", "google.httpx.AsyncClient"): (1, "settings check"),
    ("tools/web_fetch.py", "httpx.Client"): (1, "tool, not a provider"),
}


def _client_sites(path: Path) -> list:
    """Every client construction or bare HTTP call in *path*, as written."""
    sites = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "") or ""
        owner = ast.unparse(func.value) if isinstance(func, ast.Attribute) else ""
        if _CLIENT_CTOR.search(name) or (owner in ("requests", "httpx", "aiohttp")
                                         and name in _HTTP_VERBS):
            sites.append(ast.unparse(func))
    return sites


def test_every_provider_client_is_a_census_row():
    engine = ROOT / "server" / "engine_rebuild"
    found: dict = {}
    for path in sorted(engine.rglob("*.py")):
        rel = path.relative_to(engine).as_posix()
        for site in _client_sites(path):
            found[(rel, site)] = found.get((rel, site), 0) + 1
    listed = {key: count for key, (count, _row) in CENSUS.items()}
    new = {k: v for k, v in found.items() if listed.get(k) != v}
    gone = {k: v for k, v in listed.items() if k not in found}
    assert not new and not gone, (
        "provider client sites changed -- prove each new one closes on Stop (a row above) "
        "and list it in CENSUS: new/changed=%r gone=%r" % (new, gone))


def test_the_census_scan_sees_every_kind_of_client(tmp_path):
    """Negative: a new client of any kind is found, so the census test fails."""
    probe = tmp_path / "probe.py"
    probe.write_text(textwrap.dedent("""
        import anthropic, openai, httpx, aiohttp, requests
        from google import genai
        a = anthropic.AsyncAnthropic()
        b = openai.OpenAI()
        c = httpx.Client()
        d = aiohttp.ClientSession()
        e = genai.Client()
        f = requests.post("https://x")
        g = httpx.get("https://x")
    """), encoding="utf-8")
    assert _client_sites(probe) == ["anthropic.AsyncAnthropic", "openai.OpenAI", "httpx.Client",
                                    "aiohttp.ClientSession", "genai.Client", "requests.post",
                                    "httpx.get"]
