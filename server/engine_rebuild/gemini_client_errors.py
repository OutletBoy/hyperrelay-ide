"""
Rebuild Engine -- honest words for a Gemini client error (AI Studio bridge)
===========================================================================
Moved out of ``google_stream`` by argonrow (that bridge was past its size
limit); ``google_stream`` re-exports both names, so every caller and test
that reads them from the bridge is unchanged.

Four 4xx classes share Google's generic error surface. Surfacing them
DISTINCTLY tells the person the real cause instead of a raw provider string.
This maps MESSAGE TEXT; the one retry decision here is ``free_tier_refused``,
which the bridge reads so a refusal no wait can fix is not retried. The API
key is never echoed: each class message is composed from facts, never from
the exception body.

THE FREE-TIER REFUSAL (argonrow fold 7). A paid-only model asked through a
free-tier Gemini API key is refused as HTTP 429 RESOURCE_EXHAUSTED whose quota
violations are the model's *free_tier* metrics at ``limit: 0`` (captured live
2026-10-25 for gemini-4-argon, one call on a free key; the redacted body is
docs/superpowers/handbacks/2026-10-25-argonrow-free-key-refusal.json). A zero
limit is not a rate limit: no wait and no retry with that key changes it, so
the person is told the model needs a paid key, in plain words.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from server.engine_rebuild.key_shapes import KEY_SHAPES_ANY_CASE, scrub_key_shapes

# "limit: 0" as a whole number -- not 05, 0.5 or 00.
_ZERO_LIMIT = re.compile(r"limit:\s*0(?![\d.])")
_POSITIVE_LIMIT = re.compile(r"\blimit:\s*([1-9]\d*)(?![\d.])")
_MODEL_IN_TEXT = re.compile(r"\bmodel:\s*([A-Za-z0-9_./:-]+)")
_INT_VALUE = re.compile(r"^(?:0|[1-9]\d*)$")
_FREE_TIER_MARKER = "free_tier"

# Read by tools/cc-relay/lib/api_run_guard.py (FREE_TIER_OFF_WORDS) so the
# loop stops instead of rotating keys (it compares lower case): keep the
# phrase in the message.
FREE_TIER_PHRASE = "is not offered on Google's free tier"


def _body(exc: Exception) -> tuple[int, str, str]:
    code = getattr(exc, "code", 0) or 0
    status = (getattr(exc, "status", "") or "").upper()
    body = " ".join(
        str(part)
        for part in (
            getattr(exc, "message", "") or "",
            getattr(exc, "details", "") or "",
            status,
        )
    ).lower()
    return code, status, body


def free_tier_refused(exc: Exception) -> bool:
    """True when Google refused the request because the key is a free-tier
    key and the model has no free-tier allowance (a 429 naming a free_tier
    quota at limit 0). An ordinary free-tier rate limit (a real, non-zero
    limit) and a zero limit on a paid tier are not this."""
    code, _status, body = _body(exc)
    return (code == 429 and _FREE_TIER_MARKER in body
            and bool(_ZERO_LIMIT.search(body)))


def _sdk_error_body(exc: Exception) -> Any:
    """The raw error payload carried by a Gemini SDK exception."""
    details = getattr(exc, "details", None)
    if details and _error_object(details):
        return details
    msg = getattr(exc, "message", None)
    if msg:
        return msg
    return details if details else ""


def _sdk_retry_after(exc: Exception, raw_body: Any) -> float | None:
    """Named retry wait from a Gemini SDK exception's headers or body."""
    from server.engine_rebuild.key_pool_errors import retry_after_seconds  # local: cycle
    headers = getattr(getattr(exc, "response", None), "headers", None)
    return retry_after_seconds(headers, raw_body)


def google_client_error_message(exc: Exception, model: str = "") -> str:
    """Map a Gemini client-side API error to an honest, actionable message.

    * 429 + prepay-wallet marker -> AI Studio prepaid credits depleted (a
      BILLING limit, method-scoped to generateContent -- NOT a rate limit).
    * 429 + free_tier quota at limit 0 -> the model is not offered on the
      free tier; a paid key is needed (``free_tier_refused``).
    * Any other 429 -> shared ``google_429_words`` (modeldefaults-c1 Q1):
      never falls through to raw ``str(exc)``.
    * 403 API_KEY_SERVICE_BLOCKED -> the key is restricted to the OTHER Google
      API surface (Agent Platform API vs Gemini API).
    * 404 / model NOT_FOUND -> the model is absent, possibly discontinued or
      renamed (spec Sec-15 pt-3: the provider is the authority; re-pick, no
      auto-swap).

    Any other client error falls through to the raw provider string (unchanged).
    """
    code, status, body = _body(exc)

    # 429 wallet: match the PREPAY-WALLET markers specifically ("prepay*" or the
    # "credits depleted" phrasing) -- bare RESOURCE_EXHAUSTED also labels ordinary
    # quota 429s, and a lone "credit" substring could ride a quota message (e.g.
    # "free credit quota"); neither may get the wallet message.
    if code == 429 and ("prepay" in body or "credits depleted" in body):
        return (
            "Google AI Studio prepaid credits depleted -- top up your credit "
            "balance at aistudio.google.com to resume. This is a billing limit, "
            "not a rate limit."
        )

    if free_tier_refused(exc):
        return (
            "This model " + FREE_TIER_PHRASE + ", and this Gemini API key is "
            "a free-tier key, so Google refused the request. Use a paid key -- "
            "a Gemini API key from a Google Cloud project with billing turned "
            "on -- or pick a model the free tier offers. Trying again with "
            "this key will not help."
        )

    if code == 429:
        raw = _sdk_error_body(exc)
        return google_429_words(
            raw,
            model=model,
            retry_after_s=_sdk_retry_after(exc, raw),
        )

    if code == 403 and "api_key_service_blocked" in body:
        return (
            "This Google API key is restricted to the other Google API surface. "
            "In Google Cloud console, switch the key's API restriction between "
            "'Agent Platform API' and 'Gemini API' to match this agent, or use a "
            "key scoped to this agent's surface."
        )

    if code == 404 or status == "NOT_FOUND":
        return (
            "Model not found -- it may have been discontinued or renamed. "
            "Re-pick the model for this agent in Settings."
        )

    return str(exc)


# ---------------------------------------------------------------------------
# Raw HTTP errors (the Vertex REST bridge; argonglobal fold A3)
# ---------------------------------------------------------------------------
# One classifier for a Google HTTP status plus its body, for callers that talk
# REST rather than the SDK (vertex_stream today; gemlevels reuses it). The
# person never sees the raw body: the message is plain words plus Google's own
# reason codes, which tools/cc-relay/lib/api_run_guard.py sorts on
# (SERVICE_DISABLED, BILLING_DISABLED, RESOURCE_EXHAUSTED, "limit: 0").

_RETRIABLE_STATUS = frozenset({500, 502, 503})
_MAX_GOOGLE_WORDS = 300
_MAX_RAW_INSPECT = 4096
_MAX_JSON_PARSE = 256_000
_QUOTA_MAX_WAIT_S = 60.0
# A reason code as Google writes one (RESOURCE_EXHAUSTED, SERVICE_DISABLED);
# anything else in a status or reason field is dropped, never echoed.
_REASON_SHAPE = re.compile(r"^[A-Z0-9_]{1,64}$")
_MAX_REASONS = 8
_MAX_DETAILS = 50
_QUOTA_FIELD_KEYS = ("quota_metric", "quotaMetric", "quota_id", "quotaId")
_QUOTA_FIELD_RE = re.compile(
    r"(?:quota_metric|quotaMetric|quota_id|quotaId)['\"]?\s*[:=]\s*['\"]([^'\"\s,}\]]+)"
)
_QUOTA_METRIC_TEXT_RE = re.compile(
    r"quota exceeded for(?: quota)? metric[:\s]+['\"]?([A-Za-z0-9_./:-]+)", re.I
)
_QUOTA_WORD_RE = re.compile(r"(?<!not a )\bquota\b", re.I)
_DAY_WINDOW_WORDS = ("perday", "per day", "(rpd)", "daily", "per_day")
_MINUTE_WINDOW_WORDS = ("perminute", "per minute", "(rpm)", "(tpm)", "per_minute", "per-minute")


class RateLimitClass:
    """Shared classification of a Google 429 body (busywords + modeldefaults-c1):
    ``kind`` is ``"zero"``, ``"quota"`` or ``"busy"``; ``quota_name`` is the
    scrubbed metric/id when named; ``window`` is ``"day"``, ``"minute"`` or ``""``;
    ``limit`` is the integer quotaValue when named; ``free_tier`` is True only
    when a quota id says ``FreeTier``; ``model`` is the model id when named."""

    __slots__ = ("kind", "quota_name", "window", "limit", "free_tier", "model", "unit")

    def __init__(
        self,
        kind: str,
        quota_name: str = "",
        window: str = "",
        limit: int | None = None,
        free_tier: bool = False,
        model: str = "",
        unit: str = "requests",
    ) -> None:
        self.kind, self.quota_name, self.window = kind, quota_name, window
        self.limit, self.free_tier = limit, free_tier
        self.model, self.unit = model, unit


class GoogleHttpError:
    """What one Google HTTP error means: ``code`` (``http_<status>``),
    ``message`` (plain words + reason codes), ``retriable`` and the
    ``reasons`` Google named."""

    __slots__ = ("code", "message", "retriable", "reasons")

    def __init__(self, code: str, message: str, retriable: bool,
                 reasons: tuple[str, ...]) -> None:
        self.code, self.message = code, message
        self.retriable, self.reasons = retriable, reasons


def _loads_bounded(raw: str) -> Any:
    import json
    if len(raw) > _MAX_JSON_PARSE:
        return None
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


def _error_object(body) -> dict:
    """Google's ``error`` object from a body: ``{"error": {...}}``, a list
    of them (streaming endpoint), or the SDK's ``{"message": "<json>"}``
    wrapper. ``{}`` when unreadable or over the parse cap."""
    if isinstance(body, (bytes, bytearray)):
        if len(body) > _MAX_JSON_PARSE:
            return {}
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        body = _loads_bounded(body)
        if body is None:
            return {}
    for _ in range(2):
        if not (isinstance(body, dict) and "error" not in body
                and isinstance(body.get("message"), str)):
            break
        inner = _loads_bounded(body["message"])
        if not isinstance(inner, (dict, list)):
            break
        body = inner
    if isinstance(body, list):
        body = next((b for b in body if isinstance(b, dict)), {})
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return err
        if any(k in body for k in ("message", "status", "details", "code")):
            return body
    return {}


def _reason_code(value) -> str:
    """One status or reason field as a reason code, ``""`` when it is not
    one. Key shapes, in any case, are looked for BEFORE upper-casing (an
    upper-cased key no longer matches the list); a value holding one, or an
    over-long value, is dropped."""
    if not isinstance(value, str) or len(value) > 200:
        return ""
    text = value.strip()
    if KEY_SHAPES_ANY_CASE.search(text):
        return ""
    text = text.upper()
    return text if _REASON_SHAPE.match(text) else ""


def _reasons(err: dict) -> tuple[str, ...]:
    """Google's status and ``details[].reason`` codes; any other shape of
    body (details not a list, entries not objects, junk values) adds none."""
    found: list[str] = []
    details = err.get("details")
    entries = details[:_MAX_DETAILS] if isinstance(details, list) else []
    candidates = [err.get("status")] + [
        d.get("reason") for d in entries if isinstance(d, dict)]
    for value in candidates:
        code = _reason_code(value)
        if code and code not in found and len(found) < _MAX_REASONS:
            found.append(code)
    return tuple(found)


def _google_words(err: dict) -> str:
    """Google's own one-line message, capped, secrets removed (the scrub
    runs on the whole text first, so a cap never splits a key)."""
    text = err.get("message")
    if not isinstance(text, str):
        return ""
    text = scrub_key_shapes(text, "[key removed]")
    return " ".join(text.split())[:_MAX_GOOGLE_WORDS]


def _clean_quota_name(value) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().rstrip(",.;:")
    if not text or KEY_SHAPES_ANY_CASE.search(text):
        return ""
    return scrub_key_shapes(text, "[key removed]")[:120]


def _collect_quota_fields(err: dict, raw_text: str) -> list[str]:
    found: list[str] = []

    def _add(val) -> None:
        got = _clean_quota_name(val)
        if got and got not in found and len(found) < _MAX_REASONS:
            found.append(got)

    if isinstance(err, dict):
        for key in _QUOTA_FIELD_KEYS:
            _add(err.get(key))
        details = err.get("details")
        for d in (details[:_MAX_DETAILS] if isinstance(details, list) else ()):
            if not isinstance(d, dict):
                continue
            for key in _QUOTA_FIELD_KEYS:
                _add(d.get(key))
            meta = d.get("metadata")
            if isinstance(meta, dict):
                for key in _QUOTA_FIELD_KEYS:
                    _add(meta.get(key))
            viols = d.get("violations")
            for v in (viols[:_MAX_DETAILS] if isinstance(viols, list) else ()):
                if not isinstance(v, dict):
                    continue
                for key in _QUOTA_FIELD_KEYS:
                    _add(v.get(key))
    for rx in (_QUOTA_FIELD_RE, _QUOTA_METRIC_TEXT_RE):
        for m in rx.finditer(raw_text):
            _add(m.group(1))
    return found


def _bounded_raw_text(body) -> str:
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", errors="replace")
    if not isinstance(body, str):
        return ""
    text = scrub_key_shapes(body[:_MAX_RAW_INSPECT], "[key removed]")
    return " ".join(text.split())


def _parse_int_limit(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if _INT_VALUE.match(stripped):
            return int(stripped)
    return None


def _window_from_text(text: str) -> str:
    low = text.lower()
    if any(w in low for w in _DAY_WINDOW_WORDS):
        return "day"
    if any(w in low for w in _MINUTE_WINDOW_WORDS):
        return "minute"
    return ""


def _parse_violations(err: dict, words: str) -> tuple[int | None, str, bool, str, str]:
    """Read Google QuotaFailure violations: ``(limit, window, free_tier, model, unit)``."""
    viols: list[dict] = []
    details = err.get("details") if isinstance(err, dict) else None
    for d in (details[:_MAX_DETAILS] if isinstance(details, list) else ()):
        if not isinstance(d, dict):
            continue
        entries = d.get("violations")
        for v in (entries[:_MAX_DETAILS] if isinstance(entries, list) else ()):
            if isinstance(v, dict):
                viols.append(v)

    quota_ids: list[str] = []
    parsed: list[tuple[int | None, str, str, str, str]] = []
    model_found = ""
    for v in viols:
        qid = _clean_quota_name(v.get("quotaId") or v.get("quota_id") or "")
        qmetric = _clean_quota_name(v.get("quotaMetric") or v.get("quota_metric") or "")
        if qid:
            quota_ids.append(qid)
        val = _parse_int_limit(v.get("quotaValue") if "quotaValue" in v else v.get("quota_value"))
        win = _window_from_text(f"{qid} {qmetric} {v.get('description', '')}")
        dims = v.get("quotaDimensions") or v.get("quota_dimensions")
        m_val = _clean_quota_name(dims.get("model")) if isinstance(dims, dict) else ""
        if m_val and not model_found:
            model_found = m_val
        parsed.append((val, win, qid, qmetric, m_val))

    if not model_found and words:
        m = _MODEL_IN_TEXT.search(words)
        if m:
            model_found = _clean_quota_name(m.group(1))

    free_tier = any("freetier" in qid.lower() for qid in quota_ids)
    # Any zero limit takes precedence.
    if any(val == 0 for val, *_ in parsed):
        return (0, _window_from_text(" ".join(quota_ids)), free_tier, model_found, "requests")

    def _pick(target_window: str):
        # Prefer a request-scoped violation in target_window with a numeric limit.
        candidates = [p for p in parsed if p[0] is not None and p[1] == target_window]
        for p in candidates:
            low_id = f"{p[2]} {p[3]}".lower()
            if "request" in low_id or "token" not in low_id:
                return p
        return candidates[0] if candidates else None

    chosen = _pick("day") or _pick("minute")
    if chosen is None:
        with_num = [p for p in parsed if p[0] is not None]
        chosen = with_num[0] if with_num else None

    limit: int | None = None
    win = ""
    unit = "requests"
    if chosen is not None:
        limit, win, qid, qmetric, m_val = chosen
        if m_val:
            model_found = m_val
        low_id = f"{qid} {qmetric}".lower()
        if "token" in low_id and "request" not in low_id:
            unit = "tokens"
    elif words:
        m_lim = _POSITIVE_LIMIT.search(words)
        if m_lim:
            limit = int(m_lim.group(1))
    return (limit, win, free_tier, model_found, unit)


def classify_429_body(body) -> RateLimitClass:
    """One shared rule deciding zero-limit vs named quota vs shared-capacity
    busy from a Google 429 body (used by both the IDE and loop key_rotation)."""
    err = _error_object(body)
    if err:
        words = _bounded_raw_text(err.get("message"))
        reasons = _reasons(err)
        inspect_text = (words + " " + " ".join(reasons)).strip()
    else:
        words = ""
        inspect_text = _bounded_raw_text(body)
    lower = inspect_text.lower()
    quota_fields = _collect_quota_fields(err, inspect_text)
    quota_name = quota_fields[0] if quota_fields else ""
    limit, v_win, free_tier, model, unit = _parse_violations(err, words)
    q_lower = (lower + " " + " ".join(quota_fields).lower()).strip()
    window = _window_from_text(q_lower) or v_win
    if _ZERO_LIMIT.search(lower) or limit == 0:
        return RateLimitClass("zero", quota_name, window, 0, free_tier, model, unit)
    if quota_name or "quota exceeded" in lower or _QUOTA_WORD_RE.search(lower):
        return RateLimitClass("quota", quota_name, window, limit, free_tier, model, unit)
    return RateLimitClass("busy", "", "")


def next_pacific_midnight(now: float | None = None) -> float:
    """Epoch seconds of the next midnight in Pacific time (America/Los_Angeles)."""
    now_ts = time.time() if now is None else float(now)
    try:
        tz = ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=-8))
    dt = datetime.fromtimestamp(now_ts, tz=tz)
    nxt = dt.date() + timedelta(days=1)
    return datetime(nxt.year, nxt.month, nxt.day, 0, 0, 0, tzinfo=tz).timestamp()


def _local_hhmm(when: float) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(when))
    except (OverflowError, OSError, ValueError):
        return "midnight Pacific time"


def extract_error_body(err: Any) -> Any:
    """Read the raw Google error payload from a ``TurnError`` or chained SDK error."""
    seen = 0
    cur = err
    while cur is not None and seen < 4:
        for attr in ("upstream_body", "details", "body"):
            val = getattr(cur, attr, None)
            if val:
                return val
        cur = getattr(cur, "__cause__", None)
        seen += 1
    return getattr(err, "message", "") or ""


def _resolve_model_label(model: str) -> str:
    cleaned = scrub_key_shapes(str(model or "").strip()[:120], "[key removed]")
    if not cleaned:
        return ""
    from server.engine_rebuild import vertex_url  # local: keeps this module light
    return scrub_key_shapes(vertex_url.model_display(cleaned)[:120], "[key removed]")


def google_429_words(
    body,
    *,
    model: str = "",
    retry_after_s: float | None = None,
    retrying: bool | None = None,
    where: str = "",
    tag: str = "",
    now: float | None = None,
    fmt_time: Callable[[float], str] | None = None,
) -> str:
    """One shared 429-words formatter for both Google paths (SDK and REST).

    Built on ``classify_429_body``. Never returns raw provider error text.
    """
    rl = classify_429_body(body)
    err = _error_object(body)
    reasons = _reasons(err)
    use_tag = tag or ("HTTP 429" + (f" {' '.join(reasons)}" if reasons else ""))
    display = _resolve_model_label(model or rl.model)

    if rl.kind == "zero":
        what = display or "This model"
        on_where = f" on {where}" if where else ""
        return (
            f"Google allows no requests for {what}{on_where} -- its quota "
            f"limit: 0 ({use_tag}). Waiting will not help; raise the quota "
            "or use another project."
        )

    if rl.kind == "quota":
        if rl.limit is not None and rl.limit > 0 and rl.window in ("minute", "day"):
            prefix = "Google's free tier" if rl.free_tier else "This key's plan"
            noun = rl.unit[:-1] if rl.limit == 1 and rl.unit.endswith("s") else rl.unit
            for_model = f" for {display}" if display else " for this model"
            if rl.window == "day":
                back = (fmt_time or _local_hhmm)(next_pacific_midnight(now))
                return (
                    f"{prefix} allows {rl.limit} {noun} a day{for_model}, "
                    f"and today's are used. They come back at {back} "
                    "(midnight Pacific time)."
                )
            wait_s: float | None = None
            if (retry_after_s is not None and isinstance(retry_after_s, (int, float))
                    and not isinstance(retry_after_s, bool)
                    and math.isfinite(retry_after_s) and retry_after_s >= 0.0):
                wait_s = float(retry_after_s)
            elif retry_after_s is None and retrying is None:
                from server.engine_rebuild.key_pool_errors import retry_after_seconds
                wait_s = retry_after_seconds(None, body)
            if wait_s is not None and 0.0 <= wait_s <= _QUOTA_MAX_WAIT_S and retrying is not False:
                secs = int(math.ceil(wait_s))
                return (
                    f"{prefix} allows {rl.limit} {noun} a minute{for_model}; "
                    f"trying again in {secs} s."
                )
            if wait_s is not None and wait_s > _QUOTA_MAX_WAIT_S:
                secs = int(math.ceil(wait_s))
                return (
                    f"{prefix} allows {rl.limit} {noun} a minute{for_model}. "
                    f"Google asked to wait {secs} s; try again later."
                )
            return f"{prefix} allows {rl.limit} {noun} a minute{for_model}. Try again in a minute."

        place = where or "this key"
        named = f": {rl.quota_name}" if rl.quota_name else ""
        return (
            f"Google says {place} is over a quota ({use_tag}){named}. "
            "Waiting for it to reset, or raising it in the Google Cloud console, "
            "will help."
        )

    return (
        f"Google is busy and turned this request away ({use_tag}). This is "
        "Google's shared capacity, not a limit you used up. It usually clears "
        "within minutes; on Vertex, the priority lane (Settings) helps "
        "Gemini 4 Argon, Carbon and Hydrogen."
    )


def _status_int(status) -> int:
    """The HTTP status as a small int; ``0`` for anything else."""
    if isinstance(status, bool):
        return 0
    try:
        value = int(status)
    except (TypeError, ValueError, OverflowError):
        return 0
    return value if 0 < value < 1000 else 0


def google_http_error(status: int, body, *, project: str = "", location: str = "",
                      model: str = "", project_set: bool = False) -> GoogleHttpError:
    """Classify one Google HTTP error (a status and its body, raw or parsed).

    500/502/503 are retriable; nothing else is -- waiting out a 429 is the
    loop's job (plan round 5 answer 4). ``project`` and ``location`` name what was
    tried (from the URL); ``model`` is the display name for the message;
    ``project_set`` says the agent already has a project (a project-less URL
    with one set is a ``us-central1-default`` row, so the 404 never asks for
    it). Never raises, whatever the body."""
    status = _status_int(status)
    err = _error_object(body)
    reasons = _reasons(err)
    words = _google_words(err)
    lower = (words + " " + " ".join(reasons)).lower()
    tag = (f"HTTP {status}" if status else "an error mid-reply") + (
        f" {' '.join(reasons)}" if reasons else "")
    where = (f"project '{project}' in Google's {location} region" if project
             else "Google's default region")
    what = scrub_key_shapes(str(model or "")[:120], "[key removed]") or "This model"

    rl = classify_429_body(body) if status == 429 else None
    if status in _RETRIABLE_STATUS:
        msg = f"Google Cloud had a temporary problem answering ({tag}). Trying again may work."
    elif ("BILLING_DISABLED" in reasons or status == 402
          or (status == 429 and "billing" in lower and rl.kind == "busy")):
        msg = (f"Google says billing is off for {where} ({tag}). Turn billing "
               "on for that project, then try again.")
    elif "SERVICE_DISABLED" in reasons:
        msg = (f"The Vertex AI API is switched off for {where} ({tag}). Turn it "
               "on in that project's console, then try again.")
    elif "API_KEY_SERVICE_BLOCKED" in reasons:
        msg = ("This Google API key is restricted to the other Google API "
               "surface. In Google Cloud console, allow 'Agent Platform API' "
               f"for this key ({tag}).")
    elif status == 429:
        msg = google_429_words(body, model=model, where=where, tag=tag)
    elif status == 401:
        msg = (f"Google did not accept this agent's key ({tag}). Check the key "
               "is a Google Cloud (Vertex) API key that is still active.")
    elif status == 403:
        msg = (f"Google refused access to {where} ({tag}). Check that this key "
               "belongs to that project and may call the Vertex AI API.")
    elif status == 404 and project:
        msg = (f"Google could not find {what} in {where} ({tag}). Check the "
               "model id, and that the project can use this model.")
    elif status == 404 and "us-central1" in lower and not project_set:
        # vertexglobal G3: with a project the call goes to the global region,
        # so the default region is reached only when none is saved.
        msg = (f"{what} is not served in Google's default region ({tag}). Add "
               "your Google Cloud project to this agent's key in Settings and "
               "it will be sent to Google's global region.")
    elif status == 404:
        msg = (f"Model not found ({tag}) -- it may have been discontinued or "
               "renamed. Re-pick the model for this agent in Settings.")
    else:
        msg = f"Google refused the request ({tag})" + (f": {words}" if words else ".")
    code = f"http_{status}" if status else "stream_error"
    return GoogleHttpError(code, msg, status in _RETRIABLE_STATUS, reasons)


def vertex_call_error(status: int, body, *, endpoint: str, model_id: str,
                      project_set: bool = False) -> GoogleHttpError:
    """``google_http_error`` for one per-model Vertex call: the project and
    region come from the URL that was called, the model's display name from
    its id. The one formatter for the chat stream, the reviewer and web
    search (argonglobal review, CQ 4)."""
    from server.engine_rebuild import vertex_url  # local: keeps this module light
    project, location = vertex_url.route_of(endpoint)
    return google_http_error(status, body, project=project, location=location,
                             model=vertex_url.model_display(model_id),
                             project_set=project_set)


def frame_error_status(parsed) -> int | None:
    """The HTTP status a Vertex stream's ``error`` frame names (``{"error":
    ...}`` or a list of them), 0 when it names none (never retried), None for
    no error. Moved here from vertex_stream (aimakeup-d, sec-9)."""
    first = parsed[0] if isinstance(parsed, list) and parsed else parsed
    err = first.get("error") if isinstance(first, dict) else None
    if not isinstance(err, dict):
        return None
    code = err.get("code")
    return code if type(code) is int else 0
