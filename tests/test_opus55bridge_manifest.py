"""opus55bridge-a D1 -- Claude Opus 5.5 has its own capability row.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md

Documented constants below are TRANSCRIBED from the vendor overview page
(https://platform.claude.com/docs/en/models/opus-5-5/overview, read
2026-09-22), never read back out of the manifest (ADR-022):
  Context window 1M tokens; Max output 128K tokens; Thinking "Adaptive
  (always on)"; Default effort medium; "The minimum cacheable prompt length
  is 512 tokens"; Reliable knowledge cutoff Jun 2026.

Before this slice ``claude-opus-5-5`` had no row and PREFIX-matched
``claude-opus-5`` -- inheriting a 128K window and an 8K output cap, an
eighth and a sixteenth of the documented values, silently.
"""
from __future__ import annotations

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest
from server.engine_rebuild.capabilities.profile import Layer

OPUS_55 = "claude-opus-5-5"
DOC_CONTEXT_WINDOW = 1_000_000
DOC_MAX_OUTPUT = 128_000
DOC_CACHE_MIN_TOKENS = 512

#: A relay dir that cannot exist, so ``resolve`` reads an EMPTY live layer
#: (the machine-local capability cache must not decide these assertions).
NO_LIVE_CACHE = "./__opus55_no_such_relay_dir__"


def _resolve(model_id: str):
    record = {"provider": "anthropic", "model": model_id}
    return resolve(model_id, record, relay_dir=NO_LIVE_CACHE)


def test_opus_55_matches_its_own_row_not_the_opus_5_prefix():
    match = match_manifest(load_manifest(), OPUS_55)
    assert match.exact is True, (
        f"{OPUS_55} matched {match.matched_key!r} by prefix -- it has no row of "
        f"its own and inherits another model's limits"
    )
    assert match.matched_key == OPUS_55


def test_opus_55_row_carries_the_documented_limits():
    p = _resolve(OPUS_55)
    assert p.context_window == DOC_CONTEXT_WINDOW
    assert p.max_output_tokens == DOC_MAX_OUTPUT
    assert p.cache_min_tokens == DOC_CACHE_MIN_TOKENS
    for axis in ("context_window", "max_output_tokens", "cache_min_tokens"):
        assert p.provenance.get(axis) is Layer.MANIFEST, axis


def test_opus_55_thinking_is_adaptive_only_by_declaration():
    """sec-14: a new Claude model declares ``thinking_budget_control``.
    Adaptive always on: budget_tokens and "disabled" both 400."""
    p = _resolve(OPUS_55)
    assert p.thinking_supported is True
    assert p.thinking_adaptive is True
    assert p.thinking_budget_control is False
    assert p.provenance.get("thinking_budget_control") is Layer.MANIFEST
    assert p.effort_supported is True
    assert p.provenance.get("effort_supported") is Layer.MANIFEST


def test_opus_55_display_metadata():
    p = _resolve(OPUS_55)
    assert p.display_name == "Claude Opus 5.5"
    assert p.knowledge_cutoff == "June 2026"


def test_dotted_spelling_resolves_the_same_row():
    assert match_manifest(load_manifest(), "claude-opus-5.5").matched_key == OPUS_55


def test_negative_opus_5_keeps_its_own_row():
    """The new row must not bleed onto its predecessor."""
    match = match_manifest(load_manifest(), "claude-opus-5")
    assert match.exact is True and match.matched_key == "claude-opus-5"
    p = _resolve("claude-opus-5")
    assert p.context_window != DOC_CONTEXT_WINDOW
    assert p.max_output_tokens != DOC_MAX_OUTPUT


def test_cache_floor_resolves_from_the_manifest_without_the_unprofiled_warning(caplog):
    from server.engine_rebuild.cache_policy import resolve_cache_min_tokens

    with caplog.at_level("WARNING"):
        assert resolve_cache_min_tokens(OPUS_55) == DOC_CACHE_MIN_TOKENS
    assert "no documented cache floor" not in caplog.text


def test_opus_55_cache_usage_is_read_by_the_anthropic_mapping():
    """sec-14 P-4 clause 2 for this model: Opus 5.5 routes to the Anthropic
    bridge, whose mapping reads the documented cache fields."""
    from server.engine_rebuild import cache_telemetry
    from server.engine_rebuild.anthropic_stream import _read_cache_usage
    from server.engine_rebuild.model_router import Provider, detect_provider

    assert detect_provider(OPUS_55) is Provider.ANTHROPIC
    bridge, reader, status = cache_telemetry.USAGE_MAPPING_POSITIONS["anthropic"]
    assert (bridge, reader, status) == ("anthropic_stream", "_read_cache_usage", "DOCUMENTED")

    class _Usage:
        input_tokens = 40
        cache_read_input_tokens = 900
        cache_creation_input_tokens = 0

    ev = _read_cache_usage(_Usage())
    assert ev is not None
    assert ev.cache_read_tokens == 900


# ---------------------------------------------------------------------------
# ADDENDUM 1 -- Claude Fable 5.1 has its own row (sec-14)
# ---------------------------------------------------------------------------
# Transcribed from https://platform.claude.com/docs/en/models/fable-5-1/overview
# (read 2026-09-22): model id "claude-fable-5-1"; Context window 1M tokens;
# Max output 128K tokens; Thinking "Adaptive (always on)"; Default effort
# high; Reliable knowledge cutoff Jun 2026. Cache floor from
# https://platform.claude.com/docs/en/build-with-claude/prompt-caching (same
# day): "512 tokens for Claude Fable 5.1". Before: no row, prefix-inherited
# ``claude-fable-5`` (128K / 8K) and logged the inheritance warning.

FABLE_51 = "claude-fable-5-1"


def test_fable_51_matches_its_own_row(caplog):
    match = match_manifest(load_manifest(), FABLE_51)
    assert match.exact is True and match.matched_key == FABLE_51, match.matched_key
    with caplog.at_level("WARNING"):
        p = _resolve(FABLE_51)
    assert "INHERITING" not in caplog.text, caplog.text
    assert p.provenance.get("thinking_budget_control") is Layer.MANIFEST


def test_fable_51_row_carries_the_documented_values():
    p = _resolve(FABLE_51)
    assert p.context_window == 1_000_000
    assert p.max_output_tokens == 128_000
    assert p.cache_min_tokens == 512
    assert p.thinking_supported is True
    assert p.thinking_adaptive is True
    assert p.thinking_budget_control is False
    assert p.effort_supported is True
    assert p.display_name == "Claude Fable 5.1"
    assert p.knowledge_cutoff == "June 2026"


def test_negative_fable_5_keeps_its_own_row():
    match = match_manifest(load_manifest(), "claude-fable-5")
    assert match.exact is True and match.matched_key == "claude-fable-5"


# ---------------------------------------------------------------------------
# ADDENDUM 1 -- the legacy claude-3 range never reaches the catch-all
# ---------------------------------------------------------------------------

LEGACY_IDS = (
    "claude-3-5-sonnet-20241022", "claude-3-5-sonnet-20240620",
    "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022",
    "claude-3-opus-20240229", "claude-3-sonnet-20240229",
    "claude-3-haiku-20240307", "claude-3.5-sonnet", "claude-3.7-sonnet",
)


def test_no_claude_3_id_resolves_through_the_claude_catch_all():
    for mid in LEGACY_IDS:
        key = match_manifest(load_manifest(), mid).matched_key
        assert key != "claude-", f"{mid} fell to the claude- catch-all"
        assert key.startswith("claude-3"), (mid, key)


def test_legacy_range_rule_is_one_stem_row_with_no_thinking_and_no_effort():
    """One rule: the ``claude-3-`` family stem. Every Claude 3.x model is
    retired on the Claude API (vendor deprecations page, read 2026-09-22), so
    Sonnet 3.7's manual budget is deliberately not modelled."""
    for mid in ("claude-3-5-sonnet-20241022", "claude-3-7-sonnet-20250219",
                "claude-3-5-haiku-20241022"):
        assert match_manifest(load_manifest(), mid).matched_key == "claude-3-", mid
        p = _resolve(mid)
        assert p.thinking_supported is False, mid
        assert p.effort_supported is False, mid


def test_the_range_row_is_never_offered_as_a_model():
    """A family stem must not appear in any pick list (known_models filters
    keys ending in '-'); a key without the dash would surface as a fake
    'claude-3' model."""
    from server.engine_rebuild.agent_capabilities import known_models

    ids = {m["model_id"] for m in known_models("anthropic", relay_dir=NO_LIVE_CACHE)}
    assert "claude-3-" not in ids and "claude-3" not in ids
    assert FABLE_51 in ids  # positive control: a real new row IS offered
