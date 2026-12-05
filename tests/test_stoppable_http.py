"""stopkill-b: ``tools/stoppable_http.post`` -- a tool's provider post that Stop ends.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Every call a turn makes").

Real sockets to a local server (tests/lib_silent_server.py) that reads the
request and says nothing, like a provider still searching. Covered: Stop in
the middle of the post (plain and TLS), Stop while the connection is still
opening (nothing sent), Stop before it starts, a post that
finished first, no Stop to watch (``cancel=None``), a cancel of an unknown
shape, an error of the post's own, and the caller's own trace kept.
"""
from __future__ import annotations

import threading
import time
import types

import httpx
import pytest

from lib_silent_server import SilentServer, http_reply, tls_env
from server.engine_rebuild.tools import stoppable_http


class Stopped(RuntimeError):
    """The caller's own stopped error (the search providers pass theirs)."""


def _stop_after_request(server, cancel, delay=0.1):
    """Press Stop *delay* after the server has the request; returns a dict
    that gets ``at`` (monotonic) when it is pressed."""
    out = {}

    def run():
        if server.got_request.wait(5):
            time.sleep(delay)
            out["at"] = time.monotonic()
            cancel.cancelled = True

    threading.Thread(target=run, daemon=True).start()
    return out


@pytest.mark.parametrize("tls", [True, False], ids=["tls", "plain"])
def test_stop_mid_post_shuts_the_connection_and_raises_the_callers_error(monkeypatch, tls):
    if tls:
        tls_env(monkeypatch)
    server = SilentServer(tls=tls)
    cancel = types.SimpleNamespace(cancelled=False)
    pressed = _stop_after_request(server, cancel)
    client = httpx.Client(timeout=30)
    with pytest.raises(Stopped) as info:
        stoppable_http.post(client, cancel, server.base + "/search", stopped=Stopped, json={"q": 1})
    ended = time.monotonic()
    assert str(info.value) == stoppable_http.STOPPED_TEXT
    waited = server.gone_within(pressed["at"])
    assert waited is not None and waited < 1.0, "the connection was still open 1 s after Stop"
    assert ended - pressed["at"] < 1.0, "the post did not end within 1 s of Stop"
    assert client.is_closed


def test_stop_before_the_post_starts_never_opens_a_connection():
    server = SilentServer(tls=False)
    cancel = types.SimpleNamespace(cancelled=True)
    client = httpx.Client(timeout=30)
    try:
        with pytest.raises(Stopped):
            stoppable_http.post(client, cancel, server.base + "/search", stopped=Stopped)
        assert not server.accepted.wait(0.5), "a stopped call opened a connection"
    finally:
        client.close()
        server.close()


def test_a_post_that_finished_first_keeps_its_reply_and_a_later_stop_is_harmless():
    server = SilentServer(tls=False, reply=http_reply(b'{"ok": true}'))
    cancel = types.SimpleNamespace(cancelled=False)
    with httpx.Client(timeout=10) as client:
        reply = stoppable_http.post(client, cancel, server.base + "/search", stopped=Stopped)
        cancel.cancelled = True                 # Stop after the answer: nothing to close
        assert reply.status_code == 200 and reply.json() == {"ok": True}


def test_no_stop_to_watch_is_a_plain_post():
    """``cancel=None`` (outside a turn): ``client.post`` as the caller wrote
    it, on the caller's thread, with no trace added."""
    seen = {}

    class Fake:
        def post(self, url, **kwargs):
            seen.update(url=url, kwargs=kwargs, thread=threading.current_thread())
            return "reply"

    assert stoppable_http.post(Fake(), None, "http://127.0.0.1:9/x", json={"a": 1}) == "reply"
    assert seen == {"url": "http://127.0.0.1:9/x", "kwargs": {"json": {"a": 1}},
                    "thread": threading.current_thread()}


def test_no_stop_to_watch_real_socket_returns_the_reply():
    server = SilentServer(tls=False, reply=http_reply(b'{"n": 2}'))
    with httpx.Client(timeout=10) as client:
        assert stoppable_http.post(client, None, server.base + "/x").json() == {"n": 2}


def test_a_cancel_of_unknown_shape_is_never_a_stop():
    """A cancel object without ``cancelled`` (an unknown caller) never stops a
    post: the safe floor is the call running as before, no crash."""
    server = SilentServer(tls=False, reply=http_reply(b"{}"))
    with httpx.Client(timeout=10) as client:
        assert stoppable_http.post(client, object(), server.base + "/x").status_code == 200


def test_the_posts_own_error_reaches_the_caller_not_the_stopped_error():
    server = SilentServer(tls=False, reply=b"")          # closes with no reply
    cancel = types.SimpleNamespace(cancelled=False)
    with httpx.Client(timeout=10) as client:
        with pytest.raises(httpx.HTTPError):
            stoppable_http.post(client, cancel, server.base + "/x", stopped=Stopped)


def test_the_callers_own_trace_still_hears_every_event():
    server = SilentServer(tls=False, reply=http_reply(b"{}"))
    names = []
    with httpx.Client(timeout=10) as client:
        stoppable_http.post(client, types.SimpleNamespace(cancelled=False), server.base + "/x",
                            extensions={"trace": lambda name, info: names.append(name)})
    assert "connection.connect_tcp.complete" in names


@pytest.mark.parametrize("tls", [True, False], ids=["tls", "plain"])
def test_stop_while_the_connection_is_opening_sends_nothing_and_shuts_it(monkeypatch, tls):
    """Fix round 2, item 1: a Stop that lands while the connection is still
    being opened (name lookup, TCP connect, TLS handshake) -- before there is
    a stream to shut. The post must end unsent: the server ACCEPTS the
    connection but never gets the request, and the connection is gone within
    1 s of the accept (no request is sent, so none is billed)."""
    import socket as socket_mod
    if tls:
        tls_env(monkeypatch)
    server = SilentServer(tls=tls)
    cancel = types.SimpleNamespace(cancelled=False)
    real_connect = socket_mod.create_connection
    opened = {}

    def slow_connect(*args, **kwargs):
        cancel.cancelled = True          # the person presses Stop mid-connect
        time.sleep(0.3)                  # the watcher has seen it and given up
        sock = real_connect(*args, **kwargs)
        opened["at"] = time.monotonic()  # from here there is a connection to close
        return sock

    monkeypatch.setattr(socket_mod, "create_connection", slow_connect)
    client = httpx.Client(timeout=30)
    try:
        with pytest.raises(Stopped):
            stoppable_http.post(client, cancel, server.base + "/search", stopped=Stopped,
                                json={"q": 1})
        assert server.accepted.wait(2), "the connect never reached the server"
        waited = server.gone_within(opened["at"])
        assert not server.got_request.is_set(), "the request was sent after Stop"
        assert waited is not None and waited < 1.0, "the connection was still open 1 s after Stop"
    finally:
        client.close()
        server.close()
