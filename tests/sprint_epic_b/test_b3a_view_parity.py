"""B3a tripwire: resolve() (and post-view get_model_config) match the FROZEN
pre-B3a oracle snapshot. Survives B3.5's deletion of the old resolvers.

ORACLE = the committed snapshot of the OLD get_model_config path
(tools/freeze_epic_b_parity_oracle.py, run once against the UNMODIFIED router).
Once B3a makes get_model_config a VIEW over resolve(), the live B1 tripwire-1
comparison (resolve vs get_model_config) turns tautological; this frozen
snapshot keeps the regression guard REAL through the irreversible B3.5 delete.

PARITY IS AXIS-CLASS-SPLIT, NOT strict `==` (ADR-054, ADR-022). The naive
bit-identical oracle is unsatisfiable because the NEW capability layer
INTENTIONALLY improves on the old path for two ratified reasons:
  - hypothetical / blanket-reached ids (no MODEL_PROFILES entry): old
    catalog.get_context_window is exact-else-FLAT-128000 (no family logic), so
    old under-reports a future id's context that new's longest-prefix correctly
    inherits (claude-opus-4-9 -> 200000, grok-4-0709 -> 256000). That is the
    intended advancement (spec Sec 1) -> NON-REGRESSION (new >= old), not ==.
  - deepseek-reasoner temperature (class-5 schema reconciliation): old
    temperature_max=None (temp stripped) is represented in the richer schema as
    temperature_supported=False. Assert the reconciled field, not the raw None.
This mirrors test_b1_capability_module.test_tripwire1_seed_parity_all_paths --
same split, same axis classes, snapshot as the oracle instead of live old code.

modelsense-floor (2026-09-27) SUPERSEDES the first reason for hypothetical ids
with no manifest row of their own: the LA ruled (plan
docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md,
"Astra review amendment") that an unknown model gets the SAFE FLOOR, not a
neighbour's row. Those ids assert the floor here; real ids and hypothetical
ids that ARE a listed model (a dated snapshot) keep the split below.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.family import match_family
from server.engine_rebuild.capabilities.floor import floor_layer
from server.engine_rebuild.capabilities.manifest import load_manifest
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.model_router import get_model_config, request_output_cap

_SNAP = json.loads(
    Path("tests/sprint_epic_b/parity_oracle_snapshot.json").read_text(encoding="utf-8")
)

# B3.5-iii: the "real profiled model" set, FROZEN as a committed literal so this
# tripwire survives the irreversible deletion of MODEL_PROFILES. Captured from
# ``sorted(MODEL_PROFILES)`` at the B3.5-iii self-contain commit and asserted
# equal to it one-time at that commit (while both truths were alive). The
# is_real gate below (CLASS 2 real -> ==, CLASS 3 hypothetical -> non-regression)
# now reads this literal instead of importing the deleted dict.
_FROZEN_REAL_IDS: frozenset[str] = frozenset({
    "claude-3-haiku", "claude-3-opus", "claude-3-sonnet", "claude-haiku-3.5",
    "claude-haiku-4", "claude-haiku-4-5", "claude-opus-4", "claude-opus-4-6",
    "claude-opus-4-7", "claude-opus-4.5", "claude-opus-4.6", "claude-opus-4.7",
    "claude-sonnet-4", "claude-sonnet-4-6", "claude-sonnet-4.5", "claude-sonnet-4.6",
    "deepseek-chat", "deepseek-reasoner", "default", "gemini", "gemini-1.5-pro",
    "gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro", "gemini-3-flash",
    "gemini-3-pro", "gemini-3.1-pro", "gemini-3.5-flash", "gpt-4-turbo", "gpt-4o",
    "gpt-4o-mini", "gpt-5", "gpt-5.1", "gpt-5.2", "grok", "grok-3", "grok-3-mini",
    "grok-4", "grok-4-1-fast", "grok-4-1-fast-reasoning", "grok-4-1-reasoning-gdep",
    "grok-4-fast", "haiku", "o1", "o1-mini", "o1-preview", "o3", "o3-mini",
    "o4-mini", "opus", "sonnet",
})


# Deliberate corrections to the frozen oracle, each read from the vendor's own
# page; the oracle file itself stays frozen. modelsense-floor attempt 3, item 10:
# ai.google.dev/gemini-api/docs/models/gemini-3-pro-preview (the gemini-3-pro
# row's API id) and .../gemini-3.5-flash, read 2026-09-27: "Output token limit
# 65,536" (the old 8192 was a placeholder).
_VENDOR_CORRECTED: dict[str, dict] = {
    "gemini-3-pro": {"max_output_tokens": 65_536},
    "gemini-3.5-flash": {"max_output_tokens": 65_536},
    # reasonday-d3 fix 1, the claude-api reference read 2026-11-18 (as quoted in
    # the reasonday-d3 plan revision): shared/models.md "Claude Haiku 4.5 ... no
    # `effort` parameter"; shared/model-migration.md "Sonnet 4.5 had no `effort`
    # parameter" -- effort began with Opus 4.5, so Haiku 4 / 4.5, Opus 4 and
    # Sonnet 4 / 4.5 take none (the old True was the router's guess).
    **{m: {"supports_effort": False} for m in (
        "claude-haiku-4", "claude-haiku-4-5", "claude-opus-4", "claude-sonnet-4",
        "claude-sonnet-4.5", "haiku")},
    # aimakeup-d fix round 1, platform.claude.com/docs/en/build-with-claude/thinking
    # #sampling-parameters read 2026-12-01: Opus 4.7 returns a 400 for any
    # non-default temperature or top-p, so the view strips it (temperature_max None).
    **{m: {"temperature_max": None} for m in ("claude-opus-4-7", "claude-opus-4.7")},
}
# The oracle's key -> the manifest axis it stands for, where the names differ.
_ROW_AXIS = {"supports_effort": "effort_supported"}


def _expected(model_id: str) -> dict:
    return {**_SNAP[model_id], **_VENDOR_CORRECTED.get(model_id, {})}


def test_every_vendor_correction_changes_the_oracle_and_matches_the_row():
    rows = load_manifest().entries
    for model_id, fixed in _VENDOR_CORRECTED.items():
        row = rows.get(model_id) or rows[model_id.replace(".", "-")]
        for axis, value in fixed.items():
            assert _SNAP[model_id][axis] != value, f"{model_id} {axis}: not a correction"
            if axis == "temperature_max" and value is None:   # stripped = not supported
                assert row["axes"]["temperature_supported"] is False, model_id
                continue
            assert row["axes"][_ROW_AXIS.get(axis, axis)] == value,                 f"{model_id} {axis}: row disagrees"


def _runs_at_floor(model_id: str, is_real: bool) -> bool:
    """A hypothetical id with no row of its own that continues no known line
    (newmodels N1 replaces modelsense-floor: a continuing id is ASSUMED)."""
    m = match_family(load_manifest(), model_id)
    return not is_real and not m.same_model and not m.assumed_key


def _assumed_from(model_id: str, is_real: bool) -> str:
    """newmodels N1: the row a hypothetical newer release is assumed from."""
    m = match_family(load_manifest(), model_id)
    return "" if is_real or m.same_model else m.assumed_key


def _floor_row() -> dict:
    f = floor_layer()
    return {"context_window": f["context_window"],
            "max_output_tokens": f["max_output_tokens"],
            "thinking": False, "effort": False, "vision": False,
            "search": False, "max_uses": False}


def _widenable(new_v, old_v, model_id, axis, is_real):
    """CLASS 2 (real -> bit-identical) vs CLASS 3 (hypothetical -> non-regression)."""
    if is_real:
        assert new_v == old_v, f"{model_id} {axis} (real -> ==): {new_v!r} != {old_v!r}"
    else:
        assert new_v >= old_v, \
            f"{model_id} {axis} (hypothetical -> non-regression): new {new_v!r} < old {old_v!r}"


@pytest.mark.parametrize("model_id", sorted(_SNAP))
def test_resolve_matches_frozen_oracle(model_id):
    exp = _expected(model_id)
    is_real = model_id in _FROZEN_REAL_IDS
    p = resolve(model_id, {"provider": exp["provider"], "model": model_id, "api_key": "k"})

    row = _assumed_from(model_id, is_real)
    if row:
        q = resolve(row, {"provider": exp["provider"], "model": row, "api_key": "k"})
        for axis in ("context_window", "max_output_tokens", "thinking_supported",
                     "effort_supported", "vision", "native_search"):
            assert getattr(p, axis) == getattr(q, axis), f"{model_id} {axis} (assumed from {row})"
        assert p.provenance["context_window"] is Layer.ASSUMED, model_id
        return

    if _runs_at_floor(model_id, is_real):
        f = _floor_row()
        if p.provenance.get("native_search") is Layer.ROUTE:
            f["search"] = p.native_search        # newmodels N2: the route's own fact
        for key, axis in (("thinking", "thinking_supported"), ("effort", "effort_supported")):
            if p.provenance.get(axis) is Layer.ROUTE:   # reasonday-a: the provider's knob
                f[key] = getattr(p, axis)
        got = {"context_window": p.context_window,
               "max_output_tokens": p.max_output_tokens,
               "thinking": p.thinking_supported, "effort": p.effort_supported,
               "vision": p.vision, "search": p.native_search,
               "max_uses": p.search_max_uses_supported}
        assert got == f, f"{model_id} (no row of its own -> the floor)"
        assert p.thinking_levels == () and p.thinking_level_default == ""
        return

    # CLASS 1 -- SEARCH axes (non-widenable security core): BIT-IDENTICAL for ALL.
    assert p.native_search == exp["supports_web_search"], f"{model_id} native_search"
    assert p.search_max_uses_supported == exp["supports_web_search_max_uses"], \
        f"{model_id} search_max_uses_supported"

    # CLASS 2/3 -- widenable.
    _widenable(p.context_window, exp["context_window"], model_id, "context_window", is_real)
    if p.provenance.get("max_output_tokens") is Layer.FLOOR:
        # modelsense-floor attempt 2: a row read from the vendor page that
        # states no output limit (grok-code-fast-1). The unknown limit is not
        # sent at all, so the provider's own default applies -- no regression.
        assert not is_real, f"{model_id}: a real model lost its output limit"
        assert request_output_cap(get_model_config(model_id)) is None, model_id
    else:
        _widenable(p.max_output_tokens, exp["max_output_tokens"], model_id, "max_output_tokens", is_real)
    _widenable(p.thinking_supported, exp["supports_thinking"], model_id, "thinking_supported", is_real)
    _widenable(p.effort_supported, exp["supports_effort"], model_id, "effort_supported", is_real)
    _widenable(p.vision, exp["supports_vision"], model_id, "vision", is_real)
    # thinking_levels (tuple) / default (str): == for ALL (hypotheticals are ()/'' -> never regress).
    assert list(p.thinking_levels) == exp["thinking_levels"], f"{model_id} thinking_levels"
    assert p.thinking_level_default == exp["thinking_level_default"], \
        f"{model_id} thinking_level_default"

    # CLASS 5 -- temperature (richer schema: stripped-temp is temperature_supported=False).
    if exp["temperature_max"] is None:
        assert p.temperature_supported is False, f"{model_id} temperature_supported"
    elif is_real:
        assert p.temperature_max == exp["temperature_max"], f"{model_id} temperature_max"
    else:
        assert p.temperature_max >= exp["temperature_max"], \
            f"{model_id} temperature_max (hypothetical -> non-regression)"


@pytest.mark.parametrize("model_id", sorted(_SNAP))
def test_get_model_config_matches_frozen_oracle(model_id):
    """The VIEW (old ModelConfig schema) vs the frozen snapshot -- same split.
    The view faithfully reconciles the sole class-5 model (deepseek-reasoner
    temperature_max -> None), so old-schema temperature stays bit-identical for
    every real model."""
    exp = _expected(model_id)
    is_real = model_id in _FROZEN_REAL_IDS
    cfg = get_model_config(model_id)

    assert cfg.provider.value == exp["provider"], f"{model_id} provider"
    row = _assumed_from(model_id, is_real)
    if row:
        known = get_model_config(row)
        for axis in ("context_window", "max_output_tokens", "supports_thinking",
                     "supports_effort", "supports_vision", "supports_web_search"):
            assert getattr(cfg, axis) == getattr(known, axis), f"{model_id} {axis} (assumed from {row})"
        return
    if _runs_at_floor(model_id, is_real):
        f = _floor_row()
        p = resolve(model_id, {"provider": exp["provider"], "model": model_id, "api_key": "k"})
        if p.provenance.get("native_search") is Layer.ROUTE:
            f["search"] = cfg.supports_web_search == p.native_search and p.native_search
        for key, axis in (("thinking", "thinking_supported"), ("effort", "effort_supported")):
            if p.provenance.get(axis) is Layer.ROUTE:   # reasonday-a: the provider's knob
                f[key] = getattr(p, axis)
        got = {"context_window": cfg.context_window,
               "max_output_tokens": cfg.max_output_tokens,
               "thinking": cfg.supports_thinking, "effort": cfg.supports_effort,
               "vision": cfg.supports_vision, "search": cfg.supports_web_search,
               "max_uses": cfg.supports_web_search_max_uses}
        assert got == f, f"{model_id} (no row of its own -> the floor)"
        assert tuple(cfg.thinking_levels) == () and cfg.thinking_level_default == ""
        return
    # CLASS 1 -- SEARCH: BIT-IDENTICAL for ALL.
    assert cfg.supports_web_search == exp["supports_web_search"], f"{model_id} supports_web_search"
    assert cfg.supports_web_search_max_uses == exp["supports_web_search_max_uses"], \
        f"{model_id} supports_web_search_max_uses"

    # CLASS 2/3 -- widenable.
    _widenable(cfg.context_window, exp["context_window"], model_id, "context_window", is_real)
    if not cfg.max_output_known:  # unknown limit: not sent (see the resolve twin)
        assert not is_real and request_output_cap(cfg) is None, model_id
    else:
        _widenable(cfg.max_output_tokens, exp["max_output_tokens"], model_id, "max_output_tokens", is_real)
    _widenable(cfg.supports_thinking, exp["supports_thinking"], model_id, "supports_thinking", is_real)
    _widenable(cfg.supports_effort, exp["supports_effort"], model_id, "supports_effort", is_real)
    _widenable(cfg.supports_vision, exp["supports_vision"], model_id, "supports_vision", is_real)
    assert tuple(cfg.thinking_levels) == tuple(exp["thinking_levels"]), f"{model_id} thinking_levels"
    assert cfg.thinking_level_default == exp["thinking_level_default"], \
        f"{model_id} thinking_level_default"

    # CLASS 5 -- temperature: old schema. View reconciles deepseek-reasoner to None.
    if is_real:
        assert cfg.temperature_max == exp["temperature_max"], f"{model_id} temperature_max"
    else:
        assert cfg.temperature_max >= exp["temperature_max"], \
            f"{model_id} temperature_max (hypothetical -> non-regression)"
