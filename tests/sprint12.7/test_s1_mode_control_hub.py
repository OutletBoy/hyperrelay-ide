"""Sprint 12.7 S1 -- Unified Mode Control Hub tripwires.

Locks the contract from:
  - docs/superpowers/specs/2026-05-28-mode-effort-control-hub-design.md (SEALED eb026b2)
  - docs/superpowers/plans/2026-05-28-s1-mode-control-hub-implementation.md

S1 ships: the unified Mode Control Hub panel + 5 CC-relabeled modes (chat retired)
+ the inline per-LLM Effort row + single-source-of-truth sync + full K5 supersession.

Supersedes tests/sprint12.7/test_k5_interaction_mode.py (deleted in Task 8). The K5
migration map lives in the plan's Task 8.

All Tier B (static-text only); no DOM execution. Live behavioral verification is the
LA-fired smoke recipe in the plan Quality Gate.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

CATALOGUE_JS = REPO_ROOT / "js" / "services" / "mode-catalogue.js"

# heartbeat dropped from the roster list 2026-07-15 (LA mode audit; ADR-029 evolution):
# the mode is dead/KRONOS-parked -- it moved to the BANNED list below until KRONOS ships.
S1_MODE_IDS = ['strict_chat', 'code', 'semiauto', 'auto']


# ============================================================================
# Task 1 -- shared mode catalogue (single source of truth)
# ============================================================================

def test_catalogue_contains_core_s1_mode_ids():
    js = CATALOGUE_JS.read_text(encoding="utf-8")
    for mode_id in S1_MODE_IDS:
        assert (f"'{mode_id}'" in js) or (f'"{mode_id}"' in js), (
            f"mode-catalogue.js MUST include S1 mode ID {mode_id!r}.")


def test_catalogue_omits_unshipped_modes():
    js = CATALOGUE_JS.read_text(encoding="utf-8")
    # chat + web_chat SHIP (C2 F1); plan SHIPS (C2 F2); bypass SHIPS (C2 F3, LAST).
    # orchestra RETIRED (LA 2026-07-20, ADR-059 rename pass): stays banned from the
    # catalogue entirely -- NO metadata, de-listed everywhere.
    # heartbeat: SUPERSEDED 2026-07-20 (ADR-059). heartbeat now carries PARKED lookup
    # metadata (rendered:false) -- present in the catalogue but kept OUT of the render.
    # The parked contract (present-in-metadata AND absent-from-render) is now guarded by
    # tests/test_mode_display_catalogue.py::test_heartbeat_parked_metadata_present_render_absent;
    # the old "heartbeat absent from the file" ban was invalidated by the rename pass's
    # metadata-completeness requirement (dispatch T1/T4), so it is dropped here.
    for absent in ["'orchestra'", '"orchestra"']:
        assert absent not in js, (
            f"mode-catalogue.js MUST NOT contain {absent} (retired mode; see comment).")


def test_catalogue_uses_benefit_names_for_code_and_semiauto():
    # SUPERSEDED 2026-07-20 (ADR-059 rename-by-benefit): the S1 mechanic-named labels
    # ('Ask before edits' / 'Edit automatically') were renamed to benefit names. code
    # names what the user does ('Ask First'); semi_auto's benefit name surfaces its
    # daily-driver nature ('Auto-Edit'). Display layer only -- the ids are untouched.
    js = CATALOGUE_JS.read_text(encoding="utf-8")
    assert 'Ask First' in js, "code MUST use the benefit name 'Ask First' (ADR-059)."
    assert 'Auto-Edit' in js, "semiauto MUST use the benefit name 'Auto-Edit' (ADR-059)."


# ============================================================================
# Task 2 -- Mode Control Hub shell (ports K5 keyboard + positioning)
# ============================================================================

HUB_JS = REPO_ROOT / "js" / "ui" / "mode-control-hub.js"


def test_hub_module_exists_and_exposes_api():
    js = HUB_JS.read_text(encoding="utf-8")
    assert 'window.ModeControlHub' in js, "hub MUST expose window.ModeControlHub."
    for fn in ['open', 'close']:
        assert fn in js, f"hub MUST expose {fn}."


def test_hub_renders_via_catalogue_not_local_array():
    js = HUB_JS.read_text(encoding="utf-8")
    assert 'ModeCatalogue.renderModeList' in js, (
        "hub MUST render the mode list via ModeCatalogue.renderModeList (single source); "
        "no local MODES array.")
    # Re-introduction guard: the hub must NOT carry its own mode-id literals.
    for mode_literal in ["{ id: 'strict_chat'", '{ id: "strict_chat"']:
        assert mode_literal not in js, "hub MUST NOT redefine the mode roster locally."


def test_hub_commits_mode_via_set_interaction_mode():
    js = HUB_JS.read_text(encoding="utf-8")
    assert 'setInteractionMode' in js, "hub mode-commit MUST delegate to setInteractionMode()."


def test_hub_composes_llm_section():
    js = HUB_JS.read_text(encoding="utf-8")
    assert 'LlmControlsSection' in js, (
        "hub MUST compose the per-LLM section via window.LlmControlsSection.")


# ============================================================================
# Task 3 -- per-LLM Effort row (capability fetch + persist + sync event)
# ============================================================================

LLM_JS = REPO_ROOT / "js" / "ui" / "llm-controls-section.js"


def test_llm_section_exposes_mount():
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'window.LlmControlsSection' in js
    assert 'mount' in js


def test_llm_section_reuses_effort_dropdown_helper():
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'renderEffortDropdown' in js, (
        "S1 effort row MUST reuse cognitive-params renderEffortDropdown (no rebuild).")
    assert 'wireEffortListbox' in js, (
        "S1 effort row MUST reuse wireEffortListbox for the dropdown's interaction wiring.")


def test_llm_section_reads_fresh_canonical_not_cache():
    """Single-source-of-truth (spec section 13): the hub reads the active agent's
    current parameters FRESH from /api/agents, NEVER from window._cachedAgents
    (a cache can lag a settings-side write -> stale effort + stale-resurrect
    merge race). This is the foundational pattern S2's 5 controls inherit."""
    js = LLM_JS.read_text(encoding="utf-8")
    assert "fetch('/api/agents')" in js or 'fetch("/api/agents")' in js, (
        "per-LLM section MUST read roster fresh via GET /api/agents on render.")
    assert '_cachedAgents' not in js, (
        "per-LLM section MUST NOT read window._cachedAgents (stale-cache race; spec section 13).")


def test_llm_section_persists_via_agents_manage():
    js = LLM_JS.read_text(encoding="utf-8")
    assert '/api/agents/manage' in js, "effort change MUST persist via /api/agents/manage."


def test_llm_section_emits_roster_updated_event():
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'hyperrelay:roster-updated' in js, (
        "effort change MUST emit hyperrelay:roster-updated for single-source-of-truth sync.")


def test_llm_section_rerenders_on_active_agent_change():
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'activeAgentChanged' in js, (
        "per-LLM section MUST re-render on activeAgentChanged (effort follows the target).")


def test_llm_section_fetches_capability_endpoint():
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'agent-capabilities' in js, (
        "effort row MUST gate on the capability endpoint (is_max_effort_capable, supports_reasoning_effort).")


def test_effort_gate_is_honest_capability_only():
    # section 14 honest capability gap (2026-05-28): the hub shows the effort row
    # ONLY when the capability endpoint reports supports_reasoning_effort (computed
    # behaviorally in agent_capabilities.py). It must NOT widen to a provider
    # heuristic (e.g. `provider !== 'deepseek'`), which surfaces a FAKE effort
    # control for google/grok/deepseek -- the backend validator silently drops
    # reasoning_effort for those, so the knob no-ops on save (the gemini
    # "effort won't persist" defect). Lock the honest gate; ban the heuristic.
    js = LLM_JS.read_text(encoding="utf-8")
    assert 'supports_reasoning_effort' in js, (
        "effort gate MUST consult the capability flag supports_reasoning_effort.")
    assert "!== 'deepseek'" not in js, (
        "effort gate MUST NOT use a provider heuristic; that surfaces a non-persisting "
        "effort control for models without a reasoning_effort knob (section 14 fake capability).")


def test_effort_helpers_exposed_on_window():
    cog = (REPO_ROOT / "js" / "components" / "cognitive-params.js").read_text(encoding="utf-8")
    expo = cog.find('window.CognitiveParams = {')
    block = cog[expo: expo + 500]
    assert 'renderEffortDropdown' in block, (
        "cognitive-params.js MUST expose renderEffortDropdown on window.CognitiveParams "
        "so the hub's effort row can reuse it (verified gap at eb026b2).")
    assert 'wireEffortListbox' in block, (
        "cognitive-params.js MUST expose wireEffortListbox on window.CognitiveParams "
        "so the hub reuses the dropdown's interaction wiring (verified gap at eb026b2).")


def test_settings_effort_gate_is_honest_capability_only():
    # Q2 hotfix (2026-05-28): the SETTINGS cognitive-params effort gate MUST use
    # the honest behavioral supports_reasoning_effort flag -- NOT the
    # `provider !== 'deepseek'` heuristic that surfaced a fake (non-persisting)
    # effort dropdown for google. Mirrors the hub gate
    # (test_effort_gate_is_honest_capability_only / 3f86801); bans the heuristic's
    # return on the Settings surface too (same §14 fake-capability class).
    cog = (REPO_ROOT / "js" / "components" / "cognitive-params.js").read_text(encoding="utf-8")
    assert 'supports_reasoning_effort' in cog, (
        "Settings effort gate MUST consult the capability flag supports_reasoning_effort.")
    assert "!== 'deepseek'" not in cog, (
        "Settings effort gate MUST NOT use the provider !== 'deepseek' heuristic; that "
        "surfaces a non-persisting effort control for google (section 14 fake capability).")


# ============================================================================
# Task 4 -- wire hub into composer; delete K5 dropdown
# ============================================================================

INDEX_HTML = REPO_ROOT / "index.html"
DROPDOWN_JS = REPO_ROOT / "js" / "ui" / "interaction-mode-dropdown.js"


def test_index_loads_hub_modules_and_drops_dropdown():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'js/ui/mode-control-hub.js' in html, "index.html MUST load the hub module."
    assert 'js/services/mode-catalogue.js' in html, "index.html MUST load mode-catalogue."
    assert 'js/ui/llm-controls-section.js' in html, "index.html MUST load llm-controls-section."
    assert 'js/ui/interaction-mode-dropdown.js' not in html, (
        "index.html MUST NOT load the superseded K5 dropdown script.")
    assert 'styles/mode-control-hub.css' in html, "index.html MUST link the hub stylesheet."


def test_k5_dropdown_file_deleted():
    assert not DROPDOWN_JS.exists(), (
        "js/ui/interaction-mode-dropdown.js MUST be deleted (superseded by the hub).")


def test_index_retains_mode_select_and_gear():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="mode-select"' in html, "trigger button #mode-select must remain."
    assert 'id="mode-gear"' in html, "#mode-gear must remain (gear behavior unchanged in S1)."
    assert 'interaction-mode-selector' not in html, "legacy native select must stay absent."


# ============================================================================
# Task 5 -- settings<->hub bidirectional bridge (ADR-005 territory)
# ============================================================================

SETTINGS_MODAL_JS = REPO_ROOT / "js" / "components" / "settings-modal.js"


def test_settings_modal_subscribes_to_roster_updated_guarded():
    js = SETTINGS_MODAL_JS.read_text(encoding="utf-8")
    assert 'hyperrelay:roster-updated' in js, (
        "settings-modal.js MUST subscribe to hyperrelay:roster-updated for panel<->settings sync.")
    pos = js.find('hyperrelay:roster-updated')
    window = js[pos: pos + 320]
    assert 'renderSettingsUI' in window, (
        "the roster-updated listener MUST call renderSettingsUI() to repaint from roster.")
    # Guard present: only repaint when the modal is open (avoid wasted renders).
    assert ('isOpen' in window) or ('_open' in window) or ('this.open' in window) or ('classList.contains' in window), (
        "the listener MUST be guarded to fire only when the modal is open.")


def test_settings_modal_preserves_switchtab_after_promise():
    # K5 Test 6 carried forward: ordering contract must survive S1's edit.
    js = SETTINGS_MODAL_JS.read_text(encoding="utf-8")
    p = js.find('await Promise.all'); s = js.find('switchTab(opts.tab)')
    assert p != -1 and s != -1 and p < s, (
        "open(): switchTab(opts.tab) MUST stay AFTER await Promise.all (K5 Test 6 contract).")


def test_agent_edit_save_emits_roster_updated():
    """settings->hub direction: agent-edit save MUST emit hyperrelay:roster-updated
    so the hub reflects settings-side per-LLM writes (bidirectional invariant, spec section 13)."""
    js = (REPO_ROOT / "js" / "components" / "settings-tabs" / "agent-edit.js").read_text(encoding="utf-8")
    assert 'hyperrelay:roster-updated' in js, (
        "agent-edit.js save path MUST dispatch hyperrelay:roster-updated on success.")


# ============================================================================
# Task 6 -- Ctrl+M cycle drops retired chat
# ============================================================================

SHORTCUTS_JS = REPO_ROOT / "js" / "components" / "shortcut-registrations.js"


def test_ctrl_m_cycle_includes_chat_excludes_bypass():
    js = SHORTCUTS_JS.read_text(encoding="utf-8")
    pos = js.find("cycle-interaction-mode")
    block = js[pos: pos + 600]
    for m in ["'strict_chat'", "'web_chat'", "'chat'", "'code'", "'semiauto'", "'auto'"]:
        assert m in block, f"Ctrl+M cycle MUST include {m} (C2 F1)."
    # Safety guards (forward-looking): true-yolo + unattended modes are never cycle-reachable.
    assert "'bypass'" not in block, "Ctrl+M cycle MUST NOT include 'bypass' (consent-modal is its only entry)."
    assert "'heartbeat'" not in block, "Ctrl+M cycle MUST NOT include 'heartbeat' (panel-only)."


# ============================================================================
# Task 7 -- hub stylesheet (aesthetic surface, ADR-004)
# ============================================================================

HUB_CSS = REPO_ROOT / "styles" / "mode-control-hub.css"


def test_hub_css_exists_with_core_classes():
    assert HUB_CSS.exists(), "styles/mode-control-hub.css MUST exist."
    css = HUB_CSS.read_text(encoding="utf-8")
    for cls in ['.mch-panel', '.mch-section', '.mch-mode-item', '.mch-divider', '.mch-row-effort']:
        assert cls in css, f"hub stylesheet MUST define {cls}."


def test_hub_css_respects_reduced_motion():
    css = HUB_CSS.read_text(encoding="utf-8")
    assert 'prefers-reduced-motion' in css, (
        "hub stylesheet MUST honor prefers-reduced-motion (a11y; BINDING PAIR).")


def test_hub_panel_overflow_visible_for_effort_popup():
    # HOTFIX (2026-05-28): .mch-panel MUST NOT clip overflow, or the effort
    # combobox's absolutely-positioned options list is cut off below the panel
    # edge -> the trigger looks dead ("effort isn't functioning"). A non-visible
    # overflow on either axis makes the panel a both-axis clip container.
    css = HUB_CSS.read_text(encoding="utf-8")
    assert 'overflow: visible' in css, (
        ".mch-panel MUST set overflow: visible so the effort popup is not clipped.")
    assert 'overflow-y: auto' not in css, (
        "the overflow-y: auto clip was the 'effort isn't functioning' defect; it must not return.")


def test_hub_effort_dropdown_opens_upward():
    # HOTFIX (2026-05-28): the hub panel opens ABOVE the composer with the effort
    # row at the bottom, so the effort combobox must flip to open UPWARD (hub-scoped
    # override) instead of the shared component's default downward drop.
    css = HUB_CSS.read_text(encoding="utf-8")
    assert re.search(r'\.mch-row-effort\s+\.cog-effort-options', css), (
        "hub MUST scope a drop-direction override to .mch-row-effort .cog-effort-options.")
    override_start = css.find('.mch-row-effort .cog-effort-options')
    override_block = css[override_start: override_start + 200]
    assert 'bottom: calc(100% + 4px)' in override_block, (
        "hub effort options MUST anchor with bottom (drop-up), scoped so Settings is untouched.")


# ============================================================================
# Task 8 -- carried-forward K5 tripwires (gear routing + gear-visibility)
# ============================================================================

def test_gear_routing_literals_carry_forward():
    # K5 Test 5 carried forward verbatim: gear behavior unchanged in S1.
    js = (REPO_ROOT / "js" / "services" / "interaction-mode.js").read_text(encoding="utf-8")
    for required in ['toggleAutopilotPanel', 'settingsModal.open']:
        assert required in js
    assert 'toggleAutoPilot(' not in js


def test_gear_visibility_no_gear_modes_updated():
    # K5 Test 7 carried forward, evolved: NO_GEAR set = strict_chat/web_chat/chat/code (C2 F1).
    js = (REPO_ROOT / "js" / "services" / "interaction-mode.js").read_text(encoding="utf-8")
    pos = js.find("function _applyGearVisibility")
    window = js[pos: pos + 400]
    for mode_id in ["'strict_chat'", "'web_chat'", "'chat'", "'code'"]:
        assert mode_id in window, f"gear-visibility no-gear set MUST contain {mode_id} (C2 F1)."


# ============================================================================
# Task 9 -- documentation + ADR (ships in-slice)
# ============================================================================

HUB_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "mode-control-hub.md"
K5_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "interaction-mode-dropdown.md"
TUTORIAL_SKILL = REPO_ROOT / "skills" / "hyperrelay-tutorial" / "SKILL-rebuild.md"


def test_hub_module_guide_five_sections():
    md = HUB_GUIDE.read_text(encoding="utf-8")
    for h2 in ["## Purpose", "## Public Interface", "## Dependencies", "## Known Limitations", "## See Also"]:
        assert h2 in md, f"mode-control-hub.md missing {h2!r}."


def test_k5_module_guide_retired():
    assert not K5_GUIDE.exists(), "K5 interaction-mode-dropdown.md MUST be retired."


def test_tutorial_mentions_hub_surface():
    md = TUTORIAL_SKILL.read_text(encoding="utf-8")
    assert re.search(r'\bmode-select\b', md) or ('mode control hub' in md.lower()) or ('interaction mode' in md.lower())
