"""B3.5-ii tripwires -- capability-axes-through-layer re-points (Task 2.1 + 2.2 + R3 delta-2).

This is the SECOND of the three sequential B3.5 dispatches. It re-points the last
capability consumers onto the resolution layer WITHOUT deleting the old truth
(MODEL_PROFILES / the prefix tuples survive until B3.5-iii). Every assertion here
runs while BOTH truths are alive.

ORACLE PROVENANCE (ADR-022 -- current code is NEVER the oracle):
  - thinking_supported / thinking_adaptive parity: the oracle is the FROZEN
    MODEL_PROFILES *data* (``profile.supports_thinking`` / ``.supports_adaptive``),
    i.e. the model-capability intent that the manifest seed captured -- NOT the old
    ``_lookup_profile_flag`` code path (which this slice deletes).
  - should_redact_thinking delta-2: the oracle is THIS dispatch / the B3.5 plan
    ADDENDUM R3 (LA-ratified Option A: adopt-layer semantics where the old exact-only
    ``.get`` was a coverage gap). The two intended flips are named literals.
  - model_web_search_capable parity: the oracle is the literal semantics of the old
    ``_XAI_/_OPENAI_RESPONSES_SEARCH_PREFIXES`` tuples (Task 2.2 / ADDENDUM R1), pinned
    as explicit True/False expectations.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.model_router import (
    Provider,
    detect_provider,
    model_web_search_capable,
)
from server.engine_rebuild.thinking_config import should_redact_thinking

# B3.5-iii: FROZEN oracle sidecar (supports_thinking / supports_adaptive per id),
# captured from MODEL_PROFILES at the self-contain commit while both truths were
# alive. Post-deletion this file is the durable frozen-oracle regression tripwire
# that the layer keeps resolving what the old truth said (ADR-022 -- the oracle is
# the frozen model-capability INTENT the manifest seed captured, never live code).
# The sidecar keys were asserted == sorted(MODEL_PROFILES) at that commit.
_ORACLE = json.loads(
    (Path(__file__).parent / "b3_5_repoints_oracle.json").read_text(encoding="utf-8")
)


def _record(model_id: str) -> dict:
    """Mirror thinking_config's real call shape: record provider from detect_provider."""
    return {"provider": detect_provider(model_id).value, "model": model_id}


# ---------------------------------------------------------------------------
# Task 2.1 -- thinking axes re-pointed through resolve()
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_thinking_supported_parity_over_model_profiles(model_id):
    """resolve().thinking_supported == the frozen supports_thinking datum, all ids."""
    oracle = _ORACLE[model_id]["supports_thinking"]
    assert resolve(model_id, _record(model_id)).thinking_supported == oracle, model_id


@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_thinking_adaptive_parity_over_model_profiles(model_id):
    """resolve().thinking_adaptive == the frozen supports_adaptive datum, all ids."""
    oracle = _ORACLE[model_id]["supports_adaptive"]
    assert resolve(model_id, _record(model_id)).thinking_adaptive == oracle, model_id


def test_thinking_dated_variant_inherits_base():
    """A dated variant resolves the same thinking axes as its base (longest-prefix
    parity -- the old _lookup_profile_flag prefix fallback, preserved)."""
    base = "claude-sonnet-4-6"
    dated = "claude-sonnet-4-6-20250514"
    bp = resolve(base, _record(base))
    dp = resolve(dated, _record(dated))
    assert dp.thinking_supported == bp.thinking_supported is True
    assert dp.thinking_adaptive == bp.thinking_adaptive is True


@pytest.mark.parametrize("dated,base", [
    # Spec-1 (B3.5-iii): R4 claimed these 3 dated variants "PROBED AND HOLDS" but
    # only claude-sonnet-4-6-20250514 shipped a tripwire. Pin the narrower
    # dated-variant longest-prefix corner for the other three (each inherits its
    # base's thinking axes bit-identically). Oracle = the base model's frozen
    # supports_thinking/supports_adaptive datum (ADR-022).
    ("claude-opus-4-6-20260101", "claude-opus-4-6"),
    # modelsense-floor: gemini-2.5-pro-preview-0506 (a preview label, not a
    # bare date) has no row of its own and runs at the floor; an OpenAI
    # YYYY-MM-DD snapshot takes its place as the third date shape.
    ("gpt-5-2025-08-07", "gpt-5"),
    ("grok-4-0709", "grok-4"),
])
def test_thinking_dated_variant_inherits_base_extra(dated, base):
    dp = resolve(dated, _record(dated))
    bp = resolve(base, _record(base))
    assert dp.thinking_supported == bp.thinking_supported, f"{dated} thinking_supported"
    assert dp.thinking_adaptive == bp.thinking_adaptive, f"{dated} thinking_adaptive"


def test_thinking_unknown_id_disabled():
    """A wholly-unknown id behaves as before: no thinking, no adaptive."""
    unknown = "totally-unknown-model-zzz"
    p = resolve(unknown, _record(unknown))
    assert p.thinking_supported is False
    assert p.thinking_adaptive is False


def test_thinking_config_no_longer_imports_model_profiles():
    """thinking_config is fully off MODEL_PROFILES (import + both use-sites removed)."""
    import server.engine_rebuild.thinking_config as tc

    assert "MODEL_PROFILES" not in inspect.getsource(tc)


# ---------------------------------------------------------------------------
# R3 delta-2 -- should_redact_thinking re-pointed (INTENDED behavior change)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_should_redact_non_regression_over_model_profiles(model_id):
    """NON-REGRESSION GUARD: over every MODEL_PROFILES id the new value must NOT be
    False where the old exact-only value was True. old(exact key) == the profile's
    supports_thinking datum. A thinking model that STOPS being redacted is a NEW leak."""
    old = _ORACLE[model_id]["supports_thinking"]  # exact-key .get == the frozen datum
    new = should_redact_thinking(model_id)
    assert not (old and not new), f"{model_id}: redaction narrowed True->False (new leak)"


def test_should_redact_delta2_flagship_flips():
    """The two intended delta-2 flips (oracle = ADDENDUM R3): exact-miss flagships,
    False under the old exact-only .get, are now True (thinking stripped from history)."""
    assert should_redact_thinking("claude-opus-4-8") is True
    # modelsense-floor: claude-sonnet-4-8 has no row of its own; reasonday-a:
    # it thinks by the Anthropic route's knob, so it can produce thinking
    # blocks a history builder may drop.
    assert should_redact_thinking("claude-sonnet-4-8") is True


# ---------------------------------------------------------------------------
# Task 2.2 -- model_web_search_capable becomes a view over search_via_responses_api
# ---------------------------------------------------------------------------

# modelsense-floor attempt 2: grok-code-fast-1, grok-4.5 and gpt-4.1-mini have
# rows of their own now, each citing where its web search comes from (the
# OpenAI model page; the repo's S2.5b xAI search record), so the IDE takes no
# step back for models it offers.
_WS_TRUE = ("grok-4", "grok-code", "gpt-5", "gpt-4.1",
            "grok-code-fast-1", "grok-4.5", "gpt-4.1-mini")
# gpt-4o added per ADDENDUM R1 (OpenAI non-Responses -> False).
_WS_FALSE = (
    "grok-3", "gpt-5-search-api", "claude-opus-4-6",
    "gemini-3-pro", "deepseek-chat", "gpt-4o",
)


@pytest.mark.parametrize("model_id", _WS_TRUE)
def test_web_search_capable_true(model_id):
    assert model_web_search_capable(model_id, detect_provider(model_id)) is True


@pytest.mark.parametrize("model_id", _WS_FALSE)
def test_web_search_capable_false(model_id):
    assert model_web_search_capable(model_id, detect_provider(model_id)) is False


def test_web_search_capable_empty_model_id_guard():
    """The empty-model_id -> False guard is preserved byte-for-byte."""
    assert model_web_search_capable("", Provider.OPENAI) is False


# ---------------------------------------------------------------------------
# Task 2.2 / ADDENDUM R10 -- FULL-DOMAIN parity + the per-entry seed regression
#
# The caller-test subset (test_responses_routing.py) is EXACTLY what hid the 6th
# regressing id (grok-4-fast) at B3.5-ii. The domain is EVERY MODEL_PROFILES id,
# not a hand-picked sample. The oracle (ADR-022) is the LITERAL semantics of the
# deleted prefix tuples (_XAI_/_OPENAI_RESPONSES_SEARCH_PREFIXES), frozen here as
# code so it is independent of the live gate this slice re-points.
# ---------------------------------------------------------------------------

# Frozen oracle = the old prefix gate's exact semantics (model_router.py pre-2.2).
_OLD_XAI_PREFIXES = ("grok-4", "grok-code")
_OLD_OPENAI_PREFIXES = ("gpt-5", "gpt-4.1")


def _old_web_search_gate(model_id: str, provider: Provider) -> bool:
    """The literal semantics of the deleted _XAI_/_OPENAI_RESPONSES_SEARCH_PREFIXES
    tuples (ADR-022 oracle-from-intent -- NOT a call into the live view)."""
    if not model_id:
        return False
    mid = model_id.lower()
    if provider is Provider.XAI:
        return mid.startswith(_OLD_XAI_PREFIXES)
    if provider is Provider.OPENAI:
        if mid.startswith("gpt-5-search"):
            return False
        return mid.startswith(_OLD_OPENAI_PREFIXES)
    return False


# The SIX real profiled ids that longest-prefix-SHADOW the grok-4/gpt-5 stems and
# therefore under-seeded search_via_responses_api (ADDENDUM R10; grok-4-fast is the
# recursion-closing case the caller subset missed). Domain computed EXHAUSTIVELY:
# sweeping the old gate vs the layer over EVERY MODEL_PROFILES id yields exactly these.
_SIX_REGRESSORS = (
    "gpt-5.1", "gpt-5.2", "grok-4-1-fast",
    "grok-4-1-fast-reasoning", "grok-4-1-reasoning-gdep", "grok-4-fast",
)


@pytest.mark.parametrize("model_id", _SIX_REGRESSORS)
def test_layer_seeds_search_via_responses_api_for_shadowed_profiled_ids(model_id):
    """Per-entry seed (STEP 1): each shadowed profiled id resolves the ROUTING axis
    True on the layer. RED before the seed fix (floors False); GREEN after."""
    assert resolve(model_id, _record(model_id)).search_via_responses_api is True, model_id


@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_web_search_capable_full_domain_parity(model_id):
    """The re-pointed VIEW == the frozen old prefix gate for EVERY MODEL_PROFILES id.
    Fails if ANY real id flips vs the old gate (parity failure = STOP AND ESCALATE)."""
    prov = detect_provider(model_id)
    assert model_web_search_capable(model_id, prov) is _old_web_search_gate(model_id, prov), model_id


def test_web_search_capable_all_six_regressors_true():
    """All six (grok-4-fast NAMED -- the recursion-closing case) resolve True via the view."""
    for model_id in _SIX_REGRESSORS:
        assert model_web_search_capable(model_id, detect_provider(model_id)) is True, model_id


def test_web_search_capable_gpt5_search_api_excluded():
    """The CC-legacy dedicated search model stays False (gpt-5-search deny entry)."""
    assert model_web_search_capable("gpt-5-search-api", detect_provider("gpt-5-search-api")) is False


def test_web_search_capable_anthropic_google_never_route():
    """Representative Anthropic + Google ids never route to the Responses API."""
    assert model_web_search_capable("claude-opus-4-8", detect_provider("claude-opus-4-8")) is False
    assert model_web_search_capable("gemini-3.5-flash", detect_provider("gemini-3.5-flash")) is False


def test_web_search_capable_no_over_grant():
    """OVER-GRANT guard: no id that was old-gate-False resolves True after the seed."""
    for model_id in _ORACLE:
        prov = detect_provider(model_id)
        if not _old_web_search_gate(model_id, prov):
            assert model_web_search_capable(model_id, prov) is False, model_id
