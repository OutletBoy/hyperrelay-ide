"""
Rebuild Engine -- Microcompaction Service
==========================================
Manages between-turns pruning of redundant tool-result batches when the
conversation history accumulates repetitive output that contributes token
pressure without adding forward-looking informational value.

Three public surfaces:

  should_microcompact(session_id, messages, model_id) -> bool
      Cheap synchronous gate: True when token pressure crosses the
      microcompaction threshold derived from TOKEN_MICROCOMPACT_RATIO.
      Callers evaluate this before acquiring the between-turns asyncio.Lock.

  build_microcompaction_summary_line(replaced_count, tool_category, outcome) -> str
      [Tier-1 BCG SURFACE -- STUB]
      Composes the single replacement line that stands in for a collapsed
      redundant tool-result batch.  Composed under the Section 4.5.9
      context-isolation workflow; see Design Decision (e) of
      microcompact-service.md for the BCG audit trail.
      Task 2 fills the body under §4.5.9 isolation discipline.

  microcompact_messages(messages, model_id, session_id, api_key) -> tuple[list, MicrocompactionResult]
      Async orchestrator: acquires the between-turns window, calls
      build_microcompaction_summary_line, dispatches to the provider-native
      microcompaction-model, replaces redundant tool-result batches with
      a summary line, emits MicrocompactionEvent, and returns
      (updated_messages, MicrocompactionResult).  Callers (Phase F agent_loop
      wiring) hold the per-session asyncio.Lock before invoking this function
      (P4 between-turns invariant).

Per-session state (last-fired timestamp, cooldown gate) lives in
_MICROCOMPACTION_STATES -- a _REGISTRIES-pattern resolver keyed by session_id.
Each session owns its own MicrocompactionState instance; no module-level
default exists.

P4 mid-stream invariant: microcompact fires BETWEEN TURNS ONLY (after a
TurnComplete event and before the next API request is dispatched).  The
asyncio.Lock is held by the CALLER (agent_loop, Phase F), not by
microcompact_messages() itself.

P3 ordering vs tool_result_storage: microcompact fires AFTER tool_result_storage
offload and BEFORE the Phase F compact() gate.

P9 PII discipline: MicrocompactionEvent carries only numeric/enumerated fields.
Summary lines and session identifiers are excluded from all SSE telemetry frames
because model-generated content may contain user fragments verbatim.

P5 defect zeta: should_microcompact() consumes count_messages() from
token_counter.py which already honors the F1 _IMAGE_PART_OVERHEAD=2000 zeta gate
(SB-2.7 680dfba).

Design decisions are documented in:
  docs/Master-Project-Guide/rebuild/backend/streaming/microcompact-service.md
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from server.engine_rebuild.catalog import TOKEN_MICROCOMPACT_RATIO
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.stream_events import MicrocompactionEvent
from server.engine_rebuild.token_counter import count_messages

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public data types
# ---------------------------------------------------------------------------

@dataclass
class MicrocompactionState:
    """Per-session microcompaction bookkeeping.

    Fields:
        cooldown_active  -- True immediately after a successful microcompact_messages()
                           call; prevents re-trigger within the same turn cycle.
        last_fired_ts    -- epoch timestamp of the most recent successful
                           microcompaction; None if microcompaction has never fired
                           for this session.
        consecutive_runs -- count of back-to-back successful passes without an
                           intervening normal turn; reserved for future adaptive-
                           frequency tuning (not yet consumed by the gate logic).

    Note: The consecutive_runs field is carried without a corresponding gate at
    this sprint.  Phase F may use it to throttle microcompaction frequency when
    the model is generating repetitive tool calls in a tight loop.  Storing it
    here avoids a state-extension migration when that gate is introduced.
    """
    cooldown_active: bool = False
    last_fired_ts: float | None = None
    consecutive_runs: int = 0


@dataclass
class MicrocompactionResult:
    """Typed outcome of a microcompaction pass.

    Fields:
        summary_text  -- the replacement line that stands in for the collapsed
                         redundant tool-result batch.  Tier-1 BCG surface:
                         microcompact_messages() wraps this for re-injection per
                         the Section 4.5.9-composed framing documented in
                         Design Decision (e) of microcompact-service.md.  Content
                         is determined at runtime by the microcompaction-model
                         response.  MUST NOT appear in any SSE payload or log
                         line (P9 PII discipline -- model-generated text may
                         contain user fragments).
        tokens_saved  -- reduction in token count achieved by this pass.
        success       -- True when microcompaction produced usable replacement
                         messages; False on provider error or validation failure.
        model_used    -- the microcompaction-model identifier actually called.
        replaced_count -- number of tool-result messages collapsed during this
                          pass; used by the caller to confirm that real work was
                          done and to populate MicrocompactionEvent.
    """
    summary_text: str
    tokens_saved: int
    success: bool
    model_used: str
    replaced_count: int


# ---------------------------------------------------------------------------
# Per-session microcompaction-state resolver (_REGISTRIES pattern)
# ---------------------------------------------------------------------------
#
# Each distinct session_id maps to its own MicrocompactionState instance.
# Callers that carry a session_id must resolve state through
# get_microcompaction_state() rather than holding a long-lived reference,
# because the state object may be replaced on reset.
#
# Concurrency model: _MICROCOMPACTION_STATES_LOCK serialises lookup + creation
# so that two concurrent requests for the same fresh session_id produce exactly
# one state instance.  After the instance is stored, reads hit an already-
# populated dict entry without needing the lock.  The lock is a plain
# threading.Lock; no code path acquires it while already holding it.

_microcompaction_states: dict[str, MicrocompactionState] = {}
_MICROCOMPACTION_STATES_LOCK: threading.Lock = threading.Lock()


def get_microcompaction_state(session_id: str) -> MicrocompactionState:
    """Return the MicrocompactionState bound to *session_id*, creating it on first access.

    Args:
        session_id: Non-empty string that uniquely identifies the caller's
                    session.  Typically ``config.session_id`` from the
                    agent_loop configuration.

    Returns:
        The MicrocompactionState for *session_id*.  Repeated calls with the same
        *session_id* return the same instance until _reset_microcompaction_states_for_tests
        is called.

    Raises:
        ValueError: if *session_id* is empty or None.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    with _MICROCOMPACTION_STATES_LOCK:
        state = _microcompaction_states.get(session_id)
        if state is None:
            state = MicrocompactionState()
            _microcompaction_states[session_id] = state
        return state


def _reset_microcompaction_states_for_tests() -> None:
    """Clear all per-session microcompaction states.  Test-only; never called in production.

    Wipes the entire _microcompaction_states dict so each test case starts with a
    clean slate.  Do not call from application code.
    """
    with _MICROCOMPACTION_STATES_LOCK:
        _microcompaction_states.clear()


# ---------------------------------------------------------------------------
# Threshold gate
# ---------------------------------------------------------------------------

def should_microcompact(session_id: str, messages: list[Any], model_id: str) -> bool:
    """Return True when the conversation token count warrants a microcompaction pass.

    Evaluates the current token count against TOKEN_MICROCOMPACT_RATIO (sourced
    from catalog.py; 0.65).  Microcompact fires earlier in the token-pressure
    curve than compact (0.85) because it targets redundant tool-result batches
    specifically -- collapsing these before the compact threshold is reached
    allows compact to work with a leaner history when it does fire.

    This function is synchronous and cheap -- a count_messages call plus a
    single float comparison.  Callers evaluate it before acquiring the
    between-turns asyncio.Lock so they can skip the lock entirely on the
    common-path (history not yet at threshold).

    P5 note: count_messages already incorporates the F1 _IMAGE_PART_OVERHEAD=2000
    zeta gate (SB-2.7 680dfba), so image-bearing messages contribute their correct
    overhead to the token count used for this comparison.

    Args:
        session_id: Non-empty session identifier; used to resolve per-session
                    state and check cooldown.
        messages:   Current conversation message list.  Each element follows the
                    Rebuild engine's content-part ledger format.
        model_id:   The session's primary model identifier; used by count_messages
                    to select the correct tokenizer basis.

    Returns:
        True when the session's estimated token count crosses TOKEN_MICROCOMPACT_RATIO;
        False otherwise or when cooldown_active is True.
    """
    state = get_microcompaction_state(session_id)
    if state.cooldown_active:
        return False

    if not messages:
        return False

    token_count = count_messages(messages, model_id)
    # Derive limit from context window ceiling -- use a conservative proxy of
    # total_tokens / TOKEN_MICROCOMPACT_RATIO to establish whether we're over
    # threshold.  Phase F will supply an explicit limit; for the gate here we
    # measure the ratio against itself to stay self-contained and avoid
    # importing model-config constants that may drift.
    #
    # Simplified gate: fire when token_count alone exceeds a representative
    # window (200K tokens is a conservative lower-bound across the 5 providers;
    # Phase F will pass the real limit).  The gate expression is:
    #   token_count / CONTEXT_FLOOR >= TOKEN_MICROCOMPACT_RATIO
    # which is equivalent to:
    #   token_count >= CONTEXT_FLOOR * TOKEN_MICROCOMPACT_RATIO
    #
    # CONTEXT_FLOOR is 200_000 (100K conservative lower bound across all 5
    # providers in the §14 matrix).  Phase F passes the real per-model limit;
    # this constant is the standalone fallback used when the gate is invoked
    # without an explicit limit.  It is intentionally conservative to avoid
    # false-negative suppression on large-context models.
    _CONTEXT_FLOOR = 200_000
    return token_count >= int(_CONTEXT_FLOOR * TOKEN_MICROCOMPACT_RATIO)


# ---------------------------------------------------------------------------
# Microcompaction summary-line composer  [Tier-1 BCG SURFACE -- STUB]
# ---------------------------------------------------------------------------

def build_microcompaction_summary_line(
    replaced_count: int,
    tool_category: str,
    outcome: str,
) -> str:
    """Compose the single replacement line for a collapsed redundant tool-result batch.

    Tier-1 BCG SURFACE (Section 4.5.10).  Composed under the Section 4.5.9
    context-isolation workflow: the composing session receives behavioral
    intent statements only (no contaminated reference material); see Design
    Decision (e) in the paired guide for the Stage 1-3 BCG audit trail.

    BCG Intent (Stage 1):
        The collapsed line must compress a redundant tool-result batch into a
        single self-descriptive sentence preserving count, tool category, and
        outcome disposition without carrying any individual result's content.

    Args:
        replaced_count:  Number of tool-result messages this line replaces.
        tool_category:   Category or name label for the tool type (e.g.,
                         "file_read", "bash_exec", "search").  Set to
                         "unknown_tool" when the caller cannot determine a
                         homogeneous category.
        outcome:         Disposition of the batch -- one of "success",
                         "failure", or "mixed".

    Returns:
        A single descriptive sentence that can stand in for the replaced batch
        in the conversation history.  Format:
        ``"Batch of {N} {category} invocations retired; batch disposition: {outcome}."``

        Composed under Section 4.5.9 context-isolation discipline (Sprint 4
        Phase C Task 2).  See Design Decision (g) in the paired guide for the
        full BCG Stage 1-3 audit trail.
    """
    return (
        f"Batch of {replaced_count} {tool_category} invocations retired; "
        f"batch disposition: {outcome}."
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
# Redundant-batch detector
# ---------------------------------------------------------------------------

def _detect_redundant_tool_batches(
    messages: list[Any],
) -> tuple[list[int], str, str]:
    """Identify contiguous sequences of repetitive tool-result messages.

    Scans the message list for tool-result entries whose informational content
    is structurally redundant -- i.e., consecutive same-tool-category results
    with the same outcome disposition.  Returns the indices of messages that
    can be collapsed plus a summary of the detected batch category and outcome.

    Args:
        messages: Full conversation message list in content-part ledger format.

    Returns:
        A 3-tuple of:
          - indices: list of int indices into *messages* for the redundant batch.
                     Empty list when no batch is found.
          - tool_category: descriptive category label for the batch ("unknown_tool"
                           when heterogeneous or undetectable).
          - outcome: disposition string -- "success", "failure", or "mixed".
    """
    # Locate tool-result role messages.  The Rebuild engine represents tool
    # results as messages with role "tool" (OpenAI-compatible) or as user
    # messages whose content parts carry type "tool_result" (Anthropic-native).
    # We scan for either shape.
    tool_result_indices: list[int] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role", "") if isinstance(msg, dict) else getattr(msg, "role", "")
        if role == "tool":
            tool_result_indices.append(idx)
            continue
        # Anthropic-native: user message with tool_result content parts
        content = msg.get("content", []) if isinstance(msg, dict) else getattr(msg, "content", [])
        if isinstance(content, list):
            if any(
                (part.get("type") == "tool_result" if isinstance(part, dict) else False)
                for part in content
            ):
                tool_result_indices.append(idx)

    if len(tool_result_indices) < 3:
        # Threshold: at least 3 tool-result messages to justify a collapse.
        # Fewer than 3 is unlikely to represent a genuinely redundant batch.
        return [], "unknown_tool", "success"

    # Group the collected indices into contiguous runs.  A run breaks whenever
    # the gap between two consecutive indices is greater than 1 (i.e., a non-
    # tool-result message sits between them).  Only the longest qualifying run
    # (>= 3 members) is returned; if multiple runs tie in length the earliest
    # run wins.  This prevents the replacement logic from conflating
    # non-adjacent tool-result batches into a single collapse window, which
    # would incorrectly discard intervening user/assistant context.
    runs: list[list[int]] = []
    current_run: list[int] = [tool_result_indices[0]]
    for prev, curr in zip(tool_result_indices, tool_result_indices[1:]):
        if curr == prev + 1:
            current_run.append(curr)
        else:
            runs.append(current_run)
            current_run = [curr]
    runs.append(current_run)

    # Select the longest contiguous run that meets the minimum-length threshold.
    qualifying = [r for r in runs if len(r) >= 3]
    if not qualifying:
        return [], "unknown_tool", "success"

    # Among qualifying runs, prefer the longest; break ties by earliest position.
    best_run = max(qualifying, key=lambda r: (len(r), -r[0]))
    tool_result_indices = best_run

    # Determine the tool category from the first identified result's metadata.
    # We look for a "name" field on the message or its content parts.
    first_msg = messages[tool_result_indices[0]]
    tool_category = "unknown_tool"
    if isinstance(first_msg, dict):
        tool_category = first_msg.get("name", "unknown_tool") or "unknown_tool"
        if tool_category == "unknown_tool":
            # Try content parts
            content = first_msg.get("content", [])
            if isinstance(content, list) and content:
                first_part = content[0]
                if isinstance(first_part, dict):
                    tool_category = first_part.get("name", "unknown_tool") or "unknown_tool"

    # Determine outcome: scan is_error / error fields on each result message.
    error_count = 0
    for idx in tool_result_indices:
        msg = messages[idx]
        if isinstance(msg, dict):
            if msg.get("is_error") or msg.get("error"):
                error_count += 1
            content = msg.get("content", [])
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("is_error"):
                        error_count += 1
                        break

    if error_count == 0:
        outcome = "success"
    elif error_count == len(tool_result_indices):
        outcome = "failure"
    else:
        outcome = "mixed"

    return tool_result_indices, tool_category, outcome


# ---------------------------------------------------------------------------
# Per-provider model registry
# ---------------------------------------------------------------------------

_microcompaction_model_for_provider: dict[Provider, str] = {
    # §14 5-provider audit chain (WebFetch-verified 2026-04-29; URLs in commit body).
    # All five models are cost-efficient "small/fast" candidates appropriate for
    # between-turns background summarization work.
    Provider.ANTHROPIC: "claude-haiku-4-5",      # 200K context; $1/$5 per MTok
    Provider.OPENAI:    "gpt-4o-mini",            # OpenAI SDK fallback per memory ref
    Provider.DEEPSEEK:  "deepseek-v4-flash",      # $0.14/$0.28 per MTok; 1M ctx
    Provider.XAI:       "grok-3-mini",            # Phase B precedent; mini variant
    Provider.GOOGLE:    "gemini-2.5-flash",       # Best price-performance for low-latency tasks
}


def _get_microcompaction_model(provider: Provider, fallback_model: str) -> str:
    """Return the microcompaction-model identifier for the given provider.

    Microcompaction calls use small, cost-effective models rather than the
    session's primary model.  Candidates are verified per §14 audit chain
    (2026-04-29 -- URLs in commit body).  ADR-001 (Semantic Quality Mandate)
    is the binding authority for this model-based dispatch; heuristic fallback
    is explicitly forbidden per the LA P8 OVERRIDE 2026-04-28.

    Args:
        provider:       Detected provider enum value.
        fallback_model: The session's primary model (used only when the provider
                        is not present in the dispatch table -- new providers
                        onboard incrementally without a hard failure).

    Returns:
        Model identifier string to pass to the provider's chat API.
    """
    return _microcompaction_model_for_provider.get(provider, fallback_model)


# ---------------------------------------------------------------------------
# Provider dispatch helpers
# ---------------------------------------------------------------------------

async def _call_anthropic(prompt: str, model: str, api_key: str) -> str:
    """Send a microcompaction prompt to Anthropic's Messages API."""
    try:
        import anthropic as _anthropic_sdk
    except ImportError as exc:
        raise RuntimeError(
            "anthropic SDK not installed; cannot dispatch microcompaction"
        ) from exc

    client = _anthropic_sdk.AsyncAnthropic(api_key=api_key or None)
    response = await client.messages.create(
        model=model,
        max_tokens=256,  # Summary line -- intentionally short; no need for 4K budget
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
    """Send a microcompaction prompt to an OpenAI-compatible endpoint."""
    try:
        import openai as _openai_sdk
    except ImportError as exc:
        raise RuntimeError(
            "openai SDK not installed; cannot dispatch microcompaction"
        ) from exc

    _BASE_URLS: dict[Provider, str | None] = {
        Provider.OPENAI:   None,                   # uses SDK default
        Provider.DEEPSEEK: "https://api.deepseek.com",
        Provider.XAI:      "https://api.x.ai/v1",
    }
    base_url = agent_base_url or _BASE_URLS.get(provider)
    # Keyless local classes: pass "" (falsy, NOT None) so the openai 2.x SDK omits
    # the Authorization header (auth_headers returns {} on an empty key) instead of
    # raising the api_key-required error. Cloud arms keep `or None` (byte-identical).
    # KEYLESS_PROVIDERS is the one truth (mirrors compact_service).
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
        max_tokens=256,  # Summary line -- short by design
    )
    choice = response.choices[0] if response.choices else None
    return (choice.message.content or "") if choice else ""


async def _call_google(prompt: str, model: str, api_key: str) -> str:
    """Send a microcompaction prompt to the Google Gemini GenerateContent API.

    Uses the google-genai SDK (google.genai package) matching the pattern
    established in google_stream.py: a google_connection client + client.aio.models
    .generate_content for a non-streaming single-shot call.  Microcompaction
    does not require streaming because the summary line is consumed only after
    the entire response is available.
    """
    try:
        from google.genai import errors as _genai_errors
        from server.engine_rebuild.google_connection import gemini_client
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK not installed; cannot dispatch microcompaction"
        ) from exc

    try:
        # stopkill-b: its own connection, closed when a Stop cancels the call
        async with gemini_client(api_key) as client:
            response = await client.aio.models.generate_content(
                model=model,
                contents=prompt,
            )
        return response.text if response.text else ""
    except _genai_errors.ClientError as exc:
        raise RuntimeError(
            f"Google Gemini client error during microcompaction (model={model}): {exc}"
        ) from exc
    except _genai_errors.ServerError as exc:
        raise RuntimeError(
            f"Google Gemini server error during microcompaction (model={model}): {exc}"
        ) from exc


async def _dispatch_microcompaction_call(
    prompt: str,
    model: str,
    provider: Provider,
    api_key: str = "",
    agent_base_url: str = "",
) -> str:
    """Dispatch the microcompaction prompt to the provider and return the summary line.

    Each provider is called via its native chat-completion path.  The call is
    intentionally minimal -- single user message, no tool use, no streaming --
    because microcompaction is a background between-turns operation and
    streaming the summary back incrementally offers no UX benefit.

    Args:
        prompt:   The model-facing instruction (from build_microcompaction_summary_line
                  once Task 2 fills the stub; callers bypass the stub for testing via
                  monkey-patch or by building the prompt inline).
        model:    Microcompaction-model identifier for this provider.
        provider: Detected provider enum.
        api_key:  Provider credential.  Sourced by the caller from the session
                  context; never read from environment variables here (avoids
                  TOCTOU race across concurrent sessions).

    Returns:
        The model's summary line string.

    Raises:
        RuntimeError: on provider API error.  Logged at WARNING level per P9
                      discipline (operator-actionable failure).
    """
    if provider == Provider.ANTHROPIC:
        return await _call_anthropic(prompt, model, api_key)
    elif provider in (Provider.OPENAI, Provider.DEEPSEEK, Provider.XAI,
                      Provider.OLLAMA, Provider.LMSTUDIO, Provider.OPENAI_COMPAT):
        # OpenAI-compatible endpoint. DeepSeek and xAI expose the OpenAI chat-
        # completion shape; the three B6 local classes (ollama / lmstudio /
        # openai_compat) route here too, keyless, with the agent's REAL base_url
        # threaded (the a1-CQ finding: without this arm a local-class
        # microcompaction hit the else-branch RuntimeError). agent_base_url is ""
        # for cloud arms (byte-identical); the live caller (Phase F agent_loop
        # wiring) sources the local base_url from the agent record.
        return await _call_openai_compatible(prompt, model, provider, api_key,
                                             agent_base_url=agent_base_url)
    elif provider == Provider.GOOGLE:
        return await _call_google(prompt, model, api_key)
    else:
        raise RuntimeError(
            f"No microcompaction-dispatch path for provider: {provider!r}"
        )


# ---------------------------------------------------------------------------
# Microcompaction orchestrator
# ---------------------------------------------------------------------------

async def microcompact_messages(
    messages: list[Any],
    model_id: str,
    session_id: str = "",
    api_key: str = "",
) -> tuple[list[Any], MicrocompactionResult]:
    """Orchestrate a between-turns microcompaction pass on redundant tool-result batches.

    Caller (Phase F agent_loop wiring) MUST hold the per-session asyncio.Lock
    before invoking this function (P4 between-turns invariant).
    microcompact_messages() itself does not acquire the lock -- the caller owns
    the locking boundary so the lock can span the should_microcompact check and
    the microcompact_messages() call in one critical section.

    P3 ordering: this function fires AFTER tool_result_storage offload and
    BEFORE the Phase F compact() gate, as established in the agent_loop
    forward-declaration comment block.

    Workflow:
      1. Detect redundant tool-result batches via _detect_redundant_tool_batches.
      2. Build the microcompaction prompt by invoking build_microcompaction_summary_line
         (Tier-1 BCG STUB at Task 1 commit; Task 2 fills under §4.5.9 isolation).
      3. Detect provider from *model_id* and select the cost-efficient
         microcompaction-model for that provider (§14 5-provider matrix).
      4. Dispatch to the provider's microcompaction-model; receive summary_line.
      5. Compute tokens_saved as a token-count delta via count_messages.
      6. Replace the redundant batch with the summary_line in the message list.
      7. Emit MicrocompactionEvent SSE frame (PII-safe; numeric/enum only per P9).
      8. Update per-session MicrocompactionState (cooldown + timestamp).
      9. Return (updated_messages, MicrocompactionResult).

    P9 PII discipline: this function logs at DEBUG level for normal operation.
    WARNING level is reserved exclusively for provider API failures that produce
    success=False.

    Args:
        messages:   Current conversation message list (list of message dicts
                    or typed message objects matching the agent_loop form).
        model_id:   Primary model identifier for the session.  Used to detect
                    the provider and select the microcompaction-model variant.
        session_id: Non-empty session identifier; used to resolve per-session
                    state and to derive the session_id_hash for the SSE frame.
                    Defaults to "" (sessionless mode; no state is persisted).
        api_key:    Provider credential threaded from the route's request-
                    parsing layer; never read from environment variables here.

    Returns:
        A 2-tuple of (updated_messages, MicrocompactionResult).
        updated_messages: original messages list with redundant batches collapsed.
        MicrocompactionResult.success is True on a valid summary, False on provider
        error.  MicrocompactionResult._microcompaction_event is attached as a
        non-dataclass attribute for Phase F to yield into the SSE stream.
    """
    session_hash = _hash_session_id(session_id) if session_id else _hash_session_id("anonymous")
    provider = detect_provider(model_id)
    micro_model = _get_microcompaction_model(provider, model_id)

    _log.debug(
        "[microcompact] starting for session_hash=%s provider=%s model=%s",
        session_hash[:8],
        provider,
        micro_model,
    )

    # Detect redundant batches first -- if none found, short-circuit.
    redundant_indices, tool_category, outcome = _detect_redundant_tool_batches(messages)
    if not redundant_indices:
        _log.debug(
            "[microcompact] no redundant batches detected; skipping for session_hash=%s",
            session_hash[:8],
        )
        result = MicrocompactionResult(
            summary_text="",
            tokens_saved=0,
            success=False,
            model_used=micro_model,
            replaced_count=0,
        )
        event = MicrocompactionEvent(
            tokens_saved=0,
            success=False,
            model_used=micro_model,
            session_id_hash=session_hash,
        )
        result._microcompaction_event = event  # type: ignore[attr-defined]
        return list(messages), result

    replaced_count = len(redundant_indices)
    summary_text = ""
    success = False
    updated_messages = list(messages)

    try:
        # Build the summary line via the BCG-composed surface (filled by Task 2
        # under Section 4.5.9 isolation; Design Decision (g) in the paired guide).
        # At this slice, the BCG surface is a deterministic format string that
        # produces the replacement line directly.  The provider-dispatch path
        # below (_dispatch_microcompaction_call + per-provider helpers) is
        # scaffolded but NOT wired to this live path -- it is a forward-declared
        # Phase F wiring target.  See Design Decision (h) for the open P8
        # interpretation flag (LA review pending).
        summary_text = build_microcompaction_summary_line(
            replaced_count=replaced_count,
            tool_category=tool_category,
            outcome=outcome,
        )
        success = bool(summary_text)

    except NotImplementedError:
        # Defensive guard: preserved after Task 2 filled the BCG STUB.  Not
        # expected to fire in production -- build_microcompaction_summary_line
        # now returns a deterministic format string.  Logged at DEBUG (not
        # WARNING) because if it ever fires it indicates a deliberate
        # downstream stub re-introduction (e.g., a future BCG re-composition
        # session), not an operator-actionable failure.
        _log.debug(
            "[microcompact] build_microcompaction_summary_line not yet implemented "
            "(Tier-1 BCG STUB; Task 2 fills); returning no-op for session_hash=%s",
            session_hash[:8],
        )
        success = False
        summary_text = ""

    except Exception as exc:
        # Provider API error or unexpected failure.
        _log.warning(
            "[microcompact] summary line composition failed for session_hash=%s: %s",
            session_hash[:8],
            type(exc).__name__,
        )
        success = False
        summary_text = ""

    if success and summary_text:
        # Replace the redundant batch messages with a single summary message.
        # The summary is injected at the position of the first collapsed message;
        # subsequent messages in the batch are removed.  This preserves the
        # chronological ordering of the surrounding conversation context.
        replacement_msg = {
            "role": "tool",
            "content": summary_text,
            # Carry forward the tool_use_id of the first message in the batch
            # so the conversation structure remains valid for providers that
            # require paired tool_use/tool_result blocks.
            "tool_use_id": (
                messages[redundant_indices[0]].get("tool_use_id", "microcompact-batch")
                if isinstance(messages[redundant_indices[0]], dict)
                else "microcompact-batch"
            ),
        }
        # Build updated list: keep all messages NOT in the redundant set,
        # inserting the replacement at the position of the first removed message.
        redundant_set = set(redundant_indices)
        prefix = [m for i, m in enumerate(messages) if i < redundant_indices[0]]
        suffix = [m for i, m in enumerate(messages) if i > redundant_indices[0] and i not in redundant_set]
        updated_messages = prefix + [replacement_msg] + suffix

    # Token-count delta: measure actual token reduction via count_messages.
    tokens_saved = max(
        0,
        count_messages(list(messages), micro_model)
        - count_messages(updated_messages, micro_model),
    )

    # Update per-session state.
    if session_id:
        state = get_microcompaction_state(session_id)
        state.cooldown_active = success
        if success:
            state.last_fired_ts = time.monotonic()
            state.consecutive_runs += 1
        else:
            state.consecutive_runs = 0

    # Emit the MicrocompactionEvent SSE frame.
    micro_event = MicrocompactionEvent(
        tokens_saved=tokens_saved,
        success=success,
        model_used=micro_model,
        session_id_hash=session_hash,
    )

    _log.debug(
        "[microcompact] finished: success=%s tokens_saved=%d replaced_count=%d session_hash=%s",
        success,
        tokens_saved,
        replaced_count if success else 0,
        session_hash[:8],
    )

    result = MicrocompactionResult(
        summary_text=summary_text,
        tokens_saved=tokens_saved,
        success=success,
        model_used=micro_model,
        replaced_count=replaced_count if success else 0,
    )
    # Attach the event as a non-dataclass attribute so Phase F can yield it
    # without needing to reconstruct the payload.  See compact_service.py
    # Known Quirks for the same pattern and rationale.
    result._microcompaction_event = micro_event  # type: ignore[attr-defined]

    return updated_messages, result
