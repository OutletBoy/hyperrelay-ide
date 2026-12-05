"""
Rebuild Prompt Engine -- Cache Partition Policy
===============================================
Everything that answers "may this prefix carry a cache breakpoint, and where?"
Extracted from ``assembler.py`` at C1-R as a pure move: the assembler
ORCHESTRATES a prompt build; deciding a provider's cacheable-prefix economics
is a separate concern with its own oracle (the C0 live-docs audit) and its own
churn cadence (provider floors and tokenizer generations move independently of
the prompt's section list).

Nothing here authors instructional text and nothing here performs I/O beyond
the capability layer's own manifest read.

Contents:
  * ``MAX_CACHE_BREAKPOINTS`` -- the provider's per-request budget.
  * ``resolve_cache_min_tokens`` -- the per-model floor, via the capability layer.
  * ``resolve_cache_prefix_growth_min_tokens`` -- the per-model growth rule
    (tokens a request must add for the whole previous one to be cached).
  * ``estimate_prompt_tokens`` -- offline token estimate with the documented
    per-generation tokenizer inflation applied.
  * ``cache_breakpoint_margin`` -- how far a prefix must clear the floor.
  * ``enforce_breakpoint_budget`` -- the build-time <=4 invariant.
  * ``compute_cache_breakpoints`` -- placement over an ordered segment list.

``assembler`` re-exports the public names, so callers that import them from
there keep working; this module is the definition site.
"""

from __future__ import annotations

import logging
import math

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------
# Anthropic allows up to 4 cache breakpoints per request, counted TOGETHER
# across `tools` + `system` + `messages` -- one global pool, not per-array
# (audit 2026-07-25 SecA-1, verbatim: "You can define up to 4 cache
# breakpoints").  C1 spends at most 2 of them on the system array (end of
# product-static, end of session-static -- spec Sec 2.3); the remaining 2 are
# reserved for C2's history pair (moving tail + trailing anchor, spec Sec 2.4).
# The cap is enforced HERE, at build time, so a 5th-marker attempt is a build
# error rather than a 400 discovered on the wire.
MAX_CACHE_BREAKPOINTS: int = 4


# ---------------------------------------------------------------------------
# Per-model floor
# ---------------------------------------------------------------------------
# Fallback floor for a model the manifest does not profile, and for any
# capability-resolution failure.
#
# KNOWN LIMIT -- this number is NOT a safety property (Planner review,
# 2026-07-27): 1024 is the highest floor across the CURRENT roster only because
# Haiku-class models are excluded from the roster by preference, and their
# documented floor is higher.  Roster membership is a preference; a model
# auto-added tomorrow can have a floor above this, in which case its markers
# are sub-floor and SILENTLY uncached forever.
#
# What this slice can close honestly, it closes: every roster model with a
# documented floor now has an explicit manifest entry, so none of them reads
# this constant, and `resolve_cache_min_tokens` LOGS when a model falls through
# to it -- an unprofiled model announces itself instead of failing silently.
# What it does not close: the correct number for an unprofiled model. Raising
# this to a specific higher value would require a documented per-model floor
# this slice's sources do not carry, and inventing one is exactly the guess
# CLAUDE.md Sec 25 forbids. The durable fix is C2's runtime floor self-check
# (compare the request's actual cache behaviour against the assumed floor).
_CONSERVATIVE_CACHE_MIN_TOKENS: int = 1_024


def resolve_cache_min_tokens(model: str) -> int:
    """The provider's minimum cacheable prefix size, in tokens, for *model*.

    Resolved through the capability layer's own merge operator so the ordering
    rules are not re-implemented here.  USER and LIVE contribute nothing:

    * **USER** -- the floor is a physical constant of the provider, not a user
      preference.  The record passed to ``resolve()`` carries no
      ``capability_overrides``, so a user-declared value can never reach this
      gate, even though the axis is technically declarable
      (`agent_record_validation._WIDENABLE_TYPE` derives from the schema).
    * **LIVE** -- no provider API exposes a cache floor and no adapter maps
      one, so the live layer ``resolve()`` reads has nothing to add here.

    That leaves MANIFEST (documented per-model values) then FLOOR (the
    conservative 1024).  The manifest value comes from ``resolve()``, so the
    same rule as every other axis decides whose row it is: only a row that
    describes THIS model (exact, or the same model under a snapshot date) --
    never the longest prefix, which handed ``claude-opus-5-5-v2`` the 512 of
    a different model (modelsense-floor, addendum 1 item 2).  The record
    passed carries no ``capability_overrides``, so USER stays empty.  Any
    failure falls back to the conservative floor.
    """
    try:
        from server.engine_rebuild.capabilities import resolver
        from server.engine_rebuild.capabilities.profile import Layer

        profile = resolver.resolve(model or "", {"model": model or ""})
        value = profile.cache_min_tokens
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            if profile.provenance.get("cache_min_tokens") is not Layer.MANIFEST:
                # Unprofiled model: the floor is an assumption, not a documented
                # value, and a floor guessed too LOW produces markers that are
                # silently ignored with no error anywhere. Say so once per
                # resolution rather than letting it pass unremarked.
                _log.warning(
                    "resolve_cache_min_tokens: model '%s' has no documented "
                    "cache floor in the manifest -- assuming %d tokens. If the "
                    "model's real floor is higher, its cache breakpoints are "
                    "silently ignored. Add a manifest entry from provider docs.",
                    model,
                    value,
                )
            return value
    except Exception as _cap_exc:  # noqa: BLE001 -- containment gate
        _log.warning(
            "resolve_cache_min_tokens: capability resolution failed for model "
            "'%s' -- falling back to the conservative floor: %s",
            model,
            _cap_exc,
        )
    return _CONSERVATIVE_CACHE_MIN_TOKENS


def resolve_cache_prefix_growth_min_tokens(model: str) -> int:
    """How many tokens a request must ADD for the provider to cache the whole
    previous request, for *model*; 0 = the provider documents no such rule.

    Gemini 4 (https://aistudio.google.com/docs/caching, read 2026-11-18):
    below 2,050 added tokens the last 2,050 tokens of the previous request are
    re-processed, so only what lies ahead of them is read from the cache.
    Resolved exactly as ``resolve_cache_min_tokens`` (no user record, so USER
    never reaches it). No row, an unreadable value or any failure is 0: the
    loop's cache watch then judges every zero read as strictly as before --
    the safe direction for a stop that guards spend. Never logs: most models
    have no such rule, so a fall-through is the normal case.
    """
    try:
        from server.engine_rebuild.capabilities import resolver

        profile = resolver.resolve(model or "", {"model": model or ""})
        value = profile.cache_prefix_growth_min_tokens
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    except Exception:  # noqa: BLE001 -- containment gate: 0 is the strict side
        _log.debug("resolve_cache_prefix_growth_min_tokens: resolution failed "
                   "for model '%s'", model, exc_info=True)
    return 0


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------
# Offline token counting for Anthropic models runs on cl100k_base
# (`tokenizers/anthropic.py` -- its own docstring says so and names the
# authoritative endpoint).  cl100k approximates the PREVIOUS Claude tokenizer
# generation.  Models on the 4.7+ tokenizer produce "approximately 30% more
# tokens for the same text" (audit 2026-07-25 SecB-3, quoting the pricing
# page), so a raw cl100k count UNDER-counts them and the gate would withhold
# breakpoints that would in fact have cleared the floor.
#
# PROVENANCE: MEASURED 2026-07-27 (supersedes the DOCUMENTED-NOT-MEASURED
# placeholder C1 shipped when no funded key was reachable).  Calibrated by
# `verification/test_cache_calibration.py` against
# `api_client.request_token_count` -> `messages.count_tokens`, on the REAL
# assembled static prefix (the exact text this gate judges), two corpora:
#   model=claude-opus-5; corpus=assembled static prefix, 167,564 chars;
#     offline cl100k 39,439 -> authoritative 65,526; RATIO 1.6615
#   model=claude-opus-5; corpus=assembled static prefix, 29,331 chars;
#     offline cl100k 6,838 -> authoritative 11,205; RATIO 1.6386
#   endpoint=messages.count_tokens; retrieved=2026-07-27
#
# TWO MEASURED FACTS THAT CORRECT THE DOCUMENTED READING:
#
# 1. THE DOCUMENTED ~30% IS A FLOOR, NOT THE VALUE, FOR THIS CORPUS.  Measured
#    is ~66%.  The pricing page's own caveat ("the exact increase depends on
#    the content and workload shape") is the explanation: a prose probe on the
#    same endpoint measured 3.28 chars/token, while this corpus -- structured
#    instruction text, markdown, code fences, tool schemas -- measures 2.56.
#    Content type moves the ratio by ~28%, which is why the spec required
#    calibrating on the REAL prefix rather than adopting a documented figure.
#
# 2. EVERY ROSTER MODEL TOKENIZES IDENTICALLY AT THIS ENDPOINT.  A single
#    fixed corpus returned 646 / 647 / 647 / 647 tokens for claude-opus-5 /
#    claude-sonnet-5 / claude-fable-5 / claude-opus-4-8, and both calibration
#    corpora returned byte-identical counts across models.  This CONTRADICTS
#    the C0 audit SecB-3 reading that only "4.7 and later" models carry the
#    newer tokenizer while Sonnet 5 keeps the previous one; on the evidence of
#    the authoritative counter they share one.  Consequence: the C1 table's
#    per-model split (1.30 for two models, 1.0 default) UNDER-counted Sonnet 5
#    by ~40%.  Under-counting is the CONSERVATIVE direction -- it withholds
#    breakpoints that would have cleared the floor rather than emitting
#    sub-floor ones -- so nothing shipped broken, but it silently forfeited
#    caching on exactly the small-config case the two-config gate protects.
#
# The default stays 1.0 for a model no measurement covers: an unmeasured model
# forfeits rather than guesses (over-estimating emits a sub-floor marker that
# is silently ignored).  Re-run the calibration script when the roster changes.
_TOKENIZER_INFLATION: dict[str, float] = {
    "claude-opus-5": 1.6386,
    "claude-fable-5": 1.6386,
    "claude-sonnet-5": 1.6386,
    "claude-opus-4-8": 1.6386,
}
_DEFAULT_TOKENIZER_INFLATION: float = 1.0


def estimate_prompt_tokens(text: str, model: str) -> int:
    """Estimate *text* in tokens as *model*'s tokenizer would count it.

    ``token_counter.count_text`` supplies the base count (cl100k for Anthropic
    models); the per-generation inflation factor corrects the documented
    under-count on 4.7+ tokenizers.  See ``_TOKENIZER_INFLATION`` for the
    provenance of the factor and why it is applied only where documented.
    """
    if not text:
        return 0
    from server.engine_rebuild.token_counter import count_text

    base = count_text(text, model)
    return int(base * _TOKENIZER_INFLATION.get(model, _DEFAULT_TOKENIZER_INFLATION))


# ---------------------------------------------------------------------------
# Margin
# ---------------------------------------------------------------------------
# Safety margin above the floor, as a fraction of it.  A breakpoint that clears
# the floor by three tokens is a coin flip, and a sub-floor marker fails
# SILENTLY -- no error, no test redness, just a burned slot.
#
# DERIVATION -- RE-BASED ON MEASURED DATA 2026-07-27.  The value is
# UNCHANGED at 7.55%, but its justification is no longer the documented
# bands; it is now the measured content-dependence, which is LARGER:
#   Observed spread BETWEEN THE TWO CALIBRATION CORPORA: 1.6615 vs
#     1.6386 = 1.4% -- thin, because both are assembled static prefixes
#     and therefore similar in kind.  Sizing the margin from this alone
#     would be overconfident.
#   Observed spread ACROSS CONTENT TYPES: 3.28 chars/token (prose) vs
#     2.56 (this corpus) = ~28%.  This is the real risk -- a prompt whose
#     content mix shifts (more prose, fewer tool schemas) moves the true
#     ratio well outside the two-corpus spread.
#   The table takes the LOWER measured ratio (1.6386) so the estimate
#     errs conservative by construction, and the margin below is retained
#     at its prior size as headroom against content drift.  Two corpora
#     is thin evidence; widen the corpus set before shrinking this.
# Historical derivation (documented bands, superseded but kept for the
# audit trail):
#   Band 1 -- the "~30%" figure's own precision.  It is stated to one
#     significant figure and explicitly content-dependent ("The exact increase
#     depends on the content and workload shape"), so the true factor plausibly
#     lies in [1.25, 1.35].  Relative downside against the 1.30 midpoint:
#     0.05 / 1.30 = 3.85%.
#   Band 2 -- cl100k as a proxy for the previous-generation Claude tokenizer.
#     Anthropic publishes no offline tokenizer, and neither our source docs nor
#     `tokenizers/anthropic.py` quantify this approximation.  With no basis for
#     a smaller number, it is assumed to be the same magnitude as band 1.
#   Combined worst case: 1 - (1 - 0.0385)^2 = 7.55%.
# Replace this with the measured calibration residual once a key is available.
_ESTIMATOR_DOWNSIDE_ERROR: float = 0.0755


def cache_breakpoint_margin(floor_tokens: int) -> int:
    """Tokens a prefix must clear the floor BY before a breakpoint is emitted.

    Scales with the floor because it models a RELATIVE estimator error, not a
    fixed token count.  See ``_ESTIMATOR_DOWNSIDE_ERROR`` for the derivation.
    """
    return int(math.ceil(floor_tokens * _ESTIMATOR_DOWNSIDE_ERROR))


def enforce_breakpoint_budget(breakpoints: tuple[int, ...]) -> None:
    """Raise when *breakpoints* exceeds the provider's per-request budget.

    The Sec 2.3 allocation table is the registry's STRUCTURAL contract, not a
    convention: exceeding it returns a 400 from the provider at request time,
    which surfaces as a broken turn far from the code that caused it.  Failing
    the build instead keeps the error next to its cause.
    """
    if len(breakpoints) > MAX_CACHE_BREAKPOINTS:
        raise ValueError(
            f"cache breakpoint budget exceeded: {len(breakpoints)} requested, "
            f"{MAX_CACHE_BREAKPOINTS} allowed per request (counted across "
            f"tools + system + messages). Breakpoints: {breakpoints}"
        )


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------

def compute_cache_breakpoints(
    *,
    ordered_pairs: list[tuple[str, str]],
    static_count: int,
    registry: list,
    model: str,
) -> tuple[int, ...]:
    """Place breakpoints at the churn-class boundaries that earn one.

    Two candidates today, per the spec Sec 2.3 allocation table:
      * **BP1** -- the last product-static block (identity prefix + static
        blocks).  Catches the case where session-static content changes
        mid-session (a rules edit, a role swap) and the product prefix is still
        reusable.
      * **BP2** -- the last session-static section.  The big one: it closes the
        whole ~99% stable prefix.

    Each candidate is gated INDEPENDENTLY on the prefix it actually closes,
    against the per-model floor plus a derived margin.  A candidate that does
    not clear it is dropped rather than emitted, because a sub-floor marker is
    accepted and silently ignored by the provider -- it burns one of four slots
    and nothing anywhere reports a failure.

    Per-segment counts are accumulated rather than re-counting each prefix from
    scratch, so the whole pass costs one tokenization of the prompt.
    """
    if not ordered_pairs:
        return ()

    cacheable_by_name = {d.name: d.cacheable for d in registry}

    # BP1: last product-static segment. Index 0 is the identity prefix.
    candidates: list[int] = []
    if static_count > 0:
        candidates.append(static_count)

    # BP2: last session-static segment. Session-static sections are contiguous
    # and begin right after the static blocks, by construction upstream.
    last_session_static = -1
    for index, (name, _content) in enumerate(ordered_pairs):
        if index <= static_count:
            continue
        if cacheable_by_name.get(name, False):
            last_session_static = index
        else:
            break
    if last_session_static >= 0:
        candidates.append(last_session_static)

    floor_tokens = resolve_cache_min_tokens(model)
    threshold = floor_tokens + cache_breakpoint_margin(floor_tokens)

    per_segment = [estimate_prompt_tokens(c, model) for _n, c in ordered_pairs]
    breakpoints: list[int] = []
    for index in sorted(set(candidates)):
        # The prefix a marker at `index` closes is segments[0..index] inclusive.
        if sum(per_segment[: index + 1]) >= threshold:
            breakpoints.append(index)

    result = tuple(breakpoints)
    enforce_breakpoint_budget(result)
    return result
