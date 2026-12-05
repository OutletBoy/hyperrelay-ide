"""google_connection.py -- the connection a Gemini send rides on, and its close.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-stop-closes-the-call-in-every-phase.md
      docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md
Guide: docs/Master-Project-Guide/rebuild/backend/providers/google-stream.md
       docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Every call a turn makes")

Why (stopkill): the google-genai SDK's default async transport is aiohttp.
When Stop cancels a read that is waiting (Gemini thinking, or not started),
the SDK releases the aiohttp response. That begins a polite TLS close, which
only finishes while the turn's event loop keeps running, and the pump closes
that loop at once. The socket stayed open and the model kept writing (and
billing) to the end of its reply. An ``httpx.AsyncClient`` closes the socket
itself, as every other bridge's connection does, so ``stream_google`` hands
the SDK one of its own (``open_http_client``) and closes it on every exit.

stopkill-b: the turn's other Gemini calls -- the confinement reviewer,
compaction and microcompaction -- built a bare SDK client on that same
aiohttp default. ``new_client`` is now the one place a Gemini SDK client is
built (tests/test_stop_side_calls.py fails on any other), and
``gemini_client`` gives a one-shot call its client and closes both on every
exit, a Stop's cancel included.
"""
from __future__ import annotations

import contextlib
import logging
import re
from typing import Any, AsyncIterator

import httpx
from google.genai import types as genai_types

_log = logging.getLogger(__name__)

_API_VERSION = re.compile(r"v\d+(?:alpha|beta)?", re.IGNORECASE)


def sdk_client_options(base_url: Any, http_client: Any = None) -> dict:
    """``genai.Client`` keyword options for a record's saved address
    (googleurl). The SDK adds its own api version, so a trailing version
    segment (``.../v1beta``, the address Settings saves) moves into
    ``api_version`` instead of doubling into ``/v1beta/v1beta`` (a 404).
    A saved host stays explicit; an empty address keeps the SDK default.

    *http_client* (stopkill): the bridge's own ``httpx.AsyncClient``, which
    the SDK then sends over instead of its default (aiohttp, when installed)."""
    raw = (base_url or "").strip().rstrip("/") if isinstance(base_url, str) else ""
    extra = {"httpx_async_client": http_client} if http_client is not None else {}
    if not raw:
        return {"http_options": genai_types.HttpOptions(**extra)} if extra else {}
    head, _, last = raw.rpartition("/")
    if "://" in head and head.split("://", 1)[1] and _API_VERSION.fullmatch(last):
        return {"http_options": genai_types.HttpOptions(base_url=head + "/",
                                                        api_version=last.lower(), **extra)}
    return {"http_options": genai_types.HttpOptions(base_url=raw, **extra)}


def open_http_client() -> httpx.AsyncClient:
    """A fresh connection for one Gemini send, with the settings the SDK gives
    its own httpx client; proxy and certificate variables are honoured
    (``trust_env``)."""
    return httpx.AsyncClient(follow_redirects=True)


def new_client(api_key: Any, base_url: Any, http_client: httpx.AsyncClient) -> Any:
    """The one place a Gemini SDK client is built: it sends over
    *http_client*, never the SDK's own default. The SDK module is looked up
    at call time, so a test's stand-in client is honoured."""
    from google import genai
    return genai.Client(api_key=api_key or None, **sdk_client_options(base_url, http_client))


@contextlib.asynccontextmanager
async def gemini_client(api_key: Any, base_url: Any = None) -> AsyncIterator[Any]:
    """A Gemini SDK client for one call (the confinement reviewer,
    compaction, microcompaction). Its connection and the client close on
    every exit: a reply, an error, or a Stop cancelling the call -- the
    socket is gone at once, not when the model finishes."""
    http_client = open_http_client()
    client = None
    try:
        client = new_client(api_key, base_url, http_client)
        yield client
    finally:
        await close_send(http_client, client)


async def quiet_close(closer: Any) -> None:
    """Run one close; it never replaces the turn's error or clean end
    (cancellation and generator exit still pass)."""
    if closer is None:
        return
    try:
        await closer()
    except Exception:
        _log.debug("gemini client close failed", exc_info=True)


async def close_send(http_client: httpx.AsyncClient, client: Any) -> None:
    """Close a send: the connection first, then the SDK client (an older SDK
    has no ``aio.aclose``), each on every exit. The SDK's reply stream is
    freed only by the garbage collector, and the SDK never closes a
    connection it was handed -- so both close here."""
    try:
        await quiet_close(http_client.aclose)
    finally:
        if client is not None:
            await quiet_close(getattr(client.aio, "aclose", None))


__all__ = ["close_send", "gemini_client", "new_client", "open_http_client", "quiet_close",
           "sdk_client_options"]
