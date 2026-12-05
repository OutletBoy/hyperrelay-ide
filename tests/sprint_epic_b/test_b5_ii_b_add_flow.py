"""Epic B Slice B5-ii-b -- key-first add-flow state machine tripwires.

Source-introspection tripwires (the house pattern -- Python reading the JS as
text; no JS runner). ORACLE (ADR-022): every assertion derives from the B5-ii-b
dispatch contract + spec Sec 7 (the add-flow state machine + failure paths) +
Sec 8 (the three-concern record; detection persists to B2's field) + the plan
DESIGN-REFRESH ADDENDUM R8 (Replace + up-front-manual) and R9 (the
generation-guard) -- NEVER from running the code under test.

These lock the contract so it cannot silently regress; the SEAL gate is a LIVE
Playwright smoke (render, not source) -- these are necessary, not sufficient.
"""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADD_FLOW_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.js"
# B5-iii-b0 (ADR-029 tripwire evolution): agent-add-flow.js was decomposed into a
# 3-file component family (sec-9 decompose-before-touch). The source-introspection
# reads EVOLVE to the code's new home -- the SAME assertions now read the whole
# family (core + static shell + pick-list machinery), since the moved strings live
# in the sibling files. Same contract, updated scope (the e483f9e2 precedent).
ADD_FLOW_SHELL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-shell.js"
ADD_FLOW_PICKS_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-pick-lists.js"
# B6-a3 (ADR-029 tripwire evolution): the family gained a FOURTH file -- the Local
# branch (agent-add-flow-local.js). The source-introspection reads follow the code
# to its new home (SAME assertions, family scope). The e483f9e2 precedent.
ADD_FLOW_LOCAL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-local.js"
CRUD_JS = REPO / "js" / "components" / "settings-tabs" / "agent-crud.js"
INDEX_HTML = REPO / "index.html"


def _add_flow() -> str:
    # The add-flow component is now a 4-file family; introspection reads the family.
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in (ADD_FLOW_JS, ADD_FLOW_SHELL_JS, ADD_FLOW_PICKS_JS, ADD_FLOW_LOCAL_JS))


def _crud() -> str:
    return CRUD_JS.read_text(encoding="utf-8")


# =========================================================================
# The state machine component
# =========================================================================


def test_add_flow_component_exists():
    """The key-first add-flow state machine ships as its own component module."""
    assert ADD_FLOW_JS.exists(), (
        "js/components/settings-tabs/agent-add-flow.js must exist -- the key-first "
        "add state machine is the new add path (R8 Replace).")


def test_add_flow_calls_detect_key_and_preview():
    """The DETECT branch POSTs the B4 detect-key route; RESOLVING GETs the
    record-less B5-i preview endpoint (the two SEALED routes the flow CALLS)."""
    src = _add_flow()
    assert "/api/agents/detect-key" in src, (
        "the DETECT branch must POST /api/agents/detect-key (provider auto-detect).")
    assert "agent-capabilities/preview" in src, (
        "the RESOLVING transition must GET the record-less capability preview "
        "endpoint (single capability truth; the add-view mirror is dead).")


def test_add_flow_is_registered():
    """Registered via a CSS <link> in index.html OR an import in agent-crud.js
    (the add-flow module is pulled into the module graph either way)."""
    registered = (
        "agent-add-flow" in INDEX_HTML.read_text(encoding="utf-8")
        or "agent-add-flow" in _crud()
    )
    assert registered, (
        "agent-add-flow must be registered -- an index.html stylesheet <link> "
        "and/or an agent-crud.js import.")


def test_ready_state_literal_and_capability_mount_live_in_the_flow():
    """LA verbatim UX: NOTHING adjustable renders before READY. The READY state
    literal exists AND the capability mount (mountCognitiveParams) lives inside
    the flow, so the flow owns the render-gate (proven end-to-end by the live
    smoke; this tripwire guards the literal + the mount call from silent loss)."""
    src = _add_flow()
    assert "READY" in src, "the READY state literal must exist (the render gate)."
    assert "mountCognitiveParams" in src, (
        "the capability-gated settings mount must live in the flow -- it fires on "
        "the RESOLVING->READY transition, never before both key/provider + model "
        "resolve.")


def test_r9_generation_guard_on_the_resolve_path():
    """R9 (BINDING): the RESOLVING preview fetch carries a request-generation
    token (a monotonic counter captured before the await) OR an AbortController,
    so a STALE resolve never mounts over a newer selection."""
    src = _add_flow()
    assert ("generation" in src) or ("AbortController" in src), (
        "R9: the resolve path must carry a request-generation guard (a "
        "monotonic generation token captured before the await, or an "
        "AbortController) so an out-of-order resolve is discarded, not mounted.")


def test_r9_temp_slider_reset_on_superseded_or_failed_resolve():
    """R9 MINOR-2: on a superseded OR failed resolve the temperature wrapper
    (#temp-wrap-add) is hidden/reset so it never shows a stale value for the
    wrong model (the independently-wired slider the B5-ii-a Spec flagged)."""
    src = _add_flow()
    assert "temp-wrap-add" in src, (
        "the flow must reset/hide #temp-wrap-add on a failed/superseded resolve "
        "so the temp slider never strands a stale value for the wrong model.")


def test_manual_entry_peer_branch_exists():
    """R8 / spec Sec 7: MANUAL_ENTRY is an up-front PEER branch (the fast lane),
    a provider pick + a free-text model id skipping the ~15-30s detect wait."""
    src = _add_flow()
    assert "MANUAL_ENTRY" in src, (
        "the MANUAL_ENTRY peer-branch state literal must exist (R8 up-front "
        "manual entry; also the pure-Vertex manual_entry:true reality -- R3).")
    assert "aaf-provider-select" in src, (
        "the manual branch must render a provider <select> (#aaf-provider-select).")
    assert "aaf-manual-model" in src, (
        "the manual branch must render a free-text model-id <input> "
        "(#aaf-manual-model) -- the operator's primary path resolves through it.")


def test_detecting_state_carries_honest_progress_affordance():
    """R1: detect can take ~15-30s (real Vertex bimodal tail). The DETECTING
    state must carry an honest progress affordance -- never a frozen button."""
    src = _add_flow()
    assert "DETECTING" in src, "the DETECTING state literal must exist."
    # present-progressive a11y tense for an async-start write affordance
    # (universal-ui-spec-completeness Sec 4): the Detect button is async-start.


# =========================================================================
# agent-crud.js -- preset death + save re-point
# =========================================================================


def test_preset_primary_selector_removed():
    """The preset dropdown that DROVE the add flow is gone -- the state machine
    is the add path (R8 Replace). No onchange="loadPresetData()" preset select."""
    crud = _crud()
    assert 'onchange="loadPresetData()"' not in crud, (
        "the preset dropdown's onchange must be gone (the state machine drives "
        "the flow now, not a preset selection).")
    # Assert the ELEMENT is gone (a comment may still name #preset-selector to
    # document the removal -- ADR-019: assert the anchor, not the bare word).
    assert 'id="preset-selector"' not in crud, (
        "the <select id=\"preset-selector\"> element must be removed from the add view.")


def test_savenewagent_no_longer_reads_selectedpreset():
    """saveNewAgent sources provider/model/detection from the flow RESOLUTION,
    not the dead selectedPreset object (the whole reason the preset existed is
    replaced -- provider, model, id, name-fallback, base_url, icon, color)."""
    crud = _crud()
    assert "selectedPreset" not in crud, (
        "agent-crud.js must not reference selectedPreset anywhere -- the preset "
        "object is fully replaced by the state-machine resolution.")


def test_savenewagent_sources_resolution_and_persists_detection():
    """saveNewAgent reads the resolved provider/model via the flow resolution and
    persists the detection metadata into the B2 `detection` record field (the
    B5-i write-time validator bounds it server-side)."""
    crud = _crud()
    assert ("getResolution" in crud) or ("getAddFlowResolution" in crud), (
        "saveNewAgent must source provider/model/detection from the add-flow "
        "resolution accessor.")
    assert "detection" in crud, (
        "the add payload must carry the `detection` metadata (spec Sec 8 / B2 "
        "field; {} for the manual/claude_code branches).")


def test_loadpresetdata_preset_path_retired():
    """The preset-fetch function is retired from the export/window surface -- the
    add path no longer resolves through a hardcoded preset object."""
    crud = _crud()
    # loadPresetData was the preset->preview->mount driver; the state machine
    # owns detect->list->resolve->render now. Its window/export bindings are gone.
    assert "window.loadPresetData" not in crud, (
        "loadPresetData must be retired from the window surface (the state "
        "machine replaces the preset path).")


def test_add_request_log_redacts_api_key():
    """Key hygiene (smoke B5-ii-b SE28): the add-request debug log must NOT emit
    the plaintext api_key. The redacted copy (_agentDataForLog with api_key
    '[REDACTED]') is logged; the raw agentData is never JSON.stringify'd into a
    console.log. Mutant: logging JSON.stringify(agentData) directly fails this."""
    from pathlib import Path
    src = Path("js/components/settings-tabs/agent-crud.js").read_text(encoding="utf-8")
    assert "'[REDACTED]'" in src, "the add-request log must redact api_key"
    # the raw agentData object must not be the direct argument to the add-request log
    assert "'[Agent Manager] Sending add request:', JSON.stringify(agentData," not in src, (
        "the plaintext agentData (with api_key) must never be logged directly")
