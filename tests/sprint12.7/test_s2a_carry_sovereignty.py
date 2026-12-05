"""Sprint 12.7 S2a -- PURE SOVEREIGNTY structural tripwires (Tier B).

Carry/clamp/flag apparatus stripped (LA 2026-05-29 AMENDMENT 2). S2a now ships:
  - The ADR-004 aesthetic foundation + hub-scoped effort restyle + flare meter
  - Pure sovereignty: each agent keeps its OWN stored reasoning_effort; switching
    never changes it; within-model clamp is automatic via renderEffortDropdown +
    the S1 honest gate.

Widened regression-ban: asserts the carry tokens are ABSENT from all four carry
files, so a partial un-revert (e.g. frontend cleaned but backend whitelist left)
can't slip through.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LLM_JS = REPO_ROOT / "js" / "ui" / "llm-controls-section.js"
HUB_CSS = REPO_ROOT / "styles" / "mode-control-hub.css"
AGENT_MANAGER = REPO_ROOT / "server" / "agent_manager.py"
AGENT_CRUD = REPO_ROOT / "js" / "components" / "settings-tabs" / "agent-crud.js"
AGENT_EDIT = REPO_ROOT / "js" / "components" / "settings-tabs" / "agent-edit.js"


# ---------------------------------------------------------------------------
# Widened regression-ban (AMENDMENT 2) -- carry tokens ABSENT everywhere
# ---------------------------------------------------------------------------

CARRY_TOKENS = [
    "_lastActiveEffort",
    "_clampEffort",
    "_ceilingFor",
    "_shouldCarry",
    "_EFFORT_ORDER",
]
FLAG_TOKEN = "reasoning_effort_user_set"

FLAG_FILES = {
    "llm-controls-section.js": LLM_JS,
    "agent-crud.js": AGENT_CRUD,
    "agent-edit.js": AGENT_EDIT,
    "agent_manager.py": AGENT_MANAGER,
}


def test_carry_tokens_absent_from_llm_js():
    js = LLM_JS.read_text(encoding="utf-8")
    for tok in CARRY_TOKENS:
        assert tok not in js, (
            f"CARRY REGRESSION: '{tok}' found in llm-controls-section.js -- "
            "the carry apparatus must be fully stripped (AMENDMENT 2).")


def test_flag_token_absent_from_all_four_files():
    """reasoning_effort_user_set must be absent from ALL FOUR carry files.

    A partial un-revert (frontend cleaned but backend whitelist left, or vice
    versa) cannot slip through because this test covers all four files at once.
    """
    for name, path in FLAG_FILES.items():
        content = path.read_text(encoding="utf-8")
        assert FLAG_TOKEN not in content, (
            f"FLAG REGRESSION: '{FLAG_TOKEN}' found in {name} -- "
            "all four carry files must be clean (AMENDMENT 2 widened-ban).")


# ---------------------------------------------------------------------------
# Honest-gate + sovereignty invariant (S1 carry-independent behavior)
# ---------------------------------------------------------------------------

def test_honest_gate_intact():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "supports_reasoning_effort" in js, (
        "S1 §14 honest gate (supports_reasoning_effort) MUST remain in _loadEffort.")


def test_sovereign_read_uses_stored_or_medium_fallback():
    js = LLM_JS.read_text(encoding="utf-8")
    # Post-strip, _loadEffort must read the stored value with a 'medium' fallback:
    # var current = (agent.parameters && agent.parameters.reasoning_effort) || 'medium';
    assert "reasoning_effort" in js, "stored effort read MUST be present."
    assert "'medium'" in js, "fresh-load fallback to 'medium' MUST be present."


def test_display_tier_maps_xhigh_to_high():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "_displayTier" in js, (
        "_displayTier MUST be present: a sovereign xhigh display-maps to 'high' "
        "so the shared dropdown (no xhigh option) renders correctly without "
        "persisting the change (sovereignty preserved on disk).")
    assert "'xhigh'" in js, "_displayTier body MUST reference 'xhigh' tier."


def test_window_exposure_is_mount_only():
    js = LLM_JS.read_text(encoding="utf-8")
    expo = js.find("window.LlmControlsSection")
    assert expo != -1, "window.LlmControlsSection MUST be present."
    block = js[expo: expo + 80]
    # Pure sovereignty: only mount is exposed (no clamp/ceiling/shouldCarry helpers)
    assert "mount" in block, "mount MUST be exposed."
    for tok in ["_clampEffort", "_ceilingFor", "_shouldCarry"]:
        assert tok not in block, (
            f"CARRY REGRESSION: '{tok}' found in window.LlmControlsSection -- "
            "the S1 shape is { mount: mount } only.")


def test_write_effort_does_not_set_flag():
    js = LLM_JS.read_text(encoding="utf-8")
    wi = js.find("function _writeEffort")
    assert wi != -1
    block = js[wi: wi + 600]
    assert FLAG_TOKEN not in block, (
        "FLAG REGRESSION: _writeEffort MUST NOT write reasoning_effort_user_set "
        "(carry mechanism stripped; pure sovereignty writes only reasoning_effort).")


# ---------------------------------------------------------------------------
# Task 2 -- ADR-004 aesthetic foundation + hub-scoped effort restyle (CSS tripwires)
# ---------------------------------------------------------------------------


def test_reusable_row_foundation_classes_present():
    css = HUB_CSS.read_text(encoding="utf-8")
    for cls in ['.mch-row', '.mch-row-label', '.mch-row-control']:
        assert cls in css, f"S2a MUST establish the reusable row class {cls} for S2b/c inheritance."


def test_effort_restyle_is_hub_scoped_not_shared_base():
    css = HUB_CSS.read_text(encoding="utf-8")
    assert ".mch-row-effort" in css, "the effort row restyle MUST exist."
    # Protect the SHARED Settings combobox instance (spec §2.2 / §2.5 invariant 4):
    # the hub may restyle .cog-effort-* ONLY via HUB-SCOPED descendant selectors
    # (".mch-row-effort .cog-effort-* { ... }"), NEVER via an UNSCOPED base rule
    # (".cog-effort-trigger { ... }") -- an unscoped rule would alter the Settings
    # instance too.
    #
    # PLAN-TRIPWIRE CORRECTION (S2a implementer, documented in handback): the
    # original plan used a naive substring guard ('".cog-effort-options {" not in
    # css'). That guard is UNSATISFIABLE -- it mis-fires on the SANCTIONED, S1-shipped
    # rule ".mch-row-effort .cog-effort-options {" (whose tail IS that substring), and
    # on the plan's own Step-3 skeleton ".mch-row-effort .cog-effort-trigger {". This
    # regex encodes the ACTUAL invariant: every .cog-effort-trigger/options RULE must
    # be hub-scoped under .mch-row-effort. (Settings-instance protection preserved;
    # legitimate hub-scoped restyle permitted.)
    for base in ["cog-effort-trigger", "cog-effort-options"]:
        for m in re.finditer(r"\.%s\s*\{" % re.escape(base), css):
            brace = css.rfind("{", 0, m.start())
            close = css.rfind("}", 0, m.start())
            sel_start = max(brace, close) + 1  # selector begins after the nearest { or }
            selector = css[sel_start:m.start()]
            assert ".mch-row-effort" in selector, (
                f"UNSCOPED .{base} rule found (selector={selector.strip()!r}) -- the hub "
                "MUST scope every .cog-effort-* restyle under .mch-row-effort so the shared "
                "Settings combobox instance is untouched.")


def test_aesthetic_a11y_branches_present():
    css = HUB_CSS.read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css, "reduced-motion branch MUST be present (a11y)."
    assert "prefers-reduced-transparency" in css, "reduced-transparency fallback MUST be present."


def test_effort_dropdown_contained_no_overflow_bleed():
    css = HUB_CSS.read_text(encoding="utf-8")
    # (d) smoke fix: the hub effort popup must be width-capped so the tier descriptions don't
    # overflow the panel and bleed over chat; the descriptions must WRAP within the cap.
    # Hub-scoped (.mch-row-effort) -- shared base untouched.
    blocks = re.findall(r"\.mch-row-effort\s+\.cog-effort-options\s*\{[^}]*\}", css)
    assert any(re.search(r"(max-width|width)\s*:", b) for b in blocks), (
        "hub effort popup (.mch-row-effort .cog-effort-options) MUST cap its width so the tier "
        "descriptions don't bleed past the panel over chat (smoke (d)).")
    assert re.search(r"\.mch-row-effort\s+\.cog-effort-option[\w-]*\s*\{[^}]*(white-space|overflow-wrap|word-break)", css), (
        "hub effort tier descriptions MUST wrap within the capped popup "
        "(white-space/overflow-wrap), not force horizontal overflow (smoke (d)).")


def test_effort_options_have_per_tier_meter_flare():
    css = HUB_CSS.read_text(encoding="utf-8")
    # The user-requested flare: a per-tier "effort meter" accent (::before) keyed by
    # data-value, escalating LOW->MAX. Hub-scoped. A regression that flattens it back to
    # the factory look trips here. (Aesthetic quality itself is the LA's eye, per ADR-004.)
    for tier in ["low", "medium", "high", "max"]:
        assert re.search(r'\.mch-row-effort\s+\.cog-effort-option\[data-value="%s"\]::before' % tier, css), (
            f"hub effort option [{tier}] MUST carry the per-tier meter accent (::before) -- the flare.")


def test_non_opus_hides_max_and_fills_high():
    css = HUB_CSS.read_text(encoding="utf-8")
    # Non-max-capable (non-opus) models: hide the disabled MAX option + render HIGH's meter
    # FULL (HIGH is the ceiling). Hub-scoped, CSS-only via :has() on the shared component's
    # disabled-MAX class. Opus models (MAX not disabled) are unaffected.
    assert re.search(r"\.mch-row-effort\s+\.cog-effort-option--disabled\s*\{[^}]*display\s*:\s*none", css), (
        "non-opus MAX (the disabled option) MUST be hidden (display:none) in the hub.")
    assert re.search(
        r":has\(\.cog-effort-option--disabled\)\s+\.cog-effort-option\[data-value=\"high\"\]::before", css), (
        "HIGH meter MUST render FULL for non-opus (disabled-MAX) models, via :has() -- hub-scoped.")


# ---------------------------------------------------------------------------
# Task 3 -- documentation (ADR-024 Rebuild tree + §12 tutorial-skill)
# ---------------------------------------------------------------------------

HUB_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "mode-control-hub.md"
TUTORIAL = REPO_ROOT / "skills" / "hyperrelay-tutorial" / "SKILL-rebuild.md"


def test_guide_documents_pure_sovereignty():
    md = HUB_GUIDE.read_text(encoding="utf-8")
    assert "sovereignty" in md.lower(), "hub guide MUST document per-model effort sovereignty."
    # AMENDMENT 2 regression-ban: carry-era tokens must be absent from the guide.
    # These were present in the Path-2 carry build; pure sovereignty strips them.
    for banned in ["_shouldCarry", "reasoning_effort_user_set", "first-touch carry"]:
        assert banned not in md, (
            f"DOC CARRY REGRESSION: '{banned}' found in mode-control-hub.md -- "
            "carry language must be removed (AMENDMENT 2, pure sovereignty).")


def test_tutorial_mentions_effort_not_carry():
    md = TUTORIAL.read_text(encoding="utf-8")
    assert "effort" in md.lower(), "tutorial-skill MUST mention the effort sovereignty behavior."
    # AMENDMENT 2 regression-ban: tutorial must not describe carry as current behavior.
    assert "carries over the effort level" not in md, (
        "TUTORIAL CARRY REGRESSION: tutorial still describes carry behavior -- "
        "update to pure sovereignty wording (each model keeps its own effort).")
