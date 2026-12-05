"""Epic B Slice B5-iii-b0 -- add-flow decompose + two LA-directed hygiene features.

Source-introspection tripwires (the house pattern -- Python reading the JS as
text; no JS runner). ORACLE (ADR-022): every assertion derives from the B5-iii-b0
dispatch contract -- NEVER from running the code under test:
  - Task 1: the 994-line add-flow module is decomposed into a 3-file family under
    the sec-9 decompose-before-touch rule; behavior-preserving.
  - Task 2 (LA-directed): the Add-Model button starts disabled and is enabled only
    when the add-flow resolves a provider + model (getAddFlowResolution() non-null).
  - Task 3 (LA-directed, security): the use-existing-key dropdown label no longer
    interpolates the raw api_key -- it shows a masked …last-4 tail.

These lock the contract so it cannot silently regress; the SEAL gate is a LIVE
Playwright smoke (render, not source) -- these are necessary, not sufficient.
"""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SETTINGS = REPO / "js" / "components" / "settings-tabs"
CORE_JS = SETTINGS / "agent-add-flow.js"
SHELL_JS = SETTINGS / "agent-add-flow-shell.js"
PICKS_JS = SETTINGS / "agent-add-flow-pick-lists.js"
# B6-a3 (ADR-029 evolution): the family gained a fourth file (the Local branch);
# it too must stay under the sec-9 soft limit.
LOCAL_JS = SETTINGS / "agent-add-flow-local.js"
CRUD_JS = SETTINGS / "agent-crud.js"


def _core() -> str:
    return CORE_JS.read_text(encoding="utf-8")


def _crud() -> str:
    return CRUD_JS.read_text(encoding="utf-8")


# =========================================================================
# Task 1 -- the 3-file component family (decompose structural guard)
# =========================================================================


def test_add_flow_family_all_three_files_exist():
    """The decompose ships three files: the state-machine core + the static shell +
    the pick-list machinery."""
    assert CORE_JS.exists(), "the state-machine core must exist"
    assert SHELL_JS.exists(), "the static shell (renderAddFlow) must exist"
    assert PICKS_JS.exists(), "the pick-list machinery module must exist"


def test_core_imports_both_siblings():
    """The core imports renderAddFlow (shell) + the pick-list loaders so the family
    resolves transitively through the core (no index.html change needed)."""
    core = _core()
    assert "./agent-add-flow-shell.js" in core, "core must import the shell sibling"
    assert "./agent-add-flow-pick-lists.js" in core, "core must import the pick-list sibling"


def test_core_reexports_public_surface_unchanged():
    """The public add-flow surface is unchanged by the split: the four named exports
    (incl. renderAddFlow, re-exported from the shell) + window.AgentAddFlow."""
    core = _core()
    for name in ("renderAddFlow", "initAddFlow", "resetAddFlow", "getAddFlowResolution", "STATES"):
        assert name in core, f"the core must (re-)export {name}"
    assert "window.AgentAddFlow" in core, "the window exposure must survive the split"


def test_family_files_under_soft_limit():
    """Each family file lands under the sec-9 700-line soft limit -- the decompose
    created real headroom, not a token move (the whole reason for the slice). B6-a3
    (ADR-029): the fourth family file (the Local branch) is included in the check."""
    for f in (CORE_JS, SHELL_JS, PICKS_JS, LOCAL_JS):
        lines = len(f.read_text(encoding="utf-8").splitlines())
        assert lines < 700, f"{f.name} is {lines} lines -- must be under the 700 soft limit"


def test_state_seam_is_a_registered_accessor_not_a_global_reach():
    """The pick-list loaders guard stale populates with the core's per-select token
    map via a REGISTERED live accessor (setGenMapAccessor), keyed per select --
    NOT by reaching into a shared module global. Mutant: revert to a shared
    `++flow._knownGen` counter and this fails."""
    core, picks = _core(), PICKS_JS.read_text(encoding="utf-8")
    assert "setGenMapAccessor(() => flow._knownGen)" in core, (
        "the core must register the live token-map accessor")
    assert "setGenMapAccessor" in picks, "the pick-list module must export the accessor setter"
    assert "_genMap()[selId]" in picks, "the guard must be keyed per select id"
    assert "++flow._knownGen" not in picks, "the shared-counter form must be gone"


# =========================================================================
# Task 2 -- Add-Model disabled-until-resolution (LA-directed)
# =========================================================================


def test_add_model_button_has_id_and_starts_disabled():
    """The Add-Model button carries id=agent-add-save-btn AND renders with the
    `disabled` attribute (nothing is saveable until the flow resolves). Mutant:
    drop `disabled` (button ships enabled) or drop the id (the gate can't find it)
    and this fails."""
    crud = _crud()
    assert '<button id="agent-add-save-btn" disabled onclick="saveNewAgent()"' in crud, (
        "the Add-Model button must render with the id + the disabled attribute")


def test_add_model_disabled_idiom_matches_settings_surface():
    """The disabled state uses the existing settings-surface Tailwind idiom
    (disabled:opacity-50 disabled:cursor-not-allowed, per presets-tab.js) -- no
    invented classes."""
    crud = _crud()
    idx = crud.index('id="agent-add-save-btn"')
    btn = crud[idx:idx + 400]
    assert "disabled:opacity-50" in btn and "disabled:cursor-not-allowed" in btn, (
        "the disabled state must reuse the disabled:opacity-50 disabled:cursor-not-allowed idiom")


def test_renderstate_gates_the_button_on_resolution():
    """The add-flow state machine owns the gate: renderState() enables the button
    IFF getAddFlowResolution() returns non-null (the READY condition; claude_code
    reaches it keylessly). Mutant: delete the gate line -> this tripwire fails."""
    core = _core()
    assert "agent-add-save-btn" in core, "renderState must reference the save button id"
    assert "saveBtn.disabled = (getAddFlowResolution() === null)" in core, (
        "the enable condition must be the flow resolution (non-null) -- not a "
        "separate/looser predicate")
    # the gate lives in renderState (fires on every state transition), before the
    # gated-regions helpers that follow it.
    assert core.index("saveBtn.disabled") < core.index("function revealGatedRegions"), (
        "the button gate must live inside renderState (runs on every transition)")


def test_savenewagent_null_resolution_toast_stays():
    """Belt-and-suspenders: the disabled gate does NOT remove saveNewAgent's
    null-resolution guard toast (the server also re-validates -- both stay)."""
    crud = _crud()
    assert "getAddFlowResolution()" in crud, "saveNewAgent must still read the resolution"
    assert "select a model first" in crud, (
        "the null-resolution guard toast in saveNewAgent must remain")


# =========================================================================
# Task 3 -- mask the use-existing-key dropdown label (LA-directed; security)
# =========================================================================


def test_key_sharing_label_no_longer_interpolates_raw_key():
    """The use-existing-key option label must NOT interpolate the raw api_key --
    the `(${agent.api_key})` form is BANNED from the file (a real local key
    exposure into a visible dropdown label). Mutant: keep the raw interpolation
    and this fails."""
    core = _core()
    assert "(${agent.api_key})" not in core, (
        "the dropdown label must not render the raw api_key")


def test_key_sharing_label_shows_masked_tail():
    """The label shows a masked …last-4 tail (a short key masks entirely). The
    option VALUE + applyExistingKey are unchanged -- only the LABEL is masked."""
    core = _core()
    assert "rawKey.slice(-4)" in core, "the masked label must derive a last-4 tail"
    assert "rawKey.length >= 8" in core, (
        "a key shorter than 8 chars must mask entirely (never reveal a meaningful "
        "fraction of a short key)")
    assert "`${agent.name} (${masked})`" in core, (
        "the label template must interpolate the masked tail, not the raw key")


def test_key_sharing_option_value_still_agent_id():
    """Regression guard: the option VALUE stays agent.id (applyExistingKey resolves
    the full key from it) -- masking touches the label only, not the value."""
    core = _core()
    assert "opt.value = agent.id" in core, (
        "the option value must remain agent.id -- the full key still flows via "
        "applyExistingKey; only the visible label is masked")
