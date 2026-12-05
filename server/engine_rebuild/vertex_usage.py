"""
Rebuild Engine -- Vertex usage-metadata extraction
==================================================
Turns the ``usageMetadata`` Vertex attaches to each SSE chunk into the
engine's usage events -- cache receipt, input tokens, output tokens as
Google bills them (answer plus thinking) -- at most once per turn.

Split out of ``vertex_stream`` (vertexsafe addendum 3 N3: the bridge was over
the ~700-line soft limit); ``vertex_stream`` imports ``extract_usage`` and
calls it on every parsed chunk.

Request digests (geminicache): ``vertex_stream`` hands each request body it
sends to ``note_request``, which keeps three short SHA-256 digests per session
-- ``req`` (the whole ``contents``), ``prev`` (``contents`` without its last
model+user pair when it ends that way, else without its last entry) and
``static`` (system instruction, tools, tool config, generation config). The
loop's cache watch takes them with ``take_request_digests`` for its per-call
line: history is append-only when a call's ``prev`` equals the previous call's
``req``. Digests and counts only -- the body (which can carry file contents)
is never kept or logged. The store is bounded (``DIGEST_KEEP`` sessions).

The lane (vertexpriority P3): Google puts ``trafficType`` in every chunk's
``usageMetadata`` -- ``ON_DEMAND_PRIORITY`` when the Priority lane served the
call, ``ON_DEMAND`` when it was Standard (a downgrade when Priority was asked).
``vertex_priority.request_headers`` starts each call's record with
``note_lane``; ``extract_usage`` keeps the call's last value and logs the
lane once per call; ``take_served`` hands it to a reader, as words:
"priority", "standard (downgraded)", "standard" or "unknown". Bounded like
the digests.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import AsyncGenerator
from typing import Any

from server.engine_rebuild.cache_usage_mapping import read_vertex_cache_usage
from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    OutputTokensUsed,
    StreamEvent,
)
from server.engine_rebuild.usage_gate import UsageGate

_log = logging.getLogger(__name__)


async def extract_usage(
    parsed: dict[str, Any],
    gate: UsageGate,
    context: Any = None,
) -> AsyncGenerator[StreamEvent, None]:
    """Emit InputTokensUsed + OutputTokensUsed at most once per turn.

    Vertex attaches ``usageMetadata`` to every SSE chunk, but only the
    terminal chunk carries the populated ``promptTokenCount`` and
    ``candidatesTokenCount`` integers (earlier chunks carry only
    ``trafficType``).  The UsageGate guarantees that the first non-zero
    observation of each counter passes through and subsequent
    observations are silently dropped, so the turn-handler accumulator
    sees one emission per counter regardless of chunk count. The output
    count includes ``thoughtsTokenCount``: Google bills thinking as output
    (vertexsafe B1). With ``context`` (the turn), the chunk's
    ``trafficType`` is kept for that call (vertexpriority P3).

    NOTE: attribute names on UsageGate are ``prompt_emitted`` /
    ``completion_emitted`` -- see server/engine_rebuild/usage_gate.py.
    """
    usage = parsed.get("usageMetadata")
    if not isinstance(usage, dict):
        return
    if context is not None:
        _note_traffic(context, usage)  # vertexpriority P3: the lane that served it

    # Prompt-cache receipt (C3). Vertex spells the field in REST camelCase
    # (``cachedContentTokenCount``) where the AI Studio SDK uses snake_case --
    # the two Google surfaces get separate readers precisely so neither goes
    # silently unreported.
    if not gate.cache_emitted:
        cache_event = read_vertex_cache_usage(usage)
        if cache_event is not None:
            gate.cache_emitted = True
            yield cache_event

    if not gate.prompt_emitted:
        prompt_count = usage.get("promptTokenCount")
        if isinstance(prompt_count, int) and prompt_count > 0:
            gate.prompt_emitted = True
            yield InputTokensUsed(tokens=prompt_count)

    if not gate.completion_emitted:
        completion_count = billed_output(parsed, usage)
        if completion_count > 0:
            gate.completion_emitted = True
            yield OutputTokensUsed(tokens=completion_count)


def _count(usage: dict[str, Any], field: str) -> int:
    """A usageMetadata count, or 0 when absent or not a whole count."""
    n = usage.get(field)
    return n if type(n) is int and n > 0 else 0


def billed_output(parsed: dict[str, Any], usage: dict[str, Any]) -> int:
    """Output tokens as Google bills them: the answer
    (``candidatesTokenCount``) PLUS the thinking (``thoughtsTokenCount``,
    missing = 0). A thinking count seen before any answer count is taken
    only on the final chunk (a candidate carries ``finishReason``), so the
    single-shot gate never locks in a partial number."""
    answer = _count(usage, "candidatesTokenCount")
    thoughts = _count(usage, "thoughtsTokenCount")
    if answer == 0 and not any(
            isinstance(c, dict) and c.get("finishReason")
            for c in parsed.get("candidates") or []):
        return 0
    return answer + thoughts


# -- request digests (geminicache) -------------------------------------------

DIGEST_KEEP = 64           # sessions kept; the oldest is dropped past it
DIGEST_CHARS = 12          # hex characters shown per digest
_STATIC_KEYS = ("systemInstruction", "tools", "toolConfig", "generationConfig")
_DIGESTS: "OrderedDict[str, dict[str, str]]" = OrderedDict()
_DIGEST_LOCK = threading.Lock()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


def _chain(entry_digests: list[str]) -> str:
    return hashlib.sha256("".join(entry_digests).encode("ascii")).hexdigest()[
        :DIGEST_CHARS]


def request_digests(body: bytes) -> "dict[str, str] | None":
    """``req`` / ``prev`` / ``static`` for one serialized request body, or
    None when the body is not a JSON object. Each ``contents`` entry is
    serialized and hashed once; ``req`` and ``prev`` chain those hashes, so
    two calls compare without re-reading either body."""
    try:
        parsed = json.loads(body)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    contents = parsed.get("contents")
    contents = contents if isinstance(contents, list) else []
    entries = [hashlib.sha256(_canonical(e)).hexdigest() for e in contents]
    tail = [e.get("role") if isinstance(e, dict) else None for e in contents[-2:]]
    drop = 2 if tail == ["model", "user"] else 1
    static = {key: parsed.get(key) for key in _STATIC_KEYS}
    return {"req": _chain(entries), "prev": _chain(entries[:-drop]),
            "static": hashlib.sha256(_canonical(static)).hexdigest()[
                :DIGEST_CHARS]}


def note_request(context: Any, body: bytes) -> None:
    """Keep the digests of the request about to be sent, under its session.
    Never raises: a digest must never break the send."""
    try:
        digests = request_digests(body)
        if digests is None:
            return
        key = str(getattr(context, "session_id", "") or "")
        with _DIGEST_LOCK:
            _DIGESTS.pop(key, None)
            _DIGESTS[key] = digests
            while len(_DIGESTS) > DIGEST_KEEP:
                _DIGESTS.popitem(last=False)
    except Exception:  # noqa: BLE001 -- the send goes on without digests
        return


def take_request_digests(session: Any) -> "dict[str, str] | None":
    """The digests of the session's last request, removed (so a call that
    sent nothing new never shows the previous call's), or None."""
    with _DIGEST_LOCK:
        return _DIGESTS.pop(str(session or ""), None)


# -- the lane that served the call (vertexpriority P3) ------------------------

PRIORITY_TRAFFIC = "ON_DEMAND_PRIORITY"
STANDARD_TRAFFIC = "ON_DEMAND"
UNKNOWN_LANE = "unknown"
_TRAFFIC_CHARS = 64
_SERVED: "OrderedDict[str, dict[str, Any]]" = OrderedDict()


def note_lane(context: Any, asked: bool) -> None:
    """Start one call's lane record: whether Priority was asked. Each send
    starts a new record (a re-sent call included). Never raises."""
    try:
        key = str(getattr(context, "session_id", "") or "")
        with _DIGEST_LOCK:
            _SERVED.pop(key, None)
            _SERVED[key] = {"asked": bool(asked), "traffic": None}
            while len(_SERVED) > DIGEST_KEEP:
                _SERVED.popitem(last=False)
    except Exception:  # noqa: BLE001 -- the send goes on without a record
        return


def served_words(traffic: Any, asked: bool) -> str:
    """``priority`` / ``standard (downgraded)`` / ``standard`` / ``unknown``,
    or a value Google adds later as given (printable, at most 64 chars)."""
    if not isinstance(traffic, str):
        return UNKNOWN_LANE
    shown = "".join(c for c in traffic if c.isprintable()).strip()[:_TRAFFIC_CHARS]
    if not shown:
        return UNKNOWN_LANE
    if shown == PRIORITY_TRAFFIC:
        return "priority"
    if shown == STANDARD_TRAFFIC:
        return "standard (downgraded)" if asked else "standard"
    return shown


def _note_traffic(context: Any, usage: dict[str, Any]) -> None:
    """Keep the call's last ``trafficType``; log the lane once per call."""
    traffic = usage.get("trafficType")
    if not isinstance(traffic, str) or not traffic.strip():
        return
    key = str(getattr(context, "session_id", "") or "")
    with _DIGEST_LOCK:
        entry = _SERVED.get(key)
        if entry is None:
            entry = _SERVED[key] = {"asked": False, "traffic": None}
            while len(_SERVED) > DIGEST_KEEP:
                _SERVED.popitem(last=False)
        first = entry["traffic"] is None
        entry["traffic"] = traffic
        asked = entry["asked"]
    if first:
        _log.info("Vertex call served on: %s", served_words(traffic, asked))


def take_served(session: Any) -> "dict[str, Any] | None":
    """The session's last call's lane, removed: ``served`` (the words),
    ``traffic`` (Google's own value, "" when none came) and ``asked``; None
    when no call was recorded."""
    with _DIGEST_LOCK:
        entry = _SERVED.pop(str(session or ""), None)
    if entry is None:
        return None
    return {"served": served_words(entry["traffic"], entry["asked"]),
            "traffic": entry["traffic"] or "", "asked": entry["asked"]}
