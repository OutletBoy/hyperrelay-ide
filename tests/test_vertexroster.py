"""vertexroster -- a Vertex key alone populates the Gemini roster.

Plan: docs/PLANS/rebuild-engine/2026-09-18-vertexroster-a-vertex-key-alone-populates-the-gemini-roster.md
Oracle = the plan's Decisions + done-test table (P1-P3, N1-N6), never the code
under test. Zero live network: every adapter / httpx seam is faked; every key
below is a fixture string, never a real key.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import sys
from pathlib import Path

import pytest

from server.engine_rebuild.capabilities.adapters import google
from server.engine_rebuild.capabilities.adapters import DiscoveredModel

REPO_ROOT = Path(__file__).resolve().parents[1]
CC_RELAY = REPO_ROOT / "tools" / "cc-relay"
if str(CC_RELAY) not in sys.path:
    sys.path.insert(0, str(CC_RELAY))
from lib import api_keys as apikeyslib  # noqa: E402  -- same insert as tests/test_suffixguard.py


def _fp(key: str) -> str:
    return hashlib.sha256((key or "").encode()).hexdigest()[:12]


def test_fingerprint_matches_api_keys():
    key = "AQ.vertex-only-fixture"
    assert _fp(key) == apikeyslib.fingerprint(key)


# ===========================================================================
# TASK 1 -- discover_vertex lists the publisher catalogue
# ===========================================================================

VERTEX_LIST_FIXTURE_MODELS = {
    "models": [
        {"name": "publishers/google/models/gemini-vertex-a",
         "displayName": "Gemini Vertex A",
         "inputTokenLimit": 1048576,
         "supportedGenerationMethods": ["generateContent", "countTokens"]},
        {"name": "publishers/google/models/embed-1",
         "displayName": "Embed 1",
         "supportedGenerationMethods": ["embedContent"]},
    ],
}


class _ListResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")
        return None

    def json(self):
        return self._payload


class _ListClient:
    """GET serves the list pages (by call order); POST is the countTokens
    degrade probe -- allowed only when the test says so."""

    def __init__(self, captured, pages, get_status, post_status):
        self._captured = captured
        self._pages = pages
        self._get_status = get_status
        self._post_status = post_status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        self._captured.setdefault("urls", []).append(url)
        self._captured["url"] = self._captured["urls"][0]
        self._captured["headers"] = headers
        idx = len(self._captured["urls"]) - 1
        payload = self._pages[min(idx, len(self._pages) - 1)]
        return _ListResp(payload, self._get_status)

    async def post(self, url, headers=None, json=None):
        if self._post_status is None:
            raise AssertionError("discover_vertex must GET the list, not POST countTokens")
        self._captured.setdefault("posts", []).append(url)
        return _ListResp({}, self._post_status)


class _ListHttpx:
    """GET-capable stand-in; same AsyncClient shape as test_b5_ii_d_verify_models._FakeHttpx."""

    def __init__(self, captured, payload, *, pages=None, get_status=200, post_status=None):
        self._captured = captured
        self._pages = pages if pages is not None else [payload]
        self._get_status = get_status
        self._post_status = post_status

    def AsyncClient(self, *a, **k):
        self._captured["timeout"] = k.get("timeout")
        self._captured["follow_redirects"] = k.get("follow_redirects", False)
        return _ListClient(self._captured, self._pages, self._get_status,
                           self._post_status)


def test_vertex_list_url_is_derived_from_the_pinned_hosts():
    """Decision 1: the list collection is the SAME host + path the product
    already streams / counts tokens against, with the per-model suffix removed
    -- a derivation over the two live constants, never a second literal."""
    from server.engine_rebuild import vertex_url
    url = google._VERTEX_LIST_URL
    assert google._VERTEX_COUNT_TOKENS_BASE.startswith(url + "/")
    # argonglobal: the one Vertex URL builder's project-less URL (the stream's
    # URL for every model with no location) sits under the same base.
    assert vertex_url.model_url("gemini-2.5-flash", location="").startswith(url + "/")
    assert url.endswith("/publishers/google/models")
    assert "?" not in url and "key=" not in url


def test_vertex_mapper_emits_bare_generative_ids():
    models = google.map_vertex_list(VERTEX_LIST_FIXTURE_MODELS)
    assert [m.model_id for m in models] == ["gemini-vertex-a"]
    assert models[0].display_name == "Gemini Vertex A"
    assert models[0].axes.get("context_window") == 1048576


def test_vertex_mapper_reads_the_publisher_models_shape():
    """The publisher collection may answer under ``publisherModels`` with no
    generation-method field: generative Gemini ids survive, non-chat publisher
    models (image, embedding) are skipped, junk entries never crash."""
    raw = {"publisherModels": [
        {"name": "publishers/google/models/gemini-9-flash"},
        {"name": "publishers/google/models/imagen-9"},
        {"name": "publishers/google/models/gemini-embedding-001"},
        "not-a-dict",
        {"name": ""},
        {"name": "publishers/google/models/gemini-9-flash"},  # duplicate
    ]}
    assert [m.model_id for m in google.map_vertex_list(raw)] == ["gemini-9-flash"]


def test_vertex_mapper_tolerates_empty_and_malformed_bodies():
    assert google.map_vertex_list({}) == []
    assert google.map_vertex_list({"models": None}) == []
    assert google.map_vertex_list({"models": "x"}) == []
    assert google.map_vertex_list([]) == []
    assert google.map_vertex_list(None) == []


@pytest.mark.asyncio
async def test_discover_vertex_gets_the_publisher_collection(monkeypatch):
    """N1: a 200 list body is mapped, never discarded as []."""
    captured = {}
    monkeypatch.setattr(google, "httpx", _ListHttpx(captured, VERTEX_LIST_FIXTURE_MODELS))
    models = await google.discover_vertex("AQ.vertexkey")
    assert [m.model_id for m in models] == ["gemini-vertex-a"]
    assert captured["url"] == google._VERTEX_LIST_URL
    assert ":countTokens" not in captured["url"]
    assert "AQ.vertexkey" not in captured["url"]           # header auth, never ?key=
    assert captured["headers"]["x-goog-api-key"] == "AQ.vertexkey"
    assert captured["timeout"] == google._TIMEOUT
    assert captured["follow_redirects"] is False


@pytest.mark.asyncio
async def test_discover_vertex_ignores_a_record_base_url(monkeypatch):
    """A rostered agent's base_url never redirects where the key is sent: the
    list rides the pinned host only."""
    captured = {}
    monkeypatch.setattr(google, "httpx", _ListHttpx(captured, VERTEX_LIST_FIXTURE_MODELS))
    await google.discover_vertex("AQ.vertexkey", "https://evil.example/v1")
    assert all(u.startswith(google._VERTEX_LIST_URL) for u in captured["urls"])


@pytest.mark.asyncio
async def test_discover_vertex_follows_pages_and_stops(monkeypatch):
    """A paged collection is walked to the end; a repeated token cannot loop."""
    pages = [
        {"models": [{"name": "publishers/google/models/gemini-p1",
                     "supportedGenerationMethods": ["generateContent"]}],
         "nextPageToken": "t/2"},
        {"models": [{"name": "publishers/google/models/gemini-p2",
                     "supportedGenerationMethods": ["generateContent"]}],
         "nextPageToken": "t/2"},   # same token again -> stop, never spin
    ]
    captured = {}
    monkeypatch.setattr(google, "httpx", _ListHttpx(captured, None, pages=pages))
    models = await google.discover_vertex("AQ.k")
    assert [m.model_id for m in models] == ["gemini-p1", "gemini-p2"]
    assert len(captured["urls"]) == 2
    assert captured["urls"][1] == google._VERTEX_LIST_URL + "?pageToken=t%2F2"


@pytest.mark.asyncio
async def test_discover_vertex_page_cap_bounds_a_runaway_catalogue(monkeypatch):
    pages = [{"models": [{"name": f"publishers/google/models/gemini-{i}",
                          "supportedGenerationMethods": ["generateContent"]}],
              "nextPageToken": f"tok{i}"} for i in range(100)]
    captured = {}
    monkeypatch.setattr(google, "httpx", _ListHttpx(captured, None, pages=pages))
    models = await google.discover_vertex("AQ.k")
    assert len(captured["urls"]) == google._VERTEX_LIST_PAGE_CAP
    assert len(models) == google._VERTEX_LIST_PAGE_CAP


@pytest.mark.asyncio
async def test_discover_vertex_degrades_to_validation_when_listing_is_refused(monkeypatch):
    """Decision 6 (degrade, do not strand): a key the list refuses (the live
    401/403/404 recorded in vertex_verify) is still VALIDATED by the zero-cost
    countTokens probe and yields [] -- the verify-models path takes over,
    exactly today's behaviour for such a key."""
    captured = {}
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx(captured, {}, get_status=403, post_status=200))
    assert await google.discover_vertex("AQ.k") == []
    assert captured["posts"] == [google._VERTEX_COUNT_TOKENS]


@pytest.mark.asyncio
async def test_discover_vertex_bad_key_still_raises(monkeypatch):
    """The other polarity: listing refused AND countTokens refused -> raise, so
    refresh reports a discovery failure instead of a silent empty list."""
    captured = {}
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx(captured, {}, get_status=401, post_status=401))
    with pytest.raises(Exception):
        await google.discover_vertex("AQ.bad")


# ===========================================================================
# TASK 2 -- merge by bare id, stamp served_by, kind iterators
# ===========================================================================

from server.engine_rebuild.capabilities import gemini_roster as gr  # noqa: E402


class _RosterAM:
    """Roster stand-in; records the list_agents flags so a test can prove the
    kind walk reads RAW keys (redact_keys=False) including disabled agents."""

    def __init__(self, agents, raises=False):
        self._agents = agents
        self._raises = raises
        self.calls = []

    def list_agents(self, redact_keys=True, include_disabled=False):
        self.calls.append((redact_keys, include_disabled))
        if self._raises:
            raise RuntimeError("roster unreadable")
        return list(self._agents)


def _agent(provider, model, api_key):
    return {"provider": provider, "model": model, "api_key": api_key}


def test_roster_fingerprint_is_byte_identical_to_api_keys():
    for key in ("AQ.v", "AIzaS", "", "k" * 300):
        assert gr.fingerprint(key) == apikeyslib.fingerprint(key)


def test_bare_id_strips_vertex_and_studio_prefixes():
    assert gr.bare_id("publishers/google/models/gemini-b") == "gemini-b"
    assert gr.bare_id("models/gemini-b") == "gemini-b"
    assert gr.bare_id("gemini-b") == "gemini-b"
    assert gr.bare_id("  gemini-b  ") == "gemini-b"
    assert gr.bare_id("") == ""
    assert gr.bare_id(None) == ""


def test_merge_vertex_only_populates():
    """P1: Vertex-only hits fill the merged roster."""
    vertex = [DiscoveredModel("gemini-a", "A"), DiscoveredModel("gemini-b", "B")]
    out = gr.merge_lists(vertex_hits=[(vertex, "AQ.v")], studio_hits=[])
    assert [m["model_id"] for m in out] == ["gemini-a", "gemini-b"]
    assert all(row["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.v")}]
               for row in out)


def test_merge_ai_studio_only_unchanged():
    """P2: AI-Studio-only hits are the generativelanguage list, unchanged."""
    studio = [DiscoveredModel("gemini-x", "X")]
    out = gr.merge_lists(vertex_hits=[], studio_hits=[(studio, "AIzaS")])
    assert [m["model_id"] for m in out] == ["gemini-x"]
    assert out[0]["served_by"] == [{"kind": "ai_studio", "fingerprint": _fp("AIzaS")}]


def test_merge_both_dedupes_by_bare_id():
    """P3 + N3: both kinds, one row per bare id, no duplicates."""
    vertex = [
        DiscoveredModel("gemini-a", "A"),
        DiscoveredModel("publishers/google/models/gemini-b", "B"),
    ]
    studio = [
        DiscoveredModel("gemini-b", "B studio"),
        DiscoveredModel("models/gemini-c", "C"),
    ]
    out = gr.merge_lists(vertex_hits=[(vertex, "AQ.v")],
                         studio_hits=[(studio, "AIzaS")])
    ids = [m["model_id"] for m in out]
    assert ids == ["gemini-a", "gemini-b", "gemini-c"]
    b = next(m for m in out if m["model_id"] == "gemini-b")
    assert b["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.v")},
                              {"kind": "ai_studio", "fingerprint": _fp("AIzaS")}]
    assert b["display_name"] == "B"          # first non-empty name wins


def test_merge_fills_a_missing_name_and_axes_from_the_sibling():
    vertex = [DiscoveredModel("gemini-a", "", {"context_window": 1000})]
    studio = [DiscoveredModel("gemini-a", "Gemini A",
                              {"context_window": 9, "max_output_tokens": 50})]
    out = gr.merge_lists(vertex_hits=[(vertex, "AQ.v")],
                         studio_hits=[(studio, "AIzaS")])
    assert out[0]["display_name"] == "Gemini A"
    assert out[0]["axes"] == {"context_window": 1000, "max_output_tokens": 50}


def test_merge_same_key_twice_is_one_served_by_entry():
    hits = [([DiscoveredModel("gemini-a", "A")], "AQ.v"),
            ([DiscoveredModel("gemini-a", "A")], "AQ.v")]
    out = gr.merge_lists(vertex_hits=hits, studio_hits=[])
    assert out[0]["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.v")}]


def test_merge_skips_blank_ids_and_non_models():
    out = gr.merge_lists(
        vertex_hits=[([DiscoveredModel("", "blank"), None,
                       DiscoveredModel("publishers/google/models/", "x"),
                       DiscoveredModel("gemini-a", "A")], "AQ.v")],
        studio_hits=[],
    )
    assert [m["model_id"] for m in out] == ["gemini-a"]


def test_merge_empty_is_empty():
    assert gr.merge_lists(vertex_hits=[], studio_hits=[]) == []


def test_merge_never_echoes_the_secret():
    """N4: served_by present and secret-free."""
    out = gr.merge_lists(
        vertex_hits=[([DiscoveredModel("gemini-a", "A")], "AQ.secret-value")],
        studio_hits=[([DiscoveredModel("gemini-a", "A")], "AIzaSecretValue")],
    )
    blob = json.dumps(out)
    assert "AQ.secret-value" not in blob and "AIzaSecretValue" not in blob
    assert "secret" not in blob.lower()
    assert "served_by" in out[0]


def test_kind_iterators_split_the_roster_both_ways():
    am = _RosterAM([
        _agent("google_ai_studio", "gemini-3-flash", "AIzaOne"),
        _agent("google", "publishers/google/models/gemini-3-pro", "AQ.one"),
        _agent("vertex", "gemini-3-flash", "AQ.two"),
        _agent("google", "gemini-3-flash", "AIzaTwo"),
        _agent("google", "gemini-3-flash", "AIzaOne"),        # duplicate key
        _agent("anthropic", "claude-x", "sk-ant"),             # other family
        _agent("google", "gemini-3-flash", ""),                # blank key
        {"provider": "vertex", "model": "gemini-x", "api_key": None},
        "not-a-dict",
    ])
    assert gr.iter_ai_studio_keys(am) == ["AIzaOne", "AIzaTwo"]
    assert gr.iter_vertex_keys(am) == ["AQ.one", "AQ.two"]
    assert all(c == (False, True) for c in am.calls)


def test_kind_iterators_never_raise():
    assert gr.iter_ai_studio_keys(_RosterAM([], raises=True)) == []
    assert gr.iter_vertex_keys(_RosterAM([], raises=True)) == []
    assert gr.iter_ai_studio_keys(None) == []
    assert gr.iter_vertex_keys(None) == []


def test_vertex_verify_reads_the_same_kind_split():
    """The split cannot drift: vertex_verify's cross-feed iterator IS the
    roster module's."""
    from server.engine_rebuild.capabilities import vertex_verify as vv
    assert vv._iter_ai_studio_keys is gr.iter_ai_studio_keys


# --- list_for_store (the store polarities, adapter level) ------------------

def _adapters(vertex=None, studio=None, log=None):
    log = log if log is not None else []

    def _mk(kind, fn):
        async def _call(api_key, base_url=""):
            log.append((kind, api_key))
            if fn is None:
                raise AssertionError(f"{kind} adapter must not be called")
            if inspect.iscoroutinefunction(fn):
                return await fn(api_key)
            return fn(api_key)
        return _call
    return {"vertex": _mk("vertex", vertex),
            "google_ai_studio": _mk("studio", studio)}, log


def _raise403(api_key):
    raise RuntimeError("HTTP 403")


def _run(coro):
    return asyncio.run(coro)


def test_list_for_store_vertex_only():
    """P1 at the merger: Vertex key, empty store -> Vertex rows, not manual."""
    adapters, log = _adapters(
        vertex=lambda k: [DiscoveredModel("gemini-a", "A")],
        studio=_raise403)
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", _RosterAM([]), adapters))
    assert [r["model_id"] for r in rows] == ["gemini-a"]
    assert manual is False
    assert rows[0]["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.v")}]
    assert ("vertex", "AQ.v") in log


def test_list_for_store_ai_studio_only_never_calls_vertex():
    """P2 + N2: AI Studio key, no Vertex key in the store -> the AI Studio
    adapter is invoked and the Vertex adapter is NOT."""
    adapters, log = _adapters(
        vertex=None, studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    rows, manual = _run(gr.list_for_store("AIzaS", "google_ai_studio",
                                          _RosterAM([]), adapters))
    assert [r["model_id"] for r in rows] == ["gemini-x"]
    assert manual is False
    assert log == [("studio", "AIzaS")]


def test_list_for_store_ai_studio_own_failure_still_raises():
    """The AI Studio key's own listing failing stays the route's diagnostic
    (today's behaviour), even when a sibling could list."""
    adapters, _ = _adapters(vertex=lambda k: [DiscoveredModel("gemini-a", "A")],
                            studio=_raise403)
    am = _RosterAM([_agent("vertex", "gemini-a", "AQ.sib")])
    with pytest.raises(RuntimeError):
        _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))


def test_list_for_store_walks_rostered_studio_keys_until_one_lists():
    """P3 via the store: the in-progress Vertex key cannot reach AI Studio; the
    first rostered AI Studio key 403s (a Vertex-class key filed as google), the
    second lists -> merged, served_by names that second key only."""
    def studio(k):
        if k == "AIzaGood":
            return [DiscoveredModel("gemini-b", "B"), DiscoveredModel("gemini-c", "C")]
        raise RuntimeError("HTTP 403")
    adapters, log = _adapters(
        vertex=lambda k: [DiscoveredModel("gemini-a", "A"), DiscoveredModel("gemini-b", "B")],
        studio=studio)
    am = _RosterAM([_agent("google", "gemini-3-flash", "AQ.misfiled"),
                    _agent("google_ai_studio", "gemini-3-flash", "AIzaGood"),
                    _agent("google_ai_studio", "gemini-3-flash", "AIzaNeverTried")])
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", am, adapters))
    assert [r["model_id"] for r in rows] == ["gemini-a", "gemini-b", "gemini-c"]
    b = next(r for r in rows if r["model_id"] == "gemini-b")
    assert b["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.v")},
                              {"kind": "ai_studio", "fingerprint": _fp("AIzaGood")}]
    assert ("studio", "AIzaNeverTried") not in log
    assert manual is False


def test_list_for_store_dual_valid_key_keeps_the_ai_studio_list():
    """A dual-valid key (the console 'Gemini API' restriction) keeps today's
    AI Studio list even when the Vertex collection refuses it."""
    adapters, _ = _adapters(vertex=lambda k: [],
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    rows, manual = _run(gr.list_for_store("AQ.dual", "vertex", _RosterAM([]), adapters))
    assert [r["model_id"] for r in rows] == ["gemini-x"]
    assert rows[0]["served_by"] == [{"kind": "ai_studio", "fingerprint": _fp("AQ.dual")}]
    assert manual is False


def test_list_for_store_sibling_vertex_failure_is_non_fatal():
    """N5: AI Studio list still returns when the rostered Vertex key 403s."""
    adapters, _ = _adapters(vertex=_raise403,
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    am = _RosterAM([_agent("vertex", "gemini-x", "AQ.sib")])
    rows, manual = _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))
    assert [r["model_id"] for r in rows] == ["gemini-x"]
    assert manual is False


def test_list_for_store_ai_studio_key_merges_a_rostered_vertex_key():
    adapters, _ = _adapters(vertex=lambda k: [DiscoveredModel("gemini-v", "V")],
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    am = _RosterAM([_agent("vertex", "gemini-v", "AQ.sib")])
    rows, _ = _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))
    by_id = {r["model_id"]: r for r in rows}
    assert sorted(by_id) == ["gemini-v", "gemini-x"]
    assert by_id["gemini-v"]["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.sib")}]
    assert by_id["gemini-x"]["served_by"] == [{"kind": "ai_studio", "fingerprint": _fp("AIzaS")}]


def test_list_for_store_in_progress_key_is_not_walked_twice():
    adapters, log = _adapters(vertex=lambda k: [DiscoveredModel("gemini-a", "A")],
                              studio=_raise403)
    am = _RosterAM([_agent("google_ai_studio", "gemini-x", "AQ.v")])  # same key rostered
    _run(gr.list_for_store("AQ.v", "vertex", am, adapters))
    assert log.count(("studio", "AQ.v")) == 1


def test_list_for_store_everything_empty_is_manual_entry():
    """N6-adjacent degrade: nothing lists -> [] + manual_entry True."""
    adapters, _ = _adapters(vertex=lambda k: [], studio=_raise403)
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", _RosterAM([]), adapters))
    assert rows == [] and manual is True


def test_list_for_store_vertex_own_raise_is_non_fatal():
    adapters, _ = _adapters(vertex=_raise403,
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", _RosterAM([]), adapters))
    assert [r["model_id"] for r in rows] == ["gemini-x"] and manual is False


def test_list_for_store_slow_sibling_is_cut_off(monkeypatch):
    """A hung sibling key can never hold the user's Detect hostage: past the
    sibling budget it is dropped and the own-kind list returns."""
    monkeypatch.setattr(gr, "_SIBLING_BUDGET_S", 0.05)

    async def slow_vertex(k):
        await asyncio.sleep(5)
        return [DiscoveredModel("gemini-late", "L")]
    adapters, _ = _adapters(vertex=slow_vertex,
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    am = _RosterAM([_agent("vertex", "gemini-v", "AQ.sib")])
    rows, _ = _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))
    assert [r["model_id"] for r in rows] == ["gemini-x"]


def test_list_for_store_without_a_roster_or_adapters():
    adapters, _ = _adapters(vertex=lambda k: [DiscoveredModel("gemini-a", "A")],
                            studio=_raise403)
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", None, adapters))
    assert [r["model_id"] for r in rows] == ["gemini-a"]
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", _RosterAM([]), {}))
    assert rows == [] and manual is True


def test_list_for_store_unknown_kind_is_the_safe_floor():
    adapters, log = _adapters(vertex=None, studio=None)
    rows, manual = _run(gr.list_for_store("k", "openai", _RosterAM([]), adapters))
    assert rows == [] and manual is True and log == []


# ===========================================================================
# TASK 3 -- detect-key + refresh use the merger (the user-visible refresh)
# ===========================================================================

from unittest.mock import MagicMock  # noqa: E402


def _mock_handler(body):
    body_bytes = json.dumps(body).encode("utf-8")
    h = MagicMock()
    h.rfile.read = MagicMock(return_value=body_bytes)
    h.headers.get = MagicMock(return_value=str(len(body_bytes)))
    h._status = []
    h.send_response = lambda status: h._status.append(status)
    return h


def _resp(h):
    written = h.wfile.write.call_args_list[-1][0][0]
    return json.loads(written.decode("utf-8"))


def _async(value):
    async def _fn(*a, **k):
        return value
    return _fn


def _DR(provider, confidence, statuses):
    from server.engine_rebuild.capabilities.detection import DetectionResult
    return DetectionResult(provider, confidence, statuses)


def _DM(model_id, display_name="", axes=None):
    return DiscoveredModel(model_id, display_name, axes or {})


class _FakeAM:
    def __init__(self, agents, by_id=None):
        self._agents = agents
        self._by_id = by_id or {}

    def get_agent(self, agent_id):
        return self._by_id.get(agent_id)

    def list_agents(self, redact_keys=True, include_disabled=False):
        return list(self._agents)


def _detect(monkeypatch, tmp_path, detection, adapters, roster, key):
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    monkeypatch.setattr(akd, "detect_provider_for_key", _async(detection))
    monkeypatch.setattr(akd, "ADAPTERS", adapters)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    monkeypatch.setattr(state, "get_agent_manager",
                        lambda relay_dir=None: _FakeAM(roster))
    h = _mock_handler({"api_key": key})
    assert akd.handle_post(h, "/api/agents/detect-key") is True
    return _resp(h)


def test_detect_key_vertex_only_lists_from_vertex_adapter(tmp_path, monkeypatch):
    """P1: a Vertex key, no AI Studio key in the store, Vertex adapter returns
    models -> live list, manual_entry False. Fails on the old AI Studio fold-in."""
    called = []

    async def vertex_discover(api_key, base_url=""):
        called.append("vertex")
        return [_DM("gemini-vertex-a", "Gemini Vertex A"),
                _DM("gemini-vertex-b", "Gemini Vertex B")]

    async def studio_discover(api_key, base_url=""):
        called.append("studio")
        raise RuntimeError("403 blocked")

    resp = _detect(monkeypatch, tmp_path,
                   _DR("vertex", "endpoint-validated",
                       {"vertex": 200, "google_ai_studio": 403}),
                   {"google_ai_studio": studio_discover, "vertex": vertex_discover},
                   [], "AQ.vertexonly")
    assert resp["provider"] == "vertex"
    assert [m["model_id"] for m in resp["models"]] == ["gemini-vertex-a", "gemini-vertex-b"]
    assert resp["manual_entry"] is False
    assert "vertex" in called
    assert "AQ.vertexonly" not in json.dumps(resp)
    for m in resp["models"]:
        assert m["served_by"] == [{"kind": "vertex", "fingerprint": _fp("AQ.vertexonly")}]
        assert set(m) == {"model_id", "display_name", "served_by"}   # no axes leak


def test_detect_key_vertex_only_writes_the_capability_cache(tmp_path, monkeypatch):
    """The live Vertex rows reach the L2 cache (write-on-success) without any
    fingerprint or key in it."""
    resp = _detect(monkeypatch, tmp_path,
                   _DR("vertex", "endpoint-validated", {"vertex": 200}),
                   {"google_ai_studio": _async([]),
                    "vertex": _async([_DM("gemini-vertex-a", "Gemini\nVertex A",
                                          {"context_window": 1000})])},
                   [], "AQ.vertexonly")
    assert resp["models"][0]["display_name"] == "Gemini Vertex A"   # sanitized
    cache_blob = "".join(p.read_text(encoding="utf-8")
                         for p in tmp_path.rglob("*") if p.is_file())
    assert "gemini-vertex-a" in cache_blob
    assert "AQ.vertexonly" not in cache_blob
    assert _fp("AQ.vertexonly") not in cache_blob
    assert "served_by" not in cache_blob


def test_detect_key_ai_studio_only_does_not_require_vertex(tmp_path, monkeypatch):
    """P2: unchanged behaviour -- AI Studio lists via google_ai_studio only."""
    called = []

    async def vertex_discover(api_key, base_url=""):
        called.append("vertex")
        return [_DM("should-not-appear", "no")]

    async def studio_discover(api_key, base_url=""):
        called.append("studio")
        return [_DM("gemini-x", "Gemini X")]

    resp = _detect(monkeypatch, tmp_path,
                   _DR("google_ai_studio", "endpoint-validated", {"google_ai_studio": 200}),
                   {"google_ai_studio": studio_discover, "vertex": vertex_discover},
                   [], "AIzaStudioOnly")
    assert resp["provider"] == "google_ai_studio"
    assert [m["model_id"] for m in resp["models"]] == ["gemini-x"]
    assert resp["manual_entry"] is False
    assert called == ["studio"]
    assert resp["models"][0]["served_by"][0]["kind"] == "ai_studio"


def test_detect_key_ai_studio_listing_failure_is_still_the_diagnostic(tmp_path, monkeypatch):
    async def studio_discover(api_key, base_url=""):
        raise RuntimeError("boom AIzaStudioOnly")
    resp = _detect(monkeypatch, tmp_path,
                   _DR("google_ai_studio", "endpoint-validated", {"google_ai_studio": 200}),
                   {"google_ai_studio": studio_discover, "vertex": _async([])},
                   [], "AIzaStudioOnly")
    assert "Model listing failed" in resp["error"]
    assert "AIzaStudioOnly" not in json.dumps(resp)


def test_detect_key_both_kinds_merge_without_duplicates(tmp_path, monkeypatch):
    """P3: in-progress Vertex key plus a rostered AI Studio key."""
    async def vertex_discover(api_key, base_url=""):
        return [_DM("gemini-a", "A"), _DM("publishers/google/models/gemini-b", "B")]

    async def studio_discover(api_key, base_url=""):
        if api_key != "AIzaStudioKey":
            raise RuntimeError("403 blocked")
        return [_DM("gemini-b", "B"), _DM("gemini-c", "C")]

    roster = [_agent("google_ai_studio", "gemini-3.1-flash-lite", "AIzaStudioKey")]
    resp = _detect(monkeypatch, tmp_path,
                   _DR("vertex", "endpoint-validated",
                       {"vertex": 200, "google_ai_studio": 403}),
                   {"google_ai_studio": studio_discover, "vertex": vertex_discover},
                   roster, "AQ.vertexonly")
    ids = [m["model_id"] for m in resp["models"]]
    assert sorted(ids) == ["gemini-a", "gemini-b", "gemini-c"] and len(ids) == 3
    b = next(m for m in resp["models"] if m["model_id"] == "gemini-b")
    assert b["served_by"] == [
        {"kind": "vertex", "fingerprint": _fp("AQ.vertexonly")},
        {"kind": "ai_studio", "fingerprint": _fp("AIzaStudioKey")}]
    blob = json.dumps(resp)
    assert "AIzaStudioKey" not in blob and "AQ.vertexonly" not in blob


def test_detect_key_vertex_with_an_unreadable_roster_still_lists(tmp_path, monkeypatch):
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    monkeypatch.setattr(akd, "detect_provider_for_key",
                        _async(_DR("vertex", "endpoint-validated", {"vertex": 200})))
    monkeypatch.setattr(akd, "ADAPTERS", {
        "vertex": _async([_DM("gemini-a", "A")]),
        "google_ai_studio": _async([])})
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))

    def _boom(relay_dir=None):
        raise OSError("roster unreadable")
    monkeypatch.setattr(state, "get_agent_manager", _boom)
    h = _mock_handler({"api_key": "AQ.v"})
    akd.handle_post(h, "/api/agents/detect-key")
    resp = _resp(h)
    assert [m["model_id"] for m in resp["models"]] == ["gemini-a"]
    assert resp["manual_entry"] is False


def test_detect_key_non_google_provider_is_unchanged(tmp_path, monkeypatch):
    """Non-Google providers keep the plain adapter path: no served_by, no
    roster read."""
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    monkeypatch.setattr(akd, "detect_provider_for_key",
                        _async(_DR("anthropic", "endpoint-validated", {"anthropic": 200})))
    monkeypatch.setattr(akd, "ADAPTERS", {"anthropic": _async([_DM("claude-x", "Claude X")])})
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))

    def _no_roster(relay_dir=None):
        raise AssertionError("a non-Google detect must not read the roster")
    monkeypatch.setattr(state, "get_agent_manager", _no_roster)
    h = _mock_handler({"api_key": "sk-ant-x"})
    akd.handle_post(h, "/api/agents/detect-key")
    resp = _resp(h)
    assert resp["models"] == [{"model_id": "claude-x", "display_name": "Claude X"}]
    assert resp["manual_entry"] is False


# --- refresh-capabilities for a Vertex agent -------------------------------

def _refresh(monkeypatch, tmp_path, target, roster, adapters):
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    am = _FakeAM(roster, {target["id"]: target})
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: am)
    monkeypatch.setattr(akd, "ADAPTERS", adapters)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    h = _mock_handler({"agent_id": target["id"]})
    akd.handle_post(h, "/api/agents/refresh-capabilities")
    return _resp(h)


_VID = "publishers/google/models/"


def test_refresh_vertex_live_list_is_not_misread_as_absence(tmp_path, monkeypatch):
    """A Vertex agent stores the publishers/ form; the live list is bare ids.
    The absence signal compares BARE ids, so a listed model is never flagged
    retired -- and a truly missing one still is."""
    target = {"id": "v1", "provider": "google", "model": _VID + "gemini-a",
              "api_key": "AQ.key"}
    roster = [target,
              {"id": "v2", "provider": "google", "model": _VID + "gemini-gone",
               "api_key": "***"},
              {"id": "g1", "provider": "google", "model": "gemini-x", "api_key": "***"}]
    resp = _refresh(monkeypatch, tmp_path, target, roster,
                    {"vertex": _async([_DM("gemini-a", "A"), _DM("gemini-b", "B")])})
    assert resp["refreshed"] == 2
    assert resp["absent_model_ids"] == [_VID + "gemini-gone"]


def test_refresh_google_rows_carry_served_by_without_the_key(tmp_path, monkeypatch):
    target = {"id": "v1", "provider": "vertex", "model": _VID + "gemini-a",
              "api_key": "AQ.key"}
    resp = _refresh(monkeypatch, tmp_path, target, [target],
                    {"vertex": _async([_DM("gemini-a", "A")])})
    assert resp["models"] == [{"model_id": "gemini-a", "display_name": "A",
                               "served_by": [{"kind": "vertex",
                                              "fingerprint": _fp("AQ.key")}]}]
    assert "AQ.key" not in json.dumps(resp)


def test_refresh_ai_studio_rows_carry_their_kind(tmp_path, monkeypatch):
    target = {"id": "g1", "provider": "google_ai_studio", "model": "gemini-x",
              "api_key": "AIzaK"}
    resp = _refresh(monkeypatch, tmp_path, target, [target],
                    {"google_ai_studio": _async([_DM("gemini-x", "X")])})
    assert resp["models"][0]["served_by"] == [{"kind": "ai_studio",
                                               "fingerprint": _fp("AIzaK")}]
    assert resp["absent_model_ids"] == []


def test_refresh_non_google_rows_have_no_served_by(tmp_path, monkeypatch):
    target = {"id": "a1", "provider": "anthropic", "model": "claude-x",
              "api_key": "sk-ant"}
    resp = _refresh(monkeypatch, tmp_path, target, [target],
                    {"anthropic": _async([_DM("claude-x", "Claude X")])})
    assert resp["models"] == [{"model_id": "claude-x", "display_name": "Claude X"}]


def test_refresh_vertex_empty_is_still_not_absence(tmp_path, monkeypatch):
    """N6: the degrade [] for a Vertex agent is never absence evidence."""
    target = {"id": "v1", "provider": "google", "model": _VID + "gemini-a",
              "api_key": "AQ.key"}
    resp = _refresh(monkeypatch, tmp_path, target, [target], {"vertex": _async([])})
    assert resp["refreshed"] == 0 and resp["absent_model_ids"] == []


# ===========================================================================
# TASK 4 -- Add Model names the serving key; Vertex live select
# ===========================================================================

ROOT = REPO_ROOT
PICKS = (ROOT / "js/components/settings-tabs/agent-add-flow-pick-lists.js").read_text(encoding="utf-8")
FLOW = (ROOT / "js/components/settings-tabs/agent-add-flow.js").read_text(encoding="utf-8")
MPS = (ROOT / "js/services/model-pick-source.js").read_text(encoding="utf-8")


def test_populate_model_select_renders_served_by_kind():
    assert "served_by" in PICKS
    assert "Vertex" in PICKS and "AI Studio" in PICKS
    body = PICKS.split("function populateModelSelect")[1].split("\nfunction ")[0]
    assert "servedByLabel(m.served_by)" in body
    assert "api_key" not in body


def test_vertex_verify_hint_is_degrade_only():
    assert "Vertex keys can't list models" not in PICKS
    assert "could not list" in PICKS.lower()


def test_detect_live_select_does_not_special_case_vertex_empty():
    # The live branch remains models.length && !manual_entry, with no extra
    # `provider === 'vertex'` that forces the verify grid when models exist.
    detect_chunk = FLOW.split("if (models.length && !data.manual_entry")[1].split("function ")[0]
    assert "loadVerifiedModelsInto" not in detect_chunk.split("} else {")[0]


def test_model_pick_source_keeps_served_by_on_live_rows():
    assert "served_by" in MPS


def test_touched_frontend_files_stay_under_the_ceiling():
    """sec-9: the add-flow core does not grow; the family stays under 700."""
    for rel in ("js/components/settings-tabs/agent-add-flow.js",
                "js/components/settings-tabs/agent-add-flow-pick-lists.js",
                "js/services/model-pick-source.js"):
        n = len((ROOT / rel).read_text(encoding="utf-8").splitlines())
        assert n <= 700, f"{rel} is {n} lines"
    assert len(FLOW.splitlines()) <= 696


def test_the_add_model_list_executes_under_node():
    """The UI behaviour is EXECUTED, not just read: tests/test_vertexroster_ui.js
    runs the real modules under the dom shim. A missing node is a failure,
    not a skip (same rule as tests/test_phonemode.py)."""
    import shutil
    import subprocess
    harness = ROOT / "tests" / "test_vertexroster_ui.js"
    assert harness.exists()
    node = shutil.which("node")
    assert node, "node is not on PATH; the Add Model list would never execute"
    done = subprocess.run([node, "--test", str(harness)], capture_output=True,
                          text=True, timeout=180, cwd=str(ROOT), stdin=subprocess.DEVNULL)
    tail = (done.stdout or "")[-3000:] + (done.stderr or "")[-1500:]
    assert done.returncode == 0, tail
    assert "# fail 0" in (done.stdout or ""), tail
    assert "# pass 13" in (done.stdout or ""), tail


# ===========================================================================
# HEAD drift fixes -- the verified grid is never replaced; Detect lists once
# ===========================================================================

def test_list_for_store_vertex_that_lists_nothing_keeps_the_verified_grid():
    """A Vertex key the list call refuses (the live norm for express keys, per
    vertex_verify / roster_listing) must land on the countTokens-VERIFIED grid,
    never on a saved AI Studio key's unverified list."""
    adapters, log = _adapters(
        vertex=lambda k: [],
        studio=lambda k: ([DiscoveredModel("gemini-x", "X")] if k == "AIzaGood"
                          else _raise403(k)))
    am = _RosterAM([_agent("google_ai_studio", "gemini-x", "AIzaGood")])
    rows, manual = _run(gr.list_for_store("AQ.v", "vertex", am, adapters))
    assert rows == [] and manual is True
    assert ("studio", "AIzaGood") not in log


def test_list_for_store_vertex_list_seam_is_used_for_own_and_sibling_keys():
    """The route's list-only Vertex callable replaces adapters['vertex'] for
    Detect -- the pasted Vertex key and a saved Vertex sibling alike."""
    seen = []

    async def vertex_list(key, base_url=""):
        seen.append(key)
        return [DiscoveredModel("gemini-v", "V")]
    adapters, log = _adapters(vertex=None,
                              studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    rows, _ = _run(gr.list_for_store("AQ.v", "vertex", _RosterAM([]), adapters,
                                     vertex_list=vertex_list))
    assert [r["model_id"] for r in rows] == ["gemini-v", "gemini-x"]
    am = _RosterAM([_agent("vertex", "gemini-v", "AQ.sib")])
    _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters,
                           vertex_list=vertex_list))
    assert seen == ["AQ.v", "AQ.sib"]
    assert not any(kind == "vertex" for kind, _ in log)


def test_detect_lister_is_list_only_in_production_and_respects_a_stand_in(monkeypatch):
    import server.routes.agent_key_detect as akd
    assert akd._vertex_detect_lister() is google.list_vertex_catalog
    monkeypatch.setattr(akd, "ADAPTERS", {"vertex": _async([])})
    assert akd._vertex_detect_lister() is None


def test_detect_key_vertex_refused_list_costs_no_second_probe(tmp_path, monkeypatch):
    """Production wiring end to end with only the HTTP seam faked: a Vertex key
    whose list is refused makes ONE GET per surface and NO countTokens POST
    (detection already validated it), then degrades to manual_entry."""
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    captured = {}
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx(captured, {}, get_status=403, post_status=200))
    monkeypatch.setattr(akd, "detect_provider_for_key",
                        _async(_DR("vertex", "endpoint-validated", {"vertex": 200})))
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: _FakeAM([]))
    h = _mock_handler({"api_key": "AQ.express"})
    akd.handle_post(h, "/api/agents/detect-key")
    resp = _resp(h)
    assert resp["models"] == [] and resp["manual_entry"] is True
    assert "posts" not in captured
    assert google._VERTEX_LIST_URL in captured["urls"]
    assert all("AQ.express" not in u for u in captured["urls"])


def test_detect_key_vertex_listing_key_fills_the_live_list_in_production(tmp_path, monkeypatch):
    """The other polarity through the same production wiring: a key Google
    lets list fills the live list from the Vertex catalogue."""
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    captured = {}
    monkeypatch.setattr(google, "httpx", _ListHttpx(captured, VERTEX_LIST_FIXTURE_MODELS))
    monkeypatch.setattr(akd, "detect_provider_for_key",
                        _async(_DR("vertex", "endpoint-validated", {"vertex": 200})))
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: _FakeAM([]))
    h = _mock_handler({"api_key": "AQ.listing"})
    akd.handle_post(h, "/api/agents/detect-key")
    resp = _resp(h)
    assert [m["model_id"] for m in resp["models"]] == ["gemini-vertex-a"]
    assert resp["manual_entry"] is False
    assert {s["kind"] for s in resp["models"][0]["served_by"]} >= {"vertex"}


# ===========================================================================
# ADDENDUM 1 (Spec review NEEDS_REVISION, 2026-09-26) -- F1..F4, both ways
# ===========================================================================

# --- F1: the capability cache merges per axis ------------------------------

def _cache_entry(tmp_path, model_id):
    p = tmp_path / "capability_cache.json"
    return json.loads(p.read_text(encoding="utf-8"))["models"][model_id]


def test_f1_empty_axes_never_erase_live_reported_axes(tmp_path):
    """AI Studio reported axes; a later Vertex row for the same bare id with
    no axes and no name must not wipe them."""
    from server.engine_rebuild.capabilities.cache_writer import write_models
    write_models([_DM("gemini-x", "Gemini X",
                      {"context_window": 1048576, "thinking_supported": True})],
                 relay_dir=str(tmp_path), fetched_at="t1")
    write_models([_DM("gemini-x", "", {})], relay_dir=str(tmp_path), fetched_at="t2")
    entry = _cache_entry(tmp_path, "gemini-x")
    assert entry["axes"] == {"context_window": 1048576, "thinking_supported": True}
    assert entry["display_name"] == "Gemini X"
    assert entry["fetched_at"] == "t2"


def test_f1_a_write_that_has_data_lands_per_axis(tmp_path):
    """The other polarity: a row's non-empty axes land (overwriting that axis
    only), a False is data, None / empty values never erase."""
    from server.engine_rebuild.capabilities.cache_writer import write_models
    write_models([_DM("gemini-x", "Gemini X",
                      {"context_window": 1048576, "thinking_supported": True,
                       "temperature_max": 2.0})],
                 relay_dir=str(tmp_path))
    write_models([_DM("gemini-x", "Gemini X (Vertex)",
                      {"context_window": 2097152, "max_output_tokens": 65536,
                       "thinking_supported": False, "temperature_max": None})],
                 relay_dir=str(tmp_path))
    entry = _cache_entry(tmp_path, "gemini-x")
    assert entry["axes"] == {"context_window": 2097152, "max_output_tokens": 65536,
                             "thinking_supported": False, "temperature_max": 2.0}
    assert entry["display_name"] == "Gemini X (Vertex)"


def test_f1_a_malformed_existing_entry_is_replaced_not_crashed_on(tmp_path):
    from server.engine_rebuild.capabilities.cache_writer import write_models
    (tmp_path / "capability_cache.json").write_text(
        json.dumps({"models": {"gemini-x": "junk", "gemini-y": {"axes": [1]}}}),
        encoding="utf-8")
    write_models([_DM("gemini-x", "X", {"vision": True}),
                  _DM("gemini-y", "Y", {"pdf_input": True})], relay_dir=str(tmp_path))
    assert _cache_entry(tmp_path, "gemini-x")["axes"] == {"vision": True}
    assert _cache_entry(tmp_path, "gemini-y")["axes"] == {"pdf_input": True}


def test_f1_detect_vertex_row_without_axes_keeps_ai_studio_axes(tmp_path, monkeypatch):
    """Through the real route: the merged Vertex-only row carries no axes and
    must leave the AI Studio axes already in the cache."""
    from server.engine_rebuild.capabilities.cache_writer import write_models
    write_models([_DM("gemini-a", "Gemini A", {"context_window": 1048576})],
                 relay_dir=str(tmp_path))
    _detect(monkeypatch, tmp_path, _DR("vertex", "endpoint-validated", {"vertex": 200}),
            {"vertex": _async([_DM("gemini-a", "")]), "google_ai_studio": _async([])},
            [], "AQ.v")
    assert _cache_entry(tmp_path, "gemini-a")["axes"] == {"context_window": 1048576}
    assert _cache_entry(tmp_path, "gemini-a")["display_name"] == "Gemini A"


# --- F3: an AI Studio key's own failure reports at once --------------------

def test_f3_ai_studio_own_failure_does_not_wait_for_the_saved_vertex_key(monkeypatch):
    import time
    monkeypatch.setattr(gr, "_SIBLING_BUDGET_S", 30.0)
    seen = {"cancelled": False, "finished": False}

    async def slow_vertex(k):
        try:
            await asyncio.sleep(3)
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise
        seen["finished"] = True
        return [DiscoveredModel("gemini-v", "V")]

    async def studio_fails_after_a_moment(k):
        await asyncio.sleep(0.1)   # the Vertex walk is already running
        raise RuntimeError("HTTP 403")
    adapters, _ = _adapters(vertex=slow_vertex, studio=studio_fails_after_a_moment)
    am = _RosterAM([_agent("vertex", "gemini-v", "AQ.sib")])
    t0 = time.monotonic()
    with pytest.raises(RuntimeError):
        _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))
    assert time.monotonic() - t0 < 1.5
    assert seen["cancelled"] is True and seen["finished"] is False


def test_f3_ai_studio_success_still_waits_for_and_merges_the_vertex_key(monkeypatch):
    monkeypatch.setattr(gr, "_SIBLING_BUDGET_S", 30.0)

    async def slowish_vertex(k):
        await asyncio.sleep(0.2)
        return [DiscoveredModel("gemini-v", "V")]
    adapters, _ = _adapters(vertex=slowish_vertex,
                            studio=lambda k: [DiscoveredModel("gemini-x", "X")])
    am = _RosterAM([_agent("vertex", "gemini-v", "AQ.sib")])
    rows, manual = _run(gr.list_for_store("AIzaS", "google_ai_studio", am, adapters))
    assert [r["model_id"] for r in rows] == ["gemini-v", "gemini-x"]
    assert manual is False


def test_f3_ai_studio_failure_with_no_saved_vertex_key_still_raises():
    adapters, log = _adapters(vertex=None, studio=_raise403)
    with pytest.raises(RuntimeError):
        _run(gr.list_for_store("AIzaS", "google_ai_studio", _RosterAM([]), adapters))
    assert log == [("studio", "AIzaS")]


# --- F4: no "possibly retired" from a cut-short Vertex list ----------------

def _pages(n, token_at_end=True):
    out = []
    for i in range(n):
        page = {"models": [{"name": f"publishers/google/models/gemini-{i}",
                            "supportedGenerationMethods": ["generateContent"]}]}
        if token_at_end or i < n - 1:
            page["nextPageToken"] = f"tok{i}"
        out.append(page)
    return out


@pytest.mark.asyncio
async def test_f4_page_capped_listing_is_marked_incomplete(monkeypatch):
    captured = {}
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx(captured, None, pages=_pages(100)))
    models = await google.list_vertex_catalog("AQ.k")
    assert len(models) == google._VERTEX_LIST_PAGE_CAP
    assert google.listing_complete(models) is False


@pytest.mark.asyncio
async def test_f4_a_listing_that_ends_is_complete(monkeypatch):
    captured = {}
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx(captured, None, pages=_pages(3, token_at_end=False)))
    models = await google.discover_vertex("AQ.k")
    assert [m.model_id for m in models] == ["gemini-0", "gemini-1", "gemini-2"]
    assert google.listing_complete(models) is True
    assert google.listing_complete([_DM("x")]) is True   # a plain adapter list


@pytest.mark.asyncio
async def test_f4_a_repeated_page_token_is_incomplete(monkeypatch):
    pages = [{"models": [{"name": "publishers/google/models/gemini-p1",
                          "supportedGenerationMethods": ["generateContent"]}],
              "nextPageToken": "same"}] * 3
    monkeypatch.setattr(google, "httpx", _ListHttpx({}, None, pages=pages))
    models = await google.list_vertex_catalog("AQ.k")
    assert google.listing_complete(models) is False


def test_f4_refresh_of_a_page_capped_vertex_list_flags_nothing(tmp_path, monkeypatch):
    target = {"id": "v1", "provider": "google", "model": _VID + "gemini-a",
              "api_key": "AQ.key"}
    roster = [target, {"id": "v2", "provider": "google",
                       "model": _VID + "gemini-gone", "api_key": "***"}]
    monkeypatch.setattr(google, "httpx", _ListHttpx({}, None, pages=_pages(100)))
    resp = _refresh(monkeypatch, tmp_path, target, roster,
                    {"vertex": google.discover_vertex})
    assert resp["refreshed"] == google._VERTEX_LIST_PAGE_CAP
    assert resp["absent_model_ids"] == []


def test_f4_refresh_of_a_complete_vertex_list_still_flags_a_missing_gemini(tmp_path, monkeypatch):
    target = {"id": "v1", "provider": "google", "model": _VID + "gemini-0",
              "api_key": "AQ.key"}
    roster = [target, {"id": "v2", "provider": "google",
                       "model": _VID + "gemini-gone", "api_key": "***"}]
    monkeypatch.setattr(google, "httpx",
                        _ListHttpx({}, None, pages=_pages(2, token_at_end=False)))
    resp = _refresh(monkeypatch, tmp_path, target, roster,
                    {"vertex": google.discover_vertex})
    assert resp["absent_model_ids"] == [_VID + "gemini-gone"]


def test_f4_only_ids_the_vertex_filter_could_list_are_flagged(tmp_path, monkeypatch):
    """A saved Vertex model the listing's filter could never admit (another
    publisher, an embedding model, a non-Gemini shape) is never called retired;
    a Gemini chat id that is missing still is."""
    target = {"id": "v1", "provider": "vertex", "model": _VID + "gemini-a",
              "api_key": "AQ.key"}
    roster = [target,
              {"id": "v2", "provider": "vertex",
               "model": "publishers/anthropic/models/claude-x", "api_key": "***"},
              {"id": "v3", "provider": "vertex", "model": _VID + "gemini-embedding-9",
               "api_key": "***"},
              {"id": "v4", "provider": "vertex", "model": _VID + "imagen-9",
               "api_key": "***"},
              {"id": "v5", "provider": "vertex", "model": _VID + "gemini-gone",
               "api_key": "***"}]
    resp = _refresh(monkeypatch, tmp_path, target, roster,
                    {"vertex": _async([_DM("gemini-a", "A")])})
    assert resp["absent_model_ids"] == [_VID + "gemini-gone"]


def test_f4_vertex_listable_shape_both_ways():
    assert google.vertex_could_list("gemini-9-pro") is True
    assert google.vertex_could_list(_VID + "gemini-9-pro") is True
    assert google.vertex_could_list("gemini-embedding-9") is False
    assert google.vertex_could_list("publishers/anthropic/models/claude-x") is False
    assert google.vertex_could_list("") is False
    assert google.vertex_could_list(None) is False


def test_f4_ai_studio_refresh_absence_is_unchanged(tmp_path, monkeypatch):
    target = {"id": "g1", "provider": "google_ai_studio", "model": "gemini-x",
              "api_key": "AIzaK"}
    roster = [target, {"id": "g2", "provider": "google_ai_studio",
                       "model": "imagen-old", "api_key": "***"}]
    resp = _refresh(monkeypatch, tmp_path, target, roster,
                    {"google_ai_studio": _async([_DM("gemini-x", "X")])})
    assert resp["absent_model_ids"] == ["imagen-old"]


# --- F2: the detect response names the pasted key by fingerprint -----------

def test_f2_detect_response_names_the_pasted_key_by_fingerprint_only(tmp_path, monkeypatch):
    resp = _detect(monkeypatch, tmp_path, _DR("vertex", "endpoint-validated", {"vertex": 200}),
                   {"vertex": _async([_DM("gemini-a", "A")]), "google_ai_studio": _async([])},
                   [], "AQ.pasted")
    assert resp["key_fingerprint"] == _fp("AQ.pasted")
    assert "AQ.pasted" not in json.dumps(resp)


def test_f2_non_google_detect_has_no_key_fingerprint(tmp_path, monkeypatch):
    resp = _detect(monkeypatch, tmp_path, _DR("anthropic", "prefix", {"anthropic": 200}),
                   {"anthropic": _async([_DM("claude-x", "Claude X")])}, [], "sk-ant-x")
    assert "key_fingerprint" not in resp


def test_f2_add_flow_passes_the_detected_kind_and_the_key_id():
    assert "populateModelSelect(models, data.provider, data.key_fingerprint)" in FLOW
