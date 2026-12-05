"""Epic B Slice B5-ii-c -- manifest-derived KNOWN-MODELS endpoint + the visible
pick-list sites (source-introspection for the JS half; behavioral for the route).

ORACLE (ADR-022): every expected value derives from the B5-ii-c CONTRACT -- the
slice dispatch + the plan DESIGN-REFRESH ADDENDUM R10 -- NEVER from running the
code under test. The manifest DATA is a fixed input, not the oracle; the oracle
is the STATED rule ("family stems + bare aliases + the 'default' entry + UNKNOWN
attributions appear in NO list; google and vertex return the identical gemini
entries; anthropic returns the claude entries").

IMPLEMENTATION NOTE (verified at source, deviation-from-dispatch-mechanism to
PRESERVE the dispatch's BEHAVIORAL contract): the dispatch's stated filter
"exclude ids that detect UNKNOWN" does NOT by itself remove opus/haiku/sonnet/
default -- detect_provider() maps those to ANTHROPIC via model_router's
_ANTHROPIC_ALIASES set, not to UNKNOWN. known_models() therefore excludes the
canonical _ANTHROPIC_ALIASES set (opus/sonnet/haiku/default) AND stems AND any
UNKNOWN attribution -- which is exactly what the behavioral requirement asks for.
"""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ADD_FLOW_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.js"
# B5-iii-b0 (ADR-029 tripwire evolution): the add-flow module was decomposed into a
# 3-file family; the source-introspection reads follow the moved code to its new
# home (SAME assertions, family scope). See test_b5_ii_b_add_flow.py's note.
ADD_FLOW_SHELL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-shell.js"
ADD_FLOW_PICKS_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-pick-lists.js"
# B6-a3 (ADR-029 evolution): the family gained a fourth file (the Local branch).
ADD_FLOW_LOCAL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-local.js"

_ADD_FLOW_FAMILY = (ADD_FLOW_JS, ADD_FLOW_SHELL_JS, ADD_FLOW_PICKS_JS, ADD_FLOW_LOCAL_JS)


def _add_flow() -> str:
    # The add-flow component is now a 4-file family; introspection reads the family.
    return "\n".join(p.read_text(encoding="utf-8") for p in _ADD_FLOW_FAMILY)


# =========================================================================
# Task 1 -- the known-models resolver (pure)
# =========================================================================


def test_known_models_exported_and_callable():
    """known_models is a public entry point on the resolver module (the route
    stays thin -- it consumes this pure helper)."""
    from server.engine_rebuild import agent_capabilities as mod

    assert "known_models" in mod.__all__
    assert callable(mod.known_models)


def test_anthropic_returns_claude_entries():
    """provider=anthropic returns the concrete claude-* manifest entries; every
    id attributes to ANTHROPIC and the shape is {model_id, display_name}.

    Anchor spelling note (stale-test fix, 2026-09-23): C3-D1 (bc251e62,
    2026-07-28) deleted the manifest's duplicate dotted/hyphenated row pairs
    -- including "claude-sonnet-4.6" -- keeping the canonical hyphenated
    spelling "claude-sonnet-4-6" as the one row known_models() enumerates.
    match_manifest still resolves either spelling on LOOKUP; only the stored
    (and therefore listed) key changed."""
    from server.engine_rebuild.agent_capabilities import known_models
    from server.engine_rebuild.model_router import Provider, detect_provider

    models = known_models("anthropic")
    ids = {m["model_id"] for m in models}
    assert ids, "anthropic must return a non-empty known list"
    assert all(set(m.keys()) == {"model_id", "display_name"} for m in models)
    assert all(detect_provider(mid) is Provider.ANTHROPIC for mid in ids)
    # a couple of concrete anchors that must be present
    assert "claude-opus-4-8" in ids
    assert "claude-sonnet-4-6" in ids


def test_alias_stem_and_default_ids_appear_in_no_list():
    """The BEHAVIORAL contract (R10): bare aliases (opus/haiku/sonnet/default),
    the 'default' entry, and every family stem (a key ending '-') appear in NO
    provider's list. This is the crux the dispatch's UNKNOWN-only filter misses."""
    from server.engine_rebuild.agent_capabilities import known_models

    provs = ["anthropic", "google", "vertex", "openai", "deepseek", "xai"]
    all_ids = set()
    for p in provs:
        all_ids |= {m["model_id"] for m in known_models(p)}

    for noise in ("opus", "haiku", "sonnet", "default"):
        assert noise not in all_ids, f"{noise!r} is a bare alias -- must not list"
    # no family stem (key ending '-') survives
    assert not any(mid.endswith("-") for mid in all_ids), (
        "family stems (keys ending '-') must never appear as a pickable id")


def test_google_and_vertex_return_identical_gemini_lists():
    """R10: a Vertex key serves the google FAMILY, so provider=vertex returns the
    IDENTICAL list to provider=google (the gemini entries) -- a Vertex key now
    populates (the gap-3 fix)."""
    from server.engine_rebuild.agent_capabilities import known_models
    from server.engine_rebuild.model_router import Provider, detect_provider

    google = known_models("google")
    vertex = known_models("vertex")
    assert google == vertex, "vertex maps to the google family -- identical lists"
    assert google, "the google/vertex list must be non-empty (the gemini entries)"
    assert all(detect_provider(m["model_id"]) is Provider.GOOGLE for m in google)


def test_unknown_provider_returns_empty_list():
    """A provider with no manifest entries returns an empty list -- honest, not a
    fabricated catalog (200 at the route; [] here)."""
    from server.engine_rebuild.agent_capabilities import known_models

    assert known_models("cohere") == []
    assert known_models("") == []


def test_models_sorted_by_model_id():
    from server.engine_rebuild.agent_capabilities import known_models

    ids = [m["model_id"] for m in known_models("anthropic")]
    assert ids == sorted(ids), "known-models must be sorted by model_id"


def test_display_name_from_meta_else_empty():
    """display_name = the entry meta display_name when present, else '' (the
    client then shows the model_id). claude-opus-4-8 carries NO display_name in
    the manifest -> ''; a labelled entry carries its label.

    Anchor spelling note (stale-test fix, 2026-09-23): see
    test_anthropic_returns_claude_entries -- C3-D1 (bc251e62) canonicalised
    the listed key to "claude-sonnet-4-6" (hyphenated)."""
    from server.engine_rebuild.agent_capabilities import known_models

    by_id = {m["model_id"]: m["display_name"] for m in known_models("anthropic")}
    assert by_id["claude-opus-4-8"] == "", "no manifest display_name -> empty string"
    assert by_id["claude-sonnet-4-6"] == "Claude Sonnet 4.6"


# =========================================================================
# Task 1 -- the route branch (behavioral, via a capturing handler)
# =========================================================================


class _CapturingHandler:
    def __init__(self):
        self.status = None
        self.wfile = BytesIO()
        self.path = ""

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        pass

    def end_headers(self):
        pass

    def get_body(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _invoke_known(query: dict):
    from server.routes import engine_rebuild_agent_capabilities as route

    handler = _CapturingHandler()
    path = "/api/engine-rebuild/agent-capabilities/known-models"
    handler.path = path
    handled = route.handle_get(handler, path, query)
    return handled, handler


def test_route_known_models_serves_list():
    handled, handler = _invoke_known({"provider": ["anthropic"]})
    assert handled is True
    assert handler.status == 200
    body = handler.get_body()
    assert body["provider"] == "anthropic"
    assert isinstance(body["models"], list) and body["models"]
    assert set(body["models"][0].keys()) == {"model_id", "display_name"}


def test_route_known_models_vertex_populates():
    """The R10 gap-3 proof at the route: a vertex provider returns a non-empty
    list (the gemini entries) -- an empty dropdown was never required."""
    handled, handler = _invoke_known({"provider": ["vertex"]})
    assert handled is True
    assert handler.status == 200
    assert handler.get_body()["models"], "a vertex key must POPULATE known models"


def test_route_known_models_400_on_missing_provider():
    handled, handler = _invoke_known({})
    assert handled is True
    assert handler.status == 400


def test_route_known_models_path_present_in_source():
    """Tier-B tripwire: the route module carries the known-models path + delegates
    to known_models (guards against a silent removal of the branch)."""
    import inspect

    from server.routes import engine_rebuild_agent_capabilities as route

    src = inspect.getsource(route)
    assert "known-models" in src
    assert "known_models" in src


# =========================================================================
# Task 2 -- the three pick-list sites (agent-add-flow.js source tripwires)
# =========================================================================


def test_add_flow_fetches_known_models_endpoint():
    """The flow GETs the known-models endpoint to source the fallback pick lists."""
    src = _add_flow()
    assert "agent-capabilities/known-models" in src, (
        "the manual + vertex-fallback pick lists must fetch the known-models "
        "endpoint (manifest-derived catalog).")


def test_manual_branch_uses_a_visible_select():
    """The MANUAL branch is a visible <select> populated from known-models (not a
    type-only input / datalist). The free-text input (#aaf-manual-model) survives
    as the Custom path only."""
    src = _add_flow()
    assert "aaf-manual-model-select" in src, (
        "the manual branch must render a visible model <select> "
        "(#aaf-manual-model-select) fed by known-models.")
    assert "aaf-manual-model" in src, (
        "the free-text custom input (#aaf-manual-model) stays first-class for "
        "brand-new / unlisted ids.")
    # the superseded invisible datalist is gone
    assert 'list="aaf-manual-model-list"' not in src, (
        "the invisible datalist is superseded by the visible select.")


def test_detect_fallback_uses_a_visible_select():
    """The detect-branch manual fallback (manual_entry / listing-failed) populates
    a visible <select> from known-models so a Vertex key now POPULATES."""
    src = _add_flow()
    assert "aaf-detect-manual-select" in src, (
        "the detect-branch manual fallback must render a visible model <select> "
        "(#aaf-detect-manual-select) fed by known-models -- a Vertex key populates.")


def test_custom_option_reveals_free_text():
    """A 'Custom model id…' option keeps brand-new ids first-class -- selecting it
    reveals the free-text input."""
    src = _add_flow()
    assert "Custom model id" in src, (
        "each pick list must carry a 'Custom model id…' option that reveals the "
        "free-text input (unknown/brand-new ids stay first-class).")


def test_live_detected_list_still_consumes_response_models():
    """The DETECTED live list is UNCHANGED -- live wins when available; known-models
    is only the fallback source. populateModelSelect still consumes response.models."""
    src = _add_flow()
    assert "populateModelSelect" in src, (
        "the live model list (response.models) path must remain -- known-models "
        "is the fallback, not a replacement for the live catalog.")


def test_known_models_populate_carries_a_generation_guard():
    """A stale populate on a rapid provider switch must be discarded (reuse the
    flow's generation-token pattern) so an out-of-order known-models response
    never populates the wrong provider's list."""
    src = _add_flow()
    assert "_knownGen" in src or "AbortController" in src, (
        "the known-models populate must carry a generation guard so a stale "
        "out-of-order response is discarded.")


# --------------------------------------------------------------------------
# LIVE-UNION + re-entry fixes (LA live-caught 2026-07-11)
# --------------------------------------------------------------------------

def _write_cache(tmp_path, models: dict):
    import json
    (tmp_path / "capability_cache.json").write_text(json.dumps(
        {"models": {k: {"axes": {}, "display_name": v, "fetched_at": "t"}
                    for k, v in models.items()}}), encoding="utf-8")


def test_known_models_unions_live_discoveries(tmp_path):
    """Bug 2: a live-discovered day-one model (grok-4.5 class) MUST appear in
    the pick list for its provider on a later manual add -- else the user who
    just watched it auto-populate is told to type it (the R12-forbidden path)."""
    from server.engine_rebuild.agent_capabilities import known_models
    _write_cache(tmp_path, {"grok-4.5": "Grok 4.5"})
    ids = {m["model_id"]: m["display_name"]
           for m in known_models("xai", relay_dir=str(tmp_path))}
    assert ids.get("grok-4.5") == "Grok 4.5"          # live entry surfaced
    assert "grok-4" in ids                             # manifest arm intact


def test_known_models_live_union_filters_foreign_providers(tmp_path):
    from server.engine_rebuild.agent_capabilities import known_models
    _write_cache(tmp_path, {"grok-4.5": "Grok 4.5", "gpt-4o-mini": ""})
    ids = [m["model_id"] for m in known_models("xai", relay_dir=str(tmp_path))]
    assert "gpt-4o-mini" not in ids                    # attribution holds


def test_known_models_manifest_display_name_wins_over_live(tmp_path):
    from server.engine_rebuild.agent_capabilities import known_models
    _write_cache(tmp_path, {"grok-4": "SomeProviderName"})
    ids = {m["model_id"]: m["display_name"]
           for m in known_models("xai", relay_dir=str(tmp_path))}
    # the curated manifest name (non-empty) is not clobbered by the live one
    from server.engine_rebuild.capabilities.manifest import load_manifest
    curated = load_manifest().entries["grok-4"].get("display_name") or ""
    if curated:
        assert ids["grok-4"] == curated


def test_known_models_absent_cache_is_manifest_only(tmp_path):
    from server.engine_rebuild.agent_capabilities import known_models
    base = known_models("xai", relay_dir=str(tmp_path))   # empty dir = no cache
    assert base and all("grok" in m["model_id"] or "x" in m["model_id"]
                        for m in base)


def test_live_catalog_never_raises_on_corrupt_cache_shapes(tmp_path):
    """CQ finding #1 (2026-07-11): json.loads succeeds on a top-level LIST and on
    a non-dict "models" value -- the (OSError, ValueError) net catches neither.
    Every corrupt shape must degrade to {} (the documented "never raises"
    contract), never AttributeError through the endpoint."""
    from server.engine_rebuild.capabilities.live_cache import live_catalog
    cache = tmp_path / "capability_cache.json"

    for corrupt in ("[]", '{"models": ["a", "b"]}', '"just a string"',
                    '{"models": null}', "42"):
        cache.write_text(corrupt, encoding="utf-8")
        assert live_catalog(relay_dir=str(tmp_path)) == {}, (
            f"corrupt cache shape {corrupt!r} must degrade to {{}}, not raise")


def test_known_models_degrades_to_manifest_on_corrupt_cache(tmp_path):
    """The resilience property the union must NOT cost: a corrupt cache (partial
    write, legacy shape) leaves the pick-list endpoint serving the manifest-only
    list it served before the union existed -- never a 500."""
    from server.engine_rebuild.agent_capabilities import known_models
    (tmp_path / "capability_cache.json").write_text("[]", encoding="utf-8")
    ids = {m["model_id"] for m in known_models("xai", relay_dir=str(tmp_path))}
    assert "grok-4" in ids, "manifest arm must survive a corrupt cache"


def test_live_layer_and_display_name_never_raise_on_corrupt_shapes(tmp_path):
    """The same wrong-shape gap existed pre-union in the resolve() hot-path
    readers (CQ #1 follow-up note) -- all three readers share _read_models now."""
    from server.engine_rebuild.capabilities.live_cache import (
        live_display_name, live_layer)
    cache = tmp_path / "capability_cache.json"
    for corrupt in ("[]", '{"models": ["a", "b"]}'):
        cache.write_text(corrupt, encoding="utf-8")
        assert live_layer("grok-4", relay_dir=str(tmp_path)) == {}
        assert live_display_name("grok-4", relay_dir=str(tmp_path)) == ""


def test_add_flow_wiring_guard_is_dom_anchored():
    """Bug 1: the once-guard must live on the DOM node (dataset.aafWired), NOT a
    module flag -- renderSettingsUI() rebuilds the add view's DOM after a save,
    killing listeners while a module flag stays true (the frozen second add)."""
    src = _add_flow()  # ADR-029: read the whole family (the guard lives in the core).
    assert "dataset.aafWired" in src
    assert "_wired" not in src, "the module-level once-guard must be gone"
