"""Sprint 12.7 S2c-ii -- Settings temperature parity + temperature_max single-source.

Backend tripwires (Tier A behavioral): the per-provider temperature_max capability
field (anthropic 1.0 / openai+google+xai+deepseek-chat 2.0 / deepseek-reasoner NULL),
sourced from the spec's §25 table (ADR-022 oracle: current code is NEVER the oracle).

Frontend tripwires (Tier B static-text): the hub descriptor migration + null-gate + pin
single-source export; the shared temperature-control module; the edit-view render + wire
+ dual-sync listener; the add-view server-preview capability sourcing + slider drive
(the add-view client stub + its DRIFT guard were EVOLVED per ADR-029 when the mirror was
deleted in Epic B B5-ii-a -- the server is now the single capability truth).
"""
from pathlib import Path

import pytest

from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.agent_capabilities import get_agent_capabilities

REPO = Path(__file__).resolve().parents[2]


class _FakeAgentManager:
    def __init__(self, agents): self._a = {a["id"]: a for a in agents}
    def get_agent(self, aid): return self._a.get(aid)


def _agent(model, *, aid="a", provider=None):
    r = {"id": aid, "model": model}
    if provider is not None: r["provider"] = provider
    return r


@pytest.mark.parametrize(("model", "expected"), [
    ("claude-opus-4-6", 1.0),            # anthropic 0-1.0
    ("gpt-5.1", 2.0),                    # openai 0-2
    ("gemini-3-flash-preview", 2.0),    # google 0-2
    ("grok-4", 2.0),                    # xai 0-2 (verified 2026-05-30)
    ("deepseek-chat", 2.0),             # deepseek chat 0-2
    ("deepseek-reasoner", None),        # temp STRIPPED -> honest-gate null
])
def test_model_config_temperature_max(model, expected):
    assert get_model_config(model).temperature_max == expected


def test_descriptor_surfaces_temperature_max():
    mgr = _FakeAgentManager([_agent("claude-opus-4-6", aid="x", provider="anthropic")])
    assert get_agent_capabilities("x", mgr)["temperature_max"] == 1.0


def test_vertex_gemini_temperature_max_via_bare_id():
    # the agent_capabilities bare-id normalization must make Vertex Gemini resolve to 2.0.
    mgr = _FakeAgentManager([_agent("publishers/google/models/gemini-3.5-flash", aid="v", provider="google")])
    assert get_agent_capabilities("v", mgr)["temperature_max"] == 2.0


def test_deepseek_reasoner_null_gate():
    mgr = _FakeAgentManager([_agent("deepseek-reasoner", aid="r", provider="deepseek")])
    assert get_agent_capabilities("r", mgr)["temperature_max"] is None


# ---------------------------------------------------------------------------
# Task 2 -- Hub migration: read the descriptor + null-gate + expose the pin rule
# ---------------------------------------------------------------------------

HUB_JS = REPO / "js" / "ui" / "llm-controls-section.js"


def test_hub_temp_reads_descriptor_and_retires_client_constant():
    js = HUB_JS.read_text(encoding="utf-8")
    assert "cap.temperature_max" in js, "the hub temp row MUST read cap.temperature_max (the descriptor)."
    assert "_TEMP_MAX_BY_PROVIDER" not in js, "the S2b client temp-range constant MUST be retired."
    assert "_temperatureMaxFor" not in js, "the S2b client temp-range function MUST be retired."


def test_hub_temp_null_gate():
    js = HUB_JS.read_text(encoding="utf-8")
    body = js[js.find("function _appendTemperatureRow"): js.find("function _appendRoleRow")]
    assert "temperature_max == null" in body or "temperature_max === null" in body or "temperature_max == undefined" in body, (
        "the hub temp row MUST honest-gate (return) when cap.temperature_max is null (deepseek-reasoner).")


def test_hub_temp_writer_untouched():
    js = HUB_JS.read_text(encoding="utf-8")
    # the sealed S2b writer stays; pure sovereignty carry stays stripped
    assert "function _writeTemperature" in js
    assert "_lastActiveEffort" not in js and "_clampEffort" not in js


def test_hub_exposes_pin_rule_for_reuse():
    js = HUB_JS.read_text(encoding="utf-8")
    assert "temperatureDisabledReason: _temperatureDisabledReason" in js, (
        "the hub MUST expose _temperatureDisabledReason so the shared Settings module reuses the SINGLE pin rule (anti-drift).")


# ---------------------------------------------------------------------------
# Task 3 -- Shared Settings temperature-control module (the DRY brain)
# ---------------------------------------------------------------------------

TEMP_CTRL = REPO / "js" / "components" / "settings-tabs" / "temperature-control.js"
INDEX = REPO / "index.html"


def test_temperature_control_module_exists_and_wired():
    src = TEMP_CTRL.read_text(encoding="utf-8")
    assert "function updateTemperatureControl" in src, "the shared updater MUST exist."
    # single source: the slider max comes from cap.temperature_max
    assert "cap.temperature_max" in src or "capability.temperature_max" in src
    # null honest-gate: hide the temp block when temperature_max is null
    assert "== null" in src or "=== null" in src
    # PIN RULE SINGLE-SOURCE (anti-drift): reuse the hub's _temperatureDisabledReason; do NOT
    # replicate the anthropic+ext-thinking->1.0 rule or its reason string here.
    assert "LlmControlsSection.temperatureDisabledReason" in src, "the pin MUST reuse the hub's single pin rule."
    assert "Pinned to 1.0 by Extended thinking" not in src, "the pin REASON string MUST live only in the hub (no replication)."
    assert "extended_thinking_enabled" in src, "the live re-pin builds params with the ext-thinking key."
    assert TEMP_CTRL.name in INDEX.read_text(encoding="utf-8"), "module MUST be script-tagged in index.html."


# ---------------------------------------------------------------------------
# Task 4 -- Edit view: render #edit-temperature + wire the updater + Option-A refresh
# ---------------------------------------------------------------------------

EDIT_JS = REPO / "js" / "components" / "settings-tabs" / "agent-edit.js"


def test_edit_renders_temperature_slot_and_wires_updater():
    js = EDIT_JS.read_text(encoding="utf-8")
    assert "id=\"edit-temperature\"" in js or "id='edit-temperature'" in js, (
        "the edit form MUST RENDER the #edit-temperature slider (was an orphaned read).")
    assert "temp-wrap-edit" in js, "the edit temp block MUST have the temp-wrap-edit container (for the null-gate)."
    assert "TemperatureControl.updateTemperatureControl" in js, "edit MUST call the shared updater after the cap fetch."


def test_edit_listens_roster_updated_for_dual_sync():
    js = EDIT_JS.read_text(encoding="utf-8")
    # Option A: a roster-updated listener refreshes the temp control (caller-side; not a re-mount).
    idx = js.find("addEventListener('hyperrelay:roster-updated'")
    assert idx != -1, "edit MUST listen for hyperrelay:roster-updated to refresh the temp control (Option A)."
    # Window sized to the real listener body (re-read agent + descriptor THEN updateTemperatureControl);
    # the call lands ~780 chars in past the two nested fetches -- 1000 scopes the listener without
    # bleeding into unrelated module code (the listener is the last block before WINDOW EXPOSURE).
    body = js[idx: idx + 1000]
    assert "updateTemperatureControl" in body, "the listener MUST refresh the temp control (Option A)."
    assert "loadAndMountCognitiveParams" not in body, "the listener MUST NOT re-mount cognitive-params (would wipe in-progress edits)."


# ---------------------------------------------------------------------------
# Task 5 -- Add view: server-preview capability sourcing + slider drive
# (EVOLVED per ADR-029, Epic B B5-ii-a: the client capability mirror was deleted;
#  the add view now sources capabilities from the server preview endpoint, so the
#  JS-mirror-vs-server drift class the two guards below once policed is DEAD BY
#  CONSTRUCTION. They are evolved -- never orphaned asserting deleted code.
#  RE-EVOLVED per ADR-029, Epic B B5-ii-b: the key-first add-flow state machine
#  (agent-add-flow.js) REPLACED the preset path and RELOCATED the preview fetch +
#  the slider drive out of agent-crud.js's now-deleted loadPresetData into the
#  state-machine component. The invariants are unchanged -- server preview + a
#  descriptor-driven slider + no client mirror -- only their HOME moved to
#  ADD_FLOW_JS; the assertions follow the code to its new home.)
# ---------------------------------------------------------------------------

CRUD_JS = REPO / "js" / "components" / "settings-tabs" / "agent-crud.js"
ADD_FLOW_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.js"
CAPABILITIES_UI_JS = REPO / "js" / "components" / "settings-tabs" / "agent-capabilities-ui.js"

# Assemble the deleted symbol name from parts so THIS file is not itself a
# git-grep hit for it -- the B5-ii-a orphan-scan tripwire
# (tests/sprint_epic_b/test_b5_ii_a_third_truth_deletion.py) asserts ZERO hits for
# the token under tests/; a literal here would false-positive as an orphaned
# assertion of deleted code.
_STUB = "buildPreset" + "CapabilityStub"


def test_add_stub_has_temperature_max_mirroring_server():
    """ADR-029 sanctioned tripwire evolution (Epic B B5-ii-a). Was: the add-view
    client stub carries a client-computed temperature_max mirroring the server.
    Now: the client mirror is DELETED and the add view sources capabilities
    (temperature_max included) from the server preview endpoint -- the
    JS-mirror-vs-server drift class is dead by construction. Asserts mirror
    ABSENCE + preview wiring."""
    caps = CAPABILITIES_UI_JS.read_text(encoding="utf-8")
    assert _STUB not in caps, (
        "the add-view capability mirror MUST be deleted (server preview is the single truth).")
    # B5-ii-b: the preview fetch moved into the add-flow state machine.
    add_flow = ADD_FLOW_JS.read_text(encoding="utf-8")
    assert "agent-capabilities/preview" in add_flow, (
        "the add view (now the key-first state machine) MUST fetch the server preview endpoint.")


def test_add_slider_migrated_and_wraps():
    # The temp block MARKUP still lives in agent-crud's add view (renderAddAgentView)...
    crud = CRUD_JS.read_text(encoding="utf-8")
    assert "temp-wrap-add" in crud, "the add temp block MUST have a temp-wrap-add container (null-gate)."
    # ...but B5-ii-b relocated the slider DRIVE into the add-flow state machine's
    # RESOLVING->READY mount (out of the deleted loadPresetData).
    add_flow = ADD_FLOW_JS.read_text(encoding="utf-8")
    assert "TemperatureControl.updateTemperatureControl" in add_flow, (
        "the add flow MUST drive the add slider from the fetched server descriptor.")


def test_add_stub_temperature_max_DRIFT_guard():
    """ADR-029 sanctioned tripwire evolution (Epic B B5-ii-a). Was: the DRIFT
    tripwire that the client stub's temperature rule matched the §25 server table
    (anthropic 1.0 / deepseek-reasoner null / else 2.0). Now RETIRED because the
    stub is gone -- there is no client rule left to drift from the server. What
    survives: the add temperature slider is still DRIVEN, now from the fetched
    server descriptor rather than a client mirror."""
    # B5-ii-b: the slider drive moved into the add-flow state machine.
    add_flow = ADD_FLOW_JS.read_text(encoding="utf-8")
    assert "TemperatureControl.updateTemperatureControl" in add_flow, (
        "the add flow MUST still drive the add slider (now from the fetched descriptor).")
    caps = CAPABILITIES_UI_JS.read_text(encoding="utf-8")
    assert _STUB not in caps, (
        "the client stub MUST be gone (no client temperature rule left to drift from the server).")


# ---------------------------------------------------------------------------
# Task 6 -- Docs
# ---------------------------------------------------------------------------

def test_docs_document_temperature_max():
    md = (REPO / "docs/Master-Project-Guide/rebuild/backend/agent-capabilities.md").read_text(encoding="utf-8")
    assert "temperature_max" in md
