"""
Rebuild Engine -- Context Analysis Service
==========================================
Pre-turn examination of the canonical conversation history; produces a typed
ContextAnalysis verdict that the agent_loop uses to decide compaction strategy
and the IDE uses to render context-pressure indicators.

Public surfaces:

  analyze_context(history, system_blocks, model, *, session_id) -> ContextAnalysis
      Synchronous analysis entry point.  Inspects the canonical Anthropic-shaped
      history and system-block list, computes token-utilization ratios, classifies
      the situation into a ContextStrategy, and assembles a ranked breakdown of
      the largest content contributors.  Returns a frozen ContextAnalysis.

  build_context_analysis_event(analysis, session_id, total_tokens, context_window)
      -> ContextAnalysisEvent
      Constructs the SSE wire event from an analysis verdict.  Flattens the
      ContextStrategy enum to its string value; hashes session_id for P9
      PII discipline.  Emitted once per pre-turn check by the Phase F
      agent_loop call site.

  get_analysis_state(session_id) -> ContextAnalysisState
      Per-session state resolver (_REGISTRIES pattern, SB-3.52 8b471fe).
      Creates a fresh ContextAnalysisState on first access; returns the
      existing instance on subsequent calls for the same session_id.

  _reset_analysis_states_for_tests() -> None
      Test-only utility.  Clears all per-session state so tests start clean.
      Never call from production code.

Per-session state lives in _ANALYSIS_STATES -- a dict keyed by session_id,
protected by _ANALYSIS_STATES_LOCK.  Each session owns a ContextAnalysisState
that caches the most recent analysis verdict and a flag marking whether that
cache is still valid.

P7 canonical-ledger coverage: analyze_context operates on Anthropic-shaped
history (canonical form).  Per-provider translation (OpenAI-compat, Gemini-
specific) is handled upstream (Cluster 9 V2 openai_compat_history).  No raw
provider-shape touch occurs here.

P9 PII discipline: ContextAnalysisEvent carries only numeric and enumerated
fields.  The full ContextAnalysis (including largest_components, which may
contain component-kind labels derived from message inspection) stays in-process
and is never serialized to the SSE wire.  Log statements emit only numeric,
hash, or enum values -- never message content or component details.

Design decisions are documented in:
  docs/Master-Project-Guide/rebuild/backend/streaming/context-analysis.md
"""

from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from server.engine_rebuild.catalog import (
    TOKEN_COMPACT_RATIO,
    TOKEN_CRITICAL_RATIO,
    get_context_window,
)
from server.engine_rebuild.stream_events import ContextAnalysisEvent
from server.engine_rebuild.token_counter import count_messages, count_text

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Local threshold constant
# ---------------------------------------------------------------------------
#
# Microcompaction sits between normal operation and the full-compact threshold.
# The value 0.65 mirrors Phase C's microcompact_service trigger level --
# keeping the two sibling services aligned so the IDE can display a consistent
# three-band pressure indicator (yellow at 65%, orange at 85%, red at 95%).
# Documented in context-analysis.md Design Decisions (b).

TOKEN_MICROCOMPACT_THRESHOLD: float = 0.65

# How many component kinds to surface in largest_components.  Top-5 covers
# the visible IDE context-breakdown panel without overwhelming it.
_MAX_COMPONENT_ENTRIES: int = 5


# ---------------------------------------------------------------------------
# Public data types
# ---------------------------------------------------------------------------

class ContextStrategy(Enum):
    """Recommended compaction action based on current token pressure.

    Values are lowercase strings so they serialize to the wire without
    a separate marshaling step.
    """
    NONE = "none"
    MICROCOMPACT = "microcompact"
    COMPACT = "compact"
    CRITICAL = "critical"


@dataclass(frozen=True)
class ComponentEntry:
    """One category of content contributing to the token budget.

    Fields:
        kind        -- identifier for the content category (e.g. "tool_result",
                       "file_read", "memory", "text", "image", "thinking").
                       Enum-style string; one of the fixed kinds produced by
                       _classify_content_part().
        tokens      -- total token cost for all items in this category
        count       -- number of distinct content parts in this category
        percentage  -- tokens / total_history_tokens, expressed as a fraction
                       (0.0-1.0); caller may display as a percentage
    """
    kind: str
    tokens: int
    count: int
    percentage: float


@dataclass(frozen=True)
class ContextAnalysis:
    """Typed verdict from a single analyze_context() pass.

    Fields:
        usage_pct          -- token utilization as a fraction of the model's
                              context window (0.0-1.0; clamped)
        strategy           -- recommended compaction action
        largest_components -- ranked breakdown of the biggest content categories
                              (sorted descending by tokens; top _MAX_COMPONENT_ENTRIES)
        recommendation     -- enum-style action identifier aligned 1:1 with strategy;
                              e.g. "no_action", "microcompact_advised",
                              "compact_advised", "compact_critical"
    """
    usage_pct: float
    strategy: ContextStrategy
    largest_components: list[ComponentEntry]
    recommendation: str


@dataclass
class ContextAnalysisState:
    """Per-session analysis bookkeeping (mutable).

    Fields:
        last_result         -- the most recent ContextAnalysis; None if no
                               analysis has run for this session yet
        cache_valid         -- True immediately after analyze_context()
                               updates last_result; callers set this to False
                               when history changes materially (e.g. new turn
                               appended) so the next pre-turn check re-runs
        threshold_overrides -- optional per-session threshold customization;
                               None means catalog defaults apply
    """
    last_result: ContextAnalysis | None = None
    cache_valid: bool = False
    threshold_overrides: dict[str, float | int] | None = None


# ---------------------------------------------------------------------------
# Per-session state registry (_REGISTRIES pattern, SB-3.52 8b471fe)
# ---------------------------------------------------------------------------
#
# Concurrency model: _ANALYSIS_STATES_LOCK serialises lookup + creation so
# two concurrent requests for the same fresh session_id produce exactly one
# state instance.  After the instance is stored, reads hit an already-
# populated dict entry without re-acquiring the lock.
#
# No code path acquires the lock while already holding it.

_ANALYSIS_STATES: dict[str, ContextAnalysisState] = {}
_ANALYSIS_STATES_LOCK: threading.Lock = threading.Lock()


def get_analysis_state(session_id: str) -> ContextAnalysisState:
    """Return the ContextAnalysisState bound to *session_id*.

    Creates a fresh state instance on first access.  Subsequent calls with
    the same session_id return the same instance until
    _reset_analysis_states_for_tests() is called.

    Args:
        session_id: Non-empty string that uniquely identifies the caller's
                    session.  Typically sourced from the route's
                    request-parsing layer.

    Returns:
        The ContextAnalysisState for *session_id*.

    Raises:
        ValueError: if *session_id* is empty or None.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    with _ANALYSIS_STATES_LOCK:
        state = _ANALYSIS_STATES.get(session_id)
        if state is None:
            state = ContextAnalysisState()
            _ANALYSIS_STATES[session_id] = state
        return state


def _reset_analysis_states_for_tests() -> None:
    """Clear all per-session analysis states.  Test-only; never called in production.

    Wipes _ANALYSIS_STATES so each test case starts with a clean slate.
    """
    with _ANALYSIS_STATES_LOCK:
        _ANALYSIS_STATES.clear()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _hash_session_id(session_id: str) -> str:
    """Return a non-reversible SHA-256 hex digest of *session_id*.

    Used to carry a correlation token in ContextAnalysisEvent without
    exposing the raw session identifier (P9 PII discipline).  Same pattern
    as compact_service._hash_session_id.

    Args:
        session_id: Raw session identifier string.

    Returns:
        64-character lowercase hex string (SHA-256 digest).
    """
    return hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()


def _classify_content_part(part: dict[str, Any]) -> str:
    """Map an Anthropic-shape content-part dict to a ComponentEntry kind label.

    Returns one of the fixed kind strings:
      "tool_result"  -- tool_result content parts
      "tool_use"     -- tool_use invocation blocks
      "image"        -- image / image_url parts
      "thinking"     -- reasoning content blocks (Anthropic extended-thinking)
      "text"         -- ordinary visible-text parts (default for unrecognized types)

    File-read content is not separately classified at the content-part level;
    large tool_result or text parts resulting from file reads are captured
    under their respective kinds.  A future advancement may add semantic
    classification (inspect tool_use.name for read-file patterns) when IDE
    file-read analytics is prioritized.

    Args:
        part: A dict representing one element of a message's content array.

    Returns:
        A kind string from the set above.
    """
    part_type = part.get("type", "")
    if part_type == "tool_result":
        return "tool_result"
    if part_type == "tool_use":
        return "tool_use"
    if part_type in ("image", "image_url"):
        return "image"
    if part_type in ("thinking", "redacted_thinking"):
        return "thinking"
    # text, or anything unrecognized, maps to the generic text kind
    return "text"


_IMAGE_PART_OVERHEAD: int = 85   # rough token cost per image part
_TOOL_PART_OVERHEAD: int = 12    # schema / framing overhead per tool_use or tool_result


def _count_part_tokens(part: dict[str, Any], model: str) -> int:
    """Estimate the token cost of one content part.

    Mirrors the logic in token_counter._count_content_parts but returns
    the cost for a single part so callers can accumulate per-kind totals.

    Args:
        part:  One content-part dict from the Anthropic-shape message format.
        model: Model identifier for the tokenizer dispatch.

    Returns:
        Integer token estimate for this part.
    """
    part_type = part.get("type", "")
    if part_type == "text":
        return count_text(part.get("text", ""), model)
    if part_type in ("image", "image_url"):
        return _IMAGE_PART_OVERHEAD
    if part_type == "tool_use":
        tool_text = part.get("name", "")
        tool_input = part.get("input") or {}
        import json as _json
        if not isinstance(tool_input, str):
            tool_input = _json.dumps(tool_input)
        return _TOOL_PART_OVERHEAD + count_text(tool_text + " " + tool_input, model)
    if part_type == "tool_result":
        inner = part.get("content") or ""
        base = count_text(inner if isinstance(inner, str) else "", model)
        return _TOOL_PART_OVERHEAD + base
    if part_type == "thinking":
        return count_text(part.get("thinking", ""), model)
    if part_type == "redacted_thinking":
        blob = part.get("data", "")
        if isinstance(blob, str):
            return max(1, len(blob) // 4)
        return 0
    return 0


_RECOMMENDATION_MAP: dict[ContextStrategy, str] = {
    ContextStrategy.NONE:         "no_action",
    ContextStrategy.MICROCOMPACT: "microcompact_advised",
    ContextStrategy.COMPACT:      "compact_advised",
    ContextStrategy.CRITICAL:     "compact_critical",
}


def _derive_strategy(usage_pct: float) -> ContextStrategy:
    """Map a usage_pct fraction to the appropriate ContextStrategy tier.

    Threshold hierarchy (ascending pressure):
      NONE:        usage_pct < TOKEN_MICROCOMPACT_THRESHOLD (0.65)
      MICROCOMPACT: TOKEN_MICROCOMPACT_THRESHOLD (0.65) <= usage_pct < TOKEN_COMPACT_RATIO (0.85)
      COMPACT:     TOKEN_COMPACT_RATIO (0.85) <= usage_pct < TOKEN_CRITICAL_RATIO (0.95)
      CRITICAL:    TOKEN_CRITICAL_RATIO (0.95) <= usage_pct

    Args:
        usage_pct: Token utilization fraction (0.0-1.0).

    Returns:
        The ContextStrategy enum value for this utilization level.
    """
    if usage_pct >= TOKEN_CRITICAL_RATIO:
        return ContextStrategy.CRITICAL
    if usage_pct >= TOKEN_COMPACT_RATIO:
        return ContextStrategy.COMPACT
    if usage_pct >= TOKEN_MICROCOMPACT_THRESHOLD:
        return ContextStrategy.MICROCOMPACT
    return ContextStrategy.NONE


def _build_component_breakdown(
    history: list[dict[str, Any]],
    model: str,
    total_tokens: int,
) -> list[ComponentEntry]:
    """Walk history and produce a ranked list of the largest content categories.

    Each message's content array is inspected; each part is classified by
    _classify_content_part() and its token cost added to the running total
    for that kind.  String-content messages are counted as a single "text"
    part.

    Args:
        history:      Anthropic-shape message list.
        model:        Model identifier for tokenizer dispatch.
        total_tokens: Total token count for the full history (used to compute
                      per-kind percentage values).

    Returns:
        List of ComponentEntry sorted descending by tokens, up to
        _MAX_COMPONENT_ENTRIES entries.  Kinds with zero tokens are omitted.
    """
    kind_tokens: dict[str, int] = {}
    kind_counts: dict[str, int] = {}

    for msg in history:
        content = msg.get("content", "")
        if isinstance(content, str):
            k = "text"
            t = count_text(content, model)
            kind_tokens[k] = kind_tokens.get(k, 0) + t
            kind_counts[k] = kind_counts.get(k, 0) + 1
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                k = _classify_content_part(part)
                t = _count_part_tokens(part, model)
                kind_tokens[k] = kind_tokens.get(k, 0) + t
                kind_counts[k] = kind_counts.get(k, 0) + 1

    denom = max(1, total_tokens)
    entries = [
        ComponentEntry(
            kind=k,
            tokens=v,
            count=kind_counts.get(k, 0),
            percentage=round(v / denom, 4),
        )
        for k, v in kind_tokens.items()
        if v > 0
    ]
    entries.sort(key=lambda e: e.tokens, reverse=True)
    return entries[:_MAX_COMPONENT_ENTRIES]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def analyze_context(
    history: list[dict[str, Any]],
    system_blocks: list[dict[str, Any]] | None,
    model: str,
    *,
    session_id: str | None = None,
) -> ContextAnalysis:
    """Examine the canonical history and return a typed context-analysis verdict.

    Synchronous (no I/O, no async).  Safe to call at the start of every
    agent_loop turn with negligible overhead for typical conversation sizes.

    Consumes the Anthropic-shaped canonical ledger only (P7 canonical-ledger
    coverage).  Per-provider history translation is handled upstream; no
    raw provider-shape branching occurs here.

    Workflow:
      1. Count total tokens: history via count_messages + system-block text
         via count_text on the concatenated system_blocks content.
      2. Fetch the model's context window from the catalog.
      3. Compute usage_pct = total_tokens / context_window, clamped to [0,1].
      4. Derive strategy via threshold hierarchy.
      5. Build largest_components breakdown from content-part classification.
      6. Derive recommendation string aligned to strategy.
      7. If session_id provided, update per-session cache.

    P9 PII discipline: this function logs at DEBUG level only.  WARNING level
    is reserved for genuinely operator-actionable failures (malformed inputs
    that prevent token counting; should not occur in normal operation).

    Args:
        history:      Anthropic-shape message list (the canonical conversation
                      ledger after upstream provider translation).
        system_blocks: List of system-block dicts from the prompt assembler
                       (each with a "text" field).  Pass None or [] when no
                       system blocks are in play.
        model:        Model identifier for tokenizer dispatch and context-window
                      lookup.  Unknown models fall back to the catalog's default
                      context window.
        session_id:   Optional session identifier.  When provided, the analysis
                      result is stored in ContextAnalysisState.last_result and
                      cache_valid is set to True.

    Returns:
        A frozen ContextAnalysis instance.
    """
    # Step 1: count history tokens
    history_tokens = count_messages(history, model)

    # Count system block text, if any
    system_tokens = 0
    if system_blocks:
        for block in system_blocks:
            block_text = block.get("text", "") if isinstance(block, dict) else ""
            if block_text:
                system_tokens += count_text(block_text, model)

    total_tokens = history_tokens + system_tokens

    # Step 2: fetch context window
    context_window = get_context_window(model)

    # Step 3: compute usage_pct
    if context_window <= 0:
        usage_pct = 0.0
    else:
        usage_pct = min(1.0, max(0.0, total_tokens / context_window))

    # Step 4: derive strategy
    strategy = _derive_strategy(usage_pct)

    # Step 5: build component breakdown
    largest_components = _build_component_breakdown(history, model, max(1, total_tokens))

    # Step 6: derive recommendation
    recommendation = _RECOMMENDATION_MAP[strategy]

    analysis = ContextAnalysis(
        usage_pct=usage_pct,
        strategy=strategy,
        largest_components=largest_components,
        recommendation=recommendation,
    )

    _log.debug(
        "[analyze_context] session_hash=%s usage_pct=%.3f strategy=%s total_tokens=%d",
        _hash_session_id(session_id)[:8] if session_id else "none",
        usage_pct,
        strategy.value,
        total_tokens,
    )

    # Step 7: update per-session cache
    if session_id:
        state = get_analysis_state(session_id)
        state.last_result = analysis
        state.cache_valid = True

    return analysis


def build_context_analysis_event(
    analysis: ContextAnalysis,
    session_id: str,
    total_tokens: int,
    context_window: int,
) -> ContextAnalysisEvent:
    """Construct the SSE wire event from an analysis verdict and session metadata.

    Flattens ContextStrategy enum to its string value for JSON serialization.
    Derives the session_id_hash via SHA-256 so the raw identifier is not
    surfaced in telemetry (P9 PII discipline).

    The full ContextAnalysis.largest_components is deliberately excluded from
    the wire payload; it stays in-process for agent_loop consumption.  The IDE
    frontend receives only the summary fields it needs to render a context
    pressure indicator.

    Args:
        analysis:       Completed ContextAnalysis from analyze_context().
        session_id:     Raw session identifier (will be hashed before emission).
        total_tokens:   Integer token count for the current history + system blocks.
        context_window: Integer context-window ceiling for the active model.

    Returns:
        A ContextAnalysisEvent ready for format_sse_event().
    """
    return ContextAnalysisEvent(
        usage_pct=analysis.usage_pct,
        strategy=analysis.strategy.value,
        total_tokens=total_tokens,
        context_window=context_window,
        session_id_hash=_hash_session_id(session_id),
    )
