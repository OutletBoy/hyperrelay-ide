"""Sprint 12.7 S2c-i -- Hub Thinking control + Extended-thinking toggle + temp
pin-seam structural tripwires (Tier B -- static-text only; no DOM execution).

Adds ONE morphing per-LLM "Thinking" row to the Mode Control Hub, honest-gated by
the capability descriptor (cap-parity computed it server-side):

  - Gemini (cap.supports_thinking_config + cap.thinking_levels) -> a "Thinking level"
    dropdown rendered FROM cap.thinking_levels (3.1 Pro shows no `minimal` because the
    descriptor OMITS it -- the client never computes per-model availability; hardcoding a
    flat level list here would be the Q2 client-heuristic anti-pattern, banned below).
  - Anthropic (cap.supports_extended_thinking) -> an "Extended thinking" toggle, which is
    the trigger for the S2b temperature pin-seam (Task 2).
  - else (auto-reasoners / no-thinking models) -> no row (honest gate).

Persists via the backend-validated keys -- google `thinking_level`, anthropic
`extended_thinking_enabled` (server/agent_manager._validate_parameters) -- through a
generic _writeParam writer for the NEW controls; the sealed S2a `_writeEffort` + S2b
`_writeTemperature` writers stay UNTOUCHED (Condition c; mild dup logged as a CQ backlog
DRY pass). Pure sovereignty throughout (each agent keeps its own value; no carry).

All Tier B (static-text only); live behavioral verification is the LA-fired smoke recipe
in the plan Quality Gate. A `node --check` syntax pass is run by the implementer to catch
JS syntax errors the static tripwires cannot.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LLM_JS = REPO_ROOT / "js" / "ui" / "llm-controls-section.js"


# ---------------------------------------------------------------------------
# Task 1 -- Morphing Thinking row (descriptor-driven, honest-gated, sovereign)
# ---------------------------------------------------------------------------

def test_thinking_row_present_and_honest_gated():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "mch-row-thinking" in js, "S2c-i MUST add a .mch-row-thinking row."
    # honest gate keyed on the capability descriptor, NOT a provider heuristic
    assert "supports_thinking_config" in js, "gemini thinking MUST gate on supports_thinking_config."
    assert "supports_extended_thinking" in js, "anthropic ext-thinking MUST gate on supports_extended_thinking."


def test_gemini_levels_rendered_from_descriptor_not_hardcoded():
    js = LLM_JS.read_text(encoding="utf-8")
    # the dropdown renders the SERVER-computed list; client-side level logic is the Q2 anti-pattern
    assert "thinking_levels" in js, "gemini dropdown MUST render cap.thinking_levels (server-computed)."
    assert "_THINKING_LEVELS" not in js, (
        "NO client-side flat level constant -- per-model availability is the descriptor's job (cap-parity).")
    assert "'dynamic'" not in js and '"dynamic"' not in js, "no fake 'dynamic' 3.x level."


def test_thinking_persist_keys_match_backend():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "thinking_level" in js, "gemini thinking MUST persist the thinking_level param."
    assert "extended_thinking_enabled" in js, "anthropic ext-thinking MUST persist extended_thinking_enabled."


def test_thinking_label_morphs_per_provider():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "Thinking level" in js, "gemini row label MUST be 'Thinking level' (LA (a))."
    assert "Extended thinking" in js, "anthropic row label MUST be 'Extended thinking'."


def test_new_writers_via_writeparam_sealed_untouched():
    js = LLM_JS.read_text(encoding="utf-8")
    assert "_writeParam" in js, "new controls MUST use a generic _writeParam writer."
    assert "_writeThinking" in js and "_writeExtThinking" in js
    # sealed writers stay (we did not delete them) -- pure-sovereignty carry stays stripped
    assert "_writeTemperature" in js and "_writeEffort" in js
    assert "_lastActiveEffort" not in js and "_clampEffort" not in js, "carry apparatus MUST stay stripped."


def test_thinking_row_wired_between_effort_and_temperature():
    # §9 Integration Gate: the plan's tripwires verify _appendThinkingRow is DEFINED but not
    # that it is CALLED. A defined-but-unwired method is an orphan (the row never appears in the
    # hub). Anchor on the call sites (trailing ';' -- definitions end in ' {'), and assert the
    # render order Effort -> Thinking -> Temperature (reasoning controls grouped before temp).
    js = LLM_JS.read_text(encoding="utf-8")
    i_eff = js.find("_appendEffortRow(rows, agent, cap);")
    i_think = js.find("_appendThinkingRow(rows, agent, cap);")
    i_temp = js.find("_appendTemperatureRow(rows, agent, cap);")
    assert i_eff != -1, "_appendEffortRow MUST be called in the capability-load row sequence."
    assert i_think != -1, "_appendThinkingRow MUST be CALLED (not just defined) -- orphan otherwise (§9)."
    assert i_temp != -1, "_appendTemperatureRow MUST be called in the capability-load row sequence."
    assert i_eff < i_think < i_temp, "Thinking row MUST render between Effort and Temperature."


# ---------------------------------------------------------------------------
# Task 2 -- Temperature pin-seam (Anthropic ext-thinking ON -> temp pinned 1.0)
# ---------------------------------------------------------------------------

def test_pin_seam_wired_anthropic_extthinking():
    js = LLM_JS.read_text(encoding="utf-8")
    idx = js.find("function _temperatureDisabledReason")
    assert idx != -1
    body = js[idx: idx + 600]
    assert "extended_thinking_enabled" in body, "the pin-seam MUST key on extended_thinking_enabled."
    assert "anthropic" in body.lower(), "the pin-seam MUST be Anthropic-scoped (via cap.provider)."
    assert "1.0" in body or "Extended thinking" in body, "ext-thinking ON MUST produce the pin reason (temp -> 1.0)."


# ---------------------------------------------------------------------------
# Task 3 -- Thinking-row styling (inherit S2a/S2b foundation) + docs
# ---------------------------------------------------------------------------

HUB_CSS = REPO_ROOT / "styles" / "mode-control-hub.css"
HUB_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "mode-control-hub.md"


def test_thinking_row_styled_hub_scoped():
    css = HUB_CSS.read_text(encoding="utf-8")
    assert ".mch-row-thinking" in css, "Thinking row MUST have a hub-scoped style."
    assert "prefers-reduced-motion" in css


def test_guide_documents_thinking_and_pin():
    md = HUB_GUIDE.read_text(encoding="utf-8")
    assert "Thinking level" in md or "thinking level" in md.lower()
    assert "Extended thinking" in md and ("1.0" in md or "pin" in md.lower()), (
        "guide MUST document the ext-thinking -> temp-pinned-to-1.0 behavior.")


# ---------------------------------------------------------------------------
# LA smoke fixes (2026-05-30)
# ---------------------------------------------------------------------------

def test_pin_state_size_invariant_no_hint_line():
    # LA smoke r3 (2026-05-30): the pin reason was tried inline (round 1) then on its own
    # wrapped line under the slider (round 2). BOTH changed the panel height when ext-thinking
    # toggled -- the "balloon". The pinned state MUST be SIZE-IDENTICAL to the unpinned state:
    # NO extra line at all. The controls grey + lock to 1.0 (the visible signal); the reason is
    # a hover tooltip (title) -- zero layout. (S2b's seam contract -- pinReason + disabled -- is
    # preserved; only the presentation of the reason changes from a line to a tooltip.)
    js = LLM_JS.read_text(encoding="utf-8")
    body = js[js.find("function _appendTemperatureRow"): js.find("function _appendRoleRow")]
    assert "mch-row-hint" not in body, (
        "the pinned temperature render MUST NOT add a hint line (it ballooned the panel on "
        "toggle). Convey the reason via a tooltip, not a new line.")
    assert "pinReason" in body and "disabled" in body, (
        "the S2b pin seam (pinReason + disabled greyout) MUST remain.")
    assert "titleAttr" in body and "_esc(pinReason)" in body, (
        "the pinned control MUST carry a title tooltip built from pinReason (zero-layout, "
        "replaces the size-changing hint line).")
    css = HUB_CSS.read_text(encoding="utf-8")
    assert ".mch-row-hint" not in css, "the dead pin-hint CSS rule MUST be removed."
    assert "flex-wrap: wrap; row-gap: 0" not in css, (
        "the temp-row flex-wrap/row-gap machinery (only there to host the removed hint line) "
        "MUST be removed so toggling ext-thinking never changes the panel size.")


def test_gemini_thinking_uses_effort_combobox_not_native_select():
    # LA smoke 2026-05-30 (finding 2): the Gemini Thinking-level control must be 1:1 with the
    # Effort/GPT dropdown -- the SAME combobox (trigger + drop-up listbox + meter + colored
    # labels), reusing the .cog-effort-* assets. The native <select> (off-design, dropped DOWN)
    # is gone. Still descriptor-driven (cap.thinking_levels), never a hardcoded level constant.
    js = LLM_JS.read_text(encoding="utf-8")
    body = js[js.find("function _appendThinkingRow"): js.find("function _appendTemperatureRow")]
    assert "cog-effort-listbox" in body and "cog-effort-trigger" in body and "cog-effort-option" in body, (
        "Gemini Thinking level MUST reuse the effort combobox assets (1:1 with Effort/GPT).")
    assert "_wireThinkingCombobox" in js, "the thinking combobox MUST have open/close/select wiring."
    assert "<select" not in body and "mch-thinking-select" not in js, (
        "Gemini Thinking level MUST NOT be a native <select> (dropped down, off-design).")
    assert "thinking_levels" in js, "still descriptor-driven (cap.thinking_levels)."
    assert "_THINKING_LEVELS" not in js, "no client-side flat level constant (Q2 anti-pattern)."


def test_thinking_combobox_reuses_effort_scope_via_multiclass():
    # Option A (LA 2026-05-30): the Gemini Thinking row carries BOTH mch-row-effort and
    # mch-row-thinking, so its combobox inherits EVERY sealed .mch-row-effort .cog-effort-*
    # rule (trigger, drop-UP, meter, colored labels) 1:1 -- with ZERO edits to those sealed
    # rules (S1/S2a stay green by construction; the Settings combobox, outside any
    # mch-row-effort element, stays untouched). Only the 'minimal' rail delta lives under
    # .mch-row-thinking. The native <select> (off-design, dropped DOWN) is gone.
    js = LLM_JS.read_text(encoding="utf-8")
    think = js[js.find("function _appendThinkingRow"): js.find("function _wireThinkingCombobox")]
    assert "'mch-row mch-row-effort mch-row-thinking'" in think, (
        "the Gemini Thinking row MUST carry mch-row-effort (+mch-row-thinking) to inherit the "
        "effort combobox styling 1:1 via multi-class composition.")
    # a Gemini agent has NO effort row to inject the shared base styles -> the thinking path must.
    assert "ensureCogParamsStyles" in think, (
        "the Thinking combobox MUST ensure the shared cog-effort base styles (no effort row on Gemini).")
    css = HUB_CSS.read_text(encoding="utf-8")
    # the sealed drop-UP + trigger rules remain (the thinking combobox inherits them; bleed-guard).
    assert ".mch-row-effort .cog-effort-trigger {" in css, "sealed effort trigger rule MUST remain (bleed-guard)."
    dropup = css.find(".mch-row-effort .cog-effort-options")
    assert dropup != -1 and "bottom: calc(100% + 4px)" in css[dropup: dropup + 400], (
        "the sealed drop-UP rule MUST remain -- the thinking combobox inherits it (drops UPWARD, 1:1).")
    assert '.mch-row-thinking .cog-effort-option[data-value="minimal"]::before' in css, (
        "the 'minimal' thinking level MUST get a meter rail (effort never had minimal).")
    assert ".mch-thinking-select" not in css, "the dead native-select rule MUST be removed."


def test_thinking_preselect_guards_stored_not_in_list():
    # Section 4.7.5 follow-up (LA 2026-05-30): the validator accepts the full {minimal..high} set,
    # NOT per-model (agent_manager.py:554), so a 3.1 Pro agent can carry "minimal" after a model
    # switch. The Gemini preselection MUST guard a stored level not in cap.thinking_levels -> fall
    # back to the per-model default; a naive || would leave NO option selected (combobox shows the
    # FIRST option while the stored value silently differs).
    js = LLM_JS.read_text(encoding="utf-8")
    assert "levels.indexOf(_storedLvl)" in js, (
        "thinking-level preselection MUST guard stored-value-not-in-list via indexOf "
        "(not a naive ||, which leaves no option selected when the stored level isn't offered).")


# ---------------------------------------------------------------------------
# LA smoke fixes round 2 (2026-05-30)
# ---------------------------------------------------------------------------

def test_thinking_high_meter_renders_full_ceiling():
    # LA smoke r2 (finding 1): HIGH is Gemini's TOP thinking level (there is no MAX), but the
    # Thinking combobox inherits the EFFORT meter ramp where HIGH = 75% (because effort has MAX
    # above it). A 3/4 bar on the ceiling level wrongly implies a higher level exists. The
    # Thinking scope MUST override HIGH's rail to FULL. Hub-scoped (.mch-row-thinking); the
    # effort row's HIGH stays 75% (it legitimately has MAX above it).
    css = HUB_CSS.read_text(encoding="utf-8")
    import re
    m = re.search(
        r'\.mch-row-thinking\s+\.cog-effort-option\[data-value="high"\]::before\s*\{([^}]*)\}', css)
    assert m, ("the Thinking scope MUST override HIGH's meter rail (it is the ceiling -- no MAX -- "
               "so it must read FULL, not the inherited effort 75%).")
    body = m.group(1)
    # full bar = a solid fill or a gradient with no unlit zinc-700 stop (the 75% ramp has zinc-700)
    assert "var(--purple-500)" in body and "var(--zinc-700)" not in body, (
        "HIGH's Thinking rail MUST be a FULL purple bar (no unlit zinc-700 remainder).")


def test_pin_reason_accessible_via_tooltip_and_aria_zero_layout():
    # LA smoke r3 (2026-05-30): with the hint line removed, the reason stays DISCOVERABLE with
    # zero layout impact -- a title tooltip (mouse) on the control wrapper AND an enriched
    # aria-label (screen readers) on the disabled inputs, both sourced from pinReason (the seam's
    # reason -- single source, not a hardcoded duplicate).
    js = LLM_JS.read_text(encoding="utf-8")
    body = js[js.find("function _appendTemperatureRow"): js.find("function _appendRoleRow")]
    # title tooltip on the control wrapper (div is never disabled, so the tooltip always shows)
    assert "mch-row-control\"' + titleAttr" in body or "titleAttr +" in body, (
        "the .mch-row-control wrapper MUST carry the title tooltip when pinned.")
    # aria-label enriched with the reason for screen-reader users (no visual layout)
    assert "slLabel" in body and "numLabel" in body, (
        "the disabled temperature inputs MUST carry an aria-label enriched with the pin reason.")
    css = HUB_CSS.read_text(encoding="utf-8")
    assert "[title]" in css and "cursor: help" in css, (
        "the pinned control wrapper SHOULD show a help cursor to surface the tooltip affordance.")


# ---------------------------------------------------------------------------
# LA smoke fix round 2 -- finding 3: hub->Settings ext-thinking dual-sync
# (LA-AUTHORIZED cross into cognitive-params.js, normally S2c-ii/cap-parity territory)
# ---------------------------------------------------------------------------

COG_JS = REPO_ROOT / "js" / "components" / "cognitive-params.js"


def test_settings_extthinking_checkbox_binds_stored_value():
    # LA smoke r2 (finding 3): toggling Extended thinking in the hub persists
    # extended_thinking_enabled + broadcasts roster-updated (hub side correct). But the Settings
    # cognitive panel's Anthropic checkbox rendered WITHOUT a checked binding -- it only set
    # `disabled` from capability, never `checked` from the stored value -- so opening Settings
    # after a hub toggle always showed it UNCHECKED (the desync). The render MUST bind `checked`
    # to currentValues.extended_thinking_enabled (mirrors the Google thinking_level select right
    # below it, which already reads currentValues). getCognitiveParamsValues already reads it back.
    js = COG_JS.read_text(encoding="utf-8")
    # Scope to the renderProviderPanels function body (where the Anthropic checkbox lives),
    # not a tight char-window: the stored-value read is a `const` a few lines ABOVE the input.
    fn_start = js.find("function renderProviderPanels")
    assert fn_start != -1, "renderProviderPanels MUST exist."
    fn_end = js.find("\nfunction ", fn_start + 10)
    fn = js[fn_start: fn_end if fn_end != -1 else fn_start + 4000]
    anchor = fn.find("data-cog-extended-thinking")
    assert anchor != -1, "the Anthropic extended-thinking checkbox MUST exist in renderProviderPanels."
    assert "extended_thinking_enabled" in fn, (
        "the Anthropic checkbox render MUST read currentValues.extended_thinking_enabled.")
    # the `checked` binding must sit AT the checkbox input (after the anchor), keyed on the read.
    near = fn[anchor: anchor + 160]
    assert "checked" in near, (
        "the Anthropic checkbox MUST emit `checked` from the stored value so a hub-side toggle "
        "round-trips into the Settings UI (the hub->Settings ext-thinking sync fix).")
