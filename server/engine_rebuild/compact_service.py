"""
Rebuild Engine -- Compaction Service
======================================
Manages between-turns context reduction when the conversation history
approaches the provider's context-window ceiling.

Three public surfaces:

  should_compact(history, token_count, limit) -> bool
      Cheap synchronous gate: True when token pressure crosses the
      compaction threshold derived from TOKEN_COMPACT_RATIO.  Callers
      evaluate this before acquiring the between-turns asyncio.Lock.

  build_compaction_prompt(history) -> str   [Tier-1 BCG SURFACE]
      Constructs the model-facing instruction that guides the compaction
      model through summarizing the history.  Composed under the Section
      4.5.9 context-isolation workflow; see Design Decision (f) of
      compact-service.md for the BCG audit trail.

  compact(history, model, session_id) -> CompactionResult
      Async orchestrator: acquires the between-turns window, calls
      build_compaction_prompt, dispatches to the provider-native
      compaction-model, emits CompactionEvent, and returns a
      CompactionResult whose new_history is a REQUEST-TIME COMPACTED
      PROJECTION (summary + trailing context window) for model calls.
      PROJECTION LOCK (LA 2026-07-03, Sprint-4 composition addendum):
      compaction NEVER rewrites the persisted chat ledger -- the on-disk
      history stays append-only and complete, because revert anchors
      (anchor_message_id), edit-log records, and Hyper Relay's durable
      turn_saved hand-back reads all resolve against it.  Phase-F callers
      consume new_history for REQUEST ASSEMBLY ONLY and MUST NOT persist
      it over the chat file (same pattern as Blind History Masking:
      transform at the bridge, persist untouched).  Callers hold the
      per-session asyncio.Lock before invoking this function (P3
      invariant).

Per-session state (cooldown gate, last-fired timestamp) lives in
_COMPACTION_STATES -- a _REGISTRIES-pattern resolver (SB-3.52 8b471fe)
keyed by session_id.  Each session owns its own CompactionState instance;
no module-level default exists.

P9 PII discipline: CompactionEvent carries only numeric/enumerated fields.
The summary_text is deliberately excluded from all telemetry frames because
model-generated content may contain user fragments verbatim.

Design decisions are documented in:
  docs/Master-Project-Guide/rebuild/backend/streaming/compact-service.md
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.stream_events import CompactionEvent
from server.engine_rebuild.token_counter import count_messages

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public data types
# ---------------------------------------------------------------------------

@dataclass
class CompactionState:
    """Per-session compaction bookkeeping.

    Fields:
        cooldown_active  -- True immediately after a successful compact() call;
                           prevents re-trigger within the same turn cycle.
        last_fired_ts    -- epoch timestamp of the most recent successful
                           compaction; None if compaction has never fired for
                           this session.

    Note: last_summary_cache is intentionally omitted.  The field would cache
    the most recent summary_text to skip re-compaction when history has not
    changed, but the agent_loop always replaces history on a successful
    compact() call, making the cache's primary use-case vacuous.  Adding it
    would complicate CompactionState without a measurable benefit at this
    sprint.  Revisit if differential compaction (partial-history replacement)
    is introduced in a later phase.
    """
    cooldown_active: bool = False
    last_fired_ts: float | None = None


@dataclass
class CompactionResult:
    """Typed outcome of a compaction pass.

    Fields:
        summary_text  -- the model's summary, injected as the replacement
                         context for subsequent turns.  Tier-1 BCG surface:
                         compact() wraps this for re-injection per the
                         Section 4.5.9-composed framing documented in
                         Design Decision (f) of compact-service.md.  Content
                         is determined at runtime by the compaction-model
                         response.  MUST NOT appear in any SSE payload or log
                         line (P9 PII discipline -- model-generated text may
                         contain user fragments).
        new_history   -- replacement conversation history list; shorter than
                         the input history by design.
        tokens_saved  -- reduction in token count achieved by this pass.
        success       -- True when compaction produced a usable replacement
                         history; False on provider error or validation failure.
    """
    summary_text: str
    new_history: list[Any]
    tokens_saved: int
    success: bool


# ---------------------------------------------------------------------------
# Per-session compaction-state resolver (SB-3.52 8b471fe pattern)
# ---------------------------------------------------------------------------
#
# Each distinct session_id maps to its own CompactionState instance.  Callers
# that carry a session_id must resolve state through get_compaction_state()
# rather than holding a long-lived reference, because the state object may be
# replaced on reset.
#
# Concurrency model: _COMPACTION_STATES_LOCK serialises lookup + creation so
# that two concurrent requests for the same fresh session_id produce exactly
# one state instance.  After the instance is stored, reads hit an already-
# populated dict entry without needing the lock.  The lock is a plain
# threading.Lock; no code path acquires it while already holding it.

_COMPACTION_STATES: dict[str, CompactionState] = {}
_COMPACTION_STATES_LOCK: threading.Lock = threading.Lock()


def get_compaction_state(session_id: str) -> CompactionState:
    """Return the CompactionState bound to *session_id*, creating it on first access.

    Args:
        session_id: Non-empty string that uniquely identifies the caller's
                    session.  Typically ``config.session_id`` from the
                    agent_loop configuration.

    Returns:
        The CompactionState for *session_id*.  Repeated calls with the same
        *session_id* return the same instance until _reset_compaction_states_for_tests
        is called.

    Raises:
        ValueError: if *session_id* is empty or None.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    with _COMPACTION_STATES_LOCK:
        state = _COMPACTION_STATES.get(session_id)
        if state is None:
            state = CompactionState()
            _COMPACTION_STATES[session_id] = state
        return state


def _reset_compaction_states_for_tests() -> None:
    """Clear all per-session compaction states.  Test-only; never called in production.

    Wipes the entire _COMPACTION_STATES dict so each test case starts with a
    clean slate.  Do not call from application code.
    """
    with _COMPACTION_STATES_LOCK:
        _COMPACTION_STATES.clear()


# ---------------------------------------------------------------------------
# Threshold gate
# ---------------------------------------------------------------------------

def should_compact(history: list[Any], token_count: int, limit: int) -> bool:
    """Return True when the conversation token count warrants a compaction pass.

    Evaluates the ratio token_count / limit against TOKEN_COMPACT_RATIO
    (imported from the catalog; currently 0.85).  This reuses the same
    threshold constant as token_counter.is_over_compact without duplicating
    the ratio value inline (P3 post-zeta binding; SB-2.7 680dfba).

    This function is synchronous and cheap -- a single float comparison plus
    one argument validation.  Callers evaluate it before acquiring the
    between-turns asyncio.Lock so they can skip the lock entirely on the
    common-path (history not yet at threshold).

    Args:
        history:     Current conversation history list.  Passed for future
                     extension (e.g., differential compaction that inspects
                     recent turn count); not inspected in this implementation.
        token_count: Actual token count for the current history, as reported
                     by the post-zeta token_counter module (Sprint 1M Slice 0A
                     F1 count_tokens API + F3 tokenizer dispatch).
        limit:       Context-window token ceiling for the active model.  The
                     caller sources this from token_counter / catalog for the
                     model being used in the session.

    Returns:
        True when token_count >= limit * TOKEN_COMPACT_RATIO; False otherwise.
    """
    if limit <= 0:
        return False
    return token_count >= limit * TOKEN_COMPACT_RATIO


# ---------------------------------------------------------------------------
# Compaction-prompt builder  [Tier-1 BCG surface]
# ---------------------------------------------------------------------------

def build_compaction_prompt(history: list[Any]) -> str:
    """Build the model-facing instruction for the compaction-model call.

    Tier-1 BCG SURFACE (Section 4.5.10).  Composed under the Section 4.5.9
    context-isolation workflow: the composing session received behavioral
    intent statements only (no contaminated reference material); see Design
    Decision (f) in the paired guide for the Stage 1-3 BCG audit trail.

    Args:
        history: Full conversation history to be summarized.  Each element
                 is a message dict (or typed equivalent) following the Rebuild
                 engine's content-part ledger format.

    Returns:
        A model-facing instruction string directing the compaction model to
        produce a self-contained account of the conversation that retains
        every load-bearing fact while removing informational dead weight.
    """
    import json as _json

    # Serialize history to a portable representation so the compaction model
    # receives a faithful picture of every message including role, content
    # type, and any structured parts.  ensure_ascii=False preserves Unicode
    # that may appear in user messages; default=str handles non-JSON-native
    # objects (e.g., typed content-part dataclasses) without raising.
    serialized = _json.dumps(history, ensure_ascii=False, default=str)

    return (
        "Your task is to produce a self-contained written account of the "
        "conversation below, preserving every piece of information an active "
        "reasoning agent would need to carry forward without re-reading the "
        "original thread.\n\n"
        "Retain:\n"
        "- The chain of decisions that were reached and the reasoning "
        "that led to each one.\n"
        "- Every point where a tracked value, file path, or named entity "
        "changed state -- include both the old value and the new one.\n"
        "- Errors or failure conditions that arose and how they were "
        "resolved, including any workarounds that remain in effect.\n"
        "- Preferences and constraints the user declared explicitly "
        "(output format, scope limits, naming conventions, and similar).\n"
        "- The current status of any task or edit that is still in "
        "progress at the end of the conversation.\n\n"
        "Remove:\n"
        "- Tool invocation log entries and their raw output when the "
        "meaningful result has already been stated in plain language.\n"
        "- Step-by-step confirmation exchanges where both sides agreed "
        "and no new information was introduced.\n"
        "- Repeated restatements of the same fact across multiple turns.\n"
        "- Progress percentage updates and other ephemeral status "
        "indicators whose final value is what matters.\n\n"
        "Write the account in continuous prose. Do not number the points "
        "you retained. Do not open with a meta-statement about what you "
        "are doing.\n\n"
        "Conversation to condense:\n"
        f"{serialized}"
    )


# ---------------------------------------------------------------------------
# Session-ID hashing (P9 PII discipline)
# ---------------------------------------------------------------------------

def _hash_session_id(session_id: str) -> str:
    """Return a non-reversible SHA-256 hex digest of *session_id*.

    Follows the same pattern used in diagnostics.py and permission_engine.py
    across the Rebuild engine -- hashlib.sha256 with UTF-8 encoding.  This
    allows cross-event correlation in telemetry without exposing the raw
    session identifier.

    Args:
        session_id: Raw session identifier string.

    Returns:
        64-character lowercase hex string (SHA-256 digest).
    """
    return hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()


# ---------------------------------------------------------------------------
# Provider dispatch helpers
# ---------------------------------------------------------------------------

def _compaction_model_for_provider(provider: Provider, requested_model: str) -> str:
    """Return the compaction-model identifier for the given provider.

    Compaction calls use small, cost-effective models rather than the
    session's primary model.  Candidates are selected per §14 audit chain
    (WebFetch'd 2026-04-29 -- URLs in commit body).

    Args:
        provider:        Detected provider enum value.
        requested_model: The session's primary model (used as fallback when
                         no provider-specific small model is mapped).

    Returns:
        Model identifier string to pass to the provider's chat API.
    """
    _COMPACT_MODELS: dict[Provider, str] = {
        Provider.ANTHROPIC: "claude-haiku-4-5",
        Provider.OPENAI:    "gpt-4o-mini",
        Provider.DEEPSEEK:  "deepseek-v4-flash",
        Provider.XAI:       "grok-3-mini",
        Provider.GOOGLE:    "gemini-2.5-flash",
    }
    return _COMPACT_MODELS.get(provider, requested_model)


async def _dispatch_compaction_call(
    prompt: str,
    model: str,
    provider: Provider,
    api_key: str = "",
    agent_base_url: str = "",
) -> str:
    """Dispatch the compaction prompt to the provider and return the summary text.

    Each provider is called via its native chat-completion path.  The call is
    intentionally minimal -- single user message, no tool use, no streaming --
    because compaction is a background between-turns operation and streaming
    the summary back incrementally offers no UX benefit.

    Args:
        prompt:   The model-facing instruction from build_compaction_prompt.
        model:    Compaction-model identifier for this provider.
        provider: Detected provider enum.
        api_key:  Provider credential.  Sourced by the caller from the session
                  context; never read from environment variables here (avoids
                  TOCTOU race across concurrent sessions).

    Returns:
        The model's summary text string.

    Raises:
        RuntimeError: on provider API error after retry budget is exhausted.
                      Logged at WARNING level per P9 discipline (operator-
                      actionable failure).
    """
    # Provider-native dispatch: each branch uses the provider's OpenAI-
    # compatible or native SDK.  Import is deferred to avoid circular imports
    # at module load time.
    if provider == Provider.ANTHROPIC:
        return await _call_anthropic(prompt, model, api_key)
    elif provider in (Provider.OPENAI, Provider.DEEPSEEK, Provider.XAI,
                      Provider.OLLAMA, Provider.LMSTUDIO, Provider.OPENAI_COMPAT):
        # OpenAI-compatible endpoint. DeepSeek and xAI both expose the OpenAI
        # chat-completion shape; the three B6 local classes (ollama / lmstudio /
        # openai_compat) route here too, keyless, with the agent's REAL base_url
        # threaded (the a1-CQ finding: without this arm a local-class compaction
        # hit the else-branch RuntimeError). agent_base_url is "" for cloud arms
        # (byte-identical) and the loopback/custom URL for local classes; the live
        # caller (Phase F agent_loop wiring) sources it from the agent record.
        return await _call_openai_compatible(prompt, model, provider, api_key,
                                             agent_base_url=agent_base_url)
    elif provider == Provider.GOOGLE:
        return await _call_google(prompt, model, api_key)
    else:
        raise RuntimeError(f"No compaction-dispatch path for provider: {provider!r}")


async def _call_anthropic(prompt: str, model: str, api_key: str) -> str:
    """Send a compaction prompt to Anthropic's Messages API."""
    try:
        import anthropic as _anthropic_sdk
    except ImportError as exc:
        raise RuntimeError("anthropic SDK not installed; cannot dispatch compaction") from exc

    client = _anthropic_sdk.AsyncAnthropic(api_key=api_key or None)
    response = await client.messages.create(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text if response.content else ""


async def _call_openai_compatible(
    prompt: str,
    model: str,
    provider: Provider,
    api_key: str,
    agent_base_url: str = "",
) -> str:
    """Send a compaction prompt to an OpenAI-compatible endpoint."""
    try:
        import openai as _openai_sdk
    except ImportError as exc:
        raise RuntimeError("openai SDK not installed; cannot dispatch compaction") from exc

    _BASE_URLS: dict[Provider, str | None] = {
        Provider.OPENAI:   None,               # uses SDK default
        Provider.DEEPSEEK: "https://api.deepseek.com",
        Provider.XAI:      "https://api.x.ai/v1",
    }
    base_url = agent_base_url or _BASE_URLS.get(provider)
    # Keyless local classes must NOT be rejected for an empty key. Passing ""
    # (falsy but NOT None) makes the openai 2.x SDK omit the Authorization header
    # entirely (its auth_headers returns {} on an empty key) instead of raising the
    # api_key-required error that api_key=None triggers. Cloud arms keep `or None`
    # (byte-identical: a real key is unchanged). KEYLESS_PROVIDERS is the one truth.
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    keyless = provider.value in KEYLESS_PROVIDERS
    # a2 CQ guard: a keyless local class with NO resolvable base_url must fail
    # LOUDLY here -- omitting the kwarg would fall through to the SDK's own
    # default host (api.openai.com), silently egressing a keyless local request
    # to OpenAI's cloud (the exact confusing-failure class B6 exists to close).
    if keyless and not base_url:
        raise RuntimeError(
            f"No base_url resolvable for keyless local provider {provider!r}; "
            "refusing the SDK's cloud default."
        )
    # LIVE-SMOKE FIX (B6-a, 2026-07-14): the openai SDK appends /chat/completions
    # to ITS base_url, and local records store the runtime ROOT -- hand the SDK
    # <root>/v1 (idempotent on an already-/v1 base). Cloud arms byte-identical.
    if keyless and base_url:
        base_url = base_url.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url += "/v1"
    client = _openai_sdk.AsyncOpenAI(
        api_key=(api_key or "") if keyless else (api_key or None),
        **({"base_url": base_url} if base_url else {}),
    )
    response = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=4096,
    )
    choice = response.choices[0] if response.choices else None
    return (choice.message.content or "") if choice else ""


async def _call_google(prompt: str, model: str, api_key: str) -> str:
    """Send a compaction prompt to the Google Gemini GenerateContent API.

    Uses the google-genai SDK (google.genai package) matching the pattern
    established in google_stream.py: a google_connection client + client.aio.models
    .generate_content for a non-streaming single-shot call.  Compaction
    does not require streaming because the summary is consumed only after
    the entire response is available.
    """
    try:
        from google.genai import errors as _genai_errors
        from server.engine_rebuild.google_connection import gemini_client
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK not installed; cannot dispatch compaction"
        ) from exc

    try:
        # stopkill-b: its own connection, closed when a Stop cancels the call
        async with gemini_client(api_key) as client:
            response = await client.aio.models.generate_content(
                model=model,
                contents=prompt,
            )
        # The response text is carried on the first candidate's first part;
        # the SDK also exposes a convenience .text attribute on the response.
        return response.text if response.text else ""
    except _genai_errors.ClientError as exc:
        raise RuntimeError(
            f"Google Gemini client error during compaction (model={model}): {exc}"
        ) from exc
    except _genai_errors.ServerError as exc:
        raise RuntimeError(
            f"Google Gemini server error during compaction (model={model}): {exc}"
        ) from exc


# ---------------------------------------------------------------------------
# Compaction orchestrator
# ---------------------------------------------------------------------------

async def compact(
    history: list[Any],
    model: str,
    session_id: str,
    api_key: str = "",
    agent_base_url: str = "",
) -> CompactionResult:
    """Orchestrate a between-turns context compaction pass.

    Caller (Phase F agent_loop wiring) MUST hold the per-session asyncio.Lock
    before invoking this function (P3 between-turns invariant; SB-1.3 kappa
    fcd362b).  compact() itself does not acquire the lock -- the caller owns
    the locking boundary so the lock can span the should_compact check and
    the compact() call in one critical section.

    Workflow:
      1. Build the compaction prompt via build_compaction_prompt (Tier-1 BCG
         surface composed under Section 4.5.9 isolation).
      2. Detect provider from *model* and select the cost-efficient compaction
         model for that provider (§14 5-provider matrix).
      3. Dispatch to the provider's compaction-model; receive summary_text.
      4. Compute tokens_saved as a token-count delta via count_messages
         against the compaction-model tokenizer.
      5. Replace history with a single user-role message wrapping
         summary_text per the Section 4.5.9-composed framing (see Design
         Decision (f) of compact-service.md).
      6. Emit CompactionEvent SSE frame (PII-safe; numeric/enum only per P9).
      7. Update per-session CompactionState (cooldown + timestamp).
      8. Return CompactionResult.

    P9 PII discipline: this function logs at DEBUG level for normal operation.
    WARNING level is reserved exclusively for provider API failures that
    exhaust the retry budget and produce success=False.

    Args:
        history:    Current conversation history list (list of message dicts
                    or typed message objects matching the agent_loop form).
        model:      Primary model identifier for the session.  Used to detect
                    the provider and select the compaction-model variant.
        session_id: Non-empty session identifier; used to resolve per-session
                    state and to derive the session_id_hash for the SSE frame.
        api_key:    Provider credential threaded from the route's request-
                    parsing layer; never read from environment variables here.
        agent_base_url: The agent record's base_url, threaded to the OpenAI-compat
                    dispatch so a keyless local-class agent (ollama / lmstudio /
                    openai_compat) compacts against its own endpoint. "" for cloud
                    agents (byte-identical to prior behavior). The live caller
                    (Phase F agent_loop wiring) sources it from the agent record.

    Returns:
        CompactionResult with success=True on a valid summary, success=False
        on provider error.  new_history is always set (original history on
        failure; replacement history on success).
    """
    state = get_compaction_state(session_id)
    session_hash = _hash_session_id(session_id)
    provider = detect_provider(model)
    compact_model = _compaction_model_for_provider(provider, model)

    _log.debug(
        "[compact] starting compaction for session_hash=%s provider=%s model=%s",
        session_hash[:8],
        provider,
        compact_model,
    )

    summary_text = ""
    success = False
    new_history: list[Any] = list(history)

    try:
        prompt = build_compaction_prompt(history)
        summary_text = await _dispatch_compaction_call(
            prompt=prompt,
            model=compact_model,
            provider=provider,
            api_key=api_key,
            agent_base_url=agent_base_url,
        )

        # BCG-composed re-injection wrapping (Sprint 4 Phase B Task 2,
        # Section 4.5.9 isolated composition).  The summary is presented
        # as a user-role message so the next model reads it as authoritative
        # incoming context rather than as its own prior output.  The prefix
        # "Context established so far:" is a neutral, present-tense
        # orientation phrase; it carries no meta-commentary about compaction,
        # no enumeration of what was removed, and no boilerplate framing.
        # Role rationale documented in Design Decision (f) of compact-service.md.
        new_history = [{"role": "user", "content": f"Context established so far:\n\n{summary_text}"}]
        success = bool(summary_text)

    except NotImplementedError:
        # Defensive guard: build_compaction_prompt should not raise in normal
        # operation.  If it does (e.g., a future regression re-introduces a
        # stub for some reason, or a test patches the function to raise),
        # treat as a soft failure and return the original history unchanged.
        _log.debug(
            "[compact] build_compaction_prompt raised NotImplementedError "
            "(defensive guard; not expected in normal operation) for "
            "session_hash=%s",
            session_hash[:8],
        )
        success = False
        new_history = list(history)

    except Exception as exc:
        # Provider API error or unexpected failure.  Log at WARNING (P9:
        # operator-actionable -- the compaction-model call failed).
        _log.warning(
            "[compact] provider dispatch failed for session_hash=%s provider=%s: %s",
            session_hash[:8],
            provider,
            type(exc).__name__,
        )
        success = False
        new_history = list(history)

    # Token-count delta: measure actual token reduction using count_messages
    # against compact_model (the compaction-model identifier selected above).
    # Using compact_model rather than the caller's primary model ensures the
    # delta reflects the same tokenizer basis as the compaction budget -- the
    # compaction threshold is evaluated against the context window of whatever
    # model is doing the summarisation, so measuring savings in those same
    # tokens gives the most accurate picture of budget recovered.
    tokens_saved = max(
        0,
        count_messages(list(history), compact_model)
        - count_messages(new_history, compact_model),
    )

    # Update per-session state.
    state.cooldown_active = success
    if success:
        state.last_fired_ts = time.monotonic()

    # Emit the CompactionEvent SSE frame.  The event itself is returned to the
    # caller for yielding into the stream; compact() does not hold a reference
    # to the SSE writer.  Phase F wires the yield call at the agent_loop level.
    compaction_event = CompactionEvent(
        tokens_saved=tokens_saved,
        success=success,
        model_used=compact_model,
        session_id_hash=session_hash,
    )

    _log.debug(
        "[compact] finished: success=%s tokens_saved=%d session_hash=%s",
        success,
        tokens_saved,
        session_hash[:8],
    )

    # NOTE: Phase F yields `compaction_event` into the SSE stream from the
    # agent_loop call site.  It is attached to CompactionResult so the caller
    # can emit it without needing to reconstruct the payload.
    result = CompactionResult(
        summary_text=summary_text,
        new_history=new_history,
        tokens_saved=tokens_saved,
        success=success,
    )
    # Attach the event as a non-dataclass attribute so Phase F can yield it.
    # This avoids adding sse_event to CompactionResult's frozen interface at
    # this sprint stage; the attachment is documented in compact-service.md
    # Known Quirks.
    result._compaction_event = compaction_event  # type: ignore[attr-defined]

    return result
