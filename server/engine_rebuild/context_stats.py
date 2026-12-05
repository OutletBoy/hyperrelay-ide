"""
Rebuild Engine -- Context Statistics Service
=============================================
Per-session context-window usage accounting for the Rebuild engine.

Three public surfaces:

  get_session_stats_store(session_id) -> ContextStatsStore
      Resolver that returns the per-session ContextStatsStore, creating it on
      first access.  Mirrors the _REGISTRIES pattern used in compact_service.py.

  ContextStatsStore.record_turn(input_tokens, output_tokens) / .record_fill(r)
      record_turn adds one provider call's BILLED tokens to the sums (they only
      grow; never the chat's size); record_fill keeps the chat's true size as
      last read (chatsize-c C1, context_fill), replacing the last one.

  ContextStatsStore.compute_stats(model, session_id) -> ContextStats
      Produce an immutable ContextStats snapshot reflecting the current
      accumulated state.  Phase E3 emits this snapshot as a ContextStatsEvent
      SSE frame.

Supporting surfaces:

  compute_dynamic_soft_limit_min(baseline_overhead, model_limit, recent_budget)
      Compute the minimum safe soft-token-limit for meaningful compaction
      checkpointing.  Port of the Stable engine's identically-named function,
      with the model_recent_budget dependency replaced by a caller-provided
      recent_budget parameter.

  get_baseline_overhead(component_counts) -> int
      Aggregate token cost of all non-chat context injected into a Rebuild
      engine request.  Accepts a dict of per-component counts from the caller
      (option-b caller-provides design; documented in Design Decisions below).

  derive_strategy(total_tokens, context_limit) -> ContextPressureStrategy
      Map the current token pressure to a strategy enum value based on the
      threshold ratios in catalog.py.

Per-session state lives in _STATS_STORES -- a _REGISTRIES-pattern resolver
keyed by session_id.  Each session owns its own ContextStatsStore instance.
No module-level defaults exist; store creation is lazy on first access.

PII discipline: ContextStats carries only a SHA-256 hash of the session_id,
never the raw identifier.

Design decisions are documented in:
  docs/Master-Project-Guide/rebuild/backend/streaming/context-stats.md
  (E3 graduates the placeholder guide to a full guide as part of its task.)

Design Decision A -- get_baseline_overhead caller-provides pattern (option b):
  The Stable engine's get_baseline_overhead pulls from 8 Stable-only modules
  (customizations, persistent_memory, learning_store, skill_loader, etc.) that
  do not exist in the Rebuild engine at this sprint.  Porting those imports
  would violate §16 (Stable engine is read-only reference) and create false
  cross-module dependencies.  Instead, the Rebuild port accepts a
  component_counts dict from the caller -- the entity that assembled the prompt
  and knows the token cost of each component it injected.  Phase F integration
  (agent_loop / turn_handler) will pass the actual counts.  The base overhead
  constant (1_150) covers system prompt infrastructure tokens that are always
  present regardless of customization state.  This decision is flagged as
  DONE_WITH_CONCERNS so Phase F integration can finalize the caller interface.

Design Decision B -- compute_dynamic_soft_limit_min recent_budget parameter:
  The Stable engine resolves recent_budget by calling model_recent_budget() from
  context_utils.py -- a Stable-only module.  The Rebuild port accepts
  recent_budget as a parameter with a 8_000 default (matching the Stable fallback
  value).  This preserves the function's semantics while deferring the per-model
  dynamic budget lookup to Phase F integration.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Any

from server.engine_rebuild.catalog import (
    TOKEN_COMPACT_RATIO,
    TOKEN_CRITICAL_RATIO,
    TOKEN_WARNING_RATIO,
)
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.token_counter import (
    _IMAGE_PART_OVERHEAD,
    count_text,
    get_context_limit,
)
from server.engine_rebuild.tokenizers import tokenizer_for

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants (ported from Stable engine context_stats.py, original HyperRelay
# code per §16.1 -- no IP risk in referencing)
# ---------------------------------------------------------------------------

#: Minimum safe soft-token-limit regardless of computed dynamic value.
ABSOLUTE_MIN_SOFT_LIMIT: int = 15_000

#: Estimated token cost of the context manifest that appears after compaction.
MANIFEST_OVERHEAD_ESTIMATE: int = 2_000

#: Round the dynamic soft limit up to the nearest multiple of this step.
SOFT_LIMIT_ROUND_STEP: int = 5_000

#: Base token overhead for always-present system prompt infrastructure.
#: Covers identity block, OS context, tool dialect prefix, and role marker.
#: Mirrors the sum of the Stable engine's fixed-overhead constants (850 + 300).
_BASE_SYSTEM_OVERHEAD: int = 1_150


# ---------------------------------------------------------------------------
# ContextPressureStrategy enum
# ---------------------------------------------------------------------------

class ContextPressureStrategy(str, Enum):
    """Categorized pressure level indicating how full the context window is.

    Values are lowercase strings so SSE serialization produces clean,
    JSON-compatible labels without extra transformation.

    Boundary rules (from catalog.py ratios):
      NORMAL           -- below TOKEN_WARNING_RATIO (0.75)
      APPROACHING_SOFT -- at or above warning ratio, below compact ratio (0.85)
      OVER_SOFT        -- at or above compact ratio, below critical ratio (0.95)
      APPROACHING_HARD -- at or above critical ratio
    """

    NORMAL = "normal"
    APPROACHING_SOFT = "approaching_soft"
    OVER_SOFT = "over_soft"
    APPROACHING_HARD = "approaching_hard"


# ---------------------------------------------------------------------------
# Public data types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextStats:
    """Immutable snapshot of context-window usage for a session at a point in time.

    Produced by ContextStatsStore.compute_stats().  E3 emits this as a
    ContextStatsEvent SSE frame.

    Carries exactly the 11 fields defined in the (j) payload contract from
    Phase E REWRITE §11.  No additional fields are present on the frozen
    snapshot; in particular:

      * ``total_tokens`` is NOT a field -- callers compute
        ``stats.input_tokens + stats.output_tokens`` on demand.
      * ``turn_count`` is internal accumulator state on the mutable
        ``ContextStatsStore``; it is intentionally absent from the frozen
        wire payload because it is a session-progress counter rather than a
        token-pressure measurement.
      * The hard context-window ceiling field is named ``hard_limit`` (the
        ``context_limit`` name used in pre-restoration drafts is retired).

    Fields (in (j) contract order):
        input_tokens        -- the session's BILLED prompt tokens, summed over
                               every provider call; NOT the chat's size (that is
                               the store's ``last_fill``, chatsize-c C1)
        output_tokens       -- the session's billed completion tokens, summed
        thinking_tokens     -- reasoning-channel tokens; provider-conditional (E2).
                               Populated by compute_thinking_tokens when ``messages``
                               is supplied to compute_stats; otherwise 0.  Non-zero
                               only for providers with a native reasoning channel
                               whose thinking content lands in the canonical ledger
                               (Anthropic thinking blocks, Google thought-flagged
                               parts).  Honest zero for OpenAI / DeepSeek / xAI
                               because their reasoning_tokens live in the usage
                               block only and are not persisted to the ledger.
        tool_result_tokens  -- tokens consumed by tool_result content blocks in the
                               canonical-ledger view (E2).  Populated by
                               compute_tool_result_tokens when ``messages`` is
                               supplied to compute_stats; otherwise 0.  Computed
                               from the Anthropic-shape canonical ledger because
                               history translators normalise all providers to that
                               shape before stats are computed.
        system_tokens       -- baseline-overhead component (Phase F integration).
                               Always 0 in E2/E3; populated once Phase F wires the
                               per-component baseline-overhead breakdown into the
                               compute_stats call site.
        history_tokens      -- tiered-history component (Phase F integration).
                               Always 0 in E2/E3; populated once Phase F lands.
        manifest_tokens     -- baseline-overhead component (Phase F integration).
                               Always 0 in E2/E3; populated once Phase F lands.
        soft_limit          -- compaction trigger threshold
                               (int(hard_limit * TOKEN_COMPACT_RATIO))
        hard_limit          -- hard context-window ceiling for the session model
        strategy            -- pressure category derived from input_tokens +
                               output_tokens vs. hard_limit
        session_id_hash     -- SHA-256 hex digest of the session_id (PII-safe)

    Design Decision E2-A -- thinking_tokens sourcing:
        Anthropic: walk assistant messages for content parts where type=="thinking";
            count the "thinking" field text via F1 count_text.
        Google Gemini: walk messages for content parts where thought==True; count
            via F3 tokenizer_for(Provider.GOOGLE).
        OpenAI / DeepSeek / xAI: reasoning_tokens are in the usage block only, not
            persisted to the canonical message ledger.  Honest zero per CLAUDE.md §14
            forbidden anti-patterns ("never fabricate a thinking-token count by
            parsing visible text").
        All other providers / UNKNOWN: honest zero by construction.

    Design Decision E2-B -- tool_result_tokens canonical-ledger view:
        The canonical Anthropic-shape ledger is the single source for tool_result
        token measurement.  OpenAI-compat history translator (Cluster 9 V2
        openai_compat_history.translate_messages) already normalises incoming
        provider shapes to this canonical form before stats are computed.
        Per-provider branching inside compute_tool_result_tokens is therefore
        intentionally absent -- provider is accepted for API symmetry with
        compute_thinking_tokens but is not branched on.

    Design Decision (j)-Contract -- field-set lock:
        The 11 listed fields are the binding wire-payload contract.  Adding,
        removing, or renaming fields here is a breaking change to the
        ContextStatsEvent SSE wire frame and to every downstream consumer
        (frontend Context Wheel, telemetry pipelines, JSON-schema parity
        tests).  test_j_contract_field_set_lock in tests/test_context_stats.py
        is the structural guard that prevents silent regressions.
    """

    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    tool_result_tokens: int
    system_tokens: int
    history_tokens: int
    manifest_tokens: int
    soft_limit: int
    hard_limit: int
    strategy: ContextPressureStrategy
    session_id_hash: str


def _billable(value: Any) -> int:
    """A count for the billed sums: negative or torn (bool, str, None) adds 0."""
    return max(0, value) if type(value) is int else 0


@dataclass
class ContextStatsStore:
    """Per-session mutable accumulator for context-window token statistics.

    One instance per session, managed through get_session_stats_store().
    Callers must not hold a reference across sessions; always resolve through
    the registry to avoid working with a stale or replaced instance.

    Fields:
        accumulated_input/output_tokens -- BILLED tokens summed over every call
        turn_count                      -- number of provider calls recorded
        last_fill                       -- the chat's true size (FillReading) or None
    """

    accumulated_input_tokens: int = 0
    accumulated_output_tokens: int = 0
    turn_count: int = 0
    last_fill: Any = None

    def record_fill(self, reading: Any) -> None:
        """Keep *reading* as the chat's size: it REPLACES the last one."""
        self.last_fill = reading

    def record_turn(self, input_tokens: int, output_tokens: int) -> None:
        """Add one provider call's BILLED tokens to the sums (a torn or negative
        count adds 0); turn_count counts every call, zero counts included."""
        self.accumulated_input_tokens += _billable(input_tokens)
        self.accumulated_output_tokens += _billable(output_tokens)
        self.turn_count += 1

    def compute_stats(
        self,
        model: str,
        session_id: str,
        messages: list[dict[str, Any]] | None = None,
    ) -> ContextStats:
        """Produce an immutable ContextStats snapshot for the current state.

        Uses get_context_limit(model) from token_counter (F1 surface) to
        source the hard limit.  Soft limit is derived as
        int(context_limit * TOKEN_COMPACT_RATIO) to match the catalog-based
        formula used in compact_service.py and token_counter.py.

        When *messages* is supplied (E2 wiring), the snapshot also includes:
          - thinking_tokens: provider-aware reasoning-channel token count
            (non-zero only for Anthropic and Google when thinking content is
            present in the canonical ledger; honest zero for all other
            providers per §14 forbidden anti-patterns).
          - tool_result_tokens: canonical-ledger tool_result block token count.

        Backward compatibility: callers that omit *messages* receive a snapshot
        with thinking_tokens=0 and tool_result_tokens=0, exactly as in E1.

        Args:
            model:      Model identifier for the session.  Used to look up the
                        context-window ceiling and run threshold comparisons.
            session_id: Raw session identifier.  Hashed before storage; never
                        included in the returned snapshot as plain text.
            messages:   Optional canonical message ledger.  When provided,
                        populates thinking_tokens and tool_result_tokens.
                        Defaults to None (backward-compatible zero values).

        Returns:
            A frozen ContextStats instance.
        """
        hard_limit = get_context_limit(model)
        soft_limit = int(hard_limit * TOKEN_COMPACT_RATIO)
        total = self.accumulated_input_tokens + self.accumulated_output_tokens
        strategy = derive_strategy(total, hard_limit)
        session_hash = _hash_session_id(session_id)

        if messages is not None:
            provider = detect_provider(model)
            thinking = compute_thinking_tokens(
                messages=messages, provider=provider, model=model,
            )
            tool_result = compute_tool_result_tokens(
                messages=messages, provider=provider, model=model,
            )
        else:
            thinking = 0
            tool_result = 0

        # system_tokens / history_tokens / manifest_tokens are Phase F
        # integration concerns -- they are populated once the per-component
        # baseline-overhead and tiered-history breakdowns flow into this
        # call site.  In E2/E3 they remain at honest zero.
        return ContextStats(
            input_tokens=self.accumulated_input_tokens,
            output_tokens=self.accumulated_output_tokens,
            thinking_tokens=thinking,
            tool_result_tokens=tool_result,
            system_tokens=0,
            history_tokens=0,
            manifest_tokens=0,
            soft_limit=soft_limit,
            hard_limit=hard_limit,
            strategy=strategy,
            session_id_hash=session_hash,
        )


# ---------------------------------------------------------------------------
# Per-session stats-store resolver (_REGISTRIES pattern)
# ---------------------------------------------------------------------------
#
# Mirrors _COMPACTION_STATES / _COMPACTION_STATES_LOCK in compact_service.py
# (Phase B sibling, SB-3.52 8b471fe pattern).
#
# Concurrency model: _STATS_STORES_LOCK is held unconditionally on every call,
# covering both the lookup and the conditional creation as a single atomic step.
# This is intentionally straightforward given the expected request rate.  A
# double-checked-locking optimisation (skip the lock on warm-path lookups) is
# a viable future micro-optimisation, but only after verifying GIL semantics
# against the CPython release in use at that time.

_STATS_STORES: dict[str, ContextStatsStore] = {}
_STATS_STORES_LOCK: threading.Lock = threading.Lock()


def get_session_stats_store(session_id: str | None) -> ContextStatsStore:
    """Return the ContextStatsStore bound to *session_id*, creating it on first access.

    Args:
        session_id: Non-empty string that uniquely identifies the caller's
                    session.  Typically the same identifier used for compaction
                    state and permission engine lookups.

    Returns:
        The ContextStatsStore for *session_id*.  Repeated calls with the same
        *session_id* return the same instance until _reset_stats_stores_for_tests
        is called.

    Raises:
        ValueError: if *session_id* is empty, None, or not a string.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    with _STATS_STORES_LOCK:
        store = _STATS_STORES.get(session_id)
        if store is None:
            store = ContextStatsStore()
            _STATS_STORES[session_id] = store
        return store


def _reset_stats_stores_for_tests() -> None:
    """Clear all per-session stats stores.  Test-only; never called in production.

    Wipes the entire _STATS_STORES dict so each test case starts with a clean
    slate.  Do not call from application code.
    """
    with _STATS_STORES_LOCK:
        _STATS_STORES.clear()


# ---------------------------------------------------------------------------
# PII helper
# ---------------------------------------------------------------------------

def _hash_session_id(session_id: str) -> str:
    """Return a non-reversible SHA-256 hex digest of *session_id*.

    Uses the same hashlib.sha256 + UTF-8 encoding pattern established across
    other Rebuild engine modules (compact_service.py, diagnostics.py,
    permission_engine.py).  Allows cross-event correlation in telemetry without
    exposing the raw session identifier.

    Args:
        session_id: Raw session identifier string.

    Returns:
        64-character lowercase hex string (SHA-256 digest).
    """
    return hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()


# ---------------------------------------------------------------------------
# Threshold classification
# ---------------------------------------------------------------------------

def derive_strategy(total_tokens: int, context_limit: int) -> ContextPressureStrategy:
    """Map current token pressure to a ContextPressureStrategy value.

    Boundary conditions (using catalog.py ratios):
      total / limit >= TOKEN_CRITICAL_RATIO (0.95) -> APPROACHING_HARD
      total / limit >= TOKEN_COMPACT_RATIO  (0.85) -> OVER_SOFT
      total / limit >= TOKEN_WARNING_RATIO  (0.75) -> APPROACHING_SOFT
      otherwise                                    -> NORMAL

    Args:
        total_tokens:   Total accumulated token count (input + output).
        context_limit:  Hard context-window ceiling for the model.

    Returns:
        The appropriate ContextPressureStrategy enum value.  Returns NORMAL
        when context_limit is zero or negative (safe default for edge cases).
    """
    if context_limit <= 0:
        return ContextPressureStrategy.NORMAL

    ratio = total_tokens / context_limit
    if ratio >= TOKEN_CRITICAL_RATIO:
        return ContextPressureStrategy.APPROACHING_HARD
    if ratio >= TOKEN_COMPACT_RATIO:
        return ContextPressureStrategy.OVER_SOFT
    if ratio >= TOKEN_WARNING_RATIO:
        return ContextPressureStrategy.APPROACHING_SOFT
    return ContextPressureStrategy.NORMAL


# ---------------------------------------------------------------------------
# Soft-limit computation (port of Stable engine function, §16.1 clean)
# ---------------------------------------------------------------------------

def compute_dynamic_soft_limit_min(
    baseline_overhead: int,
    model_limit: int,
    recent_budget: int = 8_000,
) -> int:
    """Compute the minimum safe soft-token-limit for meaningful compaction checkpointing.

    The computed floor ensures that a compaction trigger does not fire before the
    session has accumulated enough history for the summary to be meaningfully
    smaller than the input.  Below this floor, compaction yields no effective
    compression because the baseline injection overhead alone consumes most of
    the available budget.

    Soft-limit formula: ceil((baseline + buffer) / ROUND_STEP) * ROUND_STEP,
    then clamped to ABSOLUTE_MIN_SOFT_LIMIT.

    Buffer = recent_budget + MANIFEST_OVERHEAD_ESTIMATE, where recent_budget
    is the expected post-compaction context window size (tokens reserved for
    the most-recent turns visible after summarization).  The default of 8_000
    matches the Stable engine's fallback value for model_recent_budget().

    Port note: the Stable engine sources recent_budget from context_utils.model_recent_budget().
    The Rebuild port accepts it as a parameter (Design Decision B) to avoid
    pulling in the Stable-only context_utils module.  Phase F integration will
    pass the per-model dynamic value when available.

    Args:
        baseline_overhead: Estimated token cost of all non-chat context injected
                           into every request (from get_baseline_overhead or an
                           equivalent measurement).
        model_limit:       The active model's hard context-window ceiling.
                           Accepted for API continuity but not applied in the
                           current implementation.  Phase F integration may wire
                           per-model clamping once dynamic per-model budgets land.
        recent_budget:     Tokens reserved for the most-recent turns visible
                           after compaction.  Defaults to 8_000.

    Returns:
        Minimum soft-token-limit as a positive integer, always >= ABSOLUTE_MIN_SOFT_LIMIT
        and always a multiple of SOFT_LIMIT_ROUND_STEP.
    """
    baseline = max(0, int(baseline_overhead or 0))
    budget = max(0, int(recent_budget or 0))
    buffer = budget + MANIFEST_OVERHEAD_ESTIMATE
    dynamic_min = math.ceil((baseline + buffer) / SOFT_LIMIT_ROUND_STEP) * SOFT_LIMIT_ROUND_STEP
    return max(ABSOLUTE_MIN_SOFT_LIMIT, dynamic_min)


# ---------------------------------------------------------------------------
# Baseline overhead aggregation (option-b caller-provides pattern)
# ---------------------------------------------------------------------------

def get_baseline_overhead(component_counts: dict[str, int] | None) -> int:
    """Aggregate the token cost of all non-chat context injected into a Rebuild request.

    Accepts a per-component token-count dict from the caller (the entity that
    assembled the prompt and knows each component's token cost).  Sums the
    component values and adds the built-in base overhead constant that covers
    always-present system prompt infrastructure.

    Design Decision A: option-b caller-provides pattern.  The Stable engine
    pulls from 8 Stable-only modules (customizations, persistent_memory, etc.)
    that do not exist in the Rebuild engine at this sprint.  The Rebuild port
    instead accepts the counts as inputs.  Phase F integration will pass the
    actual component counts sourced from each assembler block's token measurement.

    Example caller usage (Phase F):
        overhead = get_baseline_overhead({
            "rules": count_text(rules_text, model),
            "memories": count_text(mem_text, model),
            "tool_schemas": count_text(json.dumps(tools), model),
            "skills_catalog": count_text(skills_text, model),
        })

    Args:
        component_counts: Dict mapping component label -> token count integer.
                          All values are summed.  None and empty dict are
                          equivalent and return only the base overhead.

    Returns:
        Total estimated baseline token cost (base overhead + component sum).
    """
    total = _BASE_SYSTEM_OVERHEAD
    if component_counts:
        for count in component_counts.values():
            total += max(0, int(count or 0))
    return total


# ---------------------------------------------------------------------------
# E2: Provider-aware thinking-token aggregation
# ---------------------------------------------------------------------------

def compute_thinking_tokens(
    messages: list[dict[str, Any]] | None,
    provider: Provider,
    model: str = "claude-sonnet-4-6",
) -> int:
    """Count reasoning-channel tokens present in the canonical message ledger.

    Sourcing strategy is per-provider because each provider exposes its
    native reasoning channel differently in the canonical ledger:

    Anthropic:
        Reasoning is persisted as content parts of type "thinking" inside
        assistant messages.  Each such part carries a "thinking" field
        holding the reasoning text as a plain string.  Token count uses
        F1 count_text(text, model) for accuracy.

    Google Gemini:
        Reasoning parts carry a boolean "thought" flag set to True on the
        part dict.  Token count uses F3 tokenizer_for(Provider.GOOGLE)
        because Gemini uses its own token vocabulary.  Only parts where
        thought is explicitly True are counted; non-thought text parts are
        excluded regardless of their length.

    OpenAI / DeepSeek / xAI:
        Reasoning tokens for these providers are reported only in the
        usage block (completion_tokens_details.reasoning_tokens for OpenAI;
        equivalent fields for DeepSeek and xAI).  The usage block is a
        streaming-time artifact and is NOT persisted into the canonical
        message ledger.  Returning 0 from a ledger-based computation is
        therefore correct and honest -- it reflects the information actually
        available in the ledger, not a fabricated estimate.  This aligns
        with CLAUDE.md §14 forbidden anti-patterns: "never fabricate a
        thinking-token count by parsing visible text."

    All other providers (UNKNOWN, BEDROCK, VERTEX, and any future additions
    without a native reasoning channel):
        Honest zero by construction.

    Args:
        messages: Canonical Anthropic-shape message ledger.  None or empty
                  list both return 0 without error.
        provider: Provider enum value from model_router.  Determines the
                  sourcing strategy applied to the ledger.
        model:    Model identifier passed to F1 count_text for tokenizer
                  selection.  Defaults to the current Sonnet baseline.

    Returns:
        Non-negative integer token count.  Zero when the ledger carries no
        reasoning content for the given provider, or when messages is None.
    """
    if not messages:
        return 0

    if provider == Provider.ANTHROPIC:
        return _count_anthropic_thinking_blocks(messages, model)

    if provider == Provider.GOOGLE:
        return _count_google_thought_parts(messages)

    # OpenAI, DeepSeek, xAI, BEDROCK, VERTEX, UNKNOWN, and all future providers:
    # reasoning tokens are not in the canonical ledger -- honest zero.
    return 0


def _count_anthropic_thinking_blocks(
    messages: list[dict[str, Any]],
    model: str,
) -> int:
    """Sum token counts of all Anthropic thinking content blocks across *messages*.

    Walks every message looking for assistant-role messages whose content is a
    list.  Within each such list, locates parts where type == "thinking" and
    the "thinking" field holds a non-empty string.  Uses F1 count_text to
    count those strings.  The "signature" field present on Anthropic thinking
    blocks (an encrypted continuation token) is intentionally excluded --
    it is a compact opaque blob that contributes negligible tokens and is not
    natural-language text.

    Sourcing strategy note (Design Decision (f) -- see paired guide
    docs/Master-Project-Guide/rebuild/backend/streaming/context-stats.md):
    The Phase E §6 plan matrix specified "usage block on response" as the
    canonical Anthropic source for thinking_tokens.  This implementation
    deliberately uses the canonical-ledger walk via F1 count_text instead.
    Rationale: at stats-computation time the usage block is unavailable
    (it is a streaming-time artifact), and the Phase E §14 RELAXATION
    forbids new provider API plumbing in this sprint.  The ledger-sourced
    approximation suffices for stats-display purposes; expect 5-10% drift
    versus API-reported reasoning-token counts.  Exact-count parity is
    appropriately deferred to a future Phase F enhancement.

    Args:
        messages: Canonical Anthropic-shape message ledger.
        model:    Model identifier forwarded to F1 count_text.

    Returns:
        Sum of token counts across all thinking text strings found.
    """
    total = 0
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") != "thinking":
                continue
            thinking_text = part.get("thinking", "")
            if thinking_text and isinstance(thinking_text, str):
                total += count_text(thinking_text, model)
    return total


def _count_google_thought_parts(
    messages: list[dict[str, Any]],
) -> int:
    """Sum token counts of Google Gemini thought parts across *messages*.

    Walks every message looking for content parts where the "thought" key
    is explicitly True (the Gemini SDK's boolean flag for reasoning content).
    Uses F3 tokenizer_for(Provider.GOOGLE) for per-part token counting.
    Non-thought parts are excluded regardless of their length.

    Design note: the Google tokenizer (GoogleFallbackEncoder) is the correct
    choice here because Gemini uses a different vocabulary from cl100k_base.
    Using F1 count_text with a Gemini model identifier would also work (it
    delegates to the same tokenizer via model_router.detect_provider), but
    calling tokenizer_for(Provider.GOOGLE) directly avoids the provider-
    detection round-trip and makes the intent explicit.

    Args:
        messages: Message ledger.  Google messages may use "model" as the
                  role name instead of "assistant"; both are accepted.

    Returns:
        Sum of token counts across all thought=True text parts.
    """
    google_tok = tokenizer_for(Provider.GOOGLE)
    total = 0
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is not True:
                continue
            text = part.get("text", "")
            if text and isinstance(text, str):
                total += google_tok.count(text)
    return total


# ---------------------------------------------------------------------------
# E2: Canonical-ledger tool-result token aggregation
# ---------------------------------------------------------------------------

def compute_tool_result_tokens(
    messages: list[dict[str, Any]] | None,
    provider: Provider,
    model: str = "claude-sonnet-4-6",
) -> int:
    """Count tokens consumed by tool_result content blocks in the canonical ledger.

    Operates on the Anthropic-shape canonical ledger: user messages whose
    content is a list containing items with type == "tool_result".  Each
    such item carries a "content" field holding the tool output as either:

      * a plain string (typical case; the tool returned text output), OR
      * a list of typed parts (Anthropic-canonical shape; per Phase E REWRITE
        §7 the tool_result content field accepts either form).  List parts
        may include text parts (type=="text", "text" field carries the
        string) and image parts (type=="image", source carries the image
        payload).

    String content is counted via F1 count_text(content, model).  List
    content is iterated per-part: text parts route through count_text,
    image parts contribute the post-zeta image-part overhead constant
    (_IMAGE_PART_OVERHEAD = 2000, sourced from token_counter.py defect-zeta
    closure SB-2.7 680dfba), and unknown part types skip silently with
    zero contribution.

    Provider branching is intentionally absent.  The canonical message ledger
    produced by openai_compat_history.translate_messages (Cluster 9 V2
    advancement) normalises all provider wire shapes to the Anthropic-shape
    format before stats are computed.  The *provider* parameter is accepted
    for API symmetry with compute_thinking_tokens and to enable future
    per-provider extensions, but is not branched on in the current
    implementation (see Design Decision E2-B on ContextStats docstring and
    Design Decision (g) in the paired guide
    docs/Master-Project-Guide/rebuild/backend/streaming/context-stats.md).

    Args:
        messages: Canonical Anthropic-shape message ledger.  None or empty
                  list both return 0 without error.
        provider: Provider enum value.  Accepted but not branched on;
                  canonical ledger is provider-neutral for tool_result shape.
        model:    Model identifier forwarded to F1 count_text for tokenizer
                  selection.  Defaults to the current Sonnet baseline.

    Returns:
        Non-negative integer token count summed across all tool_result blocks.
        Zero when no tool_result blocks are present in the ledger.
    """
    if not messages:
        return 0

    total = 0
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") != "tool_result":
                continue
            inner = part.get("content", "")
            if isinstance(inner, str):
                if inner:
                    total += count_text(inner, model)
                continue
            if isinstance(inner, list):
                # Anthropic canonical: tool_result content may be a list of
                # typed parts (text and/or image).  Sum per-part contributions.
                for inner_part in inner:
                    if not isinstance(inner_part, dict):
                        continue
                    inner_type = inner_part.get("type")
                    if inner_type == "text":
                        text_value = inner_part.get("text", "")
                        if text_value and isinstance(text_value, str):
                            total += count_text(text_value, model)
                    elif inner_type == "image":
                        # Post-zeta image-part overhead constant (2000).
                        # Private import is acceptable inside engine_rebuild/.
                        total += _IMAGE_PART_OVERHEAD
                    # Other part types (e.g., a defensively-shaped tool_use
                    # appearing here) skip silently with zero contribution.
    return total
