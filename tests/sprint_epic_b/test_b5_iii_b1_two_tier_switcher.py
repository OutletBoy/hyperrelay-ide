"""Epic B Slice B5-iii-b1 -- the two-tier model switcher made visible everywhere.

Oracle = the B5-iii-b1 FIRE dispatch (2026-07-13) + spec Sec 8 (LOCKED Option 2:
durable default_model vs per-(chat, agent) active model) + spec Sec 15 ADDENDUM
(discontinued-while-SELECTED: WARN DON'T SWAP; absence is a signal not proof;
badge + re-pick; sends continue) -- ADR-022: expected-correct derives from the
intent, NEVER from the code under test.

Frontend source-introspection (the JS contract), mirroring the iii-a FAMILY-2
idiom (js source read by path):
  - Task 2: the shared model-pick-source resolution order (live -> catalog ->
    current) + the vertex publishers/ form + the keyless-GET (not verify) source.
  - Task 3: the settings-card switcher writes the DURABLE roster model via the
    agent-update route, NOT the per-(chat, agent) override map (two independent
    tiers -- spec Sec 8).
  - Task 4: provenance is visible-but-quiet; the Sec-15 possibly-retired badge is
    keyed on absent_model_ids; WARN, DON'T SWAP (no auto-write of any model field).
  - Task 5: the retired google_image_model reads are BANNED from all three files;
    the raw unmasked key label is BANNED from agent-edit.js.
"""
from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _src(rel):
    return (_ROOT / rel).read_text(encoding="utf-8")


def _extract_fn(src, name):
    """Body of `function <name>(...) { ... }` (brace-matched)."""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    depth, start = 0, m.end() - 1
    for j in range(m.end() - 1, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start:j + 1]
    return src[start:]


# ============================================================================
# TASK 2 -- catalog fallback: the switcher for EVERY provider
# ============================================================================

def test_resolve_order_live_then_catalog_then_current():
    """model-pick-source.resolveModels resolves the selectable list as
    live -> catalog -> current: the live refresh-capabilities list wins when
    non-empty; else the keyless known-models catalog; and the agent's CURRENT
    model is ALWAYS present (Sec-15: never drop / hide the active model)."""
    body = _extract_fn(_src("js/services/model-pick-source.js"), "resolveModels")
    assert body, "expected a resolveModels(agent) function"
    # the live refresh (the SAME discovery that carries the absence signal) is
    # attempted first; the keyless catalog is the fallback only when live is empty.
    i_live = body.find("_fetchRefresh")
    i_cat = body.find("fetchCatalogModels")
    assert i_live != -1 and i_cat != -1, "resolveModels must try live then catalog"
    assert i_live < i_cat, "live must be attempted BEFORE the catalog fallback"
    # the current model is unconditionally added when absent from the resolved list
    assert "unshift" in body, "the agent's current model must always be present"
    # every resolved entry carries provenance (the Task-4 visible-but-quiet source)
    assert "provenance" in body


def test_catalog_is_the_keyless_known_models_get_not_verify():
    """The fallback is the INSTANT keyless known-models GET (right latency class
    for a composer control), NOT the ~30s countTokens verify-models endpoint."""
    src = _src("js/services/model-pick-source.js")
    assert "/api/engine-rebuild/agent-capabilities/known-models" in src
    assert "verify-models" not in src, "must NOT use the countTokens verify endpoint"


def test_vertex_catalog_picks_take_the_publishers_form():
    """A Vertex agent's catalog picks resolve to the Vertex-routable publishers/
    form (mirror getAddFlowResolution): a bare gemini id detects GOOGLE, which a
    Vertex key is blocked on, so the picker must offer the routable id -- and only
    when the id is not already prefixed."""
    src = _src("js/services/model-pick-source.js")
    assert "publishers/google/models/" in src, "vertex catalog picks must be prefixed"
    assert re.search(r"startsWith\(\s*['\"]publishers/", src), (
        "the prefix must be conditional on the id lacking the publishers/ form")
    assert "vertex" in src.lower()


# ============================================================================
# TASK 3 -- the settings card switcher (durable tier)
# ============================================================================

def test_settings_card_switcher_writes_durable_model_via_update_route():
    """The settings-card model switcher writes the DURABLE roster model (the
    default_model tier) through the agent-update endpoint -- and NEVER the
    per-(chat, agent) override map. Two independent tiers (spec Sec 8)."""
    src = _src("js/components/settings-tabs/settings-ui.js")
    handler = _extract_fn(src, "updateAgentModel")
    assert handler, "expected an updateAgentModel(agentId, model) card handler"
    # writes the durable tier via the agent-update endpoint
    assert "/api/agents/manage" in handler
    assert re.search(r"action['\"]?\s*:\s*['\"]update['\"]", handler)
    assert re.search(r"\bmodel\b\s*:", handler), "must send the durable model field"
    # it must NEVER touch the per-(chat, agent) override map (that is iii-a's tier)
    assert "setChatActiveModel" not in handler
    assert "_chatActiveModels" not in handler


def test_settings_card_switcher_sits_above_personality_role_and_folds_display():
    """The model switcher renders directly ABOVE the Personality Role selector and
    folds the static Model display row (no duplicate model line)."""
    src = _src("js/components/settings-tabs/settings-ui.js")
    i_model = src.find("updateAgentModel('")
    i_role = src.find("updateAgentRole('")
    assert i_model != -1 and i_role != -1, "both card selects must exist in the template"
    assert i_model < i_role, "the model switcher must sit ABOVE the Personality Role select"
    # the static "Model:" <code> display row folded into the switcher (no duplicate)
    assert not re.search(r"Model:</span>\s*<code", src), (
        "the static Model display row must fold into the switcher")


def test_settings_card_switcher_populates_from_shared_source():
    """The card selects populate from the SAME model-pick-source resolution
    (live -> catalog -> current), so the durable and chat tiers agree on the list."""
    src = _src("js/components/settings-tabs/settings-ui.js")
    assert "ModelPickSource" in src and "resolveModels" in src
    assert "data-agent-model-select" in src, "each card select carries a populate hook"


# ============================================================================
# TASK 4 -- provenance + Sec-15 possibly-retired badge / re-pick
# ============================================================================

def test_provenance_grouped_visible_but_quiet():
    """Options carry provenance visibly-but-quietly via native optgroups that
    distinguish live-verified from catalog entries (consistent with the add-flow
    verified grid; no new colors/tokens)."""
    body = _extract_fn(_src("js/services/model-pick-source.js"), "appendModelOptions")
    assert body, "appendModelOptions must exist"
    assert "optgroup" in body, "provenance is grouped via native optgroups"
    assert "provenance" in body, "grouping keys on each entry's provenance"


def test_sec15_badge_keyed_on_absent_model_ids():
    """Sec-15: the possibly-retired signal derives from the refresh's
    absent_model_ids (absence is a SIGNAL). resolveModels flags the CURRENT model
    possiblyRetired iff it appears in absent_model_ids."""
    body = _extract_fn(_src("js/services/model-pick-source.js"), "resolveModels")
    assert "absent_model_ids" in body, "the retired signal must key on absent_model_ids"
    assert "possiblyRetired" in body, "resolveModels surfaces a possiblyRetired flag"


def test_sec15_warn_dont_swap_resolver_is_read_only():
    """WARN, DON'T SWAP (spec Sec 15): computing the possibly-retired signal NEVER
    auto-changes the user's selection. model-pick-source is a READ-ONLY resolver --
    it never writes the durable roster model NOR the per-(chat, agent) override; the
    only model writes are the user's explicit switches (updateAgentModel / the
    in-chat _onChatModelSelected)."""
    mps = _src("js/services/model-pick-source.js")
    assert "possiblyRetired" in mps
    assert "/api/agents/manage" not in mps, "the resolver must never write the durable model"
    assert "setChatActiveModel" not in mps, "the resolver must never write the override map"


def test_sec15_badge_present_on_both_surfaces():
    """The possibly-retired badge shows on the settings agent card AND beside the
    in-chat dropdown (spec Sec 15: badge on settings + chat controls)."""
    settings = _src("js/components/settings-tabs/settings-ui.js")
    index = _src("index.html")
    assert "data-model-retired-badge" in settings, "card badge hook missing"
    assert "chat-model-retired-badge" in index, "in-chat badge element missing"
    # the settings populate reveals the card badge without auto-writing any model
    populate = _extract_fn(settings, "_populateAgentCardModelSelects")
    assert "data-model-retired-badge" in populate or "possiblyRetired" in populate
    assert "updateAgentModel" not in populate, "revealing the badge must never auto-write"


# ============================================================================
# TASK 5 -- retirements + the edit-view key-label mask
# ============================================================================

def test_google_image_model_reads_retired_from_all_three_files():
    """The dead google_image_model affordances (a never-wired legacy stub) are
    retired from the edit and add-crud surfaces (the dead cortex panel was
    deleted in reasonday-d3). Server-side tolerance is untouched -- stored
    params stay valid; real image-gen arrives with the Multimodal Pack (W6)."""
    for rel in ("js/components/settings-tabs/agent-edit.js",
                "js/components/settings-tabs/agent-crud.js"):
        assert "google_image_model" not in _src(rel), (
            "retired google_image_model read still present in " + rel)


def test_edit_key_sharing_label_is_masked():
    """The edit-view key-sharing label shows a masked …last-4 tail (a short key
    masks entirely) -- identical rule to iii-b0 -- never the raw (server-redacted)
    key preview. The option VALUE + apply behavior are unchanged."""
    src = _src("js/components/settings-tabs/agent-edit.js")
    assert "rawKey.slice(-4)" in src, "the masked label must derive a last-4 tail"
    assert "${a.name} (${masked})" in src, "the label must interpolate the masked tail"
    # the raw unmasked key label is BANNED
    assert "(${keyPreview})" not in src, "the raw unmasked key label must be gone"
    assert "keyPreview" not in src, "the keyPreview variable is retired with the raw label"


# ---------------------------------------------------------------------------
# iii-b1 CQ remediations (2026-07-13): load-order tripwire, dead-code ban,
# vertex-prefix sync tripwire.
# ---------------------------------------------------------------------------

def test_model_pick_source_loads_before_its_consumers():
    """CQ catch: agent-roster.js consumes window.ModelPickSource with no runtime
    guard (deliberate -- a silent no-op would hide breakage; the roster sits at
    699/700 lines). The enforcement is THIS load-order tripwire instead: the
    classic-global script tag must precede agent-roster.js in index.html.
    Mutant: reorder the two <script> tags and this fails."""
    html = _src("index.html")
    pick = html.index("js/services/model-pick-source.js")
    roster = html.index("js/services/agent-roster.js")
    assert pick < roster, (
        "model-pick-source.js must load before agent-roster.js (classic-global "
        "dependency; no runtime guard exists by design)")


def test_dead_fetch_live_models_stays_deleted():
    """CQ catch: fetchLiveModels shipped with zero callers. Deleted; this ban
    keeps the extraction surface caller-honest (resolveModels wraps the live
    fetch internally -- the thin re-export was dead on arrival)."""
    src = _src("js/services/model-pick-source.js")
    assert "fetchLiveModels" not in src, "dead fetchLiveModels must stay deleted"


def test_vertex_prefix_logic_stays_in_sync_with_add_flow():
    """CQ catch: _toVertexForm (model-pick-source.js) deliberately mirrors
    getAddFlowResolution's vertex prefixing (agent-add-flow.js) without an
    import (territory + module-system split). This sync tripwire pins the
    SHARED literal in BOTH files so a rename/reshape in one flags the other.
    Mutant: change the prefix in either file and this fails."""
    prefix = "publishers/google/models/"
    pick = _src("js/services/model-pick-source.js")
    flow = _src("js/components/settings-tabs/agent-add-flow.js")
    assert pick.count(prefix) >= 1, "model-pick-source must carry the vertex prefix"
    assert flow.count(prefix) >= 1, "add-flow must carry the vertex prefix"
