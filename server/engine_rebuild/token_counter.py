"""
Rebuild Prompt Engine -- Token Counter
=======================================
Thread-safe token counting with per-provider offline tokenizer dispatch
(5-provider matrix: Anthropic, OpenAI, DeepSeek, xAI, Google) and a
character-ratio heuristic fallback when no tokenizer is available.

Four layers:
  1. Provider-aware tokenizer dispatch -- delegates to tokenizers/ subpackage
     (replaces the old encoding-name string dispatch introduced in F3)
  2. Counting functions -- exact (per-provider offline tokenizer) with
     heuristic fallback
  3. Authoritative resolution -- 2-tier fallback chain for Anthropic models
     (Tier-1: server-side count_tokens API; Tier-2: offline cl100k_base)
  4. Threshold helpers -- compare token counts against catalog ratios
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

_log = logging.getLogger(__name__)

from server.engine_rebuild.catalog import (
    TOKEN_COMPACT_RATIO,
    TOKEN_CRITICAL_RATIO,
    TOKEN_WARNING_RATIO,
    get_context_window,
)
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.api_client import (
    TokenCountUnavailable,
    request_token_count,
)
from server.engine_rebuild.tokenizers import tokenizer_for

# ---------------------------------------------------------------------------
# Backward-compat flag: indicates whether any offline tokenizer is available.
# Prior to F3 this reflected tiktoken availability directly; post-F3 the
# tokenizers/ subpackage manages per-provider availability internally.
# External test code that inspects tc._TIKTOKEN_AVAILABLE continues to work.
# ---------------------------------------------------------------------------

try:
    import tiktoken as _tiktoken_probe
    _TIKTOKEN_AVAILABLE: bool = True
    del _tiktoken_probe
except ImportError:
    _TIKTOKEN_AVAILABLE: bool = False

# ---------------------------------------------------------------------------
# Provider-aware encoder accessor (Form A -- thin token_counter)
# ---------------------------------------------------------------------------
# The per-provider branching that previously lived in _resolve_encoding_name /
# _get_encoder / _build_encoder has been migrated to the tokenizers/ subpackage
# (Sprint 1M F3).  token_counter.py now delegates all encoder selection to
# tokenizer_for(detect_provider(model)) and focuses on the message-walking,
# content-part aggregation, and threshold logic.

def _get_encoder_for_model(model: str) -> Any | None:
    """Return the per-provider TokenEncoder for *model*, or None on failure.

    Delegates to tokenizer_for(detect_provider(model)).  The TokenEncoder
    object's .count(text) method replaces the old tiktoken encoder's
    .encode(text) call.  Returns None only when the tokenizer itself raises
    unexpectedly -- the caller falls through to the heuristic.

    The typed-except pattern from SB-3.49 is preserved here: KeyError /
    ValueError at the encoder level are handled inside the tokenizer modules;
    this layer catches broad Exception only as a containment gate.
    """
    try:
        provider = detect_provider(model)
        return tokenizer_for(provider)
    except (KeyError, ValueError) as exc:
        _log.warning(
            "_get_encoder_for_model: provider resolution failed for model '%s': %s",
            model,
            exc,
        )
        return None
    except Exception as exc:  # noqa: BLE001 -- containment gate (SB-3.49)
        _log.warning(
            "_get_encoder_for_model: unexpected error resolving tokenizer for "
            "model '%s': %s",
            model,
            exc,
            exc_info=True,
        )
        return None


# ---------------------------------------------------------------------------
# File-type token density table (SB-3.40)
# ---------------------------------------------------------------------------

# Bytes-per-token rates keyed by canonical file type name.
# These rates apply ONLY to the heuristic fallback path (_heuristic_count).
# tiktoken-encoded paths produce exact counts and are unaffected.
#
# Derivation: structured data formats (JSON family) have high token density
# because their syntax characters ({, }, [, ], :, ",) are each typically a
# distinct token, doubling the tokens-per-byte ratio relative to natural
# prose.  The rate of 2 bytes/token for JSON is grounded in empirical
# observation across real-world payloads where tiktoken produces roughly
# half as many characters per token as plain prose.  All other content
# defaults to the standard prose ratio of 4 bytes/token.
#
# Extension points: additional file types (e.g. CSV, XML, HTML) may be
# added here as empirical evidence accumulates.  Do NOT add a rate without
# a documented justification -- undocumented rates are worse than the
# default because they create silent, unverifiable drift.
_BYTES_PER_TOKEN_BY_FILETYPE: dict[str, int] = {
    # JSON family -- dense structural syntax roughly halves the byte/token ratio.
    "json": 2,
    "jsonl": 2,
    "jsonc": 2,
}

_DEFAULT_BYTES_PER_TOKEN: int = 4


def bytes_per_token_for_filetype(filetype: str) -> int:
    """Return the heuristic bytes-per-token rate for a given file type.

    The returned rate is used only by the character-ratio heuristic fallback
    path.  tiktoken-encoded counting is exact and does not consult this table.

    Parameters
    ----------
    filetype:
        Canonical file type name (e.g. ``"json"``, ``"markdown"``).  Case is
        folded to lowercase before lookup.  Unknown types return the default
        rate of 4 bytes/token.

    Returns
    -------
    int
        Bytes-per-token ratio for the heuristic estimator.  Lower values
        produce higher estimated token counts for the same number of characters,
        reflecting content with dense structural syntax.
    """
    return _BYTES_PER_TOKEN_BY_FILETYPE.get(filetype.lower(), _DEFAULT_BYTES_PER_TOKEN)


# ---------------------------------------------------------------------------
# Heuristic fallback
# ---------------------------------------------------------------------------

def _heuristic_count(text: str, bytes_per_token: int = _DEFAULT_BYTES_PER_TOKEN) -> int:
    """Rough token estimate using a configurable bytes-per-token ratio.

    Parameters
    ----------
    text:
        The text to estimate.
    bytes_per_token:
        Ratio used for the estimate.  Defaults to 4 (general prose).  Pass
        ``bytes_per_token_for_filetype(ft)`` to apply a file-type-specific
        rate when the caller knows the content's file type.

    Returns
    -------
    int
        Estimated token count, minimum 1 for any non-empty input.
    """
    return int(max(1, len(text) // bytes_per_token))


# ---------------------------------------------------------------------------
# Public counting API
# ---------------------------------------------------------------------------

# Per-message overhead tokens (role marker, separators, formatting).
_MESSAGE_OVERHEAD: int = 4

# Fixed overhead estimates for non-text content parts.
# Sprint-4 dependency: Sprint 4 token-budget phases B/C/D/E dispatch is BLOCKED
# until this value is correct. Defect zeta (Systemic #1): 20x undercount on
# vision-heavy turns causes compaction thresholds to fire too late.
_IMAGE_PART_OVERHEAD: int = 2000
# _TOOL_USE_PART_OVERHEAD removed: tool_use cost is length-derived from
# name + json.dumps(input), not a fixed integer. See _count_content_parts().
_DEFAULT_PART_OVERHEAD: int = 20


def count_text(
    text: str,
    model: str = "claude-sonnet-4-6",
    *,
    filetype: str | None = None,
) -> int:
    """Count tokens in a plain text string.

    Returns 0 for empty/whitespace-only strings.  Uses tiktoken when
    available and the model is recognized; otherwise falls back to the
    character-ratio heuristic.

    Parameters
    ----------
    text:
        The plain text to count.
    model:
        Model identifier used for tiktoken encoder selection.
    filetype:
        Optional file-type hint (e.g. ``"json"``, ``"markdown"``).  When
        provided, the heuristic fallback uses a content-type-specific
        bytes-per-token rate via :func:`bytes_per_token_for_filetype`.
        This parameter has NO effect when tiktoken is available and the
        model is recognized -- exact encoding is used regardless.  Callers
        that know their content's file type should pass it to improve
        heuristic accuracy; callers without that knowledge can omit it
        (defaults to the universal 4 bytes/token rate).
    """
    if not text or not text.strip():
        return 0

    encoder = _get_encoder_for_model(model)
    if encoder is not None:
        return encoder.count(text)

    rate = (
        bytes_per_token_for_filetype(filetype)
        if filetype is not None
        else _DEFAULT_BYTES_PER_TOKEN
    )
    return _heuristic_count(text, rate)


def count_messages(messages: list[dict[str, Any]], model: str) -> int:
    """Count tokens across a list of message dicts.

    Each message should have ``role`` (str) and ``content`` (str or list).
    Token count includes per-message overhead for role markers and
    formatting separators.

    For multi-part content (list of typed objects), text parts are
    concatenated and counted together.  Non-text parts contribute a
    fixed overhead estimate based on their type.
    """
    if not messages:
        return 0

    total = 0
    for msg in messages:
        total += _MESSAGE_OVERHEAD
        content = msg.get("content", "")
        if isinstance(content, str):
            total += count_text(content, model)
        elif isinstance(content, list):
            total += _count_content_parts(content, model)
        # role field itself is minimal -- already covered by overhead
    return total


def _count_content_parts(parts: list[Any], model: str) -> int:
    """Sum tokens across a multi-part content array."""
    text_chunks: list[str] = []
    non_text_tokens = 0

    for part in parts:
        if not isinstance(part, dict):
            continue
        part_type = part.get("type", "")
        if part_type == "text":
            text_chunks.append(part.get("text", ""))
        elif part_type in ("image", "image_url"):
            non_text_tokens += _IMAGE_PART_OVERHEAD
        elif part_type == "tool_use":
            # Length-derived cost: serialize name + input as text so the tokenizer
            # counts them accurately instead of using a fixed integer.
            tool_text = part.get("name", "")
            tool_input = part.get("input") or {}
            if not isinstance(tool_input, str):
                tool_input = json.dumps(tool_input)
            text_chunks.append(tool_text + " " + tool_input)
        elif part_type == "tool_result":
            # Content already carries the token cost; add it to text chunks.
            inner = part.get("content") or ""
            if isinstance(inner, str) and inner:
                text_chunks.append(inner)
        elif part_type == "thinking":
            # Anthropic extended-reasoning response block.  The "thinking" field
            # holds the model's visible reasoning text as a plain string.  A
            # "signature" field also exists (an encrypted continuation token) but
            # is a compact opaque blob that contributes negligible tokens.
            # Schema confirmed: platform.claude.com/docs/en/api/messages (2026-04-24).
            # isinstance guard: malformed or future-schema payloads may carry a
            # non-str value; skip silently rather than raising TypeError downstream.
            reasoning_text = part.get("thinking", "")
            if reasoning_text and isinstance(reasoning_text, str):
                text_chunks.append(reasoning_text)
        elif part_type == "redacted_thinking":
            # Anthropic extended-reasoning block where the actual reasoning is
            # replaced by an encrypted opaque blob in the "data" field.  The
            # content is not human-readable, but the blob still occupies real
            # token budget when the block is passed back in multi-turn context.
            # Since the data value is opaque (encrypted), its character length
            # provides a reasonable proxy for encoded size -- we route through
            # the heuristic rather than tiktoken because the blob is not natural-
            # language text and would tokenize differently.
            # Schema confirmed: platform.claude.com/docs/en/api/messages (2026-04-24).
            # isinstance guard: malformed or future-schema payloads may carry a
            # non-str value; skip silently rather than raising TypeError in
            # _heuristic_count which expects a str argument.
            blob = part.get("data", "")
            if blob and isinstance(blob, str):
                non_text_tokens += _heuristic_count(blob)
        else:
            non_text_tokens += _DEFAULT_PART_OVERHEAD

    combined = "\n".join(text_chunks)
    return count_text(combined, model) + non_text_tokens


# ---------------------------------------------------------------------------
# Authoritative resolution: 2-tier fallback chain
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TokenCountResult:
    """Typed result from :func:`resolve_token_count`.

    Attributes
    ----------
    count:
        Token count as a non-negative integer.
    source:
        Which tier produced the count:
        - ``"api"``     -- Anthropic ``POST /v1/messages/count_tokens`` (authoritative)
        - ``"offline"`` -- offline ``cl100k_base`` / heuristic path (Tier-2 fallback)
    """

    count: int
    source: str


async def resolve_token_count(
    *,
    messages: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    model: str,
    system_text: str = "",
    tools: list[dict[str, Any]] | None = None,
    api_key: str = "",
) -> TokenCountResult:
    """Resolve an authoritative token count through the 2-tier fallback chain.

    Tier-1 (primary): Anthropic ``POST /v1/messages/count_tokens`` -- the
    server-side tokenizer that matches billing.  Attempted only when:
    - The model belongs to the Anthropic provider family.
    - ``api_key`` is non-empty.

    Tier-2 (fallback): offline ``cl100k_base`` count via :func:`count_messages`.
    Always available; used when Tier-1 is skipped or fails.

    The function NEVER propagates exceptions to the caller.  Any failure in
    Tier-1 is caught and falls through to Tier-2 within the same invocation
    envelope.  The ``source`` tag on the returned :class:`TokenCountResult`
    indicates which tier produced the count.

    Parameters
    ----------
    messages:
        Conversation history as a list or tuple of message dicts (``role`` +
        ``content``).
    model:
        Model identifier used for provider detection and offline encoding.
    system_text:
        Optional system prompt text forwarded to the Anthropic API so the
        returned count reflects the full context the model would see.
    tools:
        Optional tool definition list forwarded to the API for accurate
        tool-schema overhead accounting.
    api_key:
        Provider credential.  An empty string disables Tier-1.

    Returns
    -------
    TokenCountResult
        Always returns a valid result.  ``count`` is a non-negative integer;
        ``source`` is ``"api"`` or ``"offline"``.
    """
    msg_list = list(messages)

    # Tier-1: Anthropic server-side count
    if api_key and detect_provider(model) == Provider.ANTHROPIC:
        try:
            api_count = await request_token_count(
                api_key=api_key,
                model=model,
                messages=msg_list,
                system_text=system_text,
                tools=tools or [],
            )
            return TokenCountResult(count=api_count, source="api")
        except TokenCountUnavailable as exc:
            _log.warning(
                "resolve_token_count: Tier-1 API path failed for model '%s', "
                "falling back to offline count: %s",
                model,
                exc,
            )
        except Exception as exc:  # noqa: BLE001 -- containment gate; see docstring
            _log.warning(
                "resolve_token_count: unexpected error on Tier-1 path for "
                "model '%s' (%.80s), falling back to offline count",
                model,
                exc,
                exc_info=True,
            )

    # Tier-2: offline cl100k_base / heuristic
    offline_count = count_messages(msg_list, model)
    return TokenCountResult(count=offline_count, source="offline")


# ---------------------------------------------------------------------------
# Context limit delegation
# ---------------------------------------------------------------------------

def get_context_limit(model: str) -> int:
    """Return the context window size for *model* (delegates to catalog)."""
    return get_context_window(model)


# ---------------------------------------------------------------------------
# Threshold helpers
# ---------------------------------------------------------------------------

def is_over_warning(token_count: int, model: str) -> bool:
    """True when *token_count* reaches or exceeds the warning threshold."""
    return token_count >= get_context_window(model) * TOKEN_WARNING_RATIO


def is_over_compact(token_count: int, model: str) -> bool:
    """True when *token_count* reaches or exceeds the compaction threshold."""
    return token_count >= get_context_window(model) * TOKEN_COMPACT_RATIO


def is_over_critical(token_count: int, model: str) -> bool:
    """True when *token_count* reaches or exceeds the critical threshold."""
    return token_count >= get_context_window(model) * TOKEN_CRITICAL_RATIO
