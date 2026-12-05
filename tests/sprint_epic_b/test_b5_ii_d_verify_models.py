"""Epic B Slice B5-ii-d -- Vertex verify-models (countTokens candidate grid) +
the AI-Studio cross-feed.

ORACLE (ADR-022): every expected value derives from the B5-ii-d CONTRACT -- the
slice dispatch + the plan DESIGN-REFRESH ADDENDA R13 (the candidate grid + the
verified/unverified semantics) and R14 (the AI-Studio cross-feed + candidate_
sources) -- NEVER from running the code under test. countTokens is mocked: 200
means "real+accessible", 404 means bogus/retired (the R13 discrimination rule);
zero live network.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parents[2]


# ===========================================================================
# httpx / async fakes
# ===========================================================================

class _FakeResp:
    def __init__(self, status):
        self.status_code = status


class _FakeClient:
    def __init__(self, status=None, exc=None):
        self._status, self._exc = status, exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None):
        if self._exc:
            raise self._exc
        return _FakeResp(self._status)


class _FakeHttpx:
    """Stand-in for the `httpx` module in google.py -- only AsyncClient used."""
    def __init__(self, status=None, exc=None):
        self._status, self._exc = status, exc

    def AsyncClient(self, *a, **k):
        return _FakeClient(self._status, self._exc)


def _probe_map(real_ids):
    """A fake count_tokens_probe: True for ids in *real_ids*, else False.
    Accepts the shared-client kwarg (the 2026-07-12 fan-out fix)."""
    real = set(real_ids)

    async def _probe(model_id, api_key, client=None):
        return model_id in real

    return _probe


# ===========================================================================
# Task 0 -- count_tokens_probe (the pinned-host existence probe)
# ===========================================================================

@pytest.mark.asyncio
async def test_count_tokens_probe_200_is_true(monkeypatch):
    from server.engine_rebuild.capabilities.adapters import google
    monkeypatch.setattr(google, "httpx", _FakeHttpx(status=200))
    assert await google.count_tokens_probe("gemini-2.5-flash", "k") is True


@pytest.mark.asyncio
async def test_count_tokens_probe_404_is_false(monkeypatch):
    from server.engine_rebuild.capabilities.adapters import google
    monkeypatch.setattr(google, "httpx", _FakeHttpx(status=404))
    assert await google.count_tokens_probe("gemini-bogus-9", "k") is False


@pytest.mark.asyncio
async def test_count_tokens_probe_other_status_is_false(monkeypatch):
    """403/500/etc -> False (advisory, never a false-positive)."""
    from server.engine_rebuild.capabilities.adapters import google
    monkeypatch.setattr(google, "httpx", _FakeHttpx(status=403))
    assert await google.count_tokens_probe("gemini-2.5-flash", "k") is False


@pytest.mark.asyncio
async def test_count_tokens_probe_transport_error_is_false(monkeypatch):
    """A timeout / connection error -> False; NEVER raises (fan-out safety)."""
    from server.engine_rebuild.capabilities.adapters import google
    monkeypatch.setattr(google, "httpx", _FakeHttpx(exc=RuntimeError("timeout")))
    assert await google.count_tokens_probe("gemini-2.5-flash", "k") is False


@pytest.mark.asyncio
async def test_count_tokens_probe_empty_inputs_are_false():
    from server.engine_rebuild.capabilities.adapters import google
    assert await google.count_tokens_probe("", "k") is False
    assert await google.count_tokens_probe("gemini-2.5-flash", "") is False


def test_count_tokens_url_single_sourced_host():
    """The pinned host lives once; discover_vertex's URL is byte-identical to a
    build from the base (no host duplication -- the R13 single-source rule)."""
    from server.engine_rebuild.capabilities.adapters import google
    assert google._VERTEX_COUNT_TOKENS == google._count_tokens_url("gemini-2.5-flash")
    assert google._count_tokens_url("gemini-x").startswith(
        "https://aiplatform.googleapis.com/v1/publishers/google/models/")
    assert google._count_tokens_url("gemini-x").endswith(":countTokens")


# ===========================================================================
# Task 1 -- the generated grid (R13)
# ===========================================================================

def test_grid_follows_family_naming_and_has_no_dupes():
    """R13: the grid is version x variant x suffix -> gemini-<v>-<var>[<suf>].
    Every id matches the family shape and the set is dedupe-clean."""
    from server.engine_rebuild.capabilities.vertex_verify import grid_candidates
    grid = grid_candidates()
    assert grid, "grid must be non-empty"
    assert len(grid) == len(set(grid)), "grid must have no duplicate ids"
    pat = re.compile(r"^gemini-[0-9.]+-[a-z-]+$")
    assert all(pat.match(mid) for mid in grid), "every grid id follows the family shape"


def test_grid_surfaces_day_one_family_ids():
    """R13's stated purpose: a day-one release following the family naming is a
    candidate WITHOUT anyone typing. These documented examples must be present."""
    from server.engine_rebuild.capabilities.vertex_verify import grid_candidates
    grid = set(grid_candidates())
    for expected in ("gemini-2.5-flash", "gemini-3-pro-preview", "gemini-4-flash"):
        assert expected in grid, f"{expected} must be a generated candidate"


# ===========================================================================
# Task 1 -- candidate assembly (_assemble): cap, seed-exemption, precedence
# ===========================================================================

def _seed(mid, name=""):
    return {"model_id": mid, "display_name": name}


def test_assemble_seeds_first_then_grid_deduped():
    from server.engine_rebuild.capabilities import vertex_verify as vv
    ids, names, sources, trunc = vv._assemble(
        seeds=[_seed("gemini-2.5-flash", "Gemini 2.5 Flash"), _seed("gemini-3-pro")],
        grid=["gemini-3-pro", "gemini-4-flash"],   # gemini-3-pro dupes a seed
        live=[],
    )
    assert ids[0] == "gemini-2.5-flash" and ids[1] == "gemini-3-pro"
    assert "gemini-4-flash" in ids
    assert ids.count("gemini-3-pro") == 1, "dedupe across sources"
    assert names["gemini-2.5-flash"] == "Gemini 2.5 Flash"
    assert sources == ["manifest", "grid"]
    assert trunc is False


def test_assemble_cap_bites_sets_truncated_and_keeps_40():
    from server.engine_rebuild.capabilities import vertex_verify as vv
    grid = [f"gemini-x-{i}" for i in range(60)]
    ids, _n, _s, trunc = vv._assemble(seeds=[_seed("gemini-seed")], grid=grid, live=[])
    assert len(ids) == 40, "cap bounds the total"
    assert ids[0] == "gemini-seed"
    assert trunc is True


def test_assemble_seeds_are_never_truncated():
    """Seeds beyond the cap are ALL kept (a seed is a curated real model);
    truncated still reports that fillers were dropped."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    seeds = [_seed(f"gemini-seed-{i}") for i in range(45)]
    ids, _n, _s, trunc = vv._assemble(seeds=seeds, grid=["gemini-filler"], live=[])
    assert len(ids) == 45, "all 45 seeds survive the 40 cap"
    assert "gemini-filler" not in ids
    assert trunc is True


def test_assemble_omits_manifest_source_when_no_seeds():
    """candidate_sources reports only sources that CONTRIBUTED (honest)."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    _ids, _n, sources, _t = vv._assemble(seeds=[], grid=["gemini-4-flash"], live=[])
    assert "manifest" not in sources
    assert "grid" in sources


# ===========================================================================
# Task 1 -- verify_models fan-out (mixed 200/404 -> verified flags + sort)
# ===========================================================================

@pytest.mark.asyncio
async def test_verify_models_mixed_fanout_flags_and_sorts(monkeypatch):
    from server.engine_rebuild.capabilities import vertex_verify as vv

    monkeypatch.setattr(vv, "known_models",
                        lambda provider, relay_dir=None: [_seed("gemini-2.5-flash", "Gemini 2.5 Flash")])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-3-pro", "gemini-bogus"])
    monkeypatch.setattr(vv.google, "count_tokens_probe",
                        _probe_map({"gemini-2.5-flash", "gemini-3-pro"}))

    out = await vv.verify_models("vkey", "vertex")
    by_id = {m["model_id"]: m for m in out["models"]}
    assert by_id["gemini-2.5-flash"]["verified"] is True
    assert by_id["gemini-3-pro"]["verified"] is True
    assert by_id["gemini-bogus"]["verified"] is False
    # verified-first ordering: the single unverified id is LAST.
    assert out["models"][-1]["model_id"] == "gemini-bogus"
    # display_name precedence: the seed catalog name is carried.
    assert by_id["gemini-2.5-flash"]["display_name"] == "Gemini 2.5 Flash"
    assert out["provider"] == "vertex"
    assert set(out["candidate_sources"]) == {"manifest", "grid"}
    assert out["truncated"] is False


@pytest.mark.asyncio
async def test_verify_models_never_hides_unverified(monkeypatch):
    """Sec-15 absence-is-signal: an unverified (404) candidate is PRESENT +
    marked, never dropped from the response."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-real", "gemini-gone"])
    monkeypatch.setattr(vv.google, "count_tokens_probe", _probe_map({"gemini-real"}))
    out = await vv.verify_models("vkey", "vertex")
    ids = {m["model_id"] for m in out["models"]}
    assert ids == {"gemini-real", "gemini-gone"}


@pytest.mark.asyncio
async def test_verify_models_fanout_shares_one_client(monkeypatch):
    """The fan-out MUST construct exactly ONE AsyncClient shared by every probe
    (LA live-verify defect, measured 2026-07-12): per-probe clients = N
    concurrent TLS handshakes to the same host; contention pushed ~11s probes
    into the 30s timeout (~45s at the UI, past the '~30s' promise). The same
    probes through one shared client cost a single probe's latency (~11.5s
    worst tail). Mutant: revert verify_models to per-probe clients and this
    counts N constructions."""
    from server.engine_rebuild.capabilities import vertex_verify as vv

    constructions = []

    class _CountingHttpx:
        @staticmethod
        def AsyncClient(*a, **k):
            constructions.append(1)
            return _FakeClient(status=404, exc=None)

    monkeypatch.setattr(vv, "known_models",
                        lambda provider, relay_dir=None: [_seed("gemini-2.5-flash")])
    monkeypatch.setattr(vv, "grid_candidates",
                        lambda: [f"gemini-x{i}" for i in range(6)])
    # patch httpx at the google-module seam: BOTH the shared-client open in
    # verify_models AND any probe-internal fallback construct through it.
    monkeypatch.setattr(vv.google, "httpx", _CountingHttpx)

    out = await vv.verify_models("vkey", "vertex")
    assert len(out["models"]) == 7
    assert len(constructions) == 1, (
        f"the fan-out must share ONE client; constructed {len(constructions)}")


# ===========================================================================
# Task 1 -- the route (verify-models POST) + registration
# ===========================================================================

def _mock_handler(body):
    body_bytes = json.dumps(body).encode("utf-8") if body is not None else b""
    h = MagicMock()
    h.rfile.read = MagicMock(return_value=body_bytes)
    h.headers.get = MagicMock(return_value=str(len(body_bytes)))
    h._status = []
    h.send_response = lambda status: h._status.append(status)
    return h


def _resp(h):
    written = h.wfile.write.call_args_list[-1][0][0]
    return json.loads(written.decode("utf-8"))


def _status(h):
    return h._status[-1] if h._status else None


_VERIFY_PATH = "/api/engine-rebuild/agent-capabilities/verify-models"


def test_verify_models_registered_above_catch_all():
    """The POST dispatch row must precede the /api/engine-rebuild/ catch-all,
    else a verify-models POST never reaches this module (startswith, top-down)."""
    from server.routes import _POST_DISPATCH
    prefixes = [p for p, _m in _POST_DISPATCH]
    cap_idx = prefixes.index("/api/engine-rebuild/agent-capabilities/")
    catch_idx = prefixes.index("/api/engine-rebuild/")
    assert cap_idx < catch_idx


def test_verify_models_post_reaches_module(monkeypatch, tmp_path):
    from server.routes import engine_rebuild_agent_capabilities as mod
    from server.engine_rebuild.capabilities import vertex_verify as vv
    from server.routes.shared_state import state

    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [_seed("gemini-2.5-flash")])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-3-pro"])
    monkeypatch.setattr(vv.google, "count_tokens_probe", _probe_map({"gemini-2.5-flash"}))
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))

    h = _mock_handler({"api_key": "vkey", "provider": "vertex"})
    assert mod.handle_post(h, _VERIFY_PATH) is True
    assert _status(h) == 200
    data = _resp(h)
    assert data["provider"] == "vertex"
    assert any(m["model_id"] == "gemini-2.5-flash" and m["verified"] for m in data["models"])


def test_verify_models_wrong_tail_falls_through():
    """A POST to any OTHER agent-capabilities tail returns False (falls through
    to the catch-all) -- it does NOT 404 the world."""
    from server.routes import engine_rebuild_agent_capabilities as mod
    h = _mock_handler({})
    assert mod.handle_post(h, "/api/engine-rebuild/agent-capabilities/preview") is False
    assert mod.handle_post(h, "/api/engine-rebuild/something-else") is False


def test_verify_models_missing_key_is_400():
    from server.routes import engine_rebuild_agent_capabilities as mod
    h = _mock_handler({"provider": "vertex"})
    assert mod.handle_post(h, _VERIFY_PATH) is True
    assert _status(h) == 400


def test_verify_models_missing_provider_is_400():
    from server.routes import engine_rebuild_agent_capabilities as mod
    h = _mock_handler({"api_key": "vkey"})
    assert mod.handle_post(h, _VERIFY_PATH) is True
    assert _status(h) == 400


def test_verify_models_non_vertex_provider_is_400():
    """R13 scope: vertex-class only; an enumerable provider keeps the live list."""
    from server.routes import engine_rebuild_agent_capabilities as mod
    h = _mock_handler({"api_key": "kk", "provider": "openai"})
    assert mod.handle_post(h, _VERIFY_PATH) is True
    assert _status(h) == 400


# ===========================================================================
# Task 1 -- KEY HYGIENE tripwire (spec Sec 9.3): no api_key ever logged/echoed
# ===========================================================================

# ===========================================================================
# Task 2 -- the UI (source-introspection tripwires; the JS half). The DOM
# behavior is LA-live-verified with the real Vertex key; these guard the
# load-bearing wiring survives refactors.
# ===========================================================================

ADD_FLOW_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.js"
# B5-iii-b0 (ADR-029 tripwire evolution): the add-flow module was decomposed into a
# 3-file family; the source-introspection reads follow the moved code to its new
# home (SAME assertions, family scope). See test_b5_ii_b_add_flow.py's note.
ADD_FLOW_SHELL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-shell.js"
ADD_FLOW_PICKS_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-pick-lists.js"
# B6-a3 (ADR-029 evolution): the family gained a fourth file (the Local branch).
ADD_FLOW_LOCAL_JS = REPO / "js" / "components" / "settings-tabs" / "agent-add-flow-local.js"

_ADD_FLOW_FAMILY = (ADD_FLOW_JS, ADD_FLOW_SHELL_JS, ADD_FLOW_PICKS_JS, ADD_FLOW_LOCAL_JS)


def _add_flow():
    # The add-flow component is now a 4-file family; introspection reads the family.
    return "\n".join(p.read_text(encoding="utf-8") for p in _ADD_FLOW_FAMILY)


def test_ui_verify_models_fetched_on_vertex_path():
    """The Vertex path POSTs to verify-models (not plain known-models). Both the
    detect-branch fallback and the manual branch route provider=='vertex' to the
    verified populate."""
    js = _add_flow()
    assert "VERIFY_MODELS_URL = '/api/engine-rebuild/agent-capabilities/verify-models'" in js
    assert "fetch(VERIFY_MODELS_URL" in js
    # both call sites route vertex -> loadVerifiedModelsInto
    assert js.count("loadVerifiedModelsInto(") >= 3, "detect + manual + key-input sites"
    assert "provider === 'vertex'" in js


def test_ui_key_transits_in_body_not_query():
    """Key hygiene: the vertex verify POSTs the key in the JSON BODY, never as a
    query param appended to the verify URL."""
    js = _add_flow()
    assert "body: JSON.stringify({ api_key: apiKey, provider: 'vertex' })" in js
    assert "VERIFY_MODELS_URL + '?" not in js
    assert "VERIFY_MODELS_URL +'?" not in js


def test_ui_unverified_rendered_dimmed_not_hidden():
    """Unverified models render DIMMED (aaf-opt-dim) but PRESENT + pickable --
    the Sec-15 absence-is-signal rule (a transient 404 must not hide a model)."""
    js = _add_flow()
    css = (REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.css").read_text(encoding="utf-8")
    assert "aaf-opt-dim" in js, "dimmed option class applied in JS"
    assert ".aaf-opt-dim" in css, "dimmed option class styled in CSS"
    assert "Verified available for your key" in js
    # an unverified candidate is still appended to the select (never filtered out)
    assert "unverified.forEach" in js


def test_ui_pinned_r14_hint_verbatim():
    """The R14 settings hint ships VERBATIM on the Vertex path's help area
    (+ the R15 API-restriction switch guidance, LA-directed 2026-07-12).
    vertexroster: the opening now says THIS key could not list (the hint is
    degrade-only; a listing-capable Vertex key fills the live select)."""
    js = _add_flow()
    assert "Vertex keys can't list models" not in js
    for fragment in (
        "HyperRelay could not list this key's models live, so it verifies ",
        "known Gemini models against your key automatically. Tip: add a free Google ",
        "AI Studio key (aistudio.google.com) once — HyperRelay will also use it to ",
        "keep this list current with new Gemini releases.",
        "switch this key's API restriction from 'Agent Platform API' to 'Gemini API'",
        "re-run Detect and models populate live.",
    ):
        assert fragment in js, f"missing pinned-hint fragment: {fragment!r}"


def test_ui_graceful_degrade_to_known_models():
    """verify-models failing entirely falls back to the ii-c known-models populate
    (the user always gets a list) -- the degrade branch calls loadKnownModelsInto."""
    js = _add_flow()
    # inside loadVerifiedModelsInto, a null result degrades to known-models.
    assert "if (models === null)" in js
    assert "loadKnownModelsInto(selId, 'vertex')" in js
    assert "up to ~30s" in js, "R1 honest progress affordance"


def test_ui_custom_stays_last_expert_only():
    """R12: Custom stays the LAST option in the verified grid (expert escape)."""
    js = _add_flow()
    # populateVerifiedSelect appends the CUSTOM_OPTION after both optgroups.
    idx_grid = js.index("function populateVerifiedSelect")
    idx_custom = js.index("custom.value = CUSTOM_OPTION", idx_grid)
    idx_group = js.index("Not verified for this key", idx_grid)
    assert idx_group < idx_custom, "Custom option is appended after the unverified group"


def _src(rel):
    return (REPO / rel).read_text(encoding="utf-8")


# ===========================================================================
# Task 1b -- the AI-Studio cross-feed (R14)
# ===========================================================================

class _FakeAM:
    def __init__(self, agents):
        self._agents = agents

    def list_agents(self, redact_keys=True, include_disabled=False):
        # The cross-feed MUST read raw keys (redact_keys=False) to use them.
        return list(self._agents)


def _DM(model_id, display_name=""):
    from server.engine_rebuild.capabilities.adapters import DiscoveredModel
    return DiscoveredModel(model_id, display_name, {})


def _agent(provider, model, api_key):
    return {"provider": provider, "model": model, "api_key": api_key}


def test_iter_ai_studio_keys_excludes_vertex_keeps_all_google():
    """ADR-029 evolution of the _find_ai_studio_key tests (2026-07-12): the
    finder became an ITERATOR returning every distinct candidate -- first-key-
    wins silently dropped the cross-feed when the first roster match carried a
    key that can't enumerate (the operator-roster miss)."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    am = _FakeAM([
        _agent("vertex", "publishers/google/models/gemini-2.5-flash", "AQ.vertexkey"),
        _agent("google", "gemini-2.5-flash", "MaybeVertexClassKey"),
        _agent("google_ai_studio", "gemini-3.1-flash-lite", "AIzaStudioKey"),
        _agent("google", "gemini-3-flash-preview", "AIzaStudioKey"),  # dup key -> once
    ])
    assert vv._iter_ai_studio_keys(am) == ["MaybeVertexClassKey", "AIzaStudioKey"]


def test_iter_ai_studio_keys_empty_when_only_vertex():
    from server.engine_rebuild.capabilities import vertex_verify as vv
    am = _FakeAM([_agent("vertex", "publishers/google/models/gemini-2.5-flash", "AQ.k")])
    assert vv._iter_ai_studio_keys(am) == []


@pytest.mark.asyncio
async def test_cross_feed_tries_next_key_when_first_cannot_enumerate(monkeypatch):
    """The operator-roster regression (2026-07-12): a legacy provider:'google'
    record can hold a VERTEX-class key with a bare gemini model id -- it passes
    every roster-shape filter but 403s on AI-Studio enumeration. The cross-feed
    must try the NEXT candidate (the real AIza key further down the roster)
    instead of silently dropping the source. Mutant: revert _live_candidates to
    first-key-wins and this test fails."""
    from server.engine_rebuild.capabilities import vertex_verify as vv

    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-2.5-flash"])

    async def fake_discover(key, base_url=""):
        if key == "AQ.vertexClassInGoogleRecord":
            raise RuntimeError("403 AI-Studio-blocked")
        return [_DM("gemini-live-day-one", "Gemini Live Day-One")]
    monkeypatch.setattr(vv.google, "discover_ai_studio", fake_discover)
    monkeypatch.setattr(vv.google, "count_tokens_probe",
                        _probe_map({"gemini-live-day-one"}))

    am = _FakeAM([
        _agent("google", "gemini-3-pro-x", "AQ.vertexClassInGoogleRecord"),
        _agent("google_ai_studio", "gemini-3.1-flash-lite", "AIzaWorks"),
    ])
    out = await vv.verify_models("vkey", "vertex", agent_manager=am)
    assert "live_ai_studio" in out["candidate_sources"], (
        "a failing first key must not kill the cross-feed")
    assert "gemini-live-day-one" in {m["model_id"] for m in out["models"]}


def test_verify_select_carries_a_busy_state():
    """The LA-trapped-3x UI fix (2026-07-12): while the verify runs, the select
    must SAY it's verifying (disabled + an in-select busy option) -- an idle
    'Choose a model…' placeholder reads as an empty result."""
    src = _add_flow()  # ADR-029: read the whole family (busy state lives in pick-lists).
    assert "Verifying available models…" in src, "the in-select busy option text"
    assert "sel.disabled = true" in src, "the select disables while verifying"
    assert src.count("sel.disabled = false") >= 2, (
        "both populate paths (verified + known/degrade) must lift the disable")
    # The LOADING affordance (LA-requested 2026-07-12): a plain disabled select
    # reads as broken -- the busy window must carry a visible spinner + pulse.
    assert "aaf-select-loading" in src, "the select gets the loading treatment"
    assert "aaf-note-loading" in src, "the note carries the spinner while verifying"
    assert src.count("classList.remove('aaf-select-loading')") >= 2, (
        "both populate paths must lift the loading treatment")
    css = (REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.css").read_text(encoding="utf-8")
    assert "aaf-select-loading" in css and "aafVerifyPulse" in css, (
        "the loading styles must exist in the stylesheet")


def test_populate_tokens_are_per_select():
    """LA live-caught 2026-07-12 (the CQ #4 coupling realized): a SHARED populate
    counter let a manual-branch populate supersede the detect select's in-flight
    verify, stranding it DISABLED in the busy state ('clicking does nothing').
    Tokens must be keyed per select id -- a populate is superseded only by a
    newer populate of the SAME select. Mutant: revert to `++flow._knownGen`
    (shared int) and this fails."""
    src = _add_flow()  # ADR-029: read the whole family (the token guard lives in pick-lists).
    # Post-decompose the guard indexes the accessor-resolved map: _genMap()[selId].
    # Assert the LIVE code form (a comment-only echo of the old `_knownGen[selId]`
    # spelling must never satisfy this -- iii-b0 Spec catch, 2026-07-13) AND the
    # registration that binds _genMap to the core's flow._knownGen.
    assert "_genMap()[selId]" in src, "populate tokens must be keyed by select id"
    assert "setGenMapAccessor(() => flow._knownGen)" in src, (
        "the pick-list gen map must be bound to the core's flow._knownGen")
    assert "++flow._knownGen;" not in src, "the shared-counter form must be gone"


def test_vertex_resolution_persists_the_publishers_form():
    """LA live-caught (403 API_KEY_SERVICE_BLOCKED, 2026-07-12): a vertex agent
    saved with a BARE gemini id chat-routes to the generativelanguage host
    (detect_provider(bare) -> GOOGLE), which a Vertex-class key is blocked on.
    Chat routing keys off MODEL SHAPE -- 'publishers/' -> VERTEX -> aiplatform
    (api_client.py Provider.VERTEX arm; every pre-existing working vertex
    roster record carries the prefix). getAddFlowResolution must return the
    Vertex-routable form for provider vertex. Mutant: return flow.model raw and
    this fails."""
    src = _add_flow()  # ADR-029: read the whole family (the resolution lives in the core).
    assert "publishers/google/models/" in src, (
        "the vertex resolution must build the publishers/ routable form")
    assert "startsWith('publishers/')" in src, (
        "an already-prefixed custom id must pass through untouched")


@pytest.mark.asyncio
async def test_cross_feed_joins_live_candidates(monkeypatch):
    from server.engine_rebuild.capabilities import vertex_verify as vv

    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-2.5-flash"])

    async def fake_discover(key, base_url=""):
        return [_DM("gemini-live-day-one", "Gemini Live Day-One")]
    monkeypatch.setattr(vv.google, "discover_ai_studio", fake_discover)
    monkeypatch.setattr(vv.google, "count_tokens_probe",
                        _probe_map({"gemini-2.5-flash", "gemini-live-day-one"}))

    am = _FakeAM([_agent("google", "gemini-2.5-flash", "AIzaKey")])
    out = await vv.verify_models("vkey", "vertex", agent_manager=am)

    ids = {m["model_id"] for m in out["models"]}
    assert "gemini-live-day-one" in ids, "the live AI-Studio id joins the candidate set"
    assert "live_ai_studio" in out["candidate_sources"]
    by_id = {m["model_id"]: m for m in out["models"]}
    assert by_id["gemini-live-day-one"]["display_name"] == "Gemini Live Day-One"


@pytest.mark.asyncio
async def test_cross_feed_absent_when_no_google_key(monkeypatch):
    from server.engine_rebuild.capabilities import vertex_verify as vv
    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-2.5-flash"])
    monkeypatch.setattr(vv.google, "count_tokens_probe", _probe_map({"gemini-2.5-flash"}))
    am = _FakeAM([_agent("vertex", "publishers/google/models/gemini-2.5-flash", "AQ.k")])
    out = await vv.verify_models("vkey", "vertex", agent_manager=am)
    assert "live_ai_studio" not in out["candidate_sources"]


@pytest.mark.asyncio
async def test_cross_feed_enumeration_failure_is_non_fatal(monkeypatch):
    """Sec-15 rule 2: an AI-Studio enumeration failure NEVER subtracts -- the
    manifest+grid candidates still resolve; the source just drops."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-2.5-flash"])

    async def boom(key, base_url=""):
        raise RuntimeError("AI-Studio 500")
    monkeypatch.setattr(vv.google, "discover_ai_studio", boom)
    monkeypatch.setattr(vv.google, "count_tokens_probe", _probe_map({"gemini-2.5-flash"}))

    am = _FakeAM([_agent("google", "gemini-2.5-flash", "AIzaKey")])
    out = await vv.verify_models("vkey", "vertex", agent_manager=am)
    assert "live_ai_studio" not in out["candidate_sources"]
    assert any(m["model_id"] == "gemini-2.5-flash" for m in out["models"])


@pytest.mark.asyncio
async def test_cross_feed_key_never_in_response(monkeypatch):
    """The rostered google key (and the vertex key) never appear in the payload."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    monkeypatch.setattr(vv, "known_models", lambda provider, relay_dir=None: [])
    monkeypatch.setattr(vv, "grid_candidates", lambda: ["gemini-2.5-flash"])

    async def fake_discover(key, base_url=""):
        return [_DM("gemini-live", "Live")]
    monkeypatch.setattr(vv.google, "discover_ai_studio", fake_discover)
    monkeypatch.setattr(vv.google, "count_tokens_probe", _probe_map({"gemini-2.5-flash"}))

    am = _FakeAM([_agent("google", "gemini-2.5-flash", "AIzaSECRET")])
    out = await vv.verify_models("vkeySECRET", "vertex", agent_manager=am)
    blob = json.dumps(out)
    assert "AIzaSECRET" not in blob and "vkeySECRET" not in blob


def test_api_key_never_logged_or_interpolated():
    """The api_key must transit ONLY as a header inside the pinned probe. No
    log/print/logger line and no f-string in the new module + route may emit it."""
    sources = {
        "server/engine_rebuild/capabilities/vertex_verify.py":
            _src("server/engine_rebuild/capabilities/vertex_verify.py"),
        "server/routes/engine_rebuild_agent_capabilities.py":
            _src("server/routes/engine_rebuild_agent_capabilities.py"),
    }
    emit = ("_log", "logging", "logger", "print(")
    for name, text in sources.items():
        for lineno, line in enumerate(text.splitlines(), 1):
            if "api_key" in line and any(tok in line for tok in emit):
                raise AssertionError(f"{name}:{lineno} may log the api_key: {line.strip()!r}")
        assert "{api_key" not in text, f"{name}: f-string interpolates api_key"
