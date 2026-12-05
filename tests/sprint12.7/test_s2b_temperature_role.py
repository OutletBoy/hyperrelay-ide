"""Sprint 12.7 S2b -- Temperature + Role row structural tripwires (Tier B).

Adds two per-LLM rows to the Mode Control Hub inheriting the SEALED S2a .mch-row
foundation, under PURE SOVEREIGNTY (each agent keeps its own Temperature + Role;
switching never changes them; the carry apparatus stays stripped):

  - Temperature: a per-provider-bound slider + editable number (LA Q2), step 0.1,
    clamped [0, provider-max] from the matrix-derived _TEMP_MAX_BY_PROVIDER constant
    (flagged plug-and-play migration point, spec §2B.1). The S2c disable/pin seam is
    BUILT (the render consumes _temperatureDisabledReason; reason is '' in S2b).
  - Role: a dropdown mirroring Settings, sourced from the canonical /api/roles list,
    persisted by REUSING window.updateAgentRole (schema-mirror -- keeps origin:'ide').

All Tier B (static-text only); no DOM execution. Live behavioral verification is the
LA-fired smoke recipe in the plan Quality Gate.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LLM_JS = REPO_ROOT / "js" / "ui" / "llm-controls-section.js"


# ---------------------------------------------------------------------------
# Task 1 -- Temperature row (provider-bound slider, pure sovereignty, S2c seam)
# ---------------------------------------------------------------------------

def test_temp_provider_max_map_present_and_flagged():
    # S2c-ii MIGRATION (master-plan, sealed-S2b update sanctioned by S2b's own migration comment):
    # the client _TEMP_MAX_BY_PROVIDER constant retired; the per-provider temperature range now
    # comes from the server-computed capability descriptor (cap.temperature_max) -- ONE source of
    # truth across the hub + both Settings views. This tripwire now guards the NEW contract.
    js = LLM_JS.read_text(encoding="utf-8")
    assert "cap.temperature_max" in js, "the hub temp row MUST read cap.temperature_max (the server descriptor)."
    assert "_TEMP_MAX_BY_PROVIDER" not in js, "the S2b client temp-range constant MUST be retired (migrated to the descriptor)."
    assert "_temperatureMaxFor" not in js, "the S2b client temp-range function MUST be retired (migrated to the descriptor)."
    # the migration is annotated in the swap-out comment
    assert "migration" in js.lower(), "the descriptor swap-out MUST be annotated as the S2c-ii migration."


def test_temp_row_slider_plus_number_bound_and_sovereign():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "mch-row-temperature" in js, "temperature row MUST use a .mch-row-temperature row."
    assert 'type="range"' in js or "type='range'" in js, "temperature MUST have a slider (range input)."
    # LA Q2 (refined 2026-05-29): slider + a NUMBER value box that shows what it's set to.
    # The native up/down spinner arrows are removed (they clipped the value) -- see
    # test_temp_number_spinner_arrows_removed below -- but the number box itself stays.
    assert 'type="number"' in js or "type='number'" in js, (
        "temperature MUST pair the slider with a NUMBER value box (LA Q2 -- slider + value).")
    assert 'step="0.1"' in js or "step='0.1'" in js, (
        "temperature MUST step in 0.1 increments (0.1/0.2/.../1.3/.../2.0).")
    assert "_writeTemperature" in js, "temperature MUST persist via a dedicated writer."
    assert "_lastActiveEffort" not in js and "_clampEffort" not in js, (
        "carry apparatus MUST stay stripped (pure sovereignty).")


def test_temp_pin_seam_render_built_not_just_stub():
    # LA Q3: S2b builds the disable-RENDERING that CONSUMES the reason (so S2c only flips
    # the CONDITION, not the rendering). reason is always '' in S2b (never triggered yet),
    # but the disabled-render path MUST exist.
    js = LLM_JS.read_text(encoding="utf-8")
    assert "_temperatureDisabledReason" in js, "S2b MUST define the S2c disable/pin seam."
    # the render must CONSUME the reason (a disabled branch keyed on it)
    assert "disabled" in js and ("pinReason" in js or "disabledReason" in js), (
        "S2b MUST BUILD the disabled-render that consumes the reason (greyed + reason shown), "
        "not just an empty stub function -- else it's a stub, not a seam.")


# ---------------------------------------------------------------------------
# Task 2 -- Role row (dropdown mirroring Settings, pure sovereignty, dual-synced)
# ---------------------------------------------------------------------------

def test_role_row_reuses_canonical_writer():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "mch-row-role" in js, "role row MUST use a .mch-row-role row."
    # SCHEMA-MIRROR (feedback_handback_schema_compatibility): reuse the canonical exposed
    # writer window.updateAgentRole (settings-ui.js:299 -- sends {action:'update_role',
    # agent_id, role_id, origin:'ide'}). A bespoke re-impl risks DROPPING origin:'ide' --
    # the save-time schema-divergence class. Reuse = exact schema by construction.
    assert "updateAgentRole" in js, (
        "role write MUST reuse window.updateAgentRole (canonical schema incl origin:'ide'), "
        "NOT a bespoke re-implementation.")


def test_role_list_sourced_not_hardcoded():
    js = LLM_JS.read_text(encoding="utf-8")
    # role options come from the canonical role list (the source settings-ui.js uses), not a hardcode
    assert "/api/roles" in js or "loadAgentsAndRoles" in js or "_roleList" in js or "rolesData" in js, (
        "role options MUST be sourced from the canonical role list, not hardcoded.")


# ---------------------------------------------------------------------------
# Task 3 -- row styling (inherit S2a foundation) + docs
# ---------------------------------------------------------------------------

HUB_CSS = REPO_ROOT / "styles" / "mode-control-hub.css"
HUB_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "mode-control-hub.md"


def test_s2b_rows_styled_hub_scoped():
    css = HUB_CSS.read_text(encoding="utf-8")
    assert ".mch-row-temperature" in css and ".mch-row-role" in css, "S2b rows MUST have hub-scoped styles."
    assert "prefers-reduced-motion" in css  # inherited a11y baseline still present


def test_temp_number_spinner_arrows_removed():
    # LA 2026-05-29 (post-S2b-SEAL): the native up/down spinner arrows clipped into the
    # value in the compact box, so the user couldn't read what temperature was set to.
    # Remove the spinners (keep the slider + the readable value). Lock both the standard
    # (appearance:textfield) and the WebKit (::-webkit-*-spin-button) suppressions so the
    # arrows can't creep back on either engine.
    css = HUB_CSS.read_text(encoding="utf-8")
    assert "appearance: textfield" in css, (
        "temperature value box MUST set appearance:textfield to drop the native spinner (standard/Firefox).")
    assert "::-webkit-inner-spin-button" in css and "::-webkit-outer-spin-button" in css, (
        "temperature value box MUST hide the WebKit spin buttons (the value-clipping culprit).")


def test_guide_documents_temp_and_role():
    md = HUB_GUIDE.read_text(encoding="utf-8")
    assert "Temperature" in md and "Role" in md
    assert "sovereignty" in md.lower()


# ---------------------------------------------------------------------------
# §4.7.5 dual-sync fix (card->hub) -- completes S2b's Role dual-sync contract
# ---------------------------------------------------------------------------

SETTINGS_UI = REPO_ROOT / "js" / "components" / "settings-tabs" / "settings-ui.js"


def test_settings_card_role_change_emits_roster_updated():
    # §4.7.5 fix (2026-05-29, post-S2b-handback): the Settings agent-card role dropdown
    # (updateAgentRole) MUST emit hyperrelay:roster-updated so an OPEN Mode Control Hub
    # repaints from canonical roster (card->hub direction). It previously emitted nothing,
    # leaving the hub stale on a card-side role switch. Mirrors agent-edit.js's emit-on-save.
    js = SETTINGS_UI.read_text(encoding="utf-8")
    idx = js.find("async function updateAgentRole")
    assert idx != -1, "updateAgentRole MUST exist in settings-ui.js."
    # scan the whole function body (to the next function declaration), not a fixed window
    end = js.find("\nasync function", idx + 20)
    if end == -1:
        end = js.find("\nfunction ", idx + 20)
    block = js[idx: end if end != -1 else idx + 3000]
    assert "hyperrelay:roster-updated" in block, (
        "updateAgentRole MUST emit hyperrelay:roster-updated on success (card->hub dual-sync; §4.7.5).")
