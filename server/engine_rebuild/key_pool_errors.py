"""Rebuild Engine -- is this provider error the KEY's own limit?
================================================================
keypool-a1 (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-
pool-and-its-rotation-in-the-engine.md, decision 1). A key pool moves to its
next key only on an answer that another key could get past: the key's rate
limit, its usage quota, its credit, or the provider turning the key down. An
answer every key would get (a bad request, a model that is gone, a region the
provider does not serve, the provider's own outage) never rotates: rotating it
would only spend every key on the same refusal (brief point 40).

One verdict per error:

* ``rate``               -- a rate limit (per minute, per second);
* ``quota``              -- a usage quota for a longer window (per day);
* ``credit``             -- out of credit, billing off, prepaid wallet empty;
* ``refused``            -- the key is invalid, revoked, restricted or blocked;
* ``cannot_reach_model`` -- this key's tier cannot use this model at all
  (Google's free tier at ``limit: 0``): the key is skipped for that model;
* ``not_key_specific``   -- anything else: the reply ends with the error.

It reads the HTTP status, the provider's body and the wait the provider named
-- a status alone is wrong twice: Anthropic's empty balance is a 400, and
OpenAI's ``insufficient_quota`` and Google's prepaid wallet are 429s. Statuses
come from ``TurnError.status`` or, where a bridge raises from an SDK error
(Anthropic, the Gemini SDK), from the chained exception.

The rules are one set for every provider the detector knows
(``capabilities.detection.DETECTION_TABLE``); a provider it does not know gets
the safe floor -- rotate on a 429 only -- and never an exception. This never
reuses the loop's ``api_run_guard``: with one project per key, billing-off is
the key's own state here (brief point 32).
"""
from __future__ import annotations

import email.utils
import json
import logging
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Iterator

from server.engine_rebuild.capabilities.key_check import _CREDIT_MARKERS
from server.engine_rebuild.gemini_client_errors import (
    _FREE_TIER_MARKER, _ZERO_LIMIT, _error_object, _reasons,
)

_log = logging.getLogger(__name__)

RATE = "rate"
QUOTA = "quota"
CREDIT = "credit"
REFUSED = "refused"
CANNOT_REACH_MODEL = "cannot_reach_model"
NOT_KEY_SPECIFIC = "not_key_specific"
KINDS = (RATE, QUOTA, CREDIT, REFUSED, CANNOT_REACH_MODEL, NOT_KEY_SPECIFIC)

# A wait the provider names is honoured up to a day; past that the key is on
# its long wait anyway (key_pool_state), and a bigger number is a bad header.
MAX_RETRY_AFTER_S = 86400.0
_TEXT_CAP = 256_000          # characters of body read for the words below

# key_check's credit words, less the two that ride on an ordinary Google rate
# limit ("You exceeded your current quota, please check your plan and billing
# details"): that 429 is a rate limit, not an empty wallet.
_RATE_LIMIT_WORDS_IN_CREDIT_LIST = ("exceeded your current quota", "billing")
_CREDIT_WORDS = tuple(m for m in _CREDIT_MARKERS if m not in _RATE_LIMIT_WORDS_IN_CREDIT_LIST) + (
    "credits depleted", "billing to be enabled", "billing is disabled",
    "billing has not been enabled", "spending limit",
)
# The key itself was turned down (Google answers an invalid key with a 400).
_KEY_REFUSED_WORDS = (
    "api key not valid", "api_key_expired", "api key expired",
    "incorrect api key", "invalid api key", "invalid_api_key", "invalid x-api-key",
)
# The same answer would come back on every key: the provider does not serve
# the caller's region.
_EVERY_KEY_WORDS = (
    "unsupported_country", "country, region, or territory not supported",
    "user location is not supported",
)
_RATE_WORDS = ("rate limit", "rate_limit", "resource_exhausted", "too many requests")
_LONG_WINDOW_WORDS = ("perday", "per day", "(rpd)", "daily")
_RETRY_DELAY = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s*$")


@dataclass(frozen=True)
class KeyErrorVerdict:
    """What one error means for the key that got it.

    ``transient``: not the key's limit, but the provider's own passing
    trouble (5xx, a dropped connection) -- a same-key retry may work."""
    kind: str
    retry_after_s: float | None = None
    status: int | None = None
    transient: bool = False

    @property
    def key_specific(self) -> bool:
        return self.kind != NOT_KEY_SPECIFIC


# ---------------------------------------------------------------------------
# Reading an error (a TurnError and the SDK error it was raised from)
# ---------------------------------------------------------------------------

def _chain(err: Any) -> Iterator[Any]:
    seen = 0
    while err is not None and seen < 4:
        yield err
        err = getattr(err, "__cause__", None)
        seen += 1


def _http_status(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599:
        return value
    return None


def status_of(err: Any) -> int | None:
    """The HTTP status: ``TurnError.status``, else the chained SDK error's."""
    for e in _chain(err):
        response = getattr(e, "response", None)
        for value in (getattr(e, "status", None), getattr(e, "status_code", None),
                      getattr(e, "code", None), getattr(response, "status_code", None)):
            status = _http_status(value)
            if status is not None:
                return status
    return None


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    if value is None:
        return ""
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError, RecursionError):
        return str(value)


def _bodies(err: Any) -> list[str]:
    """Every body the error carries, raw: the bridge's upstream body, the SDK
    error's parsed body or details, and the message."""
    out: list[str] = []
    for e in _chain(err):
        for value in (getattr(e, "upstream_body", None), getattr(e, "body", None),
                      getattr(e, "details", None)):
            text = _as_text(value)
            if text:
                out.append(text)
        message = getattr(e, "message", None)
        out.append(message if isinstance(message, str) else (str(e) if isinstance(e, BaseException) else ""))
    return [b for b in out if b]


def _headers(err: Any) -> list[Any]:
    out = []
    for e in _chain(err):
        headers = getattr(getattr(e, "response", None), "headers", None)
        if headers is not None:
            out.append(headers)
    return out


def _loads(text: Any) -> Any:
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None


def _unwrap_json(text: str) -> Any:
    """A body as JSON; the Gemini SDK's ``{"message": "<the raw body>"}``
    wrapper is opened (twice at most). ``None`` when it is not JSON."""
    value = _loads(text)
    for _ in range(2):
        if not (isinstance(value, dict) and "error" not in value
                and isinstance(value.get("message"), str)):
            break
        inner = _loads(value["message"])
        if not isinstance(inner, (dict, list)):
            break
        value = inner
    return value


def _google_error(bodies: list[str]) -> dict:
    """Google's ``error`` object from the first body that has one, else {}."""
    for body in bodies:
        parsed = _unwrap_json(body)
        if parsed is not None:
            err = _error_object(parsed)
            if err:
                return err
    return {}


# ---------------------------------------------------------------------------
# The wait the provider named
# ---------------------------------------------------------------------------

def _seconds(text: Any) -> float | None:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _header(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    try:
        items = list(headers.items())
    except Exception:
        return None
    for key, value in items:
        if isinstance(key, str) and key.lower() == name:
            return value if isinstance(value, str) else None
    return None


def _from_headers(headers: Any, now: float) -> float | None:
    ms = _seconds(_header(headers, "retry-after-ms"))
    if ms is not None:
        return ms / 1000.0
    raw = _header(headers, "retry-after")
    if raw is None:
        return None
    seconds = _seconds(raw)
    if seconds is not None:
        return seconds
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0.0, when.timestamp() - now)


def _retry_delay(err_obj: dict) -> float | None:
    details = err_obj.get("details")
    for entry in details[:50] if isinstance(details, list) else []:
        delay = entry.get("retryDelay") if isinstance(entry, dict) else None
        match = _RETRY_DELAY.match(delay) if isinstance(delay, str) else None
        if match:
            return _seconds(match.group(1))
    return None


def retry_after_seconds(headers: Any = None, body: Any = None, now: float | None = None) -> float | None:
    """The wait a provider named, in seconds: the ``retry-after-ms`` or
    ``retry-after`` header (seconds or an HTTP date) and Google's RetryInfo
    ``retryDelay`` in the body. The longer of the two; capped at a day;
    ``None`` when neither names a usable wait. Never raises."""
    when = time.time() if now is None else now
    found = [_from_headers(headers, when)]
    text = _as_text(body)
    if text:
        found.append(_retry_delay(_google_error([text])))
    values = [v for v in found if v is not None]
    return min(max(values), MAX_RETRY_AFTER_S) if values else None


def http_error_fields(status: int, body: Any, headers: Any = None) -> dict:
    """What an httpx bridge puts on its ``TurnError``: the status, the raw
    body and the named wait (keypool-a1, plan decision 3)."""
    return {"status": _http_status(status), "upstream_body": _as_text(body) or None,
            "retry_after_s": retry_after_seconds(headers, body)}


def _sdk_body(details: Any) -> str:
    """The Gemini SDK keeps the raw body under ``details["message"]`` when it
    could not parse it; that raw body is the upstream body."""
    if isinstance(details, dict) and isinstance(details.get("message"), str):
        inner = _unwrap_json(details["message"])
        if isinstance(inner, (dict, list)):
            return details["message"]
    return _as_text(details)


def sdk_error_fields(exc: Any) -> dict:
    """``http_error_fields`` for a Gemini SDK ``APIError``."""
    body = _sdk_body(getattr(exc, "details", None))
    headers = getattr(getattr(exc, "response", None), "headers", None)
    return {"status": _http_status(getattr(exc, "code", None)), "upstream_body": body or None,
            "retry_after_s": retry_after_seconds(headers, body)}


def _named_wait(err: Any, bodies: list[str]) -> float | None:
    own = getattr(err, "retry_after_s", None)
    values = [own] if isinstance(own, (int, float)) and not isinstance(own, bool) else []
    for headers in _headers(err):
        values.append(retry_after_seconds(headers))
    values.append(_retry_delay(_google_error(bodies)))
    values = [float(v) for v in values if v is not None and math.isfinite(v) and v >= 0]
    return min(max(values), MAX_RETRY_AFTER_S) if values else None


# ---------------------------------------------------------------------------
# The verdict
# ---------------------------------------------------------------------------

def _known(provider: Any) -> bool:
    from server.engine_rebuild.capabilities.detection import row_for
    value = getattr(provider, "value", provider)
    return row_for(value) is not None


def _kind(status: int | None, code: str, text: str, reasons: tuple[str, ...]) -> str:
    if any(w in text for w in _EVERY_KEY_WORDS):
        return NOT_KEY_SPECIFIC
    if status in (None, 429) and _FREE_TIER_MARKER in text and _ZERO_LIMIT.search(text):
        return CANNOT_REACH_MODEL
    credit = (status == 402 or "BILLING_DISABLED" in reasons
              or any(w in text for w in _CREDIT_WORDS))
    if credit and status in (None, 400, 402, 403, 429):
        return CREDIT
    if status in (401, 403):
        return REFUSED
    if status == 400:
        keyish = "API_KEY_INVALID" in reasons or any(w in text for w in _KEY_REFUSED_WORDS)
        return REFUSED if keyish else NOT_KEY_SPECIFIC
    limited = status == 429 or (status is None and (
        code == "rate_limited" or any(w in text for w in _RATE_WORDS)))
    if limited:
        return QUOTA if any(w in text for w in _LONG_WINDOW_WORDS) else RATE
    return NOT_KEY_SPECIFIC


def _classify(err: Any, provider: Any) -> KeyErrorVerdict:
    status = status_of(err)
    code = getattr(err, "code", "")
    code = code if isinstance(code, str) else ""
    bodies = _bodies(err)
    wait = _named_wait(err, bodies)
    transient = bool(getattr(err, "retriable", False)) and status != 429
    if not _known(provider):
        floor = status == 429 or (status is None and code == "rate_limited")
        return KeyErrorVerdict(RATE if floor else NOT_KEY_SPECIFIC, wait, status,
                               transient and not floor)
    text = " ".join(bodies)[:_TEXT_CAP].lower()
    kind = _kind(status, code, text, _reasons(_google_error(bodies)))
    return KeyErrorVerdict(kind, wait, status, transient and kind == NOT_KEY_SPECIFIC)


def classify(err: Any, provider: Any) -> KeyErrorVerdict:
    """The verdict for ``err`` (a TurnError, or anything) from ``provider``
    (either id vocabulary, or a ``Provider``). Never raises: an error this
    cannot read is ``not_key_specific`` -- it ends the reply, never spends
    the other keys."""
    try:
        return _classify(err, provider)
    except Exception:  # noqa: BLE001 -- a classifier bug must never crash the send
        _log.warning("key pool: could not classify %s", type(err).__name__, exc_info=True)
        return KeyErrorVerdict(NOT_KEY_SPECIFIC)
