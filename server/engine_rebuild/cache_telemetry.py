"""
Rebuild Engine -- Prompt-Cache Telemetry
========================================
The normalized, provider-generic record of what a provider's cache actually did
on one request, plus the floor self-check that consumes the record stream.

WHY THIS MODULE EXISTS AS ITS OWN FILE.  Three separable concerns argued for it:

* **It is not a stream event.**  ``stream_events`` is a pure schema module with
  no logic, and the record is not a wire event -- it carries engine-side context
  (agent, mode, window) the provider bridge does not have and must not be
  taught.  The provider-generic ``CacheTokensUsed`` event lives there; the
  RECORD, which fuses that event with session context, lives here.
* **It is not the Anthropic bridge.**  Every provider reports cache usage under
  its own field names (unified-chain spec Sec 4: OpenAI's
  ``prompt_tokens_details.cached_tokens``, DeepSeek's
  ``prompt_cache_hit_tokens``).  Putting the record inside ``anthropic_stream``
  would make the second provider's mapping an extraction rather than an entry --
  the exact shape spec Sec 3 P-4 says a new provider must not have to pay.
* **It is not the agent loop.**  The loop orchestrates turns; per-session
  switch-detection state and a retention buffer are storage with their own
  lifecycle, and burying them in the loop makes both untestable without running
  a turn.

Nothing here performs I/O, and nothing here authors instructional text.

THE ONE BAN, STATED WHERE IT COULD BE VIOLATED
----------------------------------------------
**NEVER infer a cache hit from a drop in ``input_tokens``.**  Per the C0 audit
(SecA-6), ``input_tokens`` counts only the tokens AFTER the last breakpoint hit,
so it EXCLUDES cache reads by definition -- a large read makes it *small*, which
looks like a hit but is not evidence of one.  It fails in the other direction
too: a sub-floor request the provider silently DECLINED to cache has a perfectly
normal ``input_tokens``, so a heuristic on it would report a healthy hit for the
exact turn the floor self-check exists to catch.  Read
``cache_read_input_tokens`` / ``cache_creation_input_tokens`` directly, or do not
answer the question at all.  ``uncached_input_tokens`` below is recorded as a
cost FACT and is never read by any inference in this module.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from typing import Any

_log = logging.getLogger(__name__)
_LANE_MAX_CHARS = 64


def clean_lane(value: Any) -> str:
    """Normalize a Vertex lane label for telemetry storage and summary.

    Empty / None -> "" (not a Vertex call or no lane recorded); any non-string
    -> "unknown"; printable strings are stripped and capped at 64 chars.
    """
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return "unknown"
    shown = "".join(c for c in value if c.isprintable()).strip()[:_LANE_MAX_CHARS]
    return shown or "unknown"


# ---------------------------------------------------------------------------
# Per-provider usage-field positions (Sec 14 P-4, clause 2)
# ---------------------------------------------------------------------------
# Every provider HyperRelay ships, mapped to the bridge that reads its usage
# block and the reader that turns it into ``CacheTokensUsed``.
#
# ``NO_DOCUMENTED_TELEMETRY`` (compaction slice C-10): the three local classes
# (``ollama``, ``lmstudio``, ``openai_compat``) document no cache usage fields,
# so nothing is claimed for them -- the Context view says "this provider does
# not cache" from this status. Their rows still name the code that RUNS: they
# share ``openai_stream``, which passes every usage block through the chat
# reader, so a figure a local server volunteers is reported as sent and a
# missing one yields no event (never a fabricated zero).
#
# ``azure_openai`` (sf-1b): Azure OpenAI is not a bridge of its own. A roster
# Azure agent is provider ``openai`` with an Azure v1 base URL, so its turns run
# through ``responses_stream`` and its usage block is read by
# ``read_responses_cache_usage`` (``usage.input_tokens_details.cached_tokens``).
# Azure DOCUMENTS ``usage.prompt_tokens_details.cached_tokens`` /
# ``cache_write_tokens`` for Chat Completions (prompt-caching page, read
# 2026-09-22); the Responses container is the OpenAI Responses shape the v1
# API serves -- INFERRED for Azure, hence PARTIAL. A usage block without the
# details container yields None: no cache event, no record, no crash -- the
# documented honest gap, never fabricated zeros.
#
# Keyed by PROVIDER, not model: a new model on a mapped provider needs no row
# here (``claude-opus-5-5`` reads through ``anthropic``; pinned by
# tests/test_opus55bridge_manifest.py). Its per-model cache FLOOR lives in the
# manifest's ``cache_min_tokens``.
NO_DOCUMENTED_TELEMETRY = "NO_DOCUMENTED_TELEMETRY"

USAGE_MAPPING_POSITIONS: dict[str, tuple[str, str | None, str]] = {
    # provider: (bridge module, reader function, status)
    "anthropic": ("anthropic_stream", "_read_cache_usage", "DOCUMENTED"),
    "openai": ("responses_stream", "read_responses_cache_usage", "DOCUMENTED"),
    "openai_chat": ("openai_stream", "read_openai_chat_cache_usage", "DOCUMENTED"),
    "azure_openai": ("responses_stream", "read_responses_cache_usage", "PARTIAL"),
    "xai": ("xai_stream", "read_xai_cache_usage", "DOCUMENTED"),
    "deepseek": ("deepseek_stream", "read_deepseek_cache_usage", "DOCUMENTED"),
    "google": ("google_stream", "read_google_cache_usage", "DOCUMENTED"),
    "vertex": ("vertex_stream", "read_vertex_cache_usage", "DOCUMENTED"),
    "ollama": ("openai_stream", "read_openai_chat_cache_usage", NO_DOCUMENTED_TELEMETRY),
    "lmstudio": ("openai_stream", "read_openai_chat_cache_usage", NO_DOCUMENTED_TELEMETRY),
    "openai_compat": ("openai_stream", "read_openai_chat_cache_usage", NO_DOCUMENTED_TELEMETRY),
}


# ---------------------------------------------------------------------------
# Window key
# ---------------------------------------------------------------------------
# ``TurnContext.session_id`` is ``str | None``.  A None partition key silently
# degrades to "unknown" and -- unlike almost every other schema mistake --
# CANNOT be repaired after the fact: collected data cannot be re-keyed, so every
# measurement taken without a window key is retroactively uninterpretable the
# day multi-chat windows ship (unified-chain spec Sec 4 / Sec 7).
#
# Where a path legitimately has no session, it says so in a value that can be
# filtered and counted, rather than a None that reads as missing data.
NO_SESSION_KEY = "no-session"


def resolve_window_key(session_id: str | None) -> str:
    """The partition key for *session_id*, never None."""
    if session_id:
        return session_id
    return NO_SESSION_KEY


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CacheTelemetryRecord:
    """What one request's cache did, normalized across providers.

    Fields:
        provider              -- provider slug the numbers came from
        model                 -- model id, so a per-model floor problem is
                                 attributable to a model rather than a session
        cache_written_tokens  -- tokens written to the cache this request
        cache_read_tokens     -- tokens served FROM the cache this request
        uncached_input_tokens -- input tokens charged at full price. A cost fact
                                 only; see the module docstring's ban -- no
                                 inference in this module reads it.
        source_fields         -- the provider field names these numbers were
                                 mapped from, so a mapping is auditable under
                                 the SS14 chain without reading the bridge
        agent_id / mode       -- context dimensions: the two one-click actions
                                 that invalidate a HyperRelay cache
        window_key            -- session / chat-window partition, never None
        followed_agent_switch -- this turn is the first for a new agent
        followed_mode_switch  -- this turn is the first in a new mode
        floor_suspect         -- the P-2 self-check verdict for this request
        markers_emitted       -- how many cache markers the provider BRIDGE
                                 actually placed on this request's wire; 0
                                 when the bridge places none (all
                                 non-Anthropic bridges today).  The
                                 self-check's precondition: no markers
                                 placed means a missing write receipt is
                                 not suspicious (C2-R)
    """

    provider: str
    model: str
    cache_written_tokens: int
    cache_read_tokens: int
    uncached_input_tokens: int
    source_fields: tuple[str, ...]
    agent_id: str
    mode: str
    window_key: str
    followed_agent_switch: bool
    followed_mode_switch: bool
    floor_suspect: bool
    markers_emitted: int
    lane: str = ""


# ---------------------------------------------------------------------------
# Per-session state (switch detection) and retention (the C3 read side)
# ---------------------------------------------------------------------------

_LAST_SEEN: dict[str, tuple[str, str]] = {}
_LAST_SEEN_MAX = 512

# Bounded: a relay process is long-lived, and an unbounded telemetry list is a
# slow leak.  A deque with maxlen drops the oldest record, which is the correct
# direction -- recent behaviour is what the dashboard and the floor self-check
# both care about.
MAX_RETAINED_RECORDS = 500
_RECORDS: deque[CacheTelemetryRecord] = deque(maxlen=MAX_RETAINED_RECORDS)


def reset_cache_telemetry() -> None:
    """Clear switch-detection state and the retention buffer.

    Test seam: without it, one test's recorded agent/mode decides the next
    test's switch flags and the suite's verdict depends on execution order.
    """
    _LAST_SEEN.clear()
    _RECORDS.clear()


def recent_cache_records() -> tuple[CacheTelemetryRecord, ...]:
    """The retained records, oldest first.  C3's dashboard reads this."""
    return tuple(_RECORDS)


def _detect_switches(
    window_key: str, agent_id: str, mode: str,
) -> tuple[bool, bool]:
    """Whether this turn followed an agent switch and/or a mode switch.

    Both are ordinary one-click user actions in HyperRelay and both invalidate
    cache (unified-chain spec Sec 2): an agent switch re-renders the whole
    history under the Team Protocol, and a mode switch changes the tool array,
    which invalidates tools + system + messages together.  The hit ratio read
    without these dimensions is noise, because a mode-hopping session and a
    single-agent session have completely different honest ceilings.

    The FIRST turn of a session reports neither -- there is no previous turn to
    have switched from, and counting it as a switch inflates the very rate this
    exists to measure.
    """
    previous = _LAST_SEEN.get(window_key)

    if window_key not in _LAST_SEEN and len(_LAST_SEEN) >= _LAST_SEEN_MAX:
        _LAST_SEEN.pop(next(iter(_LAST_SEEN)))
    _LAST_SEEN[window_key] = (agent_id, mode)

    if previous is None:
        return False, False
    return previous[0] != agent_id, previous[1] != mode


def _evaluate_floor_suspect(
    *, markers_emitted: int, cache_written_tokens: int, cache_read_tokens: int,
) -> bool:
    """The P-2 self-check: did the provider DECLINE to cache despite markers?

    Signature: markers were emitted AND nothing was written AND nothing was
    read.  Documented behaviour for a request below a model's minimum cacheable
    size is "processed without caching, and no error is returned" -- so this
    reading is the ONLY signal that a model's real floor sits above the floor we
    assumed, and a new model with an undocumented higher floor announces itself
    on its first real session instead of never.

    THE DISCRIMINATOR, PINNED: ``cache_written_tokens == 0`` is load-bearing and
    must never be dropped.  A legitimate INVALIDATION -- a mode switch, an agent
    switch, a deploy that changed the prompt -- also produces ``read == 0``, but
    it is a WRITE: the provider re-caches the new prefix, so creation is
    positive.  Keying this check on "nothing was read" instead would fire on
    every healthy mode toggle, and a warning that fires during healthy operation
    is one you train yourself to ignore.

    Conversely the switch flags must NOT gate this check.  A switch and a
    sub-floor decline are independent facts, and a mode switch on a model whose
    real floor is higher than assumed produces markers, no write and no read --
    exactly the case P-2 exists to catch.  Acceptance (k) asserts both halves.
    """
    return (
        markers_emitted > 0
        and cache_written_tokens == 0
        and cache_read_tokens == 0
    )


def record_cache_usage(
    *,
    provider: str,
    model: str,
    session_id: str | None,
    agent_id: str,
    mode: str,
    markers_emitted: int,
    cache_written_tokens: int,
    cache_read_tokens: int,
    uncached_input_tokens: int,
    source_fields: tuple[str, ...],
    lane: Any = "",
) -> CacheTelemetryRecord:
    """Normalize one request's cache usage into a record, and surface P-2.

    Returns the record so the caller can act on it; retains it for the C3
    dashboard read side; logs the floor-suspect warning when the signature
    fires, because spec Sec 3 P-2 requires that verdict be surfaced, never
    silent.
    """
    window_key = resolve_window_key(session_id)
    followed_agent_switch, followed_mode_switch = _detect_switches(
        window_key, agent_id, mode,
    )
    floor_suspect = _evaluate_floor_suspect(
        markers_emitted=markers_emitted,
        cache_written_tokens=cache_written_tokens,
        cache_read_tokens=cache_read_tokens,
    )

    record = CacheTelemetryRecord(
        provider=provider,
        model=model,
        cache_written_tokens=cache_written_tokens,
        cache_read_tokens=cache_read_tokens,
        uncached_input_tokens=uncached_input_tokens,
        source_fields=tuple(source_fields),
        agent_id=agent_id,
        mode=mode,
        window_key=window_key,
        followed_agent_switch=followed_agent_switch,
        followed_mode_switch=followed_mode_switch,
        floor_suspect=floor_suspect,
        markers_emitted=markers_emitted,
        lane=clean_lane(lane),
    )
    _RECORDS.append(record)

    if floor_suspect:
        _log.warning(
            "prompt cache: floor suspect for model %s -- %d marker(s) were sent "
            "but the provider wrote 0 and read 0 tokens. A request below a "
            "model's minimum cacheable size is processed without caching and "
            "NO error is returned, so this is what a silently-declined cache "
            "looks like. Verify the documented floor for this model and add a "
            "manifest entry if it is higher than assumed. "
            "(provider=%s window=%s agent=%s mode=%s)",
            model,
            markers_emitted,
            provider,
            window_key,
            agent_id,
            mode,
        )
    else:
        _log.debug(
            "prompt cache: model=%s markers=%d written=%d read=%d uncached=%d "
            "window=%s agent=%s mode=%s agent_switch=%s mode_switch=%s",
            model,
            markers_emitted,
            cache_written_tokens,
            cache_read_tokens,
            uncached_input_tokens,
            window_key,
            agent_id,
            mode,
            followed_agent_switch,
            followed_mode_switch,
        )

    return record
