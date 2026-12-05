"""C2 Slice F3 -- BYPASS disclosure surface tripwires.

Oracle: docs/superpowers/plans/2026-07-03-c2-slice-f3-bypass.md sec.0 (7 locked
points) + docs/superpowers/specs/2026-06-27-c2-mode-system-design.md sec.4/5/6.
Design (LA-locked 2026-07-03): per-entry (stateless) typed-consent modal +
persistent click-to-exit danger badge -> CODE + the floor-under-bypass proof.

Two families in this file:
  - Tasks 1-3: Tier B static-text source-introspection of the frontend surface
    (catalogue row, validity/visuals/gear, consent modal, danger badge). No JS
    runner -- these grep the shipped source, matching the sprint12.7 S1 style.
  - Task 6: Tier A behavioral floor-under-bypass tripwires -- with mode=bypass the
    sec.3.4 catastrophic floor still BLOCKs, security.*/feature_flags.* config
    writes now hard-BLOCK (T1-e1s T2 / ADR-058 c4 -- upgraded from the never_auto
    card), and repl's catastrophic speed-bump still fires while non-catastrophic repl
    auto-runs. Oracle = the spec, NOT current code (ADR-022): these assert the RULE,
    so they guard the floor against future drift.

FRONTEND + DISCLOSURE + TESTS ONLY -- zero permission-engine changes (the backend
gating is live since Slices B/C; F3 proves the floor, it does not build it).
"""
import re
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.repl_tool import ReplTool

REPO_ROOT = Path(__file__).resolve().parents[2]

CATALOGUE_JS = REPO_ROOT / "js" / "services" / "mode-catalogue.js"
INTERACTION_JS = REPO_ROOT / "js" / "services" / "interaction-mode.js"
SHORTCUTS_JS = REPO_ROOT / "js" / "components" / "shortcut-registrations.js"


# ============================================================================
# Task 1 -- catalogue row (LAST) + validity + danger visuals + gear hidden
# ============================================================================

def test_catalogue_has_bypass_row_last():
    js = CATALOGUE_JS.read_text(encoding="utf-8")
    i_bypass = js.find("id: 'bypass'")
    assert i_bypass != -1, "mode-catalogue.js MUST carry a 'bypass' row (F3 -- never ship an inert mode)."
    # LAST: bypass sits after every other roster id (the terminal danger escalation
    # lives at the bottom of the dropdown). ADR-029 evolution 2026-07-15: heartbeat
    # dropped from this list -- the row was REMOVED from the catalogue (LA mode audit;
    # dead/KRONOS-parked). 'auto' is now the prior last row.
    for other in ["id: 'auto'", "id: 'code'", "id: 'semiauto'"]:
        i_other = js.find(other)
        assert -1 < i_other < i_bypass, f"'bypass' row MUST come AFTER {other} (bypass is LAST)."


def test_interaction_mode_accepts_bypass():
    js = INTERACTION_JS.read_text(encoding="utf-8")
    m = re.search(r"_isValidInteractionMode\(mode\)\s*\{.*?return\s*(\[.*?\])", js, re.S)
    assert m, "could not locate _isValidInteractionMode's mode array."
    assert "'bypass'" in m.group(1), "_isValidInteractionMode MUST accept 'bypass'."


def test_bypass_gear_hidden():
    js = INTERACTION_JS.read_text(encoding="utf-8")
    pos = js.find("function _applyGearVisibility")
    assert pos != -1, "could not locate _applyGearVisibility."
    window = js[pos: pos + 500]
    assert "'bypass'" in window, "BYPASS has no config panel -> gear MUST be hidden (F3 Task 1)."


def test_bypass_has_danger_visuals():
    js = INTERACTION_JS.read_text(encoding="utf-8")
    pos = js.find("function _applyModeVisuals")
    assert pos != -1, "could not locate _applyModeVisuals."
    window = js[pos: pos + 1400]
    assert re.search(r"mode\s*===\s*'bypass'", window), (
        "_applyModeVisuals MUST carry a 'bypass' branch.")
    # ROSE danger family (the project's ONE destructive family; frontend-design sec.4).
    # BYPASS escalates WITHIN it -- a DEEPER rose-500 than heartbeat's rose-400, not a
    # second hue. Tripwire against a regression to a red (second-family) token.
    assert "border-rose-500" in window, (
        "BYPASS mode-select visual MUST use a deep rose danger token (border-rose-500).")
    assert "border-red-500" not in window, (
        "BYPASS must NOT use a red token -- rose is the one destructive family (frontend-design sec.4).")


def test_ctrl_m_cycle_still_excludes_bypass():
    # F3 re-asserts the sprint12.7 guard UNTOUCHED: bypass stays out of the Ctrl+M
    # cycle -- the consent modal is its ONLY entry. Guards the assertion I must not touch.
    js = SHORTCUTS_JS.read_text(encoding="utf-8")
    pos = js.find("cycle-interaction-mode")
    block = js[pos: pos + 600]
    assert "'bypass'" not in block, (
        "Ctrl+M cycle MUST NOT include 'bypass' (the consent modal is its sole entry).")


# ============================================================================
# Task 2 -- consent modal (typed confirm) + setInteractionMode entry gate
# ============================================================================

MODAL_JS = REPO_ROOT / "js" / "components" / "bypass-consent-modal.js"
MODAL_CSS = REPO_ROOT / "styles" / "bypass-consent-modal.css"
COPY_JS = REPO_ROOT / "js" / "components" / "bypass-consent-copy.js"
INDEX_HTML = REPO_ROOT / "index.html"


def test_setinteractionmode_routes_bypass_to_modal():
    js = INTERACTION_JS.read_text(encoding="utf-8")
    # Isolate the setInteractionMode body.
    start = js.find("async function setInteractionMode")
    assert start != -1, "could not locate setInteractionMode."
    end = js.find("\nfunction _applyModeVisuals", start)
    body = js[start: end if end != -1 else len(js)]
    # The bypass branch opens the modal ...
    assert re.search(r"mode\s*===\s*'bypass'", body), (
        "setInteractionMode MUST carry a 'bypass' entry branch.")
    assert "BypassConsentModal" in body and ".open" in body, (
        "the bypass branch MUST open window.BypassConsentModal (the sole entry).")
    # ... and returns WITHOUT falling through to a direct commit for bypass.
    bpos = body.find("mode === 'bypass'")   # the if-condition, not a comment mention
    seg = body[bpos: bpos + 900]
    assert "return" in seg, "the bypass branch MUST return (never fall through to a direct commit)."


def test_bypass_gate_is_unconditional_ignores_skipconfirmations():
    """CQ/Spec 2026-07-15 hardening: the bypass entry gate MUST NOT be guarded by
    !options.skipConfirmations. Unlike auto/semiauto (whose flag replays a one-time
    ack), a skipConfirmations caller must never be able to enter modal-less bypass --
    the modal is bypass's SOLE entry. Source-introspection tripwire against a
    regression that re-adds the skip guard to the bypass condition."""
    js = INTERACTION_JS.read_text(encoding="utf-8")
    start = js.find("async function setInteractionMode")
    end = js.find("\nfunction _applyModeVisuals", start)
    body = js[start: end if end != -1 else len(js)]
    # Find the bypass IF-CONDITION line (not the comment mentions above it).
    m = re.search(r"if\s*\(([^)]*mode\s*===\s*'bypass'[^)]*)\)", body)
    assert m, "could not locate the bypass entry-gate if-condition."
    condition = m.group(1)
    assert "skipConfirmations" not in condition, (
        "the bypass gate condition MUST NOT reference skipConfirmations -- bypass is "
        "unconditional-modal (auto/semiauto may honor the flag; bypass may not).")


def test_modal_component_exists_and_exports_open():
    js = MODAL_JS.read_text(encoding="utf-8")
    assert "window.BypassConsentModal" in js, "modal MUST expose window.BypassConsentModal."
    assert re.search(r"open\b", js), "modal MUST expose an open() entry point."


def test_modal_imports_copy_from_task4_module():
    js = MODAL_JS.read_text(encoding="utf-8")
    assert "bypass-consent-copy.js" in js, (
        "modal MUST import its copy from js/components/bypass-consent-copy.js (Task 4's module).")
    for const in ["BYPASS_MODAL_TITLE", "BYPASS_MODAL_BODY", "BYPASS_CONFIRM_INSTRUCTION",
                  "BYPASS_CONFIRM_WORD", "BYPASS_CANCEL_LABEL", "BYPASS_ENABLE_LABEL"]:
        assert const in js, f"modal MUST consume the {const} copy constant."


def test_modal_typed_match_gates_enable():
    js = MODAL_JS.read_text(encoding="utf-8")
    # Enable stays disabled until the typed value matches BYPASS_CONFIRM_WORD.
    assert "BYPASS_CONFIRM_WORD" in js, "modal MUST compare the typed value to BYPASS_CONFIRM_WORD."
    assert re.search(r"disabled", js), "the Enable control MUST be gated via a disabled state."


def test_confirm_instruction_emphasizes_action_and_literal():
    """LA polish 2026-07-15: the confirm instruction must make the ACTION ('type')
    and the LITERAL to enter (the confirm word) stand out, so the user's eye lands on
    what to do + exactly what to reproduce. The visible label uses an emphasized
    build; the confirm-word token is a monospace rose pill mirroring the input."""
    js = MODAL_JS.read_text(encoding="utf-8")
    # The visible label is built via the emphasizing helper, NOT the plain instruction.
    assert "_confirmInstructionHtml()" in js, (
        "the visible confirm label MUST use the emphasizing builder.")
    assert "bcm-confirm-word" in js, "the confirm WORD must be wrapped in the .bcm-confirm-word token."
    assert "bcm-confirm-verb" in js, "the action verb must be wrapped in the .bcm-confirm-verb emphasis."
    # A11y: the input's aria-label MUST stay the PLAIN instruction (no markup for SR).
    assert re.search(r'aria-label="\$\{_esc\(BYPASS_CONFIRM_INSTRUCTION\)\}"', js), (
        "the input aria-label MUST remain the PLAIN escaped instruction (screen readers get prose, not spans).")
    # The CSS must define both emphasis tokens (rose family, not red).
    css = MODAL_CSS.read_text(encoding="utf-8")
    assert ".bcm-confirm-word" in css and ".bcm-confirm-verb" in css, (
        "the modal stylesheet MUST style both emphasis tokens.")
    assert "--rose-" in css.split(".bcm-confirm-word")[1][:200], (
        "the confirm-word token MUST use the rose family (one destructive family).")


def test_modal_confirm_commits_bypass_via_funnel():
    js = MODAL_JS.read_text(encoding="utf-8")
    # On confirm the modal drives the single funnel commitInteractionMode('bypass').
    # (It calls the caller-supplied onConfirm; the setInteractionMode gate wires that
    #  to commitInteractionMode. Assert the callback contract exists.)
    assert "onConfirm" in js, "modal confirm path MUST invoke the onConfirm callback."
    # setInteractionMode wires onConfirm -> commitInteractionMode('bypass', ...).
    inter = INTERACTION_JS.read_text(encoding="utf-8")
    gate = inter[inter.find("mode === 'bypass'"): inter.find("mode === 'bypass'") + 700]
    assert re.search(r"commitInteractionMode\(\s*'bypass'", gate), (
        "the bypass gate's onConfirm MUST commit via commitInteractionMode('bypass').")


def test_modal_dismiss_leaves_mode_unchanged():
    js = MODAL_JS.read_text(encoding="utf-8")
    # Escape / cancel / backdrop dismiss the modal WITHOUT committing (onCancel path).
    assert "onCancel" in js, "modal MUST expose an onCancel dismiss path (no mode change)."
    assert "Escape" in js, "modal MUST dismiss on the Escape key (keyboard parity)."
    # The gate's onCancel repaints the prior mode so the dropdown reverts.
    inter = INTERACTION_JS.read_text(encoding="utf-8")
    gate = inter[inter.find("mode === 'bypass'"): inter.find("mode === 'bypass'") + 700]
    assert "_applyModeVisuals" in gate, (
        "the bypass gate's onCancel MUST repaint the prior mode (dropdown reverts).")


def test_modal_is_stateless_no_persistence():
    # BINDING statelessness tripwire: NO consent flag is persisted ANYWHERE in the
    # modal path -- the modal is shown on EVERY entry. The modal file must never
    # touch localStorage / sessionStorage / a config write.
    js = MODAL_JS.read_text(encoding="utf-8")
    assert "localStorage" not in js, (
        "modal MUST NOT touch localStorage (stateless: no persisted consent flag).")
    assert "sessionStorage" not in js, "modal MUST NOT touch sessionStorage (stateless)."
    # The setInteractionMode bypass gate must NOT set an ack flag (unlike auto/semiauto).
    inter = INTERACTION_JS.read_text(encoding="utf-8")
    gate = inter[inter.find("mode === 'bypass'"): inter.find("mode === 'bypass'") + 700]
    assert "localStorage" not in gate, (
        "the bypass entry gate MUST NOT persist a consent/ack flag (stateless per-entry).")


def test_modal_registered_in_index_html():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "js/components/bypass-consent-modal.js" in html, "index.html MUST load the modal module."
    assert "styles/bypass-consent-modal.css" in html, "index.html MUST link the modal stylesheet."


def test_modal_has_dialog_a11y_contract():
    js = MODAL_JS.read_text(encoding="utf-8")
    assert 'role="dialog"' in js or "role='dialog'" in js, "modal MUST carry role=dialog."
    assert "aria-modal" in js, "modal MUST set aria-modal=true (focus-scoped dialog)."


# ============================================================================
# Task 3 -- persistent danger badge (click-to-exit -> CODE)
# ============================================================================

BADGE_JS = REPO_ROOT / "js" / "components" / "bypass-danger-badge.js"
BADGE_CSS = REPO_ROOT / "styles" / "bypass-danger-badge.css"


def test_badge_component_exists_and_exports():
    js = BADGE_JS.read_text(encoding="utf-8")
    assert "window.BypassDangerBadge" in js, "badge MUST expose window.BypassDangerBadge."
    assert "mount" in js and "unmount" in js, "badge MUST expose mount + unmount."


def test_badge_imports_copy_from_task4_module():
    js = BADGE_JS.read_text(encoding="utf-8")
    assert "bypass-consent-copy.js" in js, "badge MUST import copy from bypass-consent-copy.js (Task 4)."
    for const in ["BYPASS_BADGE_LABEL", "BYPASS_BADGE_ARIA_LABEL", "BYPASS_BADGE_TOOLTIP"]:
        assert const in js, f"badge MUST consume the {const} copy constant."


def test_badge_exit_targets_code_not_prior_mode():
    # BINDING (design fork): one click exits to CODE (deterministic), NOT the prior mode.
    js = BADGE_JS.read_text(encoding="utf-8")
    assert re.search(r"commitInteractionMode\(\s*'code'", js), (
        "badge click MUST exit to CODE via commitInteractionMode('code') (not prior-mode).")


def test_badge_mounts_only_while_bypass_active():
    # Badge rides the mode-change repaint: it listens for the mode-committed event
    # and mounts iff the committed mode is bypass (absent otherwise).
    js = BADGE_JS.read_text(encoding="utf-8")
    assert "hyperrelay:interaction-mode-committed" in js, (
        "badge MUST subscribe to the mode-committed event (rides the mode-change repaint).")
    assert "'bypass'" in js, "badge MUST gate its mount on the bypass mode."


def test_badge_has_button_a11y_contract():
    js = BADGE_JS.read_text(encoding="utf-8")
    # role=button may be set inline OR via setAttribute (the badge uses setAttribute).
    assert re.search(r"""role["'=,\s]+["']button["']""", js) or "'role', 'button'" in js, (
        "badge MUST carry role=button.")
    assert "aria-label" in js, "badge MUST set an aria-label naming the exit (BYPASS_BADGE_ARIA_LABEL)."
    css = BADGE_CSS.read_text(encoding="utf-8")
    assert ":focus-visible" in css, "badge stylesheet MUST define a :focus-visible ring (a11y)."


def test_badge_uses_rose_danger_token():
    """The badge signals danger via the shared --rose-* tokens (the project's ONE
    destructive family; frontend-design sec.4), NOT inline red hex. Tripwire against
    a regression to a second (red) destructive family or hardcoded hex."""
    css = BADGE_CSS.read_text(encoding="utf-8")
    assert "--rose-" in css, (
        "badge MUST use the shared --rose-* danger tokens (one destructive family).")
    for red_hex in ("#ef4444", "#dc2626", "#f87171", "#fca5a5", "#b91c1c"):
        assert red_hex not in css, (
            f"badge MUST NOT use the red hex {red_hex} -- rose is the one destructive family.")


def test_badge_registered_in_index_html():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "js/components/bypass-danger-badge.js" in html, "index.html MUST load the badge module."
    assert "styles/bypass-danger-badge.css" in html, "index.html MUST link the badge stylesheet."


def test_badge_stateless_no_persistence():
    js = BADGE_JS.read_text(encoding="utf-8")
    assert "localStorage" not in js, "badge MUST NOT touch localStorage (stateless)."
    assert "sessionStorage" not in js, "badge MUST NOT touch sessionStorage (stateless)."


# ============================================================================
# Task 6 -- floor-under-bypass tripwires (Tier A behavioral; TESTS ONLY, zero code)
# ----------------------------------------------------------------------------
# BYPASS is "mostly unconfined" -- NOT "literally everything" (spec sec.9.5.4). These
# tripwires assert the floor that survives true yolo: the sec.3.4 catastrophic BLOCK
# band, the security.*/feature_flags.* never_auto self-protection, and the repl
# catastrophic speed-bump -- while a benign repl DOES auto-run in bypass (the Slice-B
# evolution, asserted from F3's side). Oracle = the spec (ADR-022), NOT current code:
# they guard the floor against future drift (the DEFECT-2 class the dispatch warns of).
# ============================================================================

@pytest.fixture
def bypass_engine(tmp_path):
    # Post-Slice-D mode-aware path (yolo_mode=False): apply_yolo reads the live mode.
    mode_state._reset_for_tests()
    cfg = SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False)
    eng = PermissionEngine(cfg)
    mode_state.set_mode("byp", "bypass")
    yield eng
    mode_state._reset_for_tests()


def test_bypass_catastrophic_bash_still_blocks(bypass_engine):
    eng = bypass_engine
    dec = eng.check_permission("bash", {"command": "rm -rf /"}, session_id="byp")
    assert dec.tier is PermissionTier.BLOCK, "sec.3.4 catastrophic bash MUST BLOCK even in bypass."
    # The BLOCK survives apply_yolo (BLOCK is never promoted -- the yolo-proof floor).
    assert eng.apply_yolo(dec, session_id="byp").tier is PermissionTier.BLOCK, (
        "apply_yolo MUST NOT promote a BLOCK (the sec.3.4 floor is yolo-proof).")


def test_bypass_repl_catastrophic_speedbump_still_fires(bypass_engine):
    eng = bypass_engine
    tool = ReplTool()
    dec = eng.check_permission("repl", {"code": "import shutil; shutil.rmtree('/')"},
                               session_id="byp", tool=tool)
    assert dec.tier is PermissionTier.BLOCK, "the repl catastrophic speed-bump MUST fire in bypass."
    assert eng.apply_yolo(dec, tool=tool, session_id="byp").tier is PermissionTier.BLOCK, (
        "the repl speed-bump BLOCK MUST survive apply_yolo in bypass.")


def test_bypass_security_config_write_blocks(bypass_engine):
    # T1-e1s T2 / ADR-058 clarification 4 (FLIPPED from
    # test_bypass_security_config_write_still_cards): a security.* config write is now
    # a hard BLOCK, not a never_auto card -- a card could be requested by an injected
    # model and waved through by a fatigued human; the Settings UI is the only path.
    eng = bypass_engine
    dec = eng.check_permission(
        "config", {"action": "write", "field_path": "security.tool_policies.terminal"},
        session_id="byp")
    assert dec.tier is PermissionTier.BLOCK, (
        "a security.* config write MUST BLOCK -- guardrail self-protection.")
    assert eng.apply_yolo(dec, session_id="byp").tier is PermissionTier.BLOCK, (
        "BLOCK MUST survive apply_yolo in bypass (the agent cannot disable its own safety).")


def test_bypass_feature_flags_config_write_blocks(bypass_engine):
    # T1-e1s T2 / ADR-058 clarification 4 (FLIPPED from
    # test_bypass_feature_flags_config_write_still_cards): the yolo-flag write is now a
    # hard BLOCK in bypass, not a card.
    eng = bypass_engine
    dec = eng.check_permission(
        "config", {"action": "write", "field_path": "feature_flags.agentic_auto_approve"},
        session_id="byp")
    assert dec.tier is PermissionTier.BLOCK, (
        "a feature_flags.* config write (the yolo flag) MUST BLOCK even in bypass.")
    assert eng.apply_yolo(dec, session_id="byp").tier is PermissionTier.BLOCK, (
        "the yolo-flag write MUST NOT auto-promote in bypass (self-protection floor).")


def test_bypass_benign_repl_auto_runs(bypass_engine):
    eng = bypass_engine
    tool = ReplTool()
    dec = eng.check_permission("repl", {"code": "print(2 + 2)"}, session_id="byp", tool=tool)
    assert dec.tier is not PermissionTier.BLOCK, "a benign repl payload is not catastrophic."
    final = eng.apply_yolo(dec, tool=tool, session_id="byp")
    assert final.tier is PermissionTier.SAFE_AUTO, (
        "a benign repl MUST auto-run in bypass (the Slice-B repl-override, from F3's side).")


def test_benign_repl_cards_outside_bypass(bypass_engine):
    # Discriminator (mutant-proof): the SAME benign repl CARDS in code mode -- bypass is
    # what unlocks the repl auto-run; the override is bypass-only.
    eng = bypass_engine
    tool = ReplTool()
    mode_state.set_mode("byp", "code")
    dec = eng.check_permission("repl", {"code": "print(2 + 2)"}, session_id="byp", tool=tool)
    final = eng.apply_yolo(dec, tool=tool, session_id="byp")
    assert final.tier is not PermissionTier.SAFE_AUTO, (
        "a benign repl MUST card outside bypass (repl cards in every mode except bypass).")
