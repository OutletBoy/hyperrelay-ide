"""stoppable_http.py -- a provider call a tool makes that ends when the person presses Stop.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Every call a turn makes").

Why: the web-search tool asks a provider to search (Claude's own search,
Gemini grounding, the Responses delegate) with one blocking ``httpx.Client``
post on the tool's thread. Nothing could reach that post, so after a Stop the
turn waited -- and the provider kept working and billing -- until the search
finished or its read limit (up to a minute) ran out.

What: ``post`` runs the post on a thread of its own and watches the call's
Stop (``ctx.cancel``) every ``POLL_S``. On Stop the connection is shut (the
socket the post waits on is shut down, which ends a blocked read on every
platform), the client is closed, and the caller's *stopped* error is raised
with ``STOPPED_TEXT`` -- the call never retries and no result is made up. A
post that finished in the same instant as the Stop keeps its reply. A call
that is already stopped never starts. With no Stop to watch (outside a turn)
it is a plain ``client.post``.

The sockets are found through httpx's public ``trace`` request extension
(the connection it opened) and ``get_extra_info("socket")``. The same trace
callback checks Stop at every step of the request: a Stop that lands while
the connection is still opening (name lookup, TCP connect, TLS handshake),
when there is no stream yet to shut, ends the request at its next step --
the new stream is shut and the callback raises, which httpcore treats as a
failed connect -- so the request is never sent (and never billed).
"""
from __future__ import annotations

import contextlib
import socket
import threading
from typing import Any, Callable

from server.engine_rebuild.tools.stoppable import POLL_S, stop_requested

__all__ = ["CLOSE_WAIT_S", "STOPPED_TEXT", "post"]

#: What the call's result says when the person stopped it.
STOPPED_TEXT = ("The person stopped this reply while the search was running, so it was "
                "ended and has no results.")
#: After the close, how long the post's own thread may take to give up.
CLOSE_WAIT_S: float = 1.0

_OPENED = ("connection.connect_tcp.complete", "connection.start_tls.complete")


def _shut(streams: list) -> None:
    for stream in list(streams):
        sock = None
        with contextlib.suppress(Exception):
            sock = stream.get_extra_info("socket")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)


def post(client: Any, cancel: Any, url: str, *,
         stopped: Callable[[str], BaseException] = RuntimeError, **kwargs: Any) -> Any:
    """``client.post(url, **kwargs)`` that the person's Stop (*cancel*,
    anything with ``cancelled``) ends: the connection is shut and closed and
    ``stopped(STOPPED_TEXT)`` is raised. *client* is the call's own
    ``httpx.Client`` (closed here on Stop; closing it again is harmless)."""
    if cancel is None:
        return client.post(url, **kwargs)
    if stop_requested(cancel):
        raise stopped(STOPPED_TEXT)                 # never starts
    streams: list = []
    lock = threading.Lock()
    shut = {"done": False}             # set once the watcher has shut the streams
    extensions = dict(kwargs.pop("extensions", None) or {})
    outer = extensions.get("trace")

    def trace(name: str, info: dict) -> None:
        opened = info.get("return_value") if name in _OPENED else None
        with lock:
            if opened is not None:
                streams.append(opened)
            late = shut["done"]
        if late or stop_requested(cancel):
            # Stop landed while the connection was opening (lookup, connect,
            # handshake), or at any later step: shut what exists and end the
            # request here, unsent -- the raise aborts it inside httpcore.
            if opened is not None:
                _shut([opened])
                with contextlib.suppress(Exception):
                    opened.close()
            raise stopped(STOPPED_TEXT)
        if outer is not None:
            outer(name, info)

    extensions["trace"] = trace
    box: dict = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["reply"] = client.post(url, extensions=extensions, **kwargs)
        except BaseException as exc:  # noqa: BLE001 -- handed back to the caller
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=run, name="stoppable-http", daemon=True).start()
    while not done.wait(POLL_S):
        if stop_requested(cancel):
            with lock:
                shut["done"] = True
                found = list(streams)
            _shut(found)
            with contextlib.suppress(Exception):
                client.close()
            done.wait(CLOSE_WAIT_S)
            raise stopped(STOPPED_TEXT)
    if "error" in box:
        raise box["error"]
    return box["reply"]
