"""vertexglobal -- every Google Cloud (Vertex) model goes to Google's global region.

The LA 2026-11-17: Gemini 4 Hydrogen and Gemini 4 Carbon failed with Google's
"not available in your region" error, as Argon did before argonglobal. A model
with no ``vertex_location`` row and a known project now goes to
``projects/<p>/locations/global/`` (G1); a row still wins, and the new row value
``us-central1-default`` keeps the project-less URL (G2); a 404 on the
project-less URL names the one fix (G3); a Vertex chat send carries its key's
project for every model (G5). No model-name list is added anywhere (G4).

Plan: docs/PLANS/rebuild-engine/2026-11-17-vertexglobal-every-vertex-model-goes-to-the-global-region.md
Every key and project here is FAKE; no call leaves the process.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from server.engine_rebuild import vertex_url
from server.engine_rebuild.gemini_client_errors import google_http_error
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.stream_events import TextDelta

REPO = Path(__file__).resolve().parents[1]
ARGON = "gemini-4-argon"
HYDROGEN = "gemini-4-hydrogen"
CARBON = "gemini-4-carbon"
NEVERSEEN = "gemini-9-neverseen"
# A second invented model with no row (vertexpriority: Hydrogen and Carbon got
# their own cited rows in carbonrow, merge 543ef2f93, so they no longer stand
# for "a model with no row").
NOROW = "gemini-8-neverseen-pro"
TODAY = "https://aiplatform.googleapis.com/v1/publishers/google/models/{m}"
GLOBAL = ("https://aiplatform.googleapis.com/v1/projects/{p}/locations/global/"
          "publishers/google/models/{m}")
US_CENTRAL_404 = ("Publisher Model `projects/1/locations/us-central1/publishers/"
                  "google/models/x` was not found")


def _run(coro):
    return asyncio.run(coro)


def _google_body(code, status, message):
    return json.dumps({"error": {"code": code, "status": status,
                                 "message": message}}).encode()


# ===========================================================================
# G1 / G2 / G4 -- the builder
# ===========================================================================

def test_an_unknown_model_with_a_project_goes_global():
    assert vertex_url.model_url(NEVERSEEN, project="my-proj-1") == (
        "https://aiplatform.googleapis.com/v1/projects/my-proj-1/locations/global/"
        "publishers/google/models/gemini-9-neverseen")


@pytest.fixture(autouse=True)
def _no_region_setting(tmp_path, monkeypatch):
    """vertexpriority: the region setting is read per call; these pins hold
    for its default, never the person's own settings file."""
    from server.engine_rebuild import vertex_priority
    monkeypatch.setattr(vertex_priority, "store_file", lambda: tmp_path / "none.json")


@pytest.mark.parametrize("model", [HYDROGEN, CARBON])
def test_hydrogen_and_carbon_go_global(model):
    assert vertex_url.model_location(model) == "global"  # their own rows (carbonrow)
    for spelling in (model, "publishers/google/models/" + model, f"  {model} "):
        assert vertex_url.model_url(spelling, project="my-proj-1") == \
            GLOBAL.format(p="my-proj-1", m=model), spelling
        assert vertex_url.method_url(spelling, "streamGenerateContent",
                                     project=" My-Proj-1 ") == \
            GLOBAL.format(p="my-proj-1", m=model) + ":streamGenerateContent"


@pytest.mark.parametrize("empty", ["", "   ", None])
def test_no_project_keeps_todays_url(empty):
    for model in (NOROW, NEVERSEEN, "publishers/google/models/" + NOROW):
        bare = vertex_url.bare_model_id(model)
        assert vertex_url.model_url(model, project=empty) == TODAY.format(m=bare)
        # an empty location from a ModelConfig ("" = no row) behaves the same
        assert vertex_url.model_url(model, project=empty, location="") == TODAY.format(m=bare)


@pytest.mark.parametrize("bad,code", [("123456789012", "vertex_project_number"),
                                      ("a/b-proj", "vertex_project_invalid"),
                                      ("my.proj.1", "vertex_project_invalid"),
                                      (12345, "vertex_project_invalid")])
def test_a_bad_project_is_still_refused(bad, code):
    """vertexglobal: ``clean_project`` now runs for every model -- a bad
    project on a no-row model is refused where it used to be ignored."""
    for model in (HYDROGEN, NEVERSEEN, ARGON):
        with pytest.raises(vertex_url.VertexRouteError) as caught:
            vertex_url.model_url(model, project=bad)
        assert caught.value.code == code


def test_argon_is_unchanged():
    for spelling in (ARGON, "publishers/google/models/" + ARGON):
        assert vertex_url.model_url(spelling, project="my-proj-1") == \
            GLOBAL.format(p="my-proj-1", m=ARGON)
        with pytest.raises(vertex_url.VertexRouteError) as caught:
            vertex_url.model_url(spelling)
        assert caught.value.code == "vertex_project_needed"
        assert "Argon" in caught.value.message
    assert vertex_url.model_location(ARGON) == "global"


def test_the_default_region_row_keeps_the_projectless_url(monkeypatch):
    assert vertex_url.DEFAULT_REGION == "us-central1-default"
    assert vertex_url.model_url(HYDROGEN, project="my-proj-1",
                                location="us-central1-default") == TODAY.format(m=HYDROGEN)
    # with no project too, and never an error
    assert vertex_url.model_url(HYDROGEN, location="us-central1-default") == \
        TODAY.format(m=HYDROGEN)
    # the same value read from a manifest row (no row carries it today)
    monkeypatch.setattr(vertex_url, "model_location", lambda _m: "us-central1-default")
    assert vertex_url.model_url(HYDROGEN, project="my-proj-1") == TODAY.format(m=HYDROGEN)


@pytest.mark.parametrize("where", ["us-central1", "europe-west2", "US-CENTRAL1-DEFAULT",
                                   "us-central1-default/x", "GLOBAL"])
def test_any_other_row_value_is_still_refused(where):
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.model_url(HYDROGEN, project="my-proj-1", location=where)
    assert caught.value.code == "vertex_location_unsupported"


def test_the_accepted_row_values_are_global_and_the_default_region():
    """G2: ``us-central1-default`` beside ``global``; vertexpriority P7 adds
    the ``us`` and ``eu`` multi-regions, each on its own host."""
    assert vertex_url.MEASURED_LOCATIONS == frozenset(
        {"global", "us-central1-default", "us", "eu"})


def test_no_model_name_list_was_added():
    """G4: the default is a rule, not a list -- the builder names no model."""
    source = (REPO / "server/engine_rebuild/vertex_url.py").read_text(encoding="utf-8")
    for name in ("hydrogen", "carbon", "argon"):
        code = "\n".join(line for line in source.splitlines()
                         if not line.lstrip().startswith("#"))
        # prose in the docstring may cite Argon's measurement; no string literal may
        assert f'"gemini-4-{name}' not in code and f"'gemini-4-{name}" not in code


# ===========================================================================
# G3 -- the 404 words
# ===========================================================================

def test_a_404_without_a_project_names_the_fix():
    v = google_http_error(404, _google_body(404, "NOT_FOUND", US_CENTRAL_404),
                          model="Gemini 4 Hydrogen")
    assert "Gemini 4 Hydrogen is not served in Google's default region" in v.message
    assert ("Add your Google Cloud project to this agent's key in Settings and it "
            "will be sent to Google's global region.") in v.message
    assert v.retriable is False


def test_no_branch_says_the_project_was_not_used():
    source = (REPO / "server/engine_rebuild/gemini_client_errors.py").read_text(encoding="utf-8")
    assert "was not used" not in source
    # a project-less URL with a project set (a us-central1-default row) never
    # tells the person to add the project they already have
    v = google_http_error(404, _google_body(404, "NOT_FOUND", US_CENTRAL_404),
                          model="X", project_set=True)
    assert "Add your Google Cloud project" not in v.message
    assert "was not used" not in v.message


def test_a_404_in_the_global_region_names_the_project_and_region():
    """A model Google later removes from global: today's project branch."""
    v = google_http_error(404, _google_body(404, "NOT_FOUND", "not found"),
                          project="my-proj-1", location="global", model="Gemini 4 Hydrogen",
                          project_set=True)
    assert "my-proj-1" in v.message and "global" in v.message
    assert "Add your Google Cloud project" not in v.message


# ===========================================================================
# G5 -- the chat send carries its key's project for every model
# ===========================================================================

def _parse(monkeypatch, record, data=None):
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda _d: dict(record))
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda _m, *_a: False)
    body = {"message": "hi"}
    body.update(data or {})
    return parser_mod.parse_stream_request(body)


@pytest.mark.parametrize("model", [HYDROGEN, "publishers/google/models/" + CARBON, NEVERSEEN])
def test_a_vertex_send_carries_its_project_for_every_model(monkeypatch, model):
    config, _key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": model, "api_key": "rec-key",
        "vertex_project": " Rec-Proj-1 "})
    assert err is None and config.vertex_project == "rec-proj-1"
    # a request with its own key takes only its own project, never the record's
    config, key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": model, "api_key": "rec-key",
        "vertex_project": "rec-proj-1"}, {"api_key": "req-key"})
    assert err is None and key == "req-key" and config.vertex_project == ""


@pytest.mark.parametrize("bad,code", [("123456789012", "vertex_project_number"),
                                      ("a/b-proj", "vertex_project_invalid")])
def test_a_bad_saved_project_on_a_no_row_model_is_a_plain_400(monkeypatch, bad, code):
    _c, _k, err = _parse(monkeypatch, {
        "provider": "vertex", "model": HYDROGEN, "api_key": "rec-key",
        "vertex_project": bad})
    assert err["error"] == code and err["field"] == "vertex_project"


def test_ai_studio_and_other_providers_still_carry_no_project(monkeypatch):
    config, _k, err = _parse(monkeypatch, {
        "provider": "google", "model": HYDROGEN, "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    assert err is None and config.vertex_project == ""
    assert config.model_config.provider is Provider.GOOGLE
    # a google record on a Vertex address with a no-row model: AI Studio bridge,
    # no refusal (the re-add gate stays for a located model only)
    config, _k, err = _parse(monkeypatch, {
        "provider": "google", "model": "publishers/google/models/" + NOROW,
        "api_key": "rec-key", "vertex_project": "rec-proj-1",
        "base_url": "https://aiplatform.googleapis.com/v1"})
    assert err is None and config.vertex_project == ""
    config, _k, err = _parse(monkeypatch, {
        "provider": "anthropic", "model": "claude-opus-5-5", "api_key": "rec-key",
        "vertex_project": "123456789012"})
    assert err is None and config.vertex_project == ""


def test_a_default_region_row_is_never_told_to_re_add(monkeypatch):
    """A ``us-central1-default`` row is served project-less, so a google record
    on a Vertex address is not refused for it (only ``global`` needs Vertex)."""
    from server.routes.stream_send_target import settle_vertex_project
    cfg = dataclasses.replace(get_model_config(HYDROGEN), provider=Provider.GOOGLE,
                              vertex_location="us-central1-default")
    assert settle_vertex_project({}, {"vertex_project": "rec-proj-1"},
                                 "https://aiplatform.googleapis.com/v1", cfg) == ("", None)
    located = dataclasses.replace(cfg, vertex_location="global")
    _p, err = settle_vertex_project({}, {}, "https://aiplatform.googleapis.com/v1", located)
    assert err["error"] == "vertex_agent_needed"


# ===========================================================================
# Every caller reaches global (fake transports only)
# ===========================================================================

class _Resp:
    def __init__(self, status, lines=(), body=b""):
        self.status_code, self._lines, self._body = status, list(lines), body

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _StreamCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *_a):
        return False


class _StreamClient:
    def __init__(self, seen):
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def stream(self, method, url, **_kwargs):
        self._seen.append(url)
        return _StreamCtx(_Resp(200, [
            'data: {"candidates":[{"content":{"parts":[{"text":"hello"}]}}]}']))


async def _drain(gen):
    return [e async for e in gen]


def _chat_url(monkeypatch, model, project):
    """Parser -> turn context -> Vertex bridge: the URL the chat sends."""
    from server.engine_rebuild import vertex_stream
    from server.engine_rebuild.agent_loop import _build_turn_context
    from server.routes.stream_turn_binding import bind_turn_key
    seen: list = []
    monkeypatch.setattr(vertex_stream.httpx, "AsyncClient",
                        lambda *a, **k: _StreamClient(seen))
    config, key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": model, "api_key": "rec-key",
        "vertex_project": project})
    assert err is None
    config = bind_turn_key(config, key)  # the route's own binding step
    events = _run(_drain(vertex_stream.stream_vertex(_build_turn_context(config, ()))))
    assert any(isinstance(e, TextDelta) and e.text == "hello" for e in events)
    return seen


class _GClient:
    def __init__(self, seen):
        self._seen = seen

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def post(self, url, headers=None, json=None):
        self._seen.append(url)
        resp = type("R", (), {})()
        resp.status_code = 200
        resp.json = lambda: {"candidates": [{"content": {"parts": [{"text": "ok"}]},
                                             "groundingMetadata": {}}]}
        return resp


class _AsyncPost:
    def __init__(self, seen):
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def get(self, url, **_k):
        return type("R", (), {"status_code": 200})()

    async def post(self, url, **_k):
        self._seen.append(url)
        resp = type("R", (), {})()
        resp.status_code, resp.text = 200, ""
        resp.json = lambda: {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        return resp


def _grounding_url(monkeypatch, model, project):
    from server.engine_rebuild.providers import gemini_grounding as gg
    seen: list = []
    monkeypatch.setattr(gg, "_http_client_factory", lambda: _GClient(seen))
    ctx = type("Ctx", (), {"model": model, "agent_id": "a", "api_key": "k-test",
                           "vertex_project": project, "vertex_route": True})()
    gg.gemini_grounding_handler("q", ctx)
    return seen


def _reviewer_url(monkeypatch, model, project):
    from server.engine_rebuild.confinement import a3_client
    seen: list = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _AsyncPost(seen))
    reviewer = a3_client.ResolvedReviewer("rev", model, "r-key", Provider.VERTEX, "",
                                          "Rev", vertex_project=project)
    _run(a3_client._default_transport(reviewer, "system", "payload"))
    return seen


def _count_url(_monkeypatch, model, project):
    from server.engine_rebuild.capabilities.adapters import google
    client = _AsyncPost([])
    assert _run(google.count_tokens_probe(model, "k", client=client, project=project)) is True
    return client._seen


def _agent_probe_url(monkeypatch, model, project):
    from server.routes import agent_probe
    seen: list = []
    monkeypatch.setattr(agent_probe.httpx, "AsyncClient", lambda *a, **k: _AsyncPost(seen))
    _run(agent_probe.probe_endpoints("k-test", model, project=project))
    return seen


_CALLERS = {"chat": (_chat_url, ":streamGenerateContent"),
            "grounding": (_grounding_url, ":generateContent"),
            "reviewer": (_reviewer_url, ":generateContent"),
            "count probe": (_count_url, ":countTokens"),
            "agent probe": (_agent_probe_url, ":countTokens")}


@pytest.mark.parametrize("caller", sorted(_CALLERS))
@pytest.mark.parametrize("model", [HYDROGEN, NEVERSEEN])
def test_every_caller_reaches_global(monkeypatch, caller, model):
    drive, method = _CALLERS[caller]
    seen = drive(monkeypatch, model, "my-proj-1")
    assert seen == [GLOBAL.format(p="my-proj-1", m=model) + method], seen
    assert "/locations/global/" in seen[0]


@pytest.mark.parametrize("caller", ["chat", "grounding", "reviewer", "agent probe"])
def test_every_caller_without_a_project_keeps_todays_url(monkeypatch, caller):
    drive, method = _CALLERS[caller]
    seen = drive(monkeypatch, NOROW, "")
    assert seen == [TODAY.format(m=NOROW) + method], seen


def test_the_chat_model_config_has_no_row_for_a_model_google_has_not_listed(monkeypatch):
    """The fix is the default, not a row (G4): a model with no row carries no
    location and still reaches global with a project. (Hydrogen and Carbon
    now have their own cited rows: carbonrow, merge 543ef2f93.)"""
    assert get_model_config(NOROW).vertex_location == ""
    config = dataclasses.replace(get_model_config(NOROW), provider=Provider.VERTEX)
    assert config.vertex_location == ""
    assert vertex_url.model_url(NOROW, project="my-proj-1") ==         GLOBAL.format(p="my-proj-1", m=NOROW)
