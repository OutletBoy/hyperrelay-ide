"""C2 Slice F1 -- conversational roster (web_chat + chat) tripwires.

Tier B static-text (no JS runner). Locks the spec sec.4.1 matrix order + the
S1-remap removal. Oracle: docs/superpowers/specs/2026-06-27-c2-mode-system-design.md sec.4/5.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = (REPO_ROOT / "js" / "services" / "mode-catalogue.js").read_text(encoding="utf-8")


def test_catalogue_contains_web_chat_and_chat():
    for mode_id in ["'web_chat'", "'chat'"]:
        assert mode_id in CATALOGUE, f"mode-catalogue.js MUST include {mode_id} (F1)."


def test_catalogue_matrix_order_strict_web_chat_chat_code():
    # spec sec.4.1 conversational spine order: strict_chat < web_chat < chat < code.
    i_strict = CATALOGUE.find("'strict_chat'")
    i_web = CATALOGUE.find("'web_chat'")
    i_chat = CATALOGUE.find("id: 'chat'")   # 'id: ' disambiguates from the 'web_chat' substring
    i_code = CATALOGUE.find("'code'")
    assert -1 < i_strict < i_web < i_chat < i_code, (
        "catalogue rows MUST be ordered strict_chat -> web_chat -> chat -> code (spec sec.4.1).")


INTERACTION = (REPO_ROOT / "js" / "services" / "interaction-mode.js").read_text(encoding="utf-8")


def test_validity_accepts_web_chat_and_chat():
    # _isValidInteractionMode gate must accept both new ids (else setInteractionMode rejects them).
    import re
    m = re.search(r"_isValidInteractionMode\(mode\)\s*\{.*?return\s*(\[.*?\])", INTERACTION, re.S)
    assert m, "could not locate the _isValidInteractionMode valid-id array."
    arr = m.group(1)
    assert "'web_chat'" in arr and "'chat'" in arr, (
        "_isValidInteractionMode MUST accept 'web_chat' and 'chat' (F1).")


def test_s1_chat_remap_removed():
    # The obsolete S1 migration force-converted persisted chat -> strict_chat; reviving CHAT
    # means that remap would now silently clobber a freshly-selected CHAT on reload. It MUST go.
    # NOTE: signature is the remap-UNIQUE `getItem('<key>') === 'chat'` (both persisted keys),
    # NOT the bare `=== 'chat'` -- Task 3 adds `mode === 'chat'` visuals/gear branches that
    # legitimately contain `=== 'chat'`; a bare-substring assert would false-fail at Task 3.
    assert "hyperrelay_interaction_mode') === 'chat'" not in INTERACTION, (
        "the S1 chat->strict_chat remap (hyperrelay_interaction_mode key) MUST be removed.")
    assert "hyperrelay_last_non_heartbeat_interaction_mode') === 'chat'" not in INTERACTION, (
        "the S1 chat->strict_chat remap (last_non_heartbeat key) MUST be removed.")


def test_labels_present_for_web_chat_and_chat():
    # SUPERSEDED 2026-07-20 (ADR-059 rename pass): the mode-committed toast is now BUILT
    # FROM the single-source catalogue (mode-catalogue.js) via ModeCatalogue.getMode --
    # the former hardcoded _getInteractionModeLabel map (with its 'web_chat:'/'chat:'
    # keys) was removed as a duplicate of the roster. The intent -- web_chat + chat get
    # toast labels -- now holds via the catalogue, which carries both rows. Assert the
    # routing + the coverage instead of the retired hardcoded map.
    assert "ModeCatalogue.getMode" in INTERACTION, (
        "_getInteractionModeLabel MUST derive the toast from the single-source catalogue.")
    assert "'web_chat'" in CATALOGUE and "id: 'chat'" in CATALOGUE, (
        "the catalogue (the toast's source) MUST cover web_chat and chat.")


def test_gear_hidden_for_conversational_modes():
    # web_chat + chat have no config panel -> gear hidden, like strict_chat/code.
    pos = INTERACTION.find("function _applyGearVisibility")
    block = INTERACTION[pos: pos + 400]
    for mode_id in ["'strict_chat'", "'web_chat'", "'chat'", "'code'"]:
        assert mode_id in block, f"_applyGearVisibility MUST hide gear for {mode_id}."


SHORTCUTS = (REPO_ROOT / "js" / "components" / "shortcut-registrations.js").read_text(encoding="utf-8")


def test_ctrl_m_cycle_includes_conversational_excludes_bypass():
    pos = SHORTCUTS.find("cycle-interaction-mode")
    block = SHORTCUTS[pos: pos + 600]
    for m in ["'strict_chat'", "'web_chat'", "'chat'", "'code'", "'semiauto'", "'auto'"]:
        assert m in block, f"Ctrl+M cycle MUST include {m} (F1 conversational roster)."
    assert "'bypass'" not in block, "Ctrl+M cycle MUST NOT include 'bypass' (consent-modal is its ONLY entry)."
    assert "'heartbeat'" not in block, "Ctrl+M cycle MUST NOT include 'heartbeat' (panel-only)."
