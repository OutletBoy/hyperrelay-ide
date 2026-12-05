"""Epic B Slice B1 tripwires -- capability module.

Mutant-proof oracle = spec Sec 6 truth table (ADR-022), NOT the merge code.
Seed-parity oracle = today's live resolution paths (parity is its contract).
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.capabilities.profile import (
    AXIS_CLASSES,
    AxisClass,
    CapabilityProfile,
    Layer,
)


def test_schema_axes_and_classes_complete():
    """Every spec Sec 5 axis exists and carries its security classification."""
    expected = {
        # axis name -> class
        "context_window": AxisClass.WIDENABLE,
        "max_output_tokens": AxisClass.WIDENABLE,
        "thinking_supported": AxisClass.WIDENABLE,
        "thinking_adaptive": AxisClass.WIDENABLE,
        "thinking_levels": AxisClass.WIDENABLE,
        "thinking_level_default": AxisClass.WIDENABLE,
        "thinking_budget_control": AxisClass.WIDENABLE,
        # opus55bridge-b: the model writes progress-update thinking blocks
        # between tool calls. Read at the wire through the record-less view
        # (model_router.get_model_config), so no user layer can widen it there.
        "thinking_progress_updates": AxisClass.WIDENABLE,
        # opus55bridge-c: the provider checks replayed thinking against its
        # prefix; read at the wire through the same record-less view.
        "thinking_block_binding": AxisClass.WIDENABLE,
        "effort_supported": AxisClass.WIDENABLE,
        "effort_tiers": AxisClass.WIDENABLE,
        # reasonday-d1: a model's default effort level, and whether its manual
        # thinking interleaves only with Anthropic's interleaved beta header.
        "effort_default": AxisClass.WIDENABLE,
        "interleaved_beta_unneeded": AxisClass.WIDENABLE,
        "vision": AxisClass.WIDENABLE,
        "pdf_input": AxisClass.WIDENABLE,
        "tool_calling": AxisClass.WIDENABLE,
        "structured_outputs": AxisClass.WIDENABLE,
        "temperature_supported": AxisClass.WIDENABLE,
        "temperature_max": AxisClass.WIDENABLE,
        # C1 (prompt cache partition): the provider's minimum cacheable prefix
        # size. WIDENABLE because it is a numeric, and the v1 AUTHORITATIVE
        # operator is a boolean-offer formula that cannot express a numeric.
        "cache_min_tokens": AxisClass.WIDENABLE,
        # geminicache: tokens a request must add for the whole previous
        # request to be cached (Gemini 4: 2,050); 0 = no such rule.
        "cache_prefix_growth_min_tokens": AxisClass.WIDENABLE,
        # argonglobal: where Google Cloud serves the model (text; "" = none).
        "vertex_location": AxisClass.WIDENABLE,
        # vertexpriority: Google lists the model for Priority PayGo (bool),
        # and the multi-regions besides global that serve it.
        "vertex_priority": AxisClass.WIDENABLE,
        "vertex_regions": AxisClass.WIDENABLE,
        "native_search": AxisClass.AUTHORITATIVE,
        "search_via_responses_api": AxisClass.AUTHORITATIVE,
        "search_max_uses_supported": AxisClass.AUTHORITATIVE,
    }
    assert AXIS_CLASSES == expected


def test_profile_carries_identity_and_provenance():
    fields = CapabilityProfile.__dataclass_fields__
    for name in ("model_id", "routing_provider", "capability_family",
                 "display_name", "knowledge_cutoff", "provenance"):
        assert name in fields, name


def test_layer_vocabulary():
    assert {l.value for l in Layer} == {
        "user", "live", "manifest", "floor", "unverified", "user_overruled",
        "assumed", "route", "learned",          # newmodels N1-N3
    }


from server.engine_rebuild.capabilities.floor import floor_layer
from server.engine_rebuild.capabilities.handler_gate import handler_allows_search


def test_floor_never_offers_authoritative_axes():
    f = floor_layer()
    assert f.get("native_search") is not True
    assert f.get("search_via_responses_api") is not True
    assert f.get("search_max_uses_supported") is not True


def test_handler_gate_search_providers():
    """Shipped-search-handler set (from web_search.py _PROVIDER_HANDLERS +
    responses handlers) -- anthropic/google native, xai/openai via Responses."""
    for prov in ("anthropic", "google", "xai", "openai"):
        assert handler_allows_search(prov, raw_record_provider=prov) is True
    for prov in ("deepseek", "unknown", "ollama", "lmstudio", "openai_compat"):
        assert handler_allows_search(prov, raw_record_provider=prov) is False


def test_handler_gate_claude_code_raw_provider_denied():
    """Mutant (e) precursor: detected=anthropic but raw record=claude_code -> DENY.
    Keying on the DETECTED provider would let claude_code slip through as
    anthropic-true (spec Sec 6; agent_capabilities.py:195/:225 behavior)."""
    assert handler_allows_search("anthropic", raw_record_provider="claude_code") is False


from server.engine_rebuild.capabilities.manifest import (
    ManifestEntryMatch, load_manifest, match_manifest,
)
from server.engine_rebuild.capabilities.ingest import validate_numeric


def test_manifest_loads_and_fails_loud_on_garbage(tmp_path):
    bad = tmp_path / "manifest_data.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception):
        load_manifest(bad)  # spec Sec 10: FAIL LOUD, never silently empty


def test_manifest_exact_beats_prefix(tmp_path):
    data = {
        "version": 1,
        "entries": {
            "grok-4": {"axes": {"search_via_responses_api": "offer"}},
            "grok-4-special": {"axes": {"search_via_responses_api": "deny"}},
        },
    }
    p = tmp_path / "m.json"
    import json as _json
    p.write_text(_json.dumps(data), encoding="utf-8")
    m = load_manifest(p)
    exact = match_manifest(m, "grok-4-special")
    assert exact.axes["search_via_responses_api"] == "deny"
    prefixed = match_manifest(m, "grok-4-0709")  # longest-prefix -> grok-4
    assert prefixed.axes["search_via_responses_api"] == "offer"
    absent = match_manifest(m, "totally-unknown")
    assert absent.axes == {}


def test_manifest_tristate_vocabulary(tmp_path):
    """Axis values on [A] axes are 'offer'|'deny'; anything else fails loud."""
    import json as _json
    data = {"version": 1, "entries": {"x": {"axes": {"native_search": "maybe"}}}}
    p = tmp_path / "m.json"
    p.write_text(_json.dumps(data), encoding="utf-8")
    with pytest.raises(Exception):
        load_manifest(p)


def test_range_plausibility_accepts_novel_large_values():
    """TRIPWIRE 4 (spec Sec 11): a legitimately-novel LARGE value must be
    ACCEPTED -- a family-style ceiling would silently cap the future."""
    assert validate_numeric("context_window", 10_000_000) == 10_000_000
    assert validate_numeric("context_window", 2_000_000) == 2_000_000


def test_range_plausibility_rejects_garbage():
    assert validate_numeric("context_window", -5) is None
    assert validate_numeric("context_window", 0) is None
    assert validate_numeric("context_window", float("nan")) is None
    assert validate_numeric("context_window", 10**13) is None  # absurd (>=1e12)
    assert validate_numeric("context_window", "128000") is None  # non-numeric type


from server.engine_rebuild.capabilities.merge import merge_axes


def _merge_search(l1=None, l2=None, l3=None, handler=True):
    """Helper: merge just the native_search axis through the offer formula."""
    merged, prov = merge_axes(
        user={"native_search": l1} if l1 is not None else {},
        live={"native_search": l2} if l2 is not None else {},
        manifest={"native_search": l3} if l3 is not None else {},
        floor={"native_search": False},
        handler_search_allowed=handler,
    )
    return merged["native_search"]


# --- Spec Sec 11 mutant proofs (oracle = spec Sec 6 truth table) ---

def test_mutant_a_user_true_alone_cannot_offer():
    assert _merge_search(l1=True, l2=None, l3=None) is False


def test_mutant_b_manifest_explicit_deny_beats_fresh_live_true():
    assert _merge_search(l2=True, l3="deny") is False


def test_mutant_c_manifest_absent_plus_live_true_offers():
    assert _merge_search(l2=True, l3=None) is True


def test_mutant_d_evidence_without_handler_denies():
    assert _merge_search(l2=True, l3="offer", handler=False) is False


def test_mutant_e_user_deny_narrows_an_offer():
    assert _merge_search(l1=False, l2=True, l3="offer") is False
    # (raw-provider claude_code keying is proven at handler_gate + resolver level)


def test_mutant_f_numeric_widenable_first_defined_wins_and_user_tops():
    merged, prov = merge_axes(
        user={"context_window": 1_000_000},
        live={"context_window": 200_000},
        manifest={"context_window": 128_000},
        floor={"context_window": 128_000},
        handler_search_allowed=True,
    )
    assert merged["context_window"] == 1_000_000  # widenable: L1 wins


def test_widenable_interleaves_partial_layers():
    merged, prov = merge_axes(
        user={},
        live={"vision": True},
        manifest={"temperature_max": 1.0},
        floor={"vision": False, "temperature_max": 2.0, "native_search": False},
        handler_search_allowed=True,
    )
    assert merged["vision"] is True            # from live
    assert merged["temperature_max"] == 1.0    # from manifest
    from server.engine_rebuild.capabilities.profile import Layer
    assert prov["vision"] is Layer.LIVE
    assert prov["temperature_max"] is Layer.MANIFEST
    assert prov["native_search"] is Layer.FLOOR


def test_provenance_records_overruled_user_declaration_on_A_axis():
    """Catch C hook: user declared TRUE on [A] with no evidence -> result False,
    provenance = USER_OVERRULED -- the DISTINCT state the UI renders as
    'declared by you -- overridden by provider authority'. FLOOR is reserved
    for denied-by-absence/cache-miss ('capabilities unavailable'). The two
    must never be conflated (Helper family-verify fold 2026-07-01)."""
    merged, prov = merge_axes(
        user={"native_search": True}, live={}, manifest={},
        floor={"native_search": False}, handler_search_allowed=True,
    )
    from server.engine_rebuild.capabilities.profile import Layer
    assert merged["native_search"] is False
    assert prov["native_search"] is Layer.USER_OVERRULED


def test_floor_provenance_reserved_for_absence_not_overrule():
    """The complement: NO user declaration + no evidence -> FLOOR (state b)."""
    merged, prov = merge_axes(
        user={}, live={}, manifest={},
        floor={"native_search": False}, handler_search_allowed=True,
    )
    from server.engine_rebuild.capabilities.profile import Layer
    assert merged["native_search"] is False
    assert prov["native_search"] is Layer.FLOOR


from server.engine_rebuild.capabilities.resolver import resolve


def _record(provider="openai", model="gpt-5", **extra):
    rec = {"provider": provider, "model": model, "api_key": "k"}
    rec.update(extra)
    return rec


def test_resolver_returns_profile_with_provenance():
    p = resolve("gpt-5", _record())
    assert p.model_id == "gpt-5"
    assert p.routing_provider == "openai"
    assert p.provenance  # every resolved axis carries a deciding layer


def test_resolver_vertex_two_field_split():
    """Boundary test (spec Sec 11.7): routing stays vertex; capabilities key on
    the underlying google family (agent_capabilities.py:178-185 behavior)."""
    p = resolve("publishers/google/models/gemini-3-pro",
                _record(provider="google", model="publishers/google/models/gemini-3-pro"))
    assert p.routing_provider == "vertex"
    assert p.capability_family == "google"


def test_resolver_claude_code_search_denied_via_raw_provider():
    """Mutant (e) at the resolver level: detected anthropic, raw claude_code."""
    p = resolve("claude-opus-4-6", _record(provider="claude_code", model="claude-opus-4-6"))
    assert p.search_max_uses_supported is False
    assert p.native_search is False


def test_resolver_user_override_block_narrows_but_never_widens():
    # Carrier model MUST have no search evidence anywhere, else native_search is
    # legitimately offered by evidence (not a widen) and the [A]-cannot-widen
    # property is untestable. gpt-5 IS Responses-search-capable (seeded offer at
    # Task 6), so it would resolve native_search=True by evidence and collide
    # with tripwire-1 parity. deepseek-chat has NO search capability on any layer
    # -> the user's True declaration is the sole candidate, so False proves the
    # widen-prohibition cleanly. (Test-carrier fix; merge formula untouched.)
    rec = _record(provider="deepseek", model="deepseek-chat")
    rec["capability_overrides"] = {"native_search": True, "vision": True}
    p = resolve("deepseek-chat", rec)
    assert p.native_search is False   # [A]: cannot widen
    assert p.vision is True           # [W]: user wins


def test_resolver_missing_cache_degrades_to_floor_with_provenance():
    from server.engine_rebuild.capabilities.profile import Layer
    p = resolve("totally-unknown-model", _record(provider="openai", model="totally-unknown-model"))
    assert p.provenance.get("tool_calling") in (Layer.FLOOR, Layer.MANIFEST)


def test_resolver_manifest_cached_across_calls():
    """Cache correctness (not identity): two resolves see the same manifest."""
    p1 = resolve("gpt-5", _record())
    p2 = resolve("gpt-5", _record())
    assert p1.native_search == p2.native_search
    assert p1.context_window == p2.context_window


# --- TRIPWIRE 1 (spec Sec 11.1, Helper-widened oracle) -------------------
# RETIRED at B3.5-iii (ADR-029 sanctioned tripwire evolution; this slice's plan
# ADDENDUM R6). The former `_PARITY_MODELS` + `test_tripwire1_seed_parity_all_paths`
# was a LIVE old-vs-new comparison: it called `get_model_config(model_id)` as the
# "old" oracle and `resolve()` as the "new". Since B3a made `get_model_config` a
# VIEW over `resolve()`, that comparison turned tautological, and it imported
# `MODEL_PROFILES` (deleted at B3.5-iii) as both its parametrize domain and its
# `is_real` gate -- so it cannot survive the deletion.
#
# Its DURABLE successor is `test_b3a_view_parity.py` (`test_resolve_matches_frozen_oracle`
# + `test_get_model_config_matches_frozen_oracle`), which replays the SAME 61-id
# domain (all 51 real + 10 hypothetical/blanket ids) against the COMMITTED frozen
# snapshot (`parity_oracle_snapshot.json`, frozen from the OLD path before the B3a
# view landed) using the SAME axis-class split (ADR-054). The frozen snapshot is a
# non-live oracle, so the regression guard stays REAL through the irreversible
# delete -- strictly stronger than the tautological live comparison this replaces.
#
# The layer-only blanket-hypothetical guard below (no MODEL_PROFILES dependency)
# is KEPT unchanged: it enforces that the bare-family blanket entries carry the
# full widenable set (the ADR-054 2026-07-07 corollary's silent-downgrade guard).


@pytest.mark.parametrize("model_id,blanket", [
    ("claude-6-ultra", "claude-"),
    ("deepseek-v4-future", "deepseek-"),
])
def test_tripwire1_blanket_hypotheticals_reach_bare_family(model_id, blanket):
    """ADR-054 corollary guard: the blanket-reaching oracle cases MUST longest-prefix
    onto the BARE family entry, not a profiled stem. If a future manifest edit adds a
    profiled entry that captures one of these ids, the tripwire silently reverts to its
    blind spot -- this assertion fails loud instead. The bare family entry must also
    carry the FULL widenable set (the B1 defect was its absence)."""
    from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest
    m = load_manifest()
    match = match_manifest(m, model_id)
    assert match.matched_key == blanket, \
        f"{model_id} must reach the bare '{blanket}' blanket, got {match.matched_key!r}"
    # the blanket must carry the widenable axes old code inherits per-family
    for axis in ("max_output_tokens", "vision", "thinking_supported"):
        assert axis in match.axes, \
            f"bare '{blanket}' blanket missing widenable axis {axis!r} (silent-downgrade defect)"


# test_b1_lands_dark_no_runtime_importers DELETED at B3a (2026-07-10).
# Its contract ("no runtime module imports capabilities/ yet -- B3 re-points")
# expired at the first consumer wiring: B3a makes model_router.get_model_config a
# VIEW over capabilities.resolve, so server/engine_rebuild/model_router.py now
# legitimately imports the package. The dark-landing invariant is superseded by
# test_b3a_view_parity (the layer is live and parity-proven).
