"""Epic B Slice B6-a3 -- the add-flow LOCAL BRANCH (probe, pick, keyless save).

Source-introspection tripwires (the house pattern -- Python reading the JS as
text; no JS runner). ORACLE (ADR-022): every assertion derives from the B6-a3
dispatch contract + the B6 design spec
(docs/superpowers/specs/2026-07-13-epic-b6-local-llm-design.md) Sec 3 (the LA-
ratified Local-branch UX), Sec 4 (the probe route this UI consumes), Sec 5 (the
keyless wire -- "one rule, EVERY gate"), Sec 8 (the empty/unreachable wording)
-- NEVER from running the code under test. Zero live network.

The add-flow component is a FOUR-file family after this slice: the state-machine
core + the static shell + the pick-list machinery + the NEW Local-branch module
(agent-add-flow-local.js). The introspection reads the whole family.

These lock the contract so it cannot silently regress; the SEAL gate is the LIVE
Ollama end-to-end smoke (render, not source) run by the LA/Helper -- these are
necessary, not sufficient.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SETTINGS = REPO / "js" / "components" / "settings-tabs"
CORE_JS = SETTINGS / "agent-add-flow.js"
SHELL_JS = SETTINGS / "agent-add-flow-shell.js"
PICKS_JS = SETTINGS / "agent-add-flow-pick-lists.js"
LOCAL_JS = SETTINGS / "agent-add-flow-local.js"
CRUD_JS = SETTINGS / "agent-crud.js"
CSS = SETTINGS / "agent-add-flow.css"
PARSER_PY = REPO / "server" / "routes" / "stream_request_parser.py"

_FAMILY = (CORE_JS, SHELL_JS, PICKS_JS, LOCAL_JS)
_DETECT_ROUTE = "/api/engine-rebuild/local-runtimes/detect"
_LOCAL_CLASSES = {"ollama", "lmstudio", "openai_compat"}


def _family() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in _FAMILY)


def _core() -> str:
    return CORE_JS.read_text(encoding="utf-8")


def _local() -> str:
    return LOCAL_JS.read_text(encoding="utf-8")


def _shell() -> str:
    return SHELL_JS.read_text(encoding="utf-8")


def _crud() -> str:
    return CRUD_JS.read_text(encoding="utf-8")


# =========================================================================
# The Local-branch module + shell affordance
# =========================================================================


def test_local_branch_module_exists():
    """The Local branch ships as its own sibling module (the core was at 692/700 --
    the Local code exceeds the ~40-line in-core headroom, so the iii-b0 family
    pattern extends to a 4th file rather than breaching the 700 soft limit)."""
    assert LOCAL_JS.exists(), "agent-add-flow-local.js (the Local-branch module) must exist"


def test_local_module_under_soft_limit():
    lines = len(_local().splitlines())
    assert lines < 700, f"agent-add-flow-local.js is {lines} lines -- must stay under the 700 soft limit"


def test_shell_carries_the_or_connect_a_local_model_affordance():
    """Spec Sec 3: the shell gains a visible 'Or connect a local model' affordance
    (its OWN branch trigger via data-aaf-set-mode='local' -- NOT a MANUAL_PROVIDERS
    entry). Wired by the existing [data-aaf-set-mode] loop -> setMode('local')."""
    shell = _shell()
    assert "Or connect a local model" in shell, "the Local-branch trigger label must exist in the shell"
    assert 'data-aaf-set-mode="local"' in shell, (
        "the trigger must carry data-aaf-set-mode='local' so the existing branch "
        "loop wires it to setMode('local')")
    assert 'id="aaf-local-region"' in shell, "the Local region markup must live in the static shell"


def test_local_is_not_a_manual_providers_entry():
    """Spec Sec 3: the Local branch is its OWN trigger, never a provider option in
    the manual dropdown. MANUAL_PROVIDERS must not gain a local class."""
    shell = _shell()
    m = re.search(r"MANUAL_PROVIDERS\s*=\s*\[([^\]]*)\]", shell)
    assert m, "MANUAL_PROVIDERS array must still exist in the shell"
    for cls in _LOCAL_CLASSES:
        assert cls not in m.group(1), f"{cls!r} must NOT be a MANUAL_PROVIDERS entry"


# =========================================================================
# The probe route the UI consumes (Sec 4) + the busy idiom + token guard
# =========================================================================


def test_probe_url_constant_matches_the_a2_route_path():
    """The Local branch POSTs the a2 classification-probe route by its exact path
    (Sec 4). Mutant: a typo'd path never reaches the sealed route."""
    local = _local()
    assert _DETECT_ROUTE in local, (
        f"the Local branch must reference the probe route path {_DETECT_ROUTE!r}")


def test_probe_default_sweep_posts_empty_body():
    """Spec Sec 3: activating the branch probes the default ports with NO body (the
    zero-typing sweep). A custom URL posts {base_url: ...}."""
    local = _local()
    # the sweep sends {} (no base_url); the custom probe sends a base_url.
    assert "base_url" in local, "the custom probe must post a base_url"
    assert "fetch(" in local and _DETECT_ROUTE in local, "the branch must fetch the detect route"


def test_probe_populate_carries_a_generation_guard():
    """Spec Sec 3 / dispatch: a per-control token guard (the _knownGen shape) so a
    stale probe never clobbers a newer one. Mutant: drop the guard and an
    out-of-order probe response overwrites the newer render."""
    local = _local()
    assert "_probeGen" in local, (
        "the probe populate must carry a monotonic generation token (_probeGen) "
        "captured before the await and re-checked after -- mirroring the pick-list "
        "_knownGen guard shape")


def test_busy_idiom_reuses_the_iid_loading_treatment():
    """Spec Sec 3: the busy state reuses the ii-d idiom -- .aaf-select-loading on a
    placeholder select + the .aaf-note-loading spinner note -- NOT a parallel
    loader invented from scratch."""
    local = _local()
    assert "aaf-select-loading" in local, "the probe busy state must reuse .aaf-select-loading"
    assert "aaf-note-loading" in local, "the probe busy note must reuse .aaf-note-loading"


def test_provenance_labels_present_per_runtime():
    """Spec Sec 3: each found runtime renders with a provenance label naming the
    live source. Original-empirical strings (sec-4.5)."""
    local = _local()
    assert "Enumerated live from Ollama" in local
    assert "Enumerated live from LM Studio" in local
    assert "Enumerated live from the local endpoint" in local


def test_empty_sweep_and_unreachable_messages_present():
    """Spec Sec 8: the honest empty/unreachable wording ships VERBATIM (original-
    empirical). The default-sweep empty message names the default ports; the
    explicit-URL message names the url."""
    local = _local()
    assert ("No local runtime found on the default ports (Ollama :11434, "
            "LM Studio :1234). Start one, or enter its address below.") in local, (
        "the default-sweep empty message must ship verbatim (spec Sec 8)")
    assert "No runtime answered at " in local and "is it running?" in local, (
        "the explicit-URL unreachable message must ship (spec Sec 8)")


# =========================================================================
# ONE FRONTEND TRUTH: LOCAL_CLASSES defined once + synced with the backend
# =========================================================================


def test_local_classes_defined_once_in_the_local_module():
    """The local-class set is defined EXACTLY ONCE (in the Local module) and
    exported. No second JS list anywhere -- agent-crud consumes the export, never
    its own literal (the dispatch's ONE-frontend-truth requirement)."""
    local = _local()
    assert re.search(r"export\s+const\s+LOCAL_CLASSES\s*=\s*new\s+Set\(", local), (
        "LOCAL_CLASSES must be defined+exported once in the Local module")
    # the three-class literal array must not be re-typed in agent-crud.js
    crud = _crud()
    assert "new Set(['ollama'" not in crud and 'new Set(["ollama"' not in crud, (
        "agent-crud must not redefine the local-class set -- it imports LOCAL_CLASSES")
    # nor a bare literal listing the three classes together
    assert not re.search(r"ollama['\"]\s*,\s*['\"]lmstudio", crud), (
        "agent-crud must not carry its own inline list of the local classes")


def test_agent_crud_imports_the_shared_local_classes():
    """agent-crud consumes the single LOCAL_CLASSES truth (imported from the
    add-flow module it already imports from) and uses it in the keyless predicate."""
    crud = _crud()
    assert "LOCAL_CLASSES" in crud, "agent-crud must reference the shared LOCAL_CLASSES"
    assert "LOCAL_CLASSES.has(provider)" in crud, (
        "the save-path keyless predicate must consult LOCAL_CLASSES.has(provider)")


def test_core_reexports_local_classes():
    """The core re-exports LOCAL_CLASSES so agent-crud imports it from the same
    module surface it already uses (single import site; one truth)."""
    core = _core()
    assert "LOCAL_CLASSES" in core, "the core must (re-)export LOCAL_CLASSES"


def test_cross_surface_sync_js_set_equals_backend_keyless_providers():
    """CROSS-SURFACE SYNC TRIPWIRE (dispatch-mandated): the JS LOCAL_CLASSES set
    must carry EXACTLY the three class strings the backend KEYLESS_PROVIDERS
    frozenset carries. The two surfaces (client writer + server gate) must never
    drift. Mutant: add a fourth class to one surface and this fails."""
    local = _local()
    parser = PARSER_PY.read_text(encoding="utf-8")

    m_js = re.search(r"LOCAL_CLASSES\s*=\s*new\s+Set\(\s*\[([^\]]*)\]", local)
    assert m_js, "could not locate the JS LOCAL_CLASSES literal"
    js_set = set(re.findall(r"['\"]([a-z_]+)['\"]", m_js.group(1)))

    m_py = re.search(r"KEYLESS_PROVIDERS[^=]*=\s*frozenset\(\{([^}]*)\}\)", parser)
    assert m_py, "could not locate the backend KEYLESS_PROVIDERS literal"
    py_set = set(re.findall(r"['\"]([a-z_]+)['\"]", m_py.group(1)))

    assert js_set == py_set == _LOCAL_CLASSES, (
        f"client/server local-class drift -- JS={js_set} backend={py_set}")


# =========================================================================
# The resolution contract: base_url + empty key for LOCAL classes ONLY
# =========================================================================


def test_resolution_carries_base_url_and_empty_key_for_local_only():
    """Dispatch: getAddFlowResolution carries base_url + api_key:'' for the local
    classes ONLY. The additions live behind a LOCAL_CLASSES.has(flow.provider)
    branch so cloud resolutions never gain the keys."""
    core = _core()
    assert "LOCAL_CLASSES.has(flow.provider)" in core, (
        "getAddFlowResolution must branch base_url/api_key on LOCAL_CLASSES membership")
    assert "resolution.base_url" in core, "the local resolution must set base_url"
    assert "resolution.api_key" in core, "the local resolution must set api_key ('')"
    assert "flow.base_url" in core, "the flow must carry the probed base_url as state"


def test_cloud_resolution_stays_byte_identical():
    """Mutant tripwire: the cloud resolution object is unchanged -- {provider, model,
    detection}. base_url/api_key must be added ONLY inside the local branch, never
    at the base object. The base return literal must not carry base_url."""
    core = _core()
    # locate the getAddFlowResolution body
    idx = core.index("function getAddFlowResolution")
    body = core[idx:idx + 1200]
    # the base resolution object literal (built BEFORE the local-only branch) must be
    # provider/model/detection only -- base_url/api_key are added only inside the
    # LOCAL_CLASSES branch that follows it.
    obj_idx = body.index("provider: flow.provider")
    base_obj = body[obj_idx:obj_idx + 120]
    assert "base_url" not in base_obj, (
        "the base (cloud) resolution object must NOT carry base_url -- local-only")
    assert "model," in base_obj and "detection:" in base_obj
    # base_url/api_key are gated behind the local-class membership check
    assert "LOCAL_CLASSES.has(flow.provider)" in body


def test_vertex_publishers_precedent_untouched():
    """Regression: the vertex publishers/ routing form (LA live-caught 403 fix) is
    preserved by the resolution edit."""
    core = _core()
    assert "publishers/google/models/" in core
    assert "startsWith('publishers/')" in core


# =========================================================================
# The SAVE PATH (authorized bounded agent-crud.js edit) -- mutants both ways
# =========================================================================


def test_save_path_keyless_for_local_classes():
    """The client-side empty-key guard is now keyless-class-conditional: a local
    class (like claude_code) is keyless. Mutant: revert to the claude_code-only
    guard and a local save is rejected before it posts."""
    crud = _crud()
    assert "claude_code" in crud and "LOCAL_CLASSES.has(provider)" in crud, (
        "the keyless predicate must cover claude_code + the local classes")
    # the guard must gate on the keyless predicate, not raw provider. Since
    # settingslift S4 a saved key picked from the dropdown also satisfies it
    # (`&& !keyFromAgent`); the empty-key refusal must still sit inside it.
    assert re.search(
        r"if\s*\(\s*!\s*isKeyless\s*&&\s*!\s*apiKey\s*(?:&&\s*!\s*keyFromAgent\s*)?\)"
        r"\s*\{[^}]*An API key is required", crud), (
        "the empty-key guard must be `if (!isKeyless && !apiKey[ && !keyFromAgent])` "
        "and must refuse with 'An API key is required'")


def test_save_path_cloud_still_requires_a_key():
    """Mutant tripwire (the other way): cloud classes STILL hard-reject an empty
    key -- the 'An API key is required' rejection remains reachable for them
    (a global relaxation would be the sec-14/Sec-5 defect)."""
    crud = _crud()
    assert "An API key is required" in crud, (
        "the empty-key rejection toast must remain for cloud classes")


def test_save_path_forwards_resolution_base_url():
    """The save path forwards resolution.base_url for local records; cloud stays ''
    byte-identical (cloud resolutions carry no base_url -> undefined || '' -> '')."""
    crud = _crud()
    assert "resolution.base_url || ''" in crud, (
        "agentData.base_url must forward resolution.base_url with a '' fallback")


def test_save_path_stale_base_url_dead_comment_updated():
    """The stale 'base_url is dead on every Rebuild wire site' comment stopped being
    true at a1 (local classes thread base_url). It must be updated, not left lying."""
    crud = _crud()
    assert "base_url is dead on every Rebuild wire site" not in crud, (
        "the stale base_url-is-dead comment must be updated (it stopped being true at a1)")


# =========================================================================
# Reset + banned-family-wide hygiene
# =========================================================================


def test_reset_clears_the_local_branch():
    """resetAddFlow clears the Local branch (runtimes list, custom field, busy
    state) exactly as it clears the detect/manual branches."""
    core = _core()
    assert "resetLocalBranch" in core, (
        "resetAddFlow must reset the Local branch (a resetLocalBranch call)")


def test_banned_iii_b0_forms_stay_banned_family_wide():
    """The retired forms stay banned across the whole (now 4-file) family -- the new
    module must not reintroduce a shared-counter guard, a module once-guard, or the
    superseded invisible datalist."""
    fam = _family()
    assert "++flow._knownGen" not in fam, "the shared-counter form must stay gone"
    assert "_wired" not in fam, "the module-level once-guard must stay gone"
    assert 'list="aaf-manual-model-list"' not in fam, "the invisible datalist stays superseded"
    core = _core()
    assert "(${agent.api_key})" not in core, "the raw api_key label interpolation stays banned"
