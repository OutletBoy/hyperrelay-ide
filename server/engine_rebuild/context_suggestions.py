"""
Rebuild Engine -- Context Suggestions Service
=============================================
Pre-turn evaluation of configurable thresholds against the canonical conversation
history; produces a sorted list of advisory items the IDE renders as collapsible
suggestion cards (Sprint 12E migration).

Public surfaces:

  generate_context_suggestions(data: ContextData) -> list[ContextSuggestion]
      Synchronous, stateless entry point.  Accepts a ContextData bundle carrying
      the canonical history, token counts, context-window ceiling, and threshold
      configuration.  Evaluates five threshold conditions, assembles a list of
      ContextSuggestion items, sorts them (warnings first, savings descending),
      and returns the list.  Called after analyze_context() at each pre-turn gate.

  build_context_suggestions_event(
      suggestions: list[ContextSuggestion], session_id: str
  ) -> ContextSuggestionsEvent
      Wraps the suggestion list in the SSE wire event.  Hashes session_id for
      P8 PII discipline.  Emitted alongside ContextAnalysisEvent each pre-turn.

Tier-3 hard contract (LA P4 ratified 2026-04-28):
  ALL ContextSuggestion field values are numeric or enumerated identifiers only.
  NO free-form English prose appears in any wire-payload field.  The frontend
  renders advisory cards using the `kind` field as an i18n lookup key; the
  `numeric_context` dict carries integer parameters the rendering layer uses
  to fill in quantitative display values (e.g. "uses 12,000 tokens").  Sprint
  12E will implement full localization from the kind enum keys.

Suggestion kind constants (enum-style string identifiers):
  SUGGESTION_KIND_SINGLE_TOOL_RESULT  -- a single tool_result block exceeds
                                         the per-result budget threshold
  SUGGESTION_KIND_FILE_READ_GROUP     -- accumulated file-read blocks exceed
                                         the group budget threshold
  SUGGESTION_KIND_MEMORY_INJECTION    -- accumulated memory-injection content
                                         exceeds the injection budget threshold
  SUGGESTION_KIND_CONTEXT_CAPACITY    -- total context utilization exceeds the
                                         pre-compact warning level
  SUGGESTION_KIND_AUTO_COMPACT_DISABLED -- compaction is disabled while context
                                           usage is above the capacity warning

5-threshold justification:
  See Phase D plan 2026-04-26-sprint-4-phase-d-plan.md §6 (Patch P5) and
  Design Decisions (b) in context-suggestions.md.

Sort order: warnings before info items; within each severity band, items are
sorted by savings_tokens descending (None treated as 0 for ordering purposes).

P8 PII discipline:
  Log lines emit ONLY: severity (enum value), kind (enum value), count (int),
  savings_tokens sum (int).  NEVER log payload contents, file names, message
  text, component labels, or any user-content-derived string.  Default log
  level is DEBUG; WARNING is reserved for operator-actionable failures such as
  an unhandled exception inside generate_context_suggestions().

Design decisions are documented in:
  docs/Master-Project-Guide/rebuild/backend/streaming/context-suggestions.md
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
from server.engine_rebuild.context_analysis import ContextAnalysis
from server.engine_rebuild.stream_events import ContextSuggestion, ContextSuggestionsEvent
from server.engine_rebuild.token_counter import count_text

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Suggestion-kind enum-style constants
# ---------------------------------------------------------------------------
#
# These string identifiers are the i18n lookup keys used by the frontend to
# select the appropriate advisory-card template.  They are wire-stable: once
# published, renaming a constant would break any frontend i18n bundle that
# maps to the old string.  Treat them as published enum values, not internal
# implementation details.

SUGGESTION_KIND_SINGLE_TOOL_RESULT:   str = "single_tool_result"
SUGGESTION_KIND_FILE_READ_GROUP:      str = "file_read_group"
SUGGESTION_KIND_MEMORY_INJECTION:     str = "memory_injection"
SUGGESTION_KIND_CONTEXT_CAPACITY:     str = "context_capacity"
SUGGESTION_KIND_AUTO_COMPACT_DISABLED: str = "auto_compact_disabled"

# Severity enum-style constants
SEVERITY_INFO:    str = "info"
SEVERITY_WARNING: str = "warning"

# ---------------------------------------------------------------------------
# Context-capacity warning threshold (positioned below compact trigger)
# ---------------------------------------------------------------------------
#
# Positioned 5 percentage points below Phase B's compact trigger (0.85).  This
# gap allows the IDE to surface an advisory before automatic compaction fires,
# giving the user time to take manual action.  See Design Decision (b).
_DEFAULT_CAPACITY_WARNING_PCT: float = 0.80

# How many content parts to inspect within a single tool_result to measure its
# raw text volume when the content field is a list rather than a plain string.
_MAX_TOOL_RESULT_PARTS_INSPECT: int = 20


# ---------------------------------------------------------------------------
# Public configuration dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextSuggestionConfig:
    """Per-project threshold configuration for context suggestion evaluation.

    All thresholds are configurable.  Defaults are justified in Phase D plan
    §6 (Patch P5) and Design Decision (b) in context-suggestions.md.

    Fields:
        single_tool_result_pct      -- fraction of total_tokens above which a
                                       single tool_result block warrants a
                                       suggestion (0.0-1.0)
        single_tool_result_tokens   -- absolute token floor for the single-tool-
                                       result suggestion; fires when either this
                                       threshold OR the percentage threshold is
                                       exceeded
        file_read_group_pct         -- fraction of total_tokens above which the
                                       cumulative file-read group warrants a
                                       suggestion (0.0-1.0)
        memory_injection_pct        -- fraction of total_tokens above which
                                       cumulative memory-injection content warrants
                                       a suggestion (0.0-1.0)
        memory_injection_tokens     -- absolute token floor for the memory-injection
                                       suggestion; fires when either this threshold
                                       OR the percentage threshold is exceeded
        context_capacity_pct        -- fraction of context_window above which the
                                       overall utilization warrants a capacity
                                       warning (0.0-1.0)
        auto_compact_enabled        -- when False, auto-compact is disabled; the
                                       auto_compact_disabled suggestion fires when
                                       usage also exceeds context_capacity_pct
    """
    single_tool_result_pct:    float = 0.15
    single_tool_result_tokens: int   = 10_000
    file_read_group_pct:       float = 0.05
    memory_injection_pct:      float = 0.05
    memory_injection_tokens:   int   = 5_000
    context_capacity_pct:      float = _DEFAULT_CAPACITY_WARNING_PCT
    auto_compact_enabled:      bool  = True


# ---------------------------------------------------------------------------
# Input bundle dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextData:
    """Input to generate_context_suggestions().

    Bundles all information needed to evaluate the five threshold conditions
    without requiring re-computation of token counts that analyze_context()
    already performed.

    Fields:
        history         -- Anthropic-shaped canonical message list (same form
                           passed to analyze_context())
        total_tokens    -- total token count for history + active system blocks;
                           computed upstream (analyze_context() provides this)
        context_window  -- integer context-window ceiling for the session model
        config          -- per-project threshold configuration; callers may
                           supply a custom ContextSuggestionConfig or accept
                           the dataclass defaults
        analysis        -- optional ContextAnalysis from D1; when supplied,
                           the suggestion generator can reference the
                           largest_components breakdown to avoid re-walking
                           the full history for percentage-based thresholds
    """
    history:        list[dict[str, Any]]
    total_tokens:   int
    context_window: int
    config:         ContextSuggestionConfig = field(default_factory=ContextSuggestionConfig)
    analysis:       ContextAnalysis | None  = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _hash_session_id(session_id: str) -> str:
    """Return a non-reversible SHA-256 hex digest of *session_id*.

    Carries a correlation token in ContextSuggestionsEvent without exposing
    the raw session identifier (P8 PII discipline).

    Args:
        session_id: Raw session identifier string.

    Returns:
        64-character lowercase hex string (SHA-256 digest).
    """
    return hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()


def _estimate_tool_result_tokens(part: dict[str, Any]) -> int:
    """Estimate the token cost of one tool_result content part.

    Handles the two legal shapes for the tool_result.content field:
      - Plain string: count_text on the whole value.
      - List of content parts: sum count_text across each text-type item up to
        _MAX_TOOL_RESULT_PARTS_INSPECT (avoids unbounded iteration on very large
        batched results; the per-item cost is an approximation, not a guarantee).

    Args:
        part: A dict with type == "tool_result" from the Anthropic message format.

    Returns:
        Integer token estimate for this tool_result part.
    """
    content = part.get("content", "")
    if isinstance(content, str):
        return count_text(content, "")
    if isinstance(content, list):
        total = 0
        for item in content[:_MAX_TOOL_RESULT_PARTS_INSPECT]:
            if isinstance(item, dict) and item.get("type") == "text":
                total += count_text(item.get("text", ""), "")
        return total
    return 0


def _aggregate_history_by_kind(
    history: list[dict[str, Any]],
) -> dict[str, list[int]]:
    """Walk the canonical history and collect per-kind token cost lists.

    Returns a dict mapping kind label to a list of per-part token costs.
    Each distinct content part produces one entry in its kind's list.  This
    lets callers compute both the cumulative total (sum) and the per-item
    maximum (max) for threshold evaluation.

    Kind labels produced:
      "tool_result"  -- tool invocation result blocks
      "file_read"    -- text content parts whose producing message includes
                        tool_use blocks with read-file-adjacent names; detected
                        heuristically via tool_use.name inspection on assistant
                        messages adjacent to tool_result messages
      "memory"       -- content parts from system-block messages flagged as
                        memory injection (messages with role "system" or blocks
                        with a memory marker in text); best-effort classification
      "text"         -- ordinary visible-text parts (default for unclassified)

    Note: "file_read" and "memory" classification in this function is intentionally
    heuristic and scoped to what is detectable from the Anthropic-shape message
    format without re-running full token counting.  Future advancement (Sprint
    12E or later) may replace this with semantic classification using the
    ContextAnalysis.largest_components breakdown.

    Args:
        history: Anthropic-shaped canonical message list.

    Returns:
        Dict[str, list[int]] -- one entry per kind; list values are per-part
        token estimates.
    """
    # Pre-pass: collect tool_use names from assistant messages so we can
    # classify adjacent tool_result messages as "file_read" when the tool
    # name suggests a read operation.
    _FILE_READ_TOOL_NAMES: frozenset[str] = frozenset({
        "read", "read_file", "file_read", "view", "cat", "open",
        "read_multiple_files", "fetch_file",
    })
    tool_use_names_by_id: dict[str, str] = {}
    for msg in history:
        content = msg.get("content", "")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    uid = part.get("tool_use_id", "")
                    name = (part.get("name") or "").lower()
                    if uid:
                        tool_use_names_by_id[uid] = name

    result: dict[str, list[int]] = {
        "tool_result": [],
        "file_read": [],
        "memory": [],
        "text": [],
    }

    for msg in history:
        role = msg.get("role", "")
        content = msg.get("content", "")

        if isinstance(content, str):
            # String-content messages: system-role goes to memory; rest to text.
            cost = count_text(content, "")
            if cost > 0:
                if role == "system":
                    result["memory"].append(cost)
                else:
                    result["text"].append(cost)
            continue

        if not isinstance(content, list):
            continue

        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type", "")

            if part_type == "tool_result":
                cost = _estimate_tool_result_tokens(part)
                if cost == 0:
                    continue
                # Check whether the originating tool_use was a file-read operation
                uid = part.get("tool_use_id", "")
                tool_name = tool_use_names_by_id.get(uid, "")
                if tool_name in _FILE_READ_TOOL_NAMES or "read" in tool_name:
                    result["file_read"].append(cost)
                else:
                    result["tool_result"].append(cost)

            elif part_type == "text":
                text_val = part.get("text", "")
                cost = count_text(text_val, "")
                if cost == 0:
                    continue
                # Best-effort memory-injection detection: system-role messages
                # or text parts containing common memory-block markers.
                if role == "system" or "__memory__" in text_val.lower():
                    result["memory"].append(cost)
                else:
                    result["text"].append(cost)

    return result


# ---------------------------------------------------------------------------
# Threshold evaluation helpers
# ---------------------------------------------------------------------------

def _check_single_tool_result(
    kind_costs: dict[str, list[int]],
    total_tokens: int,
    cfg: ContextSuggestionConfig,
) -> ContextSuggestion | None:
    """Evaluate the single-tool-result threshold.

    Fires when the largest individual tool_result part (excluding file-read-
    classified results) exceeds EITHER the percentage threshold OR the absolute
    token floor -- whichever is breached first.

    Args:
        kind_costs:   Per-kind list of token costs from _aggregate_history_by_kind.
        total_tokens: Total history + system token count.
        cfg:          Active threshold configuration.

    Returns:
        A ContextSuggestion if the threshold fires; None otherwise.
    """
    tool_costs = kind_costs.get("tool_result", [])
    if not tool_costs:
        return None

    largest = max(tool_costs)
    budget_tokens = max(1, total_tokens)
    pct = largest / budget_tokens

    pct_fires = pct >= cfg.single_tool_result_pct
    abs_fires = largest >= cfg.single_tool_result_tokens

    if not (pct_fires or abs_fires):
        return None

    # savings_tokens: approximate reduction if this tool_result were summarized;
    # estimate is the full cost of the largest item (conservative lower bound).
    savings = largest

    return ContextSuggestion(
        severity=SEVERITY_WARNING,
        kind=SUGGESTION_KIND_SINGLE_TOOL_RESULT,
        savings_tokens=savings,
        numeric_context={
            "actual_tokens":    largest,
            "threshold_tokens": cfg.single_tool_result_tokens,
            "threshold_pct_bp": int(cfg.single_tool_result_pct * 10_000),
        },
    )


def _check_file_read_group(
    kind_costs: dict[str, list[int]],
    total_tokens: int,
    cfg: ContextSuggestionConfig,
) -> ContextSuggestion | None:
    """Evaluate the file-read-group threshold.

    Fires when the cumulative token cost of all file-read-classified tool_result
    parts exceeds the group percentage threshold.

    Args:
        kind_costs:   Per-kind list of token costs.
        total_tokens: Total history + system token count.
        cfg:          Active threshold configuration.

    Returns:
        A ContextSuggestion if the threshold fires; None otherwise.
    """
    file_costs = kind_costs.get("file_read", [])
    if not file_costs:
        return None

    group_total = sum(file_costs)
    budget_tokens = max(1, total_tokens)
    pct = group_total / budget_tokens

    if pct < cfg.file_read_group_pct:
        return None

    savings = group_total

    return ContextSuggestion(
        severity=SEVERITY_INFO,
        kind=SUGGESTION_KIND_FILE_READ_GROUP,
        savings_tokens=savings,
        numeric_context={
            "group_tokens":     group_total,
            "group_count":      len(file_costs),
            "threshold_pct_bp": int(cfg.file_read_group_pct * 10_000),
        },
    )


def _check_memory_injection(
    kind_costs: dict[str, list[int]],
    total_tokens: int,
    cfg: ContextSuggestionConfig,
) -> ContextSuggestion | None:
    """Evaluate the memory-injection threshold.

    Fires when cumulative memory-injection content exceeds EITHER the percentage
    threshold OR the absolute token floor.

    Args:
        kind_costs:   Per-kind list of token costs.
        total_tokens: Total history + system token count.
        cfg:          Active threshold configuration.

    Returns:
        A ContextSuggestion if the threshold fires; None otherwise.
    """
    mem_costs = kind_costs.get("memory", [])
    if not mem_costs:
        return None

    mem_total = sum(mem_costs)
    budget_tokens = max(1, total_tokens)
    pct = mem_total / budget_tokens

    pct_fires = pct >= cfg.memory_injection_pct
    abs_fires = mem_total >= cfg.memory_injection_tokens

    if not (pct_fires or abs_fires):
        return None

    savings = mem_total

    return ContextSuggestion(
        severity=SEVERITY_INFO,
        kind=SUGGESTION_KIND_MEMORY_INJECTION,
        savings_tokens=savings,
        numeric_context={
            "actual_tokens":    mem_total,
            "threshold_tokens": cfg.memory_injection_tokens,
            "threshold_pct_bp": int(cfg.memory_injection_pct * 10_000),
        },
    )


def _check_context_capacity(
    total_tokens: int,
    context_window: int,
    cfg: ContextSuggestionConfig,
) -> ContextSuggestion | None:
    """Evaluate the overall context-capacity warning threshold.

    Fires when total token utilization exceeds the capacity warning fraction
    (default 80%, positioned 5pp below Phase B's 85% compact trigger so the
    user has time to act before automatic compaction fires).

    Args:
        total_tokens:   Total history + system token count.
        context_window: Model context-window ceiling.
        cfg:            Active threshold configuration.

    Returns:
        A ContextSuggestion if the threshold fires; None otherwise.
    """
    if context_window <= 0:
        return None

    usage_pct = total_tokens / context_window

    if usage_pct < cfg.context_capacity_pct:
        return None

    # savings_tokens: not directly applicable for capacity warnings
    # (the saving depends on user action), so we report None.
    threshold_tokens = int(context_window * cfg.context_capacity_pct)

    return ContextSuggestion(
        severity=SEVERITY_WARNING,
        kind=SUGGESTION_KIND_CONTEXT_CAPACITY,
        savings_tokens=None,
        numeric_context={
            "actual_tokens":    total_tokens,
            "threshold_tokens": threshold_tokens,
            "context_window":   context_window,
            "usage_pct_bp":     int(usage_pct * 10_000),
        },
    )


def _check_auto_compact_disabled(
    total_tokens: int,
    context_window: int,
    cfg: ContextSuggestionConfig,
) -> ContextSuggestion | None:
    """Evaluate the auto-compact-disabled condition.

    Fires when compaction is disabled in configuration AND context utilization
    is above the capacity warning threshold.  A boolean condition, not a
    token threshold -- it signals that the safety net is absent precisely
    when the context is filling up.

    Args:
        total_tokens:   Total history + system token count.
        context_window: Model context-window ceiling.
        cfg:            Active threshold configuration.

    Returns:
        A ContextSuggestion if the condition fires; None otherwise.
    """
    if cfg.auto_compact_enabled:
        return None

    if context_window <= 0:
        return None

    usage_pct = total_tokens / context_window

    if usage_pct < cfg.context_capacity_pct:
        return None

    return ContextSuggestion(
        severity=SEVERITY_WARNING,
        kind=SUGGESTION_KIND_AUTO_COMPACT_DISABLED,
        savings_tokens=None,
        numeric_context={
            "actual_tokens":  total_tokens,
            "context_window": context_window,
            "usage_pct_bp":   int(usage_pct * 10_000),
        },
    )


# ---------------------------------------------------------------------------
# Sort key
# ---------------------------------------------------------------------------

def _suggestion_sort_key(s: ContextSuggestion) -> tuple[int, int]:
    """Return a (severity_rank, savings_rank) tuple for descending sort.

    Warnings sort before info items (lower severity_rank = higher priority).
    Within the same severity, higher savings_tokens floats to the top
    (savings_rank is negated so that a larger savings value gives a lower key).
    None savings_tokens is treated as 0 for ordering.

    Args:
        s: A ContextSuggestion instance.

    Returns:
        Tuple of (int, int) suitable for list.sort(key=...).
    """
    severity_rank = 0 if s.severity == SEVERITY_WARNING else 1
    savings_rank = -(s.savings_tokens or 0)
    return (severity_rank, savings_rank)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_context_suggestions(data: ContextData) -> list[ContextSuggestion]:
    """Evaluate five configurable thresholds and return a sorted advisory list.

    Stateless pure function.  Accepts a ContextData bundle and produces a list
    of ContextSuggestion items, each representing one fired threshold condition.
    The list is empty when no threshold fires.

    Consumes the Anthropic-shaped canonical ledger only (P7 canonical-ledger
    coverage, delegated from D1).  No raw provider-shape touch occurs here.

    Workflow:
      1. Guard against zero/negative context_window to avoid division-by-zero.
      2. Walk the canonical history and aggregate token costs per content kind.
      3. Evaluate each of the five threshold conditions in sequence.
      4. Collect fired suggestions into a list.
      5. Sort: warnings first; within severity, savings_tokens descending.
      6. Return the sorted list.

    P8 PII discipline: this function logs at DEBUG level only.  Logged fields
    are limited to numeric values and enum identifiers -- never payload contents,
    message text, file names, or component labels.  WARNING level is reserved
    for exceptions that would prevent evaluation from completing (a class of
    failure that warrants operator attention).

    Args:
        data: ContextData bundle carrying history, token counts, context window,
              and threshold configuration.

    Returns:
        A list of ContextSuggestion items, sorted warnings-first then
        savings_tokens descending.  Empty list if no threshold fires.
    """
    try:
        # Guard: division-by-zero protection
        if data.context_window <= 0:
            _log.debug(
                "[generate_context_suggestions] context_window=%d <= 0; returning empty",
                data.context_window,
            )
            return []

        # Step 2: aggregate token costs from history
        kind_costs = _aggregate_history_by_kind(data.history)

        # Step 3: evaluate each threshold
        candidates: list[ContextSuggestion | None] = [
            _check_single_tool_result(kind_costs, data.total_tokens, data.config),
            _check_file_read_group(kind_costs, data.total_tokens, data.config),
            _check_memory_injection(kind_costs, data.total_tokens, data.config),
            _check_context_capacity(data.total_tokens, data.context_window, data.config),
            _check_auto_compact_disabled(data.total_tokens, data.context_window, data.config),
        ]

        # Step 4: collect fired suggestions
        suggestions: list[ContextSuggestion] = [s for s in candidates if s is not None]

        # Step 5: sort
        suggestions.sort(key=_suggestion_sort_key)

        # P8 PII discipline: log only count, severity breakdown, and savings sum
        warning_count = sum(1 for s in suggestions if s.severity == SEVERITY_WARNING)
        info_count = len(suggestions) - warning_count
        savings_total = sum(s.savings_tokens or 0 for s in suggestions)

        _log.debug(
            "[generate_context_suggestions] total=%d warnings=%d info=%d savings_sum=%d",
            len(suggestions),
            warning_count,
            info_count,
            savings_total,
        )

        return suggestions

    except Exception:
        _log.warning(
            "[generate_context_suggestions] evaluation failed; returning empty list",
            exc_info=True,
        )
        return []


def build_context_suggestions_event(
    suggestions: list[ContextSuggestion],
    session_id: str,
) -> ContextSuggestionsEvent:
    """Wrap a suggestion list in the SSE wire event.

    Derives the session_id_hash via SHA-256 so the raw session identifier is
    not surfaced in telemetry (P8 PII discipline).

    Args:
        suggestions: Sorted list of ContextSuggestion items from
                     generate_context_suggestions().
        session_id:  Raw session identifier (will be hashed before emission).

    Returns:
        A ContextSuggestionsEvent ready for format_sse_event().
    """
    return ContextSuggestionsEvent(
        suggestions=list(suggestions),
        session_id_hash=_hash_session_id(session_id),
    )
