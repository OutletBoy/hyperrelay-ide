"""stopall-c (GP7b 4g) -- when Stop ends a reply, the request to the model
provider is really closed, so the model stops writing and billing.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
(What it builds, item 6).

The pump ends a stopped turn by closing the provider generator (``aclose()``),
and every layer above the bridge already closes what it iterates
(``contextlib.aclosing`` in api_client, key_pool_stream, agent_loop,
agent_runner). These tests prove the last step: closing a BRIDGE's generator
mid-reply closes the HTTP connection it rides on BEFORE ``aclose()`` returns --
not a few loop turns later, and not whenever the garbage collector gets to it.

Every bridge talks to a fake wire (``_Wire``): an httpx transport whose one
response sends the first piece of a reply and then waits, as a model still
writing would. The wire records whether the response body was closed or the
transport (the connection pool) was closed; either one closes the socket in
the real httpx transport. Nothing here touches the network.
"""
from __future__ import annotations

import asyncio
import dataclasses
import gc
import json

import httpx
import pytest

from server.engine_rebuild import (
    anthropic_stream,
    deepseek_stream,
    google_stream,
    openai_stream,
    request_self_heal,
    responses_stream,
    vertex_stream,
    xai_stream,
)
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.stream_events import TextDelta, TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind

_RealAsyncClient = httpx.AsyncClient


# ---------------------------------------------------------------------------
# The fake wire
# ---------------------------------------------------------------------------

class _Body(httpx.AsyncByteStream):
    """The reply body: the first piece, then the model keeps 'writing'
    (a wait that never ends) unless ``finish`` is set."""

    def __init__(self, wire: "_Wire") -> None:
        self._wire = wire

    async def __aiter__(self):
        yield self._wire.first
        if self._wire.finish is not None:
            yield self._wire.finish
            return
        self._wire.waiting.set()
        await asyncio.Event().wait()

    async def aclose(self) -> None:
        self._wire.body_closed = True


class _Wire(httpx.AsyncBaseTransport):
    def __init__(self, first: bytes, finish: bytes | None = None) -> None:
        self.first = first
        self.finish = finish
        self.requests = 0
        self.body_closed = False
        self.transport_closed = False
        self.waiting = asyncio.Event()

    @property
    def closed(self) -> bool:
        return self.body_closed or self.transport_closed

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=_Body(self),
        )

    async def aclose(self) -> None:
        self.transport_closed = True


def _sse(*frames: dict, named: bool = False) -> bytes:
    out = []
    for frame in frames:
        if named:
            out.append(f"event: {frame['type']}\n")
        out.append(f"data: {json.dumps(frame)}\n\n")
    return "".join(out).encode()


def _ctx(model_id: str, provider: Provider | None = None, **extra) -> TurnContext:
    cfg = get_model_config(model_id)
    if provider is not None:
        cfg = dataclasses.replace(cfg, provider=provider)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=cfg,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=EffortLevel.HIGH,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="stopall-c",
        api_key="test-key-never-sent",
        cache_breakpoints=(),
        **extra,
    )


def _patch_httpx(monkeypatch, wire: _Wire) -> None:
    """Bridges that open ``httpx.AsyncClient`` themselves get the fake wire."""

    class _Client(_RealAsyncClient):
        def __init__(self, **kw):
            kw["transport"] = wire
            super().__init__(**kw)

    monkeypatch.setattr(httpx, "AsyncClient", _Client)


# ---------------------------------------------------------------------------
# One case per bridge: the first piece of a reply on the wire, and the open
# ---------------------------------------------------------------------------

_CHAT_FIRST = _sse({
    "id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m",
    "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hel"},
                 "finish_reason": None}],
})
_CHAT_FINISH = _sse({
    "id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m",
    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
}) + b"data: [DONE]\n\n"
_GEMINI_FIRST = _sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "Hel"}]}}]})
_GEMINI_FINISH = _sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "lo"}]},
                                       "finishReason": "STOP"}]})
_RESPONSES_FIRST = _sse({"type": "response.output_text.delta", "output_index": 0,
                         "content_index": 0, "item_id": "i1", "delta": "Hel"})
_RESPONSES_FINISH = _sse({"type": "response.output_text.done", "output_index": 0,
                          "content_index": 0, "item_id": "i1", "text": "Hello"})
_ANTHROPIC_FIRST = _sse(
    {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
    named=True,
)
_ANTHROPIC_FINISH = _sse(
    {"type": "content_block_stop", "index": 0},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
     "usage": {"output_tokens": 2}},
    {"type": "message_stop"},
    named=True,
)


def _open_anthropic(monkeypatch, wire):
    real = anthropic_stream.anthropic.AsyncAnthropic

    def _client(**kw):
        return real(http_client=_RealAsyncClient(transport=wire), **kw)

    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic", _client)
    return anthropic_stream.stream_anthropic(_ctx("claude-opus-5-5"))


def _open_google(monkeypatch, wire):
    # stopkill: the bridge's own httpx client gets the wire, as production
    # sends -- never a transport handed to the SDK, which switched the SDK off
    # its default (aiohttp) and so tested a path production did not take
    _patch_httpx(monkeypatch, wire)
    return google_stream.stream_google(_ctx("gemini-2.5-flash"))


def _open_httpx(fn, ctx):
    def _open(monkeypatch, wire):
        _patch_httpx(monkeypatch, wire)
        return fn(ctx())
    return _open


BRIDGES = {
    "anthropic": (_open_anthropic, _ANTHROPIC_FIRST, _ANTHROPIC_FINISH),
    "google": (_open_google, _GEMINI_FIRST, _GEMINI_FINISH),
    "openai": (_open_httpx(openai_stream.stream_openai, lambda: _ctx("gpt-4o")),
               _CHAT_FIRST, _CHAT_FINISH),
    # the Responses bridge has two openings: OpenAI goes through the
    # self-heal runner, every other provider straight to one attempt
    "responses-openai": (_open_httpx(responses_stream.stream_responses,
                                     lambda: _ctx("gpt-5", Provider.OPENAI)),
                         _RESPONSES_FIRST, _RESPONSES_FINISH),
    "responses-xai": (_open_httpx(responses_stream.stream_responses,
                                  lambda: _ctx("grok-4", Provider.XAI)),
                      _RESPONSES_FIRST, _RESPONSES_FINISH),
    "deepseek": (_open_httpx(deepseek_stream.stream_deepseek, lambda: _ctx("deepseek-chat")),
                 _CHAT_FIRST, _CHAT_FINISH),
    "xai": (_open_httpx(xai_stream.stream_xai, lambda: _ctx("grok-4")),
            _CHAT_FIRST, _CHAT_FINISH),
    "vertex": (_open_httpx(vertex_stream.stream_vertex,
                           lambda: _ctx("publishers/google/models/gemini-2.5-flash",
                                        Provider.VERTEX, vertex_project="my-proj-1")),
               _GEMINI_FIRST, _GEMINI_FINISH),
}


@pytest.fixture(autouse=True)
def _fresh_self_heal_memory(monkeypatch):
    """The self-heal runner remembers per model; a test never leaves a trace."""
    for name in ("_MEMORY", "_TOLD", "_CAP_MEMORY"):
        monkeypatch.setattr(request_self_heal, name, {})


async def _first_text(gen) -> TextDelta:
    async def pull():
        async for event in gen:
            if isinstance(event, TextDelta):
                return event
        raise AssertionError("the reply ended before any text")
    return await asyncio.wait_for(pull(), timeout=10)


def _run(coro):
    loop = asyncio.new_event_loop()
    errors: list[dict] = []
    loop.set_exception_handler(lambda _l, ctx: errors.append(ctx))
    try:
        return loop.run_until_complete(coro), errors
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


# ---------------------------------------------------------------------------
# Stop mid-reply: closing the bridge closes the connection, at once
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bridge", sorted(BRIDGES))
def test_closing_the_bridge_mid_reply_closes_the_connection_at_once(monkeypatch, bridge):
    opener, first, _finish = BRIDGES[bridge]

    async def scenario():
        wire = _Wire(first)
        gen = opener(monkeypatch, wire)
        event = await _first_text(gen)
        assert event.text == "Hel"
        assert not wire.closed, "the wire closed before Stop -- the test proves nothing"
        await gen.aclose()                      # what the pump does on Stop
        # checked BEFORE the loop turns again: a close the garbage finalizer
        # schedules for later is not a close
        return wire.closed, wire.requests

    (closed, requests), errors = _run(scenario())
    assert requests == 1
    assert closed, f"{bridge}: the provider request was still open after aclose()"
    assert errors == [], f"{bridge}: the close left errors on the loop: {errors}"


@pytest.mark.parametrize("bridge", sorted(BRIDGES))
def test_stop_while_the_bridge_waits_for_the_next_piece_closes_the_connection(monkeypatch, bridge):
    """Stop can land while the bridge is waiting on the wire (the pump cancels
    the waiting task rather than closing at a yield). The cancel must close
    the connection too."""
    opener, first, _finish = BRIDGES[bridge]

    async def scenario():
        wire = _Wire(first)
        gen = opener(monkeypatch, wire)

        async def drain():
            async for _event in gen:
                pass

        task = asyncio.ensure_future(drain())
        await asyncio.wait_for(wire.waiting.wait(), timeout=10)
        for _ in range(5):                      # let the bridge reach its read
            await asyncio.sleep(0)
        assert not wire.closed
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        closed_now = wire.closed
        await gen.aclose()                      # the pump closes it after, too
        return closed_now

    closed, errors = _run(scenario())
    assert closed, f"{bridge}: a cancelled read left the provider request open"
    assert errors == []


@pytest.mark.parametrize("bridge", sorted(BRIDGES))
def test_a_reply_that_ends_normally_still_closes_and_keeps_its_text(monkeypatch, bridge):
    """The close added for Stop changes nothing for a reply that runs to its
    end: every piece arrives and the connection is closed after."""
    opener, first, finish = BRIDGES[bridge]

    async def scenario():
        wire = _Wire(first, finish=finish)
        gen = opener(monkeypatch, wire)
        texts = []
        async for event in gen:
            if isinstance(event, TextDelta):
                texts.append(event.text)
        return texts, wire.closed

    (texts, closed), errors = _run(scenario())
    assert texts and texts[0] == "Hel"
    assert closed
    assert errors == []


@pytest.mark.parametrize("path", ["first", "lowered-cap", "healed"])
def test_the_self_heal_runner_closes_whichever_attempt_is_running(path):
    """Stop can land during the first send, the resend with a lowered output
    limit, or the resend without a refused setting. Closing the runner closes
    the attempt that is running, before ``aclose()`` returns."""
    closed: list[int] = []

    def attempt_factory():
        calls = {"n": 0}

        async def attempt(params):
            calls["n"] += 1
            n = calls["n"]
            try:
                if n == 1 and path != "first":
                    raise TurnError(code="bad_request", message="refused", retriable=False)
                yield TextDelta(text=f"attempt {n}")
                await asyncio.Event().wait()
            finally:
                closed.append(n)
        return attempt

    async def scenario():
        runner = request_self_heal.run_with_self_heal(
            provider=request_self_heal.ANTHROPIC, model="m-stopall-c",
            params={"model": "m-stopall-c", "max_tokens": 9000, "odd_setting": 1},
            attempt=attempt_factory(),
            named_field=lambda _err: "odd_setting",
            cap_limit=(lambda _err, _cap: 4000) if path == "lowered-cap" else None,
        )
        text = await _first_text(runner)
        await runner.aclose()
        return text.text, list(closed)

    (text, closed_now), errors = _run(scenario())
    running = 1 if path == "first" else 2
    assert text == f"attempt {running}"
    assert running in closed_now, f"{path}: attempt {running} still open after aclose()"
    assert errors == []


def test_closing_before_the_first_read_opens_no_request(monkeypatch):
    """Stop before the bridge ever ran: nothing was sent, nothing to close,
    no error."""
    async def scenario():
        wires = []
        for bridge in sorted(BRIDGES):
            opener, first, _finish = BRIDGES[bridge]
            wire = _Wire(first)
            gen = opener(monkeypatch, wire)
            await gen.aclose()
            wires.append((bridge, wire.requests))
        return wires

    wires, errors = _run(scenario())
    assert [r for _b, r in wires] == [0] * len(BRIDGES), wires
    assert errors == []


def _own_connections(monkeypatch) -> list:
    """The bridge's own httpx connections, as it opens them (stopkill-b, the
    stopkill review's third note: every exit closes the connection itself,
    not only the SDK client)."""
    made: list = []

    def opener():
        made.append(_RealAsyncClient(follow_redirects=True))
        return made[-1]

    monkeypatch.setattr(google_stream, "open_http_client", opener)
    return made


def _all_closed(made: list) -> bool:
    return len(made) == 1 and all(client.is_closed for client in made)


def test_google_close_survives_a_client_without_aclose(monkeypatch):
    """google-genai is not pinned; a client build without the async close
    must not turn a finished reply (or a Stop) into a crash."""
    class _Models:
        async def generate_content_stream(self, **_k):
            async def chunks():
                from google.genai import types as genai_types
                yield genai_types.GenerateContentResponse(candidates=[genai_types.Candidate(
                    content=genai_types.Content(role="model", parts=[genai_types.Part(text="Hel")]))])
            return chunks()

    class _Client:
        def __init__(self, **_k):
            self.aio = type("A", (), {"models": _Models()})()

    monkeypatch.setattr(google_stream.genai, "Client", _Client)
    made = _own_connections(monkeypatch)

    async def scenario():
        texts = []
        async for event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
            if isinstance(event, TextDelta):
                texts.append(event.text)
        return texts

    texts, errors = _run(scenario())
    assert texts == ["Hel"]
    assert errors == []
    assert _all_closed(made)


def test_an_error_mid_reply_still_raises_turn_error_and_closes(monkeypatch):
    """The Google close runs in a ``finally``; a provider error still reaches
    the retry layer as ``TurnError`` -- the close never replaces it."""
    from google.genai import errors as genai_errors

    closed = []

    class _Models:
        async def generate_content_stream(self, **_k):
            raise genai_errors.ServerError(503, {"message": "busy", "status": "UNAVAILABLE"}, None)

    class _Aio:
        models = _Models()

        async def aclose(self):
            closed.append(True)

    class _Client:
        def __init__(self, **_k):
            self.aio = _Aio()

    monkeypatch.setattr(google_stream.genai, "Client", _Client)
    made = _own_connections(monkeypatch)

    async def scenario():
        with pytest.raises(TurnError) as raised:
            async for _event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
                pass
        return raised.value.code

    code, errors = _run(scenario())
    assert code == "server_error"
    assert closed == [True]
    assert errors == []
    assert _all_closed(made)


def test_garbage_collection_is_not_what_closes_the_wire(monkeypatch):
    """Guard on the guard: with automatic collection off, the immediate close
    still holds for the bridges whose SDK keeps its response in a cycle."""
    gc.disable()
    try:
        test_closing_the_bridge_mid_reply_closes_the_connection_at_once(monkeypatch, "google")
    finally:
        gc.enable()


# ---------------------------------------------------------------------------
# stopall-c fix round 1: a close that raises never changes what the turn
# raises or returns (cancellation and generator exit still pass)
# ---------------------------------------------------------------------------

def _google_with_failing_close(monkeypatch, opener):
    """A Google client whose ``aio.aclose()`` raises; returns the close log
    and the bridge's own connections."""
    closed = []

    class _Models:
        async def generate_content_stream(self, **_k):
            return await opener()

    class _Aio:
        models = _Models()

        async def aclose(self):
            closed.append(True)
            raise RuntimeError("transport already torn down")

    class _Client:
        def __init__(self, **_k):
            self.aio = _Aio()

    monkeypatch.setattr(google_stream.genai, "Client", _Client)
    return closed, _own_connections(monkeypatch)


def _gemini_chunks(*texts):
    async def chunks():
        from google.genai import types as genai_types
        for text in texts:
            yield genai_types.GenerateContentResponse(candidates=[genai_types.Candidate(
                content=genai_types.Content(role="model", parts=[genai_types.Part(text=text)]))])
    return chunks()


def test_a_failing_close_after_a_server_error_still_raises_the_turn_error(monkeypatch):
    from google.genai import errors as genai_errors

    async def opener():
        raise genai_errors.ServerError(503, {"message": "busy", "status": "UNAVAILABLE"}, None)

    closed, made = _google_with_failing_close(monkeypatch, opener)

    async def scenario():
        with pytest.raises(TurnError) as raised:
            async for _event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
                pass
        return raised.value.code, raised.value.retriable

    (code, retriable), errors = _run(scenario())
    assert (code, retriable) == ("server_error", True)
    assert closed == [True]
    assert errors == []
    assert _all_closed(made)


def test_a_failing_close_after_a_normal_reply_still_ends_cleanly(monkeypatch):
    async def opener():
        return _gemini_chunks("Hel", "lo")

    closed, made = _google_with_failing_close(monkeypatch, opener)

    async def scenario():
        texts = []
        async for event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
            if isinstance(event, TextDelta):
                texts.append(event.text)
        return texts

    texts, errors = _run(scenario())
    assert texts == ["Hel", "lo"]
    assert closed == [True]
    assert errors == []
    assert _all_closed(made)


def test_a_failing_close_on_stop_returns_without_raising(monkeypatch):
    async def opener():
        return _gemini_chunks("Hel", "lo")

    closed, made = _google_with_failing_close(monkeypatch, opener)

    async def scenario():
        gen = google_stream.stream_google(_ctx("gemini-2.5-flash"))
        first = await _first_text(gen)
        await gen.aclose()  # Stop at a yield: GeneratorExit runs the finally
        return first.text

    text, errors = _run(scenario())
    assert text == "Hel"
    assert closed == [True]
    assert errors == []
    assert _all_closed(made)


def test_a_cancelled_close_still_passes_the_cancellation(monkeypatch):
    """Polarity: the guard drops ordinary errors only; a cancel still passes."""
    async def opener():
        return _gemini_chunks("Hel")

    closed = []

    class _Aio:
        class models:  # noqa: N801 -- mirrors the SDK attribute
            @staticmethod
            async def generate_content_stream(**_k):
                return await opener()

        async def aclose(self):
            closed.append(True)
            raise asyncio.CancelledError()

    monkeypatch.setattr(google_stream.genai, "Client", lambda **_k: type("C", (), {"aio": _Aio()})())
    made = _own_connections(monkeypatch)

    async def scenario():
        with pytest.raises(asyncio.CancelledError):
            async for _event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
                pass
        return True

    ok, _errors = _run(scenario())
    assert ok and closed == [True]
    assert _all_closed(made)          # the connection closes first, before the SDK close raised


# ===========================================================================
# stopkill (GP7b 4j) -- Stop closes the call in EVERY phase, on every bridge
# Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-stop-closes-the-call-in-every-phase.md
# ===========================================================================

import ast  # noqa: E402
import contextlib  # noqa: E402
import datetime  # noqa: E402
import inspect  # noqa: E402
import ipaddress  # noqa: E402
import select  # noqa: E402
import socket  # noqa: E402
import ssl  # noqa: E402
import textwrap  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from server.engine_rebuild import api_client, turn_cancel  # noqa: E402
from server.engine_rebuild.stream_events import ThinkingDelta  # noqa: E402
from server.routes.engine_rebuild_stream import _close_turn, _next_event  # noqa: E402


# The no-network guard that was here (stopkill) is the root conftest's
# ``_no_network`` now, for every test (stopkill-b, lesson 140).


def _no_proxy(monkeypatch) -> None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                 "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")


def _pump(loop, agen, token):
    """One pull exactly as the pump makes it (``_next_event``, no tool call)."""
    return _next_event(loop, agen, token, SimpleNamespace(parts=[]))


# ---------------------------------------------------------------------------
# The reproduction: the REAL SDK on its default transport, real TLS, a local
# fake Gemini that -- like the real one in the smoke run (stopsmoke check 6b,
# tunnel 40) -- keeps writing after the client's polite TLS close and only
# notices when the client's socket is gone.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def tls_cert(tmp_path_factory):
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    folder = tmp_path_factory.mktemp("stopkill-tls")
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    yield str(cert_path), str(key_path)
    for path in (cert_path, key_path):
        path.unlink(missing_ok=True)


def _chunked(obj: dict) -> bytes:
    data = ("data: " + json.dumps(obj) + "\r\n\r\n").encode()
    return b"%x\r\n%s\r\n" % (len(data), data)


_G_USAGE = {"usageMetadata": {"promptTokenCount": 5, "totalTokenCount": 5}}
_G_THOUGHT = {"candidates": [{"content": {"role": "model",
                                          "parts": [{"text": "pondering", "thought": True}]}}]}
_G_TEXT = {"candidates": [{"content": {"role": "model", "parts": [{"text": "word "}]}}]}


class _TlsGemini:
    """One TLS connection: read the request, then write *chunk* every *every*
    seconds for at most *total*. Never reads again, so a TLS close message is
    ignored; ``gone_at`` is when the client's TCP socket went away."""

    def __init__(self, cert: tuple, chunk: dict, every: float, total: float = 4.0) -> None:
        self.chunk, self.every, self.total = chunk, every, total
        self.gone_at: float | None = None
        self.ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ctx.load_cert_chain(*cert)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.sock.settimeout(10)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _wait(self, conn, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([conn], [], [], 0.02)[0]:
                if not socket.socket.recv(conn, 4096, socket.MSG_PEEK):
                    raise ConnectionAbortedError("the client closed its socket")
                time.sleep(0.02)                 # a TLS close message: ignored

    def _run(self) -> None:
        raw = None
        try:
            raw, _ = self.sock.accept()
            conn = self.ctx.wrap_socket(raw, server_side=True)
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += conn.recv(65536)
            head, _, body = buf.partition(b"\r\n\r\n")
            length = next((int(line.split(b":", 1)[1]) for line in head.split(b"\r\n")
                           if line.lower().startswith(b"content-length:")), 0)
            while len(body) < length:
                body += conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                         b"Transfer-Encoding: chunked\r\n\r\n" + _chunked(_G_USAGE))
            start = time.monotonic()
            while time.monotonic() - start < self.total:
                conn.sendall(_chunked(self.chunk))
                self._wait(conn, self.every)
        except OSError:
            self.gone_at = time.monotonic()
        finally:
            with contextlib.suppress(OSError):
                if raw is not None:
                    raw.close()
            self.sock.close()


@pytest.mark.parametrize("phase", ["thinking", "waiting", "text"])
def test_stop_closes_the_real_gemini_connection_in_every_phase(monkeypatch, tls_cert, phase):
    """stopkill reproduction (red before the fix in thinking and waiting):
    the real SDK on its default transport, a TLS fake that keeps writing, and
    the pump's own pull and close. Stop while Gemini thinks (the pull is cut
    after the grace), while it has said nothing (the first-word watch), and
    during text (a close at a yield) must each close the socket within 1 s."""
    _no_proxy(monkeypatch)
    monkeypatch.setenv("SSL_CERT_FILE", tls_cert[0])
    monkeypatch.setattr(turn_cancel, "UNWIND_GRACE_S", 0.1)
    chunk, every = {"thinking": (_G_THOUGHT, 0.6), "waiting": (_G_USAGE, 0.6),
                    "text": (_G_TEXT, 0.05)}[phase]
    server = _TlsGemini(tls_cert, chunk, every)
    chat = "stopkill-real-" + phase
    ctx = dataclasses.replace(_ctx("gemini-2.5-flash"), session_id=chat,
                              base_url="https://127.0.0.1:%d/v1beta" % server.port)
    loop = asyncio.new_event_loop()
    token = turn_cancel.begin(chat)
    agen = api_client._stream_provider(ctx)
    stop_at: list[float] = []

    def stop():
        stop_at.append(time.monotonic())
        token.cancel()

    seen: list = []
    try:
        if phase == "waiting":
            loop.call_later(0.8, stop)           # the provider has said nothing yet
        for _ in range(200):
            event = _pump(loop, agen, token)
            if event is turn_cancel.STOPPED:
                break
            assert event is not turn_cancel.END, "the reply ended before Stop"
            seen.append(type(event).__name__)
            if phase == "thinking" and isinstance(event, ThinkingDelta) and not stop_at:
                loop.call_later(0.2, stop)       # lands while the next pull waits
            if phase == "text" and isinstance(event, TextDelta):
                stop()                           # lands between two events
    finally:
        _close_turn(loop, agen, token)
    server.thread.join(5)
    assert stop_at, f"Stop never landed: {seen}"
    waited = None if server.gone_at is None else server.gone_at - stop_at[0]
    assert waited is not None and waited < 1.0, (
        f"{phase}: the provider connection was still open "
        f"{'until the reply ended' if waited is None else '%.2fs' % waited} after Stop ({seen})")


# ---------------------------------------------------------------------------
# The class (ADR-166): every streaming bridge the registry can pick, Stop in
# every phase, through the pump's own pull and close
# ---------------------------------------------------------------------------

class _PhaseBody(httpx.AsyncByteStream):
    def __init__(self, wire: "_PhaseWire") -> None:
        self._wire = wire

    async def __aiter__(self):
        if self._wire.frames:
            yield self._wire.frames
        if self._wire.finish is not None:
            yield self._wire.finish
            return
        self._wire.stall()
        await asyncio.Event().wait()             # the model keeps going, silently

    async def aclose(self) -> None:
        self._wire.body_closed = True


class _PhaseWire(httpx.AsyncBaseTransport):
    """A provider in one phase of a reply: *frames* sent (None: no answer at
    all yet -- the request itself waits), then it keeps going without a word
    until closed. *finish*: the reply ends instead. ``on_stall`` runs once,
    when the wire starts waiting."""

    def __init__(self, frames: bytes | None, on_stall=None, finish: bytes | None = None) -> None:
        self.frames, self.on_stall, self.finish = frames, on_stall, finish
        self.requests = 0
        self.stalled = self.request_cancelled = self.body_closed = self.transport_closed = False

    @property
    def closed(self) -> bool:
        return self.request_cancelled or self.body_closed or self.transport_closed

    def stall(self) -> None:
        if not self.stalled:
            self.stalled = True
            if self.on_stall is not None:
                self.on_stall()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.frames is None:
            self.stall()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.request_cancelled = True
                raise
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              stream=_PhaseBody(self))

    async def aclose(self) -> None:
        self.transport_closed = True


def _chat_chunk(delta: dict, finish: str | None = None) -> dict:
    return {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


_A_START = {"type": "message_start", "message": {
    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
    "content": [], "stop_reason": None, "stop_sequence": None,
    "usage": {"input_tokens": 5, "output_tokens": 1}}}

#: Each wire family's frames for a phase: what the provider has sent when
#: Stop lands. "first-byte": the answer started, not a word yet.
_PHASE_FRAMES = {
    "anthropic": {
        "first-byte": b"",
        "thinking": _sse(_A_START, {"type": "content_block_start", "index": 0, "content_block": {
            "type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "hmm"}}, named=True),
        "text": _ANTHROPIC_FIRST,
        "tool": _sse(_A_START, {"type": "content_block_start", "index": 0, "content_block": {
            "type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "input_json_delta", "partial_json": "{\"pa"}}, named=True),
    },
    "gemini": {
        "first-byte": b"",
        "thinking": _sse({"candidates": [{"content": {"role": "model", "parts": [
            {"text": "hmm", "thought": True}]}}]}),
        "text": _GEMINI_FIRST,
        "tool": _sse({"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "read_file", "args": {"path": "a"}}}]}}]}),
    },
    "chat": {
        "first-byte": b"",
        "thinking": _sse(_chat_chunk({"role": "assistant", "reasoning_content": "hmm"})),
        "text": _CHAT_FIRST,
        "tool": _sse(_chat_chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                  "function": {"name": "read_file",
                                                               "arguments": "{\"pa"}}]})),
    },
    "responses": {
        "first-byte": b"",
        "thinking": _sse({"type": "response.reasoning_summary_text.delta", "item_id": "r1",
                          "output_index": 0, "summary_index": 0, "delta": "hmm"}),
        "text": _RESPONSES_FIRST,
        "tool": _sse({"type": "response.output_item.added", "output_index": 0, "item": {
            "type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "read_file",
            "arguments": ""}},
            {"type": "response.function_call_arguments.delta", "item_id": "fc_1",
             "output_index": 0, "delta": "{\"pa"}),
    },
}
_PHASE_FINISH = {"anthropic": _ANTHROPIC_FINISH, "gemini": _GEMINI_FINISH,
                 "chat": _CHAT_FINISH, "responses": _RESPONSES_FINISH}


def _inject_httpx(monkeypatch, wire) -> None:
    _patch_httpx(monkeypatch, wire)


_RealAsyncAnthropic = anthropic_stream.anthropic.AsyncAnthropic


def _inject_anthropic(monkeypatch, wire) -> None:
    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic",
                        lambda **kw: _RealAsyncAnthropic(
                            http_client=_RealAsyncClient(transport=wire), **kw))


#: Every streaming bridge, by the registry's own pick (``api_client._pick_bridge``):
#: row -> (bridge module, bridge function, wire family, a context that the
#: registry routes to it, how the fake wire reaches its connection).
STOP_TABLE = {
    "anthropic": ("anthropic_stream", "stream_anthropic", "anthropic",
                  lambda: _ctx("claude-opus-5-5"), _inject_anthropic),
    "google": ("google_stream", "stream_google", "gemini",
               lambda: _ctx("gemini-2.5-flash"), _inject_httpx),
    "vertex": ("vertex_stream", "stream_vertex", "gemini",
               lambda: _ctx("publishers/google/models/gemini-2.5-flash", Provider.VERTEX,
                            vertex_project="my-proj-1"), _inject_httpx),
    "responses-openai": ("responses_stream", "stream_responses", "responses",
                         lambda: _ctx("gpt-5", Provider.OPENAI), _inject_httpx),
    "responses-xai": ("responses_stream", "stream_responses", "responses",
                      lambda: _ctx("grok-4", Provider.XAI), _inject_httpx),
    "xai": ("xai_stream", "stream_xai", "chat", lambda: _ctx("grok-3", Provider.XAI),
            _inject_httpx),
    "deepseek": ("deepseek_stream", "stream_deepseek", "chat",
                 lambda: _ctx("deepseek-chat"), _inject_httpx),
    "openai-compat": ("openai_stream", "stream_openai", "chat",
                      lambda: _ctx("gpt-4o", Provider.OPENAI_COMPAT,
                                   base_url="http://127.0.0.1:9"), _inject_httpx),
}
#: Names ``_pick_bridge`` imports that are not bridges (closed set: a new
#: import is either a bridge the table must cover or added here, reviewed).
_PICK_NOT_BRIDGES = {("model_router", "model_web_search_capable")}


def _bridge_key(fn) -> tuple:
    return fn.__module__.rsplit(".", 1)[-1], fn.__name__


def _registry_bridges() -> set:
    tree = ast.parse(textwrap.dedent(inspect.getsource(api_client._pick_bridge)))
    names = {(node.module.rsplit(".", 1)[-1], alias.name)
             for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
             for alias in node.names}
    return names - _PICK_NOT_BRIDGES


def test_the_stop_table_is_every_bridge_the_registry_can_pick():
    """Derived, not listed: a bridge added to the registry and missing here
    fails; so does any provider -- a future one included -- whose pick is a
    bridge the table does not cover (it must be added, with its close)."""
    table = {(mod, fn) for mod, fn, *_rest in STOP_TABLE.values()}
    assert _registry_bridges() == table
    for row, (mod, fn, _family, make_ctx, _inject) in STOP_TABLE.items():
        assert _bridge_key(api_client._pick_bridge(make_ctx())) == (mod, fn), row
    for provider in Provider:
        picked = api_client._pick_bridge(_ctx("gemini-2.5-flash", provider))
        if isinstance(picked, TurnError):
            continue                             # deferred / unknown: never sends
        assert _bridge_key(picked) in table, f"{provider.value}: not in the Stop table"


@pytest.fixture
def no_aiohttp(monkeypatch):
    """A send over aiohttp fails loudly: no bridge may ride a connection the
    table's wire (and the bridge's own close) does not reach."""
    try:
        import aiohttp
    except ImportError:
        return

    async def refuse(*_a, **_k):
        raise AssertionError("sent over aiohttp -- a connection the bridge does not close")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", refuse)


_PHASES = ("before-send", "connect", "first-byte", "thinking", "text", "tool")
_STOP_CASES = ([(row, phase, "cut") for row in sorted(STOP_TABLE) for phase in _PHASES]
               + [(row, "text", "at-yield") for row in sorted(STOP_TABLE)])


def _drive_to_stop(monkeypatch, row: str, phase: str, mode: str, chat: str, stops: int = 1):
    """Run one reply of *row* through the registry pick, the retry and the
    first-word watch, pulled exactly as the pump pulls; Stop in *phase*.
    Returns (wire, stop time, closed-at time or None, loop errors)."""
    _mod, _fn, family, make_ctx, inject = STOP_TABLE[row]
    monkeypatch.setattr(turn_cancel, "UNWIND_GRACE_S", 0.05)
    loop = asyncio.new_event_loop()
    errors: list = []
    loop.set_exception_handler(lambda _l, c: errors.append(c))
    token = turn_cancel.begin(chat)
    stop_at: list[float] = []

    def stop():
        if not stop_at:
            stop_at.append(time.monotonic())
        for _ in range(stops):                   # what the Stop route does, n times
            turn_cancel.stop(chat)

    frames = None if phase == "connect" else _PHASE_FRAMES[family].get(phase, b"")
    cut_here = mode == "cut" and phase != "before-send"
    wire = _PhaseWire(frames, on_stall=(lambda: loop.call_later(0.02, stop)) if cut_here else None)
    inject(monkeypatch, wire)
    if phase == "before-send":                   # Stop while the bridge is still being picked
        real_pick = api_client._pick_bridge

        def slow_pick(ctx):
            time.sleep(0.3)
            return real_pick(ctx)

        monkeypatch.setattr(api_client, "_pick_bridge", slow_pick)
        loop.call_later(0.05, stop)
    agen = api_client._stream_provider(dataclasses.replace(make_ctx(), session_id=chat))
    closed_at = None
    try:
        for _ in range(100):
            event = _pump(loop, agen, token)
            if event is turn_cancel.STOPPED:
                break
            assert event is not turn_cancel.END, "the reply ended before Stop"
            assert not isinstance(event, TurnError), f"the reply failed before Stop: {event}"
            if mode == "at-yield" and isinstance(event, TextDelta):
                stop()
        else:
            pytest.fail("Stop never ended the reply")
        loop.run_until_complete(agen.aclose())   # the pump's close, before anything else
        closed_at = time.monotonic() if wire.closed else None
    finally:
        _close_turn(loop, agen, token)
    return wire, stop_at[0] if stop_at else None, closed_at, errors


@pytest.mark.parametrize("row,phase,mode", _STOP_CASES,
                         ids=[f"{r}-{p}-{m}" for r, p, m in _STOP_CASES])
def test_stop_closes_every_bridge_in_every_phase(monkeypatch, no_aiohttp, row, phase, mode):
    chat = f"stopkill-{row}-{phase}-{mode}"
    wire, stop_at, closed_at, errors = _drive_to_stop(monkeypatch, row, phase, mode, chat)
    assert stop_at is not None, "Stop never landed -- the case proves nothing"
    if phase == "before-send":
        time.sleep(0.4)                          # the pick finishes; nothing may follow
        assert wire.requests == 0, f"{row}: a request left after Stop"
    else:
        assert wire.requests == 1
        assert closed_at is not None, f"{row} {phase}: the provider request was still open"
        assert closed_at - stop_at < 1.0
    assert errors == [], f"{row} {phase}: the close left errors on the loop: {errors}"


def test_two_stops_end_the_reply_once_and_close_the_call(monkeypatch, no_aiohttp):
    wire, stop_at, closed_at, errors = _drive_to_stop(
        monkeypatch, "google", "thinking", "cut", "stopkill-two-stops", stops=2)
    assert wire.requests == 1 and closed_at is not None and closed_at - stop_at < 1.0
    assert errors == []


@pytest.mark.parametrize("row", sorted(STOP_TABLE))
def test_a_new_send_right_after_stop_is_not_closed_by_the_old_stop(monkeypatch, no_aiohttp, row):
    """Stop, then a new send in the same chat at once: the new call runs to its
    end -- every word, a clean end -- and its wire is closed only after."""
    chat = f"stopkill-again-{row}"
    _drive_to_stop(monkeypatch, row, "thinking", "cut", chat)
    _mod, _fn, family, make_ctx, inject = STOP_TABLE[row]
    wire = _PhaseWire(_PHASE_FRAMES[family]["text"], finish=_PHASE_FINISH[family])
    inject(monkeypatch, wire)
    loop = asyncio.new_event_loop()
    token = turn_cancel.begin(chat)
    agen = api_client._stream_provider(dataclasses.replace(make_ctx(), session_id=chat))
    texts, last = [], None
    try:
        for _ in range(100):
            last = _pump(loop, agen, token)
            if last in (turn_cancel.STOPPED, turn_cancel.END):
                break
            if isinstance(last, TextDelta):
                texts.append(last.text)
    finally:
        _close_turn(loop, agen, token)
    assert last is turn_cancel.END, f"{row}: the new send was stopped by the old Stop"
    assert texts and texts[0] == "Hel"
    assert not token.cancelled


def test_a_dropped_google_connection_is_a_retriable_connection_error(monkeypatch):
    """The Google send rides httpx now; a refused or dropped connection is
    the passing trouble it always was -- retried, in plain words."""
    class _Refuse(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise httpx.ConnectError("refused", request=request)

    _patch_httpx(monkeypatch, _Refuse())

    async def scenario():
        with pytest.raises(TurnError) as raised:
            async for _event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
                pass
        return raised.value

    err, errors = _run(scenario())
    assert (err.code, err.retriable) == ("connection_error", True)
    assert "Could not reach Google" in err.message
    assert errors == []


@pytest.mark.parametrize("raised", [
    lambda request: httpx.TooManyRedirects("loop", request=request),
    lambda request: httpx.DecodingError("bad gzip", request=request),
], ids=["too-many-redirects", "undecodable"])
def test_any_other_google_transport_failure_is_retried_in_plain_words(monkeypatch, raised):
    """stopkill-b (the stopkill review's second note): an httpx failure that
    is not a transport error is retried as on every sibling bridge, never a
    raw crash; the connection is still closed."""
    class _Fail(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise raised(request)

    _patch_httpx(monkeypatch, _Fail())
    made = []
    real_open = google_stream.open_http_client
    monkeypatch.setattr(google_stream, "open_http_client",
                        lambda: made.append(real_open()) or made[-1])

    async def scenario():
        with pytest.raises(TurnError) as raised_err:
            async for _event in google_stream.stream_google(_ctx("gemini-2.5-flash")):
                pass
        return raised_err.value

    err, errors = _run(scenario())
    assert (err.code, err.retriable) == ("transport_error", True)
    assert "Google's reply could not be read" in err.message
    assert errors == [] and _all_closed(made)
