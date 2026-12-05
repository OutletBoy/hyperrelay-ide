"""
Rebuild Engine -- Per-Provider Prompt-Cache Usage Mappings
==========================================================
One reader per provider surface, each mapping THAT provider's documented usage
fields onto the provider-generic ``CacheTokensUsed`` event.  Field names come
from each provider's CURRENT official docs, re-verified 2026-07-28 and recorded
in the CLAUDE.md Sec 14 prompt-caching axis table.

WHY THIS IS NOT A "UNIVERSAL HANDLER".  The multi-provider audit skill forbids a
universal layer that quietly downgrades some providers while others get a native
path (its anti-pattern 3).  Nothing here does that: every function below names
ITS OWN provider's fields explicitly and declares them on the event's
``source_fields``, so a reviewer can audit any mapping against the Sec 14 table
without reading the bridge.  What is shared is arithmetic and the honest-gap
rule, not a guess about what an un-audited provider probably reports.

Anthropic is deliberately ABSENT.  Its reader stays in ``anthropic_stream``
because it reads SDK attributes off a typed usage object rather than a JSON dict,
and because it is the only provider whose ``input_tokens`` is already the
uncached remainder -- see the asymmetry note below.

THE ASYMMETRY, STATED WHERE IT COULD BE GOT WRONG
-------------------------------------------------
``uncached_input_tokens`` means "input tokens charged at full price".  Providers
do not report it the same way, and the difference is invisible until a cost
number is wrong:

* **Anthropic** -- ``input_tokens`` is ALREADY the post-breakpoint remainder
  (its docs give ``total = cache_read + cache_creation + input_tokens``).  Read
  directly.  Handled in ``anthropic_stream``, not here.
* **Every OpenAI-compatible surface, and both Google surfaces** -- the prompt
  total INCLUDES the cached tokens, so the uncached remainder is
  ``total - cached``.  Reading the total directly would double-count the cached
  half, overstating cost on exactly the requests where caching worked best.
* **DeepSeek** -- reports the uncached count DIRECTLY as
  ``prompt_cache_miss_tokens``.  No subtraction, and no other provider's rule.

THE ONE BAN, RESTATED WHERE IT COULD BE VIOLATED
------------------------------------------------
A provider that reports NO cache fields gets NO event -- never a fabricated pair
of zeros.  Real zeros are the floor self-check's entire signature (Anthropic
documents that a sub-floor request "will be processed without caching, and no
error is returned ... if both ``cache_creation_input_tokens`` and
``cache_read_input_tokens`` are 0, the prompt was not cached").  Inventing zeros
for a provider that simply never reports would make a silent capability gap
indistinguishable from a silently-declined cache.

DeepSeek's ``prompt_cache_miss_tokens`` is the specific trap: it is a MISS count,
not a WRITE count.  It maps to ``uncached_input_tokens``.  Mapping it onto
``cache_written_tokens`` would fabricate a write receipt DeepSeek never issued
and would suppress the floor self-check for that provider.
"""

from __future__ import annotations

from typing import Any

from server.engine_rebuild.stream_events import CacheTokensUsed


# ---------------------------------------------------------------------------
# Documented field names, one constant set per provider surface
# ---------------------------------------------------------------------------
# Kept as named constants rather than inline literals so the Sec 14 table and the
# code can be diffed against each other by grep at audit time.

# OpenAI Chat Completions
_OPENAI_CHAT_DETAILS = "prompt_tokens_details"
_OPENAI_CHAT_TOTAL = "prompt_tokens"
_OPENAI_CACHED = "cached_tokens"
# Present only on GPT-5.6 and later model families; absent elsewhere, which the
# reader treats as "no write reported" rather than as zero written.
_OPENAI_CACHE_WRITE = "cache_write_tokens"

# OpenAI Responses -- same concepts, DIFFERENT container and total field
_RESPONSES_DETAILS = "input_tokens_details"
_RESPONSES_TOTAL = "input_tokens"

# xAI -- OpenAI-compatible read path; xAI documents NO write field
_XAI_DETAILS = "prompt_tokens_details"
_XAI_TOTAL = "prompt_tokens"

# DeepSeek -- flat fields, and the only provider reporting uncached directly
_DEEPSEEK_HIT = "prompt_cache_hit_tokens"
_DEEPSEEK_MISS = "prompt_cache_miss_tokens"

# Google AI Studio -- SDK attribute names, confirmed at source against the
# installed google-genai ``GenerateContentResponseUsageMetadata`` model fields
_GOOGLE_CACHED_ATTR = "cached_content_token_count"
_GOOGLE_TOTAL_ATTR = "prompt_token_count"

# Vertex -- the SAME concepts in REST camelCase.  Deliberately its own constants:
# the two Google surfaces genuinely disagree on casing, and folding them onto one
# name would make whichever surface lost the coin-toss silently report nothing.
_VERTEX_CACHED = "cachedContentTokenCount"
_VERTEX_TOTAL = "promptTokenCount"


# ---------------------------------------------------------------------------
# Shared arithmetic
# ---------------------------------------------------------------------------

def _coerce_int(value: Any) -> int | None:
    """A non-negative int, or None when the provider reported nothing usable.

    Bools are rejected explicitly: ``isinstance(True, int)`` is True in Python,
    and a stray boolean flowing into a token count would read as 1 token.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    return value


def _uncached_remainder(total: Any, cached: int) -> int:
    """``total - cached``, clamped at zero.

    Clamped because a provider reporting a cached count above its own total --
    a rolling-total race, or a semantics change we have not audited yet -- must
    not put a negative cost fact into the telemetry record.  Zero is the honest
    floor: it says "nothing was charged at full price", which is the correct
    reading of a fully-cached prefix.
    """
    resolved_total = _coerce_int(total)
    if resolved_total is None:
        return 0
    return max(0, resolved_total - cached)


def _nested_details(usage: Any, details_key: str) -> dict[str, Any] | None:
    if not isinstance(usage, dict):
        return None
    details = usage.get(details_key)
    if not isinstance(details, dict):
        return None
    return details


def _from_details_container(
    usage: Any,
    *,
    details_key: str,
    total_key: str,
    fallback_total_key: str | None = None,
    write_field: str | None = None,
) -> CacheTokensUsed | None:
    """Map an OpenAI-shaped ``usage`` block onto the typed event.

    Shared by the three OpenAI-compatible surfaces, each of which passes its own
    documented key names.  Returns None when the provider reported neither a
    cached count nor a write count -- the honest gap.
    """
    details = _nested_details(usage, details_key)
    if details is None:
        return None

    cached = _coerce_int(details.get(_OPENAI_CACHED))
    written = _coerce_int(details.get(write_field)) if write_field else None
    if cached is None and written is None:
        return None

    total = usage.get(total_key)
    if total is None and fallback_total_key is not None:
        total = usage.get(fallback_total_key)

    source_fields = [f"{details_key}.{_OPENAI_CACHED}"]
    if written is not None and write_field is not None:
        source_fields.append(f"{details_key}.{write_field}")

    return CacheTokensUsed(
        cache_written_tokens=written or 0,
        cache_read_tokens=cached or 0,
        uncached_input_tokens=_uncached_remainder(total, cached or 0),
        source_fields=tuple(source_fields),
    )


# ---------------------------------------------------------------------------
# Per-provider readers
# ---------------------------------------------------------------------------

def read_openai_chat_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """OpenAI Chat Completions: ``usage.prompt_tokens_details.cached_tokens``.

    ``cache_write_tokens`` in the same container is read when present; it exists
    only from GPT-5.6, and from that family writes are charged at 1.25x rather
    than free, so the write number stopped being cosmetic.

    This bridge also serves keyless/local Ollama turns.  Ollama's OpenAI-compat
    surface documents no prompt caching at all, and its usage block carries no
    details container -- so it falls out of the ``None`` return above as an
    honest gap, with no Ollama-specific branch needed.
    """
    return _from_details_container(
        usage,
        details_key=_OPENAI_CHAT_DETAILS,
        total_key=_OPENAI_CHAT_TOTAL,
        write_field=_OPENAI_CACHE_WRITE,
    )


def read_responses_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """OpenAI Responses: ``usage.input_tokens_details.cached_tokens``.

    A DIFFERENT container from Chat Completions -- the single most likely place
    for a copy-paste to silently report nothing, which is why the two surfaces
    get separate readers and separate tests instead of one shared path.

    ``cache_write_tokens`` is documented for GPT-5.6+ at
    ``usage.input_tokens_details.cache_write_tokens`` -- the prompt-caching
    page's own measurement code reads it there
    (https://developers.openai.com/api/docs/guides/prompt-caching, re-read
    2026-09-25, compaction slice C-10).  Earlier models do not report it, so
    the read stays defensive: if the field is there the number is real, and if
    it is not, the write stays 0.  Nothing is fabricated either way.

    The ``prompt_tokens`` fallback mirrors the total-field fallback the bridge's
    own ``_extract_usage`` already carries.
    """
    return _from_details_container(
        usage,
        details_key=_RESPONSES_DETAILS,
        total_key=_RESPONSES_TOTAL,
        fallback_total_key=_OPENAI_CHAT_TOTAL,
        write_field=_OPENAI_CACHE_WRITE,
    )


def read_xai_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """xAI: ``usage.prompt_tokens_details.cached_tokens``.

    xAI documents a read field and NO write field, so ``write_field`` is left
    unset and writes stay 0 -- the mapping must not advertise a source field the
    provider does not publish.

    This row supersedes the 2026-07-07 oracle table, which recorded xAI caching
    as NOT DOCUMENTED.  xAI now documents automatic caching on all Grok language
    models; the honest gap is closed, and closing it here is the difference
    between xAI reporting real cache reads and reporting nothing forever.
    """
    return _from_details_container(
        usage,
        details_key=_XAI_DETAILS,
        total_key=_XAI_TOTAL,
    )


def read_deepseek_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """DeepSeek: ``prompt_cache_hit_tokens`` / ``prompt_cache_miss_tokens``.

    Flat fields, not a details container.  The miss field is the UNCACHED count,
    documented as "the number of tokens in the input of this request that did
    not result in a cache hit" -- so it maps to ``uncached_input_tokens``, and
    DeepSeek's write field stays 0 because DeepSeek documents none.

    Mapping miss onto ``cache_written_tokens`` would be the plausible-looking
    error here: a miss usually does become a cache entry under automatic disk
    caching, but "usually becomes" is an inference, and the record would then
    carry a write receipt the provider never issued.
    """
    if not isinstance(usage, dict):
        return None

    hit = _coerce_int(usage.get(_DEEPSEEK_HIT))
    miss = _coerce_int(usage.get(_DEEPSEEK_MISS))
    if hit is None and miss is None:
        return None

    return CacheTokensUsed(
        cache_written_tokens=0,
        cache_read_tokens=hit or 0,
        uncached_input_tokens=miss or 0,
        source_fields=(_DEEPSEEK_HIT, _DEEPSEEK_MISS),
    )


def read_google_cache_usage(meta: Any) -> CacheTokensUsed | None:
    """Google AI Studio: SDK attribute ``cached_content_token_count``.

    Read off the same ``usage_metadata`` object that already yields
    ``InputTokensUsed``.  The attribute name is confirmed against the installed
    google-genai model fields rather than inferred from the REST spelling.

    Google documents no cache-write field, so writes stay 0.
    """
    if meta is None:
        return None

    cached = _coerce_int(getattr(meta, _GOOGLE_CACHED_ATTR, None))
    if cached is None:
        return None

    return CacheTokensUsed(
        cache_written_tokens=0,
        cache_read_tokens=cached,
        uncached_input_tokens=_uncached_remainder(
            getattr(meta, _GOOGLE_TOTAL_ATTR, None), cached,
        ),
        source_fields=(_GOOGLE_CACHED_ATTR, _GOOGLE_TOTAL_ATTR),
    )


def read_vertex_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """Vertex: REST ``usageMetadata.cachedContentTokenCount``.

    The same concept as the AI Studio reader under a different spelling, which
    is exactly why it is a separate function with separate constants: sharing
    one name between the SDK and REST surfaces would leave whichever surface
    lost the coin-toss silently reporting nothing.

    Vertex documents no cache-write field, so writes stay 0.
    """
    if not isinstance(usage, dict):
        return None

    cached = _coerce_int(usage.get(_VERTEX_CACHED))
    if cached is None:
        return None

    return CacheTokensUsed(
        cache_written_tokens=0,
        cache_read_tokens=cached,
        uncached_input_tokens=_uncached_remainder(usage.get(_VERTEX_TOTAL), cached),
        source_fields=(_VERTEX_CACHED, _VERTEX_TOTAL),
    )


# ---------------------------------------------------------------------------
# Anthropic (moved from anthropic_stream by opus55bridge D7 / modelsense, sec-9;
# re-exported there as ``_read_cache_usage``)
# ---------------------------------------------------------------------------

# The provider's own field names, mapped onto the normalized event.  Carried on
# the event so a reviewer can audit the mapping under the Sec 14 chain without
# reading this bridge (unified-chain spec Sec 4).
_CACHE_WRITE_FIELD = "cache_creation_input_tokens"
_CACHE_READ_FIELD = "cache_read_input_tokens"
_UNCACHED_FIELD = "input_tokens"


def read_anthropic_cache_usage(usage: Any) -> CacheTokensUsed | None:
    """Map the streaming ``message_start`` usage block onto the typed event.

    The two cache fields live in ``message_start.message.usage`` for streaming
    (audit 2026-07-25 SecA-6, confirmed against a literal SSE sample) -- the same
    usage object that already yields ``InputTokensUsed``.

    **NEVER infer a cache hit from a drop in ``input_tokens``.**  It counts only
    the tokens AFTER the last breakpoint hit, so it EXCLUDES cache reads by
    definition (a big read makes it small, which merely LOOKS like a hit), and a
    sub-floor request the provider silently declined to cache carries a
    perfectly normal value.  The two cache fields are read directly, here, or
    the question goes unanswered.

    Returns ``None`` when the provider reports neither cache field.  That is an
    honest capability gap: fabricating zeros would be indistinguishable from a
    genuine "declined to cache" reading and would poison the floor self-check,
    whose entire signature is a pair of real zeros.
    """
    if usage is None:
        return None

    written = getattr(usage, _CACHE_WRITE_FIELD, None)
    read = getattr(usage, _CACHE_READ_FIELD, None)
    if written is None and read is None:
        return None

    return CacheTokensUsed(
        cache_written_tokens=int(written or 0),
        cache_read_tokens=int(read or 0),
        uncached_input_tokens=int(getattr(usage, _UNCACHED_FIELD, 0) or 0),
        source_fields=(_CACHE_WRITE_FIELD, _CACHE_READ_FIELD, _UNCACHED_FIELD),
    )
