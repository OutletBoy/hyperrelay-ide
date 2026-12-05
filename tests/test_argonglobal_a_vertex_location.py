"""argonglobal slice A -- Gemini 4 Argon on Vertex in the global region.

Oracle (ADR-022): the plan, never the code under test --
docs/PLANS/rebuild-engine/2026-10-25-argonglobal-argon-on-vertex-in-the-global-region.md
(round 5 folds win). Google's page (read 2026-10-27) lists Argon in global,
us, eu, europe-west2 and asia-southeast1, not us-central1; the project-less
URL is routed to us-central1, so Argon needs the located URL with the
Google Cloud project in its path. Every other Vertex row keeps today's URL
byte for byte. No live model call is made anywhere in this file.
"""
from __future__ import annotations

import ast
import asyncio
import dataclasses
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

from server.engine_rebuild import vertex_url
from server.engine_rebuild.gemini_client_errors import google_http_error
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.stream_events import TextDelta, TurnError

REPO = Path(__file__).resolve().parents[1]
ARGON = "gemini-4-argon"
ARGON_VERTEX = "publishers/google/models/gemini-4-argon"
FLASH = "gemini-2.5-flash"
TODAY = "https://aiplatform.googleapis.com/v1/publishers/google/models/{m}"
LOCATED = ("https://aiplatform.googleapis.com/v1/projects/{p}/locations/global/"
           "publishers/google/models/{m}")
FAKE_KEY = "AIzaSy" + "Q" * 33  # key-shaped, never a real key


def _run(coro):
    return asyncio.run(coro)


# ===========================================================================
# 1. The manifest row and the axis
# ===========================================================================

def test_argon_row_names_global_and_cites_the_page():
    from server.engine_rebuild.capabilities.manifest import load_manifest
    manifest = load_manifest()  # validates every axis name
    row = manifest.entries[ARGON]
    assert row["axes"]["vertex_location"] == "global"
    assert "cloud.google.com" in json.dumps(row) and "2026-10-27" in json.dumps(row)


def test_only_argon_carries_a_location_today():
    # carbonrow (2026-11-18): Gemini 4 Carbon, Hydrogen and Neon list the same
    # regions as Argon on their model pages and use global the same way.
    from server.engine_rebuild.capabilities.manifest import load_manifest
    located = [k for k, e in load_manifest().entries.items()
               if e.get("axes", {}).get("vertex_location")]
    assert located == [ARGON, "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-neon"]


@pytest.mark.parametrize("model", [ARGON, ARGON_VERTEX, "Gemini-4-Argon ",
                                   "gemini-4-argon-2026-11-01"])
def test_every_spelling_of_argon_resolves_global(model):
    assert get_model_config(model.strip()).vertex_location == "global"
    assert vertex_url.model_location(model) == "global"


@pytest.mark.parametrize("model", ["gemini-4-pro", "gemini-9-unknown", FLASH,
                                   "publishers/google/models/gemini-3.5-flash",
                                   "claude-opus-5-5", "", "   "])
def test_any_other_model_has_no_location(model):
    assert vertex_url.model_location(model) == ""


def test_the_model_config_carries_the_location():
    fields = {f.name: f for f in dataclasses.fields(type(get_model_config(FLASH)))}
    assert fields["vertex_location"].default == ""
    assert get_model_config(ARGON_VERTEX).vertex_location == "global"


# ===========================================================================
# 2. Golden: every row with no location builds today's URL byte for byte
# ===========================================================================

def _all_unlocated_ids():
    from server.engine_rebuild.capabilities.manifest import load_manifest
    ids = [k for k, e in load_manifest().entries.items()
           if not e.get("axes", {}).get("vertex_location")]
    assert len(ids) > 20  # the real manifest, not an empty read
    return ids


def test_golden_every_unlocated_row_builds_todays_url():
    # vertexglobal G1, the LA 2026-11-17: WITH a project a row-less model goes
    # to the global region; with none it keeps today's URL byte for byte.
    for model in _all_unlocated_ids():
        bare = model
        for spelling in (bare, "publishers/google/models/" + bare):
            for project, want in (("", TODAY.format(m=bare)),
                                  ("my-proj-1", LOCATED.format(p="my-proj-1", m=bare))):
                assert vertex_url.model_url(spelling, project=project) == want, spelling
                assert vertex_url.method_url(
                    spelling, "streamGenerateContent", project=project
                ) == want + ":streamGenerateContent"


def test_golden_the_stream_endpoint_is_unchanged_for_flash():
    from server.engine_rebuild.vertex_stream import _build_endpoint
    assert _build_endpoint("publishers/google/models/gemini-2.5-flash") == (
        "https://aiplatform.googleapis.com/v1/publishers/google/models/"
        "gemini-2.5-flash:streamGenerateContent")
    # an empty location from a ModelConfig means no row, no lookup: with a
    # project that is the global region (vertexglobal G1, the LA 2026-11-17),
    # with none today's URL
    assert _build_endpoint(ARGON, "my-proj-1", "") == \
        LOCATED.format(p="my-proj-1", m=ARGON) + ":streamGenerateContent"
    assert _build_endpoint(ARGON, "", "") == TODAY.format(m=ARGON) + \
        ":streamGenerateContent"


# ===========================================================================
# 3. The builder
# ===========================================================================

def test_argon_with_a_project_gets_the_located_url():
    for spelling in (ARGON, ARGON_VERTEX):
        assert vertex_url.model_url(spelling, project="my-proj-1") == \
            LOCATED.format(p="my-proj-1", m=ARGON)
    assert vertex_url.model_url(ARGON, project="  My-Proj-1 ") == \
        LOCATED.format(p="my-proj-1", m=ARGON)


def test_argon_with_no_project_is_refused_in_plain_words():
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.model_url(ARGON)
    assert caught.value.code == "vertex_project_needed"
    msg = caught.value.message
    assert "Argon" in msg and "global" in msg and "Google Cloud project" in msg


def test_the_agent_project_is_the_only_source():
    # slice B removed the temporary switch: the caller's project or nothing
    # (tests/test_argonglobal_b_settings.py proves the refusal with it set).
    assert vertex_url.model_url(ARGON, project="agent-proj") == \
        LOCATED.format(p="agent-proj", m=ARGON)


def test_a_project_number_is_refused_with_its_own_words():
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.clean_project("123456789012")
    assert caught.value.code == "vertex_project_number"
    assert "project ID" in caught.value.message


@pytest.mark.parametrize("bad", ["a/b-proj", "my.proj.1", "proj?x=1", "x" * 31,
                                 "x" * 500, "pröj-123", "1abcdef", "abc",
                                 "my-proj-", 12345, ["my-proj-1"], {"p": 1}])
def test_a_badly_shaped_project_is_refused(bad):
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.clean_project(bad)
    assert caught.value.code == "vertex_project_invalid"
    with pytest.raises(vertex_url.VertexRouteError):
        vertex_url.model_url(ARGON, project=bad)


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_no_project_is_empty_not_an_error(empty):
    assert vertex_url.clean_project(empty) == ""


@pytest.mark.parametrize("where", ["us-central1", "europe-west2", "a/b", ".",
                                   "GLOBAL", "global/../x", 7])
def test_only_a_measured_location_is_used(where):
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.model_url(ARGON, project="my-proj-1", location=where)
    assert caught.value.code == "vertex_location_unsupported"


def test_a_saved_override_never_moves_the_url():
    """The location is read from the record-less view: an agent record has
    no way into the builder (minor 10)."""
    import inspect
    params = inspect.signature(vertex_url.model_url).parameters
    assert set(params) == {"model_id", "project", "location"}
    from server.engine_rebuild.capabilities import resolve
    record = {"provider": "vertex", "model": ARGON,
              "capability_overrides": {"vertex_location": "us-central1"}}
    resolve(ARGON, record)  # a record-ful resolve does not leak into the view
    assert vertex_url.model_location(ARGON) == "global"


def test_route_of_and_is_vertex_address():
    assert vertex_url.route_of(LOCATED.format(p="my-proj-1", m=ARGON)) == ("my-proj-1", "global")
    assert vertex_url.route_of(TODAY.format(m=FLASH)) == ("", "")
    assert vertex_url.is_vertex_address("https://aiplatform.googleapis.com/v1")
    assert not vertex_url.is_vertex_address("https://aiplatform.googleapis.com.evil.test/v1")
    assert not vertex_url.is_vertex_address("https://generativelanguage.googleapis.com/v1beta")
    assert not vertex_url.is_vertex_address("")
    assert not vertex_url.is_vertex_address("http://[::1")


# ===========================================================================
# 4. The chat stream (vertex_stream)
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


class _Client:
    def __init__(self, script, seen):
        self._script, self._seen = script, seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def stream(self, method, url, **kwargs):
        self._seen.append((url, kwargs.get("headers", {})))
        step = self._script.pop(0)
        if isinstance(step, Exception):
            raise step
        return _StreamCtx(step)


def _wire(monkeypatch, script):
    from server.engine_rebuild import vertex_stream
    seen: list = []
    monkeypatch.setattr(vertex_stream.httpx, "AsyncClient",
                        lambda *a, **k: _Client(script, seen))
    return seen


def _ctx(model=ARGON_VERTEX, project="my-proj-1", key="k-test"):
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    config = dataclasses.replace(get_model_config(model), provider=Provider.VERTEX)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=(), enabled_tools=(), model_config=config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None, api_key=key, vertex_project=project,
    )


_OK = 'data: {"candidates":[{"content":{"parts":[{"text":"hello"}]}}]}'


async def _drain(gen):
    return [e async for e in gen]


def _stream(ctx):
    from server.engine_rebuild.vertex_stream import stream_vertex
    return _run(_drain(stream_vertex(ctx)))


def test_argon_streams_to_the_located_url(monkeypatch):
    seen = _wire(monkeypatch, [_Resp(200, [_OK])])
    events = _stream(_ctx())
    assert seen[0][0] == LOCATED.format(p="my-proj-1", m=ARGON) + ":streamGenerateContent"
    assert any(isinstance(e, TextDelta) and e.text == "hello" for e in events)


def test_flash_streams_to_the_global_region_with_a_project(monkeypatch):
    # vertexglobal G1, the LA 2026-11-17 (was ..._to_todays_url_and_ignores_a_project)
    seen = _wire(monkeypatch, [_Resp(200, [_OK])])
    _stream(_ctx(model="publishers/google/models/" + FLASH, project="my-proj-1"))
    assert seen[0][0] == LOCATED.format(p="my-proj-1", m=FLASH) + ":streamGenerateContent"
    seen = _wire(monkeypatch, [_Resp(200, [_OK])])
    _stream(_ctx(model="publishers/google/models/" + FLASH, project=""))
    assert seen[0][0] == TODAY.format(m=FLASH) + ":streamGenerateContent"


def test_argon_with_no_project_raises_before_any_call(monkeypatch):
    from server.engine_rebuild import vertex_stream

    def _never(*_a, **_k):
        raise AssertionError("no HTTP client may be built")

    monkeypatch.setattr(vertex_stream.httpx, "AsyncClient", _never)
    with pytest.raises(TurnError) as caught:
        _stream(_ctx(project=""))
    assert caught.value.code == "vertex_project_needed"
    assert caught.value.retriable is False
    assert "Argon" in caught.value.message


def _google_body(code, status, message, reasons=()):
    return json.dumps({"error": {
        "code": code, "status": status, "message": message,
        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                     "reason": r} for r in reasons]}}).encode()


@pytest.mark.parametrize("status,gstatus,reason,retriable,words", [
    (429, "RESOURCE_EXHAUSTED", "", False, "Google is busy"),
    (503, "UNAVAILABLE", "", True, "temporary problem"),
    (403, "PERMISSION_DENIED", "", False, "refused access"),
    (404, "NOT_FOUND", "", False, "could not find"),
    (403, "PERMISSION_DENIED", "SERVICE_DISABLED", False, "switched off"),
    (403, "PERMISSION_DENIED", "BILLING_DISABLED", False, "billing is off"),
])
def test_http_errors_are_plain_words_naming_project_and_region(
        monkeypatch, status, gstatus, reason, retriable, words):
    raw = f"raw google words with {FAKE_KEY} inside"
    body = _google_body(status, gstatus, raw, (reason,) if reason else ())
    _wire(monkeypatch, [_Resp(status, body=body)])
    with pytest.raises(TurnError) as caught:
        _stream(_ctx())
    err = caught.value
    assert err.code == f"http_{status}"
    assert err.retriable is retriable
    assert words in err.message
    assert gstatus in err.message and (reason in err.message)
    if status not in (429, 503):
        assert "my-proj-1" in err.message and "global" in err.message
    assert "raw google words" not in err.message and FAKE_KEY not in err.message


def test_a_503_is_retried_by_the_engine_then_delivers(monkeypatch):
    from server.engine_rebuild import api_client
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    seen = _wire(monkeypatch, [
        _Resp(503, body=_google_body(503, "UNAVAILABLE", "busy")),
        _Resp(200, [_OK]),
    ])
    events = _run(_drain(api_client.stream_api_call(_ctx())))
    assert len(seen) == 2
    assert any(isinstance(e, TextDelta) and e.text == "hello" for e in events)
    assert not any(isinstance(e, TurnError) for e in events)


def test_a_429_is_not_retried_by_the_engine(monkeypatch):
    from server.engine_rebuild import api_client
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    seen = _wire(monkeypatch, [
        _Resp(429, body=_google_body(429, "RESOURCE_EXHAUSTED", "slow down")),
        _Resp(200, [_OK]),
    ])
    events = _run(_drain(api_client.stream_api_call(_ctx())))
    assert len(seen) == 1
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors and errors[-1].code == "http_429"


def test_a_dropped_connection_is_retriable(monkeypatch):
    _wire(monkeypatch, [httpx.ConnectError("boom")])
    with pytest.raises(TurnError) as caught:
        _stream(_ctx())
    assert caught.value.code == "vertex_http_error"
    assert caught.value.retriable is True
    assert "ConnectError" in caught.value.message


@pytest.mark.parametrize("frame,code,retriable", [
    ('data: {"error":{"code":503,"status":"UNAVAILABLE","message":"x"}}', "http_503", True),
    ('data: [{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","message":"x"}}]', "http_429", False),
    ('data: {"error":{"status":"INTERNAL","message":"x"}}', "stream_error", False),
    ('data: {"error":{"code":"500","message":"x"}}', "stream_error", False),
    ('data: [1, 2]', "vertex_bad_frame", False),
    ('data: "just a string"', "vertex_bad_frame", False),
    ('data: 42', "vertex_bad_frame", False),
])
def test_an_error_frame_on_a_200_stream_raises(monkeypatch, frame, code, retriable):
    _wire(monkeypatch, [_Resp(200, [_OK, frame])])
    with pytest.raises(TurnError) as caught:
        _stream(_ctx())
    assert caught.value.code == code
    assert caught.value.retriable is retriable


def test_odd_candidates_are_skipped_not_fatal(monkeypatch):
    _wire(monkeypatch, [_Resp(200, [
        'data: {"candidates":["junk", 3, null]}', "data: [DONE]", "", "event: x", _OK])])
    events = _stream(_ctx())
    assert any(isinstance(e, TextDelta) and e.text == "hello" for e in events)


def test_the_bridge_prints_nothing():
    src = (REPO / "server/engine_rebuild/vertex_stream.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "print"]
    assert calls == []


def test_missing_key_is_refused_first():
    with pytest.raises(TurnError) as caught:
        _stream(_ctx(key=""))
    assert caught.value.code == "missing_api_key"


# ===========================================================================
# 5. The HTTP classifier (gemini_client_errors.google_http_error)
# ===========================================================================

def test_classifier_keeps_googles_reason_codes():
    v = google_http_error(403, _google_body(403, "PERMISSION_DENIED", "x",
                                            ("SERVICE_DISABLED",)),
                          project="my-proj-1", location="global", model="Gemini 4 Argon")
    assert v.reasons == ("PERMISSION_DENIED", "SERVICE_DISABLED")
    assert "PERMISSION_DENIED SERVICE_DISABLED" in v.message


def test_classifier_zero_limit_is_not_a_wait():
    body = _google_body(429, "RESOURCE_EXHAUSTED",
                        "Quota exceeded for metric x, limit: 0")
    v = google_http_error(429, body, project="my-proj-1", location="global",
                          model="Gemini 4 Argon")
    assert "limit: 0" in v.message and "Waiting will not help" in v.message
    assert v.retriable is False
    v5 = google_http_error(429, _google_body(429, "RESOURCE_EXHAUSTED", "limit: 05"))
    assert "Google is busy" in v5.message


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b"[1, 2]", b'{"error": "x"}',
                                  b'{"error": {"details": [1, "x", {"reason": 5}]}}',
                                  "ÿþ", None, 12, b"[" * 5000])
def test_classifier_never_fails_on_an_odd_body(body):
    v = google_http_error(400, body)
    assert v.code == "http_400" and v.retriable is False
    assert v.message.startswith("Google refused the request (HTTP 400")


def test_classifier_402_and_billing_429_read_as_billing():
    assert "billing is off" in google_http_error(402, b"").message
    v = google_http_error(429, _google_body(429, "RESOURCE_EXHAUSTED",
                                            "billing account is not active"))
    assert "billing is off" in v.message


def test_classifier_404_without_a_project_points_at_the_region():
    v = google_http_error(404, _google_body(
        404, "NOT_FOUND", "Publisher Model ... was not found in location us-central1"))
    # vertexglobal G3, the LA 2026-11-17: the words name the one fix
    assert "default region" in v.message and "Google Cloud project" in v.message
    assert "global region" in v.message
    plain = google_http_error(404, _google_body(404, "NOT_FOUND", "no such model"))
    assert "discontinued" in plain.message


def test_classifier_scrubs_keys_and_caps_googles_words():
    v = google_http_error(400, _google_body(400, "INVALID_ARGUMENT",
                                            f"bad key {FAKE_KEY} " + "w " * 500))
    assert FAKE_KEY not in v.message and "[key removed]" in v.message
    assert len(v.message) < 420


@pytest.mark.parametrize("status", [500, 502, 503])
def test_classifier_only_5xx_are_retriable(status):
    assert google_http_error(status, b"").retriable is True
    for other in (400, 401, 403, 404, 408, 409, 429, 501, 504, 0):
        assert google_http_error(other, b"").retriable is False, other


@pytest.fixture
def loop_guard(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "tools" / "cc-relay"))
    before = set(sys.modules)
    from lib import api_run_guard
    yield api_run_guard
    for name in set(sys.modules) - before:
        if name == "lib" or name.startswith("lib."):
            sys.modules.pop(name, None)


class _State:
    def __init__(self):
        self.stopped = None

    def stop(self, why):
        self.stopped = why


@pytest.mark.parametrize("status,gstatus,reason,expect", [
    (403, "PERMISSION_DENIED", "SERVICE_DISABLED", "switched off"),
    (403, "PERMISSION_DENIED", "BILLING_DISABLED", "billing is disabled"),
    (429, "RESOURCE_EXHAUSTED", "", "rate"),        # a rate limit: the loop waits, rotates
    # argonglobal slice L: a refused key is dead for the run and the loop
    # rotates; the run stops ("refused the key") only when no live key is
    # left (tools/cc-relay/tests/argonglobal_l.py proves that end).
    (401, "UNAUTHENTICATED", "", "key"),
    (403, "PERMISSION_DENIED", "", "key"),
])
def test_the_loop_guard_sorts_the_new_messages_as_before(
        loop_guard, status, gstatus, reason, expect):
    v = google_http_error(status, _google_body(status, gstatus, "x",
                                               (reason,) if reason else ()),
                          project="my-proj-1", location="global")
    state = _State()
    kind = loop_guard._classify_error(state, v.code, v.message)
    if expect in ("rate", "key"):
        assert kind == expect and state.stopped is None
        assert loop_guard.key_refused("%s %s" % (v.code, v.message)) == (
            expect == "key")
    else:
        assert kind is None and state.stopped and expect in state.stopped


# ===========================================================================
# 6. The parser: fault 12 and the project that travels with its key
# ===========================================================================

def _parse(monkeypatch, record, data=None):
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda _d: dict(record))
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda _m, *_a: False)
    body = {"message": "hi"}
    body.update(data or {})
    return parser_mod.parse_stream_request(body)


@pytest.mark.parametrize("model", [ARGON, ARGON_VERTEX, FLASH,
                                   "publishers/google/models/" + FLASH])
def test_a_vertex_record_always_runs_on_vertex(monkeypatch, model):
    config, _key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": model, "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    assert err is None
    assert config.model_config.provider is Provider.VERTEX


def test_a_google_record_keeps_ai_studio(monkeypatch):
    config, _key, err = _parse(monkeypatch, {
        "provider": "google", "model": FLASH, "api_key": "rec-key"})
    assert err is None and config.model_config.provider is Provider.GOOGLE
    assert config.vertex_project == ""


def test_a_send_on_the_records_key_takes_the_records_project(monkeypatch):
    config, key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": ARGON, "api_key": "rec-key",
        "vertex_project": " Rec-Proj-1 "})
    assert err is None and key == "rec-key"
    assert config.vertex_project == "rec-proj-1"
    assert config.model_config.vertex_location == "global"


def test_a_request_with_its_own_key_takes_only_its_own_project(monkeypatch):
    record = {"provider": "vertex", "model": ARGON, "api_key": "rec-key",
              "vertex_project": "rec-proj-1"}
    config, key, err = _parse(monkeypatch, record,
                              {"api_key": "req-key", "vertex_project": "req-proj-1"})
    assert err is None and key == "req-key" and config.vertex_project == "req-proj-1"
    config, key, err = _parse(monkeypatch, record, {"api_key": "req-key"})
    assert err is None and config.vertex_project == ""  # never the record's


def test_a_project_given_without_a_key_is_not_paired_with_the_records_key(monkeypatch):
    record = {"provider": "vertex", "model": ARGON, "api_key": "rec-key",
              "vertex_project": "rec-proj-1"}
    config, _key, err = _parse(monkeypatch, record, {"vertex_project": "other-proj"})
    assert err is None and config.vertex_project == "rec-proj-1"


def test_every_vertex_model_carries_its_project(monkeypatch):
    # vertexglobal G5, the LA 2026-11-17 (was test_only_a_located_model_carries_a_project):
    # a Vertex send carries its key's project for every model; a bad saved
    # value is the same plain 400 Argon has
    config, _key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": FLASH, "api_key": "rec-key",
        "vertex_project": " Rec-Proj-1 "})
    assert err is None and config.vertex_project == "rec-proj-1"
    _c, _key, err = _parse(monkeypatch, {
        "provider": "vertex", "model": FLASH, "api_key": "rec-key",
        "vertex_project": "123456789012"})
    assert err["error"] == "vertex_project_number" and err["field"] == "vertex_project"


@pytest.mark.parametrize("bad,code", [("123456789012", "vertex_project_number"),
                                      ("a/b-proj", "vertex_project_invalid")])
def test_a_bad_project_is_a_plain_400(monkeypatch, bad, code):
    _c, _k, err = _parse(monkeypatch, {
        "provider": "vertex", "model": ARGON, "api_key": "rec-key",
        "vertex_project": bad})
    assert err["error"] == code and err["field"] == "vertex_project"
    _c, _k, err = _parse(monkeypatch, {"provider": "vertex", "model": ARGON,
                                       "api_key": "rec-key"},
                         {"api_key": "req-key", "vertex_project": bad})
    assert err["error"] == code


def test_a_google_record_with_a_vertex_address_is_told_to_re_add(monkeypatch):
    _c, _k, err = _parse(monkeypatch, {
        "provider": "google", "model": ARGON_VERTEX, "api_key": "rec-key",
        "base_url": "https://aiplatform.googleapis.com/v1"})
    assert err["error"] == "vertex_agent_needed"
    assert "Re-add this agent" in err["message"] and "global" in err["message"]
    config, _k, err = _parse(monkeypatch, {
        "provider": "google", "model": "publishers/google/models/" + FLASH,
        "api_key": "rec-key", "base_url": "https://aiplatform.googleapis.com/v1"})
    assert err is None and config.vertex_project == ""


def test_another_providers_record_never_carries_a_project(monkeypatch):
    config, _k, err = _parse(monkeypatch, {
        "provider": "anthropic", "model": "claude-opus-5-5", "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    assert err is None and config.vertex_project == ""


def test_a_saved_override_does_not_move_the_location(monkeypatch):
    config, _k, err = _parse(monkeypatch, {
        "provider": "vertex", "model": ARGON, "api_key": "rec-key",
        "vertex_project": "rec-proj-1",
        "capability_overrides": {"vertex_location": "us-central1"}})
    assert err is None and config.model_config.vertex_location == "global"


def test_the_loop_threads_the_project_to_the_turn():
    from server.engine_rebuild.agent_loop import AgentLoopConfig, _build_turn_context
    fields = {f.name: f.default for f in dataclasses.fields(AgentLoopConfig)}
    assert fields["vertex_project"] == ""
    import inspect
    assert "vertex_project=config.vertex_project" in inspect.getsource(_build_turn_context)


# ===========================================================================
# 7. Tools: grounding, the delegate, the ToolContext fields
# ===========================================================================

def test_vertex_tool_fields_pair_each_project_with_its_key():
    from server.engine_rebuild.web_search_delegate import ResolvedDelegate
    from server.routes.stream_tool_keys import vertex_tool_fields
    config = type("C", (), {"vertex_project": "turn-proj",
                            "model_config": get_model_config(ARGON)})()
    config.model_config = dataclasses.replace(config.model_config, provider=Provider.VERTEX)
    delegate = ResolvedDelegate("d", ARGON, "d-key", "D", "del-proj", True)
    assert vertex_tool_fields(config, delegate, False) == {
        "vertex_project": "turn-proj", "vertex_route": True,
        "web_search_delegate_vertex_project": "del-proj",
        "web_search_delegate_vertex_route": True}
    # a capable active model never takes the delegate's project
    assert vertex_tool_fields(config, delegate, True)["web_search_delegate_vertex_project"] == ""
    assert vertex_tool_fields(config, None, False)["web_search_delegate_vertex_route"] is False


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


def _ground(monkeypatch, **ctx_fields):
    from server.engine_rebuild.providers import gemini_grounding as gg
    seen: list = []
    monkeypatch.setattr(gg, "_http_client_factory", lambda: _GClient(seen))
    fields = {"model": ARGON, "agent_id": "a", "api_key": "k-test",
              "vertex_project": "", "vertex_route": False}
    fields.update(ctx_fields)
    ctx = type("Ctx", (), fields)()
    return gg, gg.gemini_grounding_handler("q", ctx), seen


def test_grounding_on_a_vertex_agent_uses_the_located_url(monkeypatch):
    _gg, result, seen = _ground(monkeypatch, vertex_route=True, vertex_project="my-proj-1")
    assert seen == [LOCATED.format(p="my-proj-1", m=ARGON) + ":generateContent"]
    assert result.answer == "ok"


def test_grounding_on_a_vertex_agent_with_a_bare_flash_id_goes_to_vertex(monkeypatch):
    _gg, _r, seen = _ground(monkeypatch, model="gemini-3.5-flash", vertex_route=True,
                            vertex_project="my-proj-1")
    # vertexglobal G1, the LA 2026-11-17: with a project, the global region
    assert seen == [LOCATED.format(p="my-proj-1", m="gemini-3.5-flash") + ":generateContent"]


def test_grounding_with_no_project_refuses_plainly(monkeypatch):
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    with pytest.raises(WebSearchProviderError) as caught:
        _ground(monkeypatch, vertex_route=True)
    assert "Google Cloud project" in str(caught.value)


def test_grounding_on_an_environment_key_takes_no_project(monkeypatch):
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    with pytest.raises(WebSearchProviderError):
        _ground(monkeypatch, api_key=None, vertex_route=True, vertex_project="my-proj-1")


def test_grounding_on_ai_studio_is_unchanged(monkeypatch):
    _gg, _r, seen = _ground(monkeypatch, vertex_project="my-proj-1")
    assert seen[0].startswith("https://generativelanguage.googleapis.com/")


def _delegate_world(tmp_path, record):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "config.json").write_text(
        json.dumps({"web_search": {"delegate_agent_id": "del"}}), encoding="utf-8")
    manager = type("M", (), {"get_agent": lambda self, aid: record if aid == "del" else None})()
    return str(relay), manager


@pytest.mark.parametrize("saved,want", [(" Del-Proj-1 ", "del-proj-1"), ("", ""),
                                        ("123456789012", ""), (None, "")])
def test_the_delegate_carries_its_own_project(tmp_path, saved, want):
    from server.engine_rebuild.web_search_delegate import resolve_web_search_delegate
    record = {"provider": "vertex", "model": ARGON, "api_key": "d-key", "name": "D"}
    if saved is not None:
        record["vertex_project"] = saved
    delegate = resolve_web_search_delegate(*_delegate_world(tmp_path, record))
    assert delegate is not None
    assert (delegate.vertex_project, delegate.vertex_route) == (want, True)


def test_a_google_delegate_has_no_vertex_route(tmp_path):
    from server.engine_rebuild.web_search_delegate import resolve_web_search_delegate
    record = {"provider": "google", "model": ARGON, "api_key": "d-key",
              "vertex_project": "del-proj-1"}
    delegate = resolve_web_search_delegate(*_delegate_world(tmp_path, record))
    assert delegate.vertex_route is False


def test_delegated_search_swaps_project_and_route_with_the_key(monkeypatch):
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tools import delegate_search as ds
    from server.engine_rebuild.tools.web_search import WebSearchProviderError, WebSearchTool
    seen = {}

    def _fake(query, ctx_prime):
        seen["ctx"] = ctx_prime
        raise WebSearchProviderError("stop here")

    monkeypatch.setattr(ds, "delegate_search", _fake)
    ctx = ToolContext(session_id="s", agent_id="a", working_dir=".",
                      api_key="turn-key", model="deepseek-chat",
                      vertex_project="turn-proj", vertex_route=False,
                      web_search_delegate_model=ARGON,
                      web_search_delegate_api_key="d-key",
                      web_search_delegate_vertex_project="del-proj-1",
                      web_search_delegate_vertex_route=True)
    result = WebSearchTool().execute({"query": "q"}, ctx)
    assert result.is_error
    prime = seen["ctx"]
    assert (prime.api_key, prime.vertex_project, prime.vertex_route) == \
        ("d-key", "del-proj-1", True)


# ===========================================================================
# 8. The reviewer, the probe, the free count check, the roster, the record
# ===========================================================================

def test_a_vertex_reviewer_record_runs_on_vertex_with_its_project():
    from server.engine_rebuild.confinement import a3_client
    record = {"provider": "vertex", "model": ARGON, "api_key": "r-key",
              "vertex_project": "Rev-Proj-1"}
    assert a3_client.reviewer_provider(record) is Provider.VERTEX
    manager = type("M", (), {"get_agent": lambda self, aid: record})()
    reviewer = a3_client.resolve_reviewer("", manager, "rev")
    assert reviewer.provider is Provider.VERTEX and reviewer.vertex_project == "rev-proj-1"
    assert a3_client._build_vertex_endpoint(reviewer.model, reviewer.vertex_project) == \
        LOCATED.format(p="rev-proj-1", m=ARGON) + ":generateContent"
    assert a3_client._build_vertex_endpoint("publishers/google/models/" + FLASH) == \
        TODAY.format(m=FLASH) + ":generateContent"
    record["vertex_project"] = "123456789012"
    assert a3_client.resolve_reviewer("", manager, "rev").vertex_project == ""
    assert a3_client.reviewer_provider({"provider": "google", "model": FLASH}) is Provider.GOOGLE


class _ProbeClient:
    def __init__(self, seen, vertex_status=200, ai_status=200):
        self._seen, self._v, self._a = seen, vertex_status, ai_status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def get(self, url, **_k):
        self._seen.append(("GET", url.split("?")[0]))
        return type("R", (), {"status_code": self._a})()

    async def post(self, url, **_k):
        self._seen.append(("POST", url))
        return type("R", (), {"status_code": self._v})()


def _probe(monkeypatch, model, project="", ai_status=200):
    from server.routes import agent_probe
    seen: list = []
    monkeypatch.setattr(agent_probe.httpx, "AsyncClient",
                        lambda *a, **k: _ProbeClient(seen, ai_status=ai_status))
    return _run(agent_probe.probe_endpoints("k-test", model, project=project)), seen


def test_the_probe_checks_argon_in_its_project(monkeypatch):
    result, seen = _probe(monkeypatch, ARGON, "my-proj-1")
    assert ("POST", LOCATED.format(p="my-proj-1", m=ARGON) + ":countTokens") in seen
    assert result["recommended"] == "vertex" and "vertex_project_needed" not in result


def test_the_probe_without_a_project_skips_vertex_and_says_why(monkeypatch):
    result, seen = _probe(monkeypatch, ARGON)
    assert [m for m, _u in seen] == ["GET"]
    assert result["vertex_project_needed"] is True
    assert "Google Cloud project" in result["vertex_note"]
    assert result["recommended"] == "ai_studio"
    result, _seen = _probe(monkeypatch, ARGON, ai_status=403)
    assert result["recommended"] == "none" and result["error"] == result["vertex_note"]


def test_the_probe_for_flash_is_unchanged(monkeypatch):
    # vertexglobal G1, the LA 2026-11-17: with a project, the global region
    result, seen = _probe(monkeypatch, FLASH, "my-proj-1")
    assert ("POST", LOCATED.format(p="my-proj-1", m=FLASH) + ":countTokens") in seen
    assert "vertex_project_needed" not in result
    result, seen = _probe(monkeypatch, FLASH)
    assert ("POST", TODAY.format(m=FLASH) + ":countTokens") in seen
    assert "vertex_project_needed" not in result


def _probe_handler(monkeypatch, body, source=None, old_signature=False):
    from server.routes import agent_probe
    from server.routes import shared_state
    out = {}

    async def _new_probe(api_key, model, project=""):
        out["call"] = (api_key, model, project)
        return {"ok": True}

    async def _old_probe(api_key, model):  # the pre-argonglobal signature (keywall's fake)
        out["call"] = (api_key, model)
        return {"ok": True}

    _fake_probe = _old_probe if old_signature else _new_probe

    monkeypatch.setattr(agent_probe, "read_json_body", lambda _h: body)
    monkeypatch.setattr(agent_probe, "send_json_error",
                        lambda _h, msg, status=400: out.update(error=(status, msg)))
    monkeypatch.setattr(agent_probe, "send_json_response",
                        lambda _h, payload, *a, **k: out.update(ok=payload))
    monkeypatch.setattr(agent_probe, "probe_endpoints", _fake_probe)
    manager = type("M", (), {"get_agent": lambda self, aid: source})()
    monkeypatch.setattr(shared_state.state, "relay_dir", "", raising=False)
    monkeypatch.setattr(shared_state.state, "get_agent_manager", lambda _rd=None: manager,
                        raising=False)
    agent_probe.handle_probe_key_post(object())
    return out


def test_the_probe_route_reads_and_checks_the_project(monkeypatch):
    out = _probe_handler(monkeypatch, {"api_key": "k", "model": ARGON,
                                       "vertex_project": " My-Proj-1"})
    assert out["call"] == ("k", ARGON, "my-proj-1")
    out = _probe_handler(monkeypatch, {"api_key": "k", "model": ARGON,
                                       "vertex_project": "123456789012"})
    assert out["error"][0] == 400 and "project ID" in out["error"][1]
    assert "call" not in out


def test_the_probe_on_a_saved_key_uses_that_keys_project(monkeypatch):
    source = {"api_key": "saved-key", "vertex_project": "saved-proj"}
    out = _probe_handler(monkeypatch, {"from_agent_id": "x", "model": ARGON}, source)
    assert out["call"] == ("saved-key", ARGON, "saved-proj")
    out = _probe_handler(monkeypatch, {"from_agent_id": "x", "model": ARGON,
                                       "vertex_project": "typed-proj"}, source)
    assert out["call"][2] == "typed-proj"
    source["vertex_project"] = "123456789012"
    out = _probe_handler(monkeypatch, {"from_agent_id": "x", "model": ARGON}, source)
    assert out["call"][2] == ""


class _CountClient:
    def __init__(self):
        self.urls = []

    async def post(self, url, **_k):
        self.urls.append(url)
        return type("R", (), {"status_code": 200})()


def test_the_free_count_check_follows_the_builder():
    from server.engine_rebuild.capabilities.adapters import google
    client = _CountClient()
    assert _run(google.count_tokens_probe(ARGON, "k", client=client)) is False
    assert client.urls == []  # no project: unverified, no call made
    assert _run(google.count_tokens_probe(ARGON_VERTEX, "k", client=client,
                                          project="my-proj-1")) is True
    assert _run(google.count_tokens_probe(FLASH, "k", client=client)) is True
    assert client.urls == [LOCATED.format(p="my-proj-1", m=ARGON) + ":countTokens",
                           TODAY.format(m=FLASH) + ":countTokens"]
    assert _run(google.count_tokens_probe(ARGON, "k", client=client,
                                          project="123456789012")) is False
    assert google._VERTEX_COUNT_TOKENS == TODAY.format(m=FLASH) + ":countTokens"


def test_verify_models_passes_the_project_to_every_probe(monkeypatch):
    from server.engine_rebuild.capabilities import vertex_verify
    from server.engine_rebuild.capabilities.adapters import google
    seen = []

    async def _probe(mid, key, client=None, **kw):
        seen.append(kw.get("project", "<absent>"))
        return True

    monkeypatch.setattr(google, "count_tokens_probe", _probe)
    _run(vertex_verify.verify_models("k", "vertex", project="my-proj-1"))
    assert seen and set(seen) == {"my-proj-1"}
    seen.clear()
    _run(vertex_verify.verify_models("k", "vertex"))
    assert seen and set(seen) == {"<absent>"}


def test_the_roster_listing_sends_each_keys_own_project():
    from server.engine_rebuild.capabilities import roster_listing
    calls = []

    async def _verify(key, project=None):
        calls.append((key, project))
        return {"models": []}

    records = [
        {"provider": "vertex", "model": ARGON, "api_key": "k1", "vertex_project": "proj-one"},
        {"provider": "vertex", "model": FLASH, "api_key": "k2"},
        {"provider": "vertex", "model": FLASH, "api_key": "k3",
         "vertex_project": "123456789012"},
    ]
    _run(roster_listing.list_live_models("vertex", records, adapters={}, verify=_verify))
    assert sorted(calls) == [("k1", "proj-one"), ("k2", None), ("k3", None)]


def test_the_verify_models_route_checks_the_project(monkeypatch):
    from server.engine_rebuild.capabilities import vertex_verify
    from server.routes import engine_rebuild_agent_capabilities as route
    out = {}

    async def _verify(api_key, provider, **kw):
        out["project"] = kw.get("project")
        return {"models": []}

    monkeypatch.setattr(vertex_verify, "verify_models", _verify)
    monkeypatch.setattr(route, "send_json_error",
                        lambda _h, msg, status=400: out.update(error=(status, msg)))
    monkeypatch.setattr(route, "send_json_response", lambda *_a, **_k: None)
    monkeypatch.setattr(route, "read_json_body", lambda _h: {
        "api_key": "k", "provider": "vertex", "vertex_project": "My-Proj-1"})
    route._post_verify_models(object())
    assert out["project"] == "my-proj-1"
    monkeypatch.setattr(route, "read_json_body", lambda _h: {
        "api_key": "k", "provider": "vertex", "vertex_project": "123456789012"})
    out.clear()
    route._post_verify_models(object())
    assert out["error"][0] == 400 and "project" not in out


def _mgr(tmp_path):
    from server.agent_manager import AgentManager
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


def test_the_agent_record_keeps_a_clean_project_and_refuses_a_number(tmp_path):
    mgr = _mgr(tmp_path)
    base = {"id": "v1", "name": "V1", "provider": "vertex", "model": ARGON,
            "api_key": "k"}
    ok, msg = mgr.add_agent({**base, "vertex_project": " My-Proj-1 "})
    assert ok, msg
    assert mgr.get_agent("v1")["vertex_project"] == "my-proj-1"
    ok, msg = mgr.update_agent("v1", {"vertex_project": "123456789012"})
    assert not ok and "project ID" in msg
    assert mgr.get_agent("v1")["vertex_project"] == "my-proj-1"
    ok, _m = mgr.update_agent("v1", {"vertex_project": "Other-Proj"})
    assert ok and mgr.get_agent("v1")["vertex_project"] == "other-proj"
    ok, _m = mgr.update_agent("v1", {"vertex_project": ""})
    assert ok and mgr.get_agent("v1")["vertex_project"] == ""
    ok, _m = mgr.update_agent("v1", {"name": "V1b"})
    assert ok and mgr.get_agent("v1")["vertex_project"] == ""
    ok, msg = mgr.add_agent({**base, "id": "v2", "name": "V2", "vertex_project": "a/b"})
    assert not ok and mgr.get_agent("v2") is None
    ok, _m = mgr.add_agent({**base, "id": "v3", "name": "V3"})
    assert ok and "vertex_project" not in mgr.get_agent("v3")


def test_the_location_cannot_be_overridden_per_agent(tmp_path):
    """Minor 10: the axis is Google's fact, so a saved override is refused on
    add and on update (and the builder never reads one anyway)."""
    from server.agent_record_validation import validate_capability_fields
    ok, msg = validate_capability_fields({"capability_overrides": {"vertex_location": ""}})
    assert not ok and "per agent" in msg
    assert validate_capability_fields({"capability_overrides": {"native_search": True}})[0]
    mgr = _mgr(tmp_path)
    base = {"id": "v1", "name": "V1", "provider": "vertex", "model": ARGON, "api_key": "k"}
    ok, _m = mgr.add_agent({**base, "capability_overrides": {"vertex_location": "us"}})
    assert not ok and mgr.get_agent("v1") is None
    assert mgr.add_agent(base)[0]
    ok, _m = mgr.update_agent("v1", {"capability_overrides": {"vertex_location": "us"}})
    assert not ok and mgr.get_agent("v1")["capability_overrides"] == {}


# ===========================================================================
# 9. One builder: no other shipping file spells the Vertex host
# ===========================================================================

_HOST = "aiplatform.googleapis.com"
# Literals that are not per-model call URLs (plan round 5, answer 7).
_ALLOWED = {
    "server/engine_rebuild/vertex_url.py": {"https://aiplatform.googleapis.com",
                                            # vertexpriority P7: the us / eu hosts
                                            "https://aiplatform.us.rep.googleapis.com",
                                            "https://aiplatform.eu.rep.googleapis.com"},
    "server/engine_rebuild/capabilities/adapters/google.py": {
        "https://aiplatform.googleapis.com/v1/publishers/google/models/"},
    "server/engine_rebuild/capabilities/detection.py": {
        "https://aiplatform.googleapis.com/v1/publishers/google/models/"
        "gemini-2.5-flash:countTokens"},
    "server/routes/agent_probe.py": {"https://aiplatform.googleapis.com/v1"},
}


# A ``:method`` suffix is how a per-model call URL ends; these sites build
# AI Studio (generativelanguage) URLs, not Vertex ones (review CQ 3).
# Each entry is the folded text (placeholders dropped).
_AI_STUDIO = "https://generativelanguage.googleapis.com/v1beta/models/"
_ALLOWED_METHODS = {
    "server/engine_rebuild/providers/gemini_grounding.py": {"/:generateContent"},
    "server/image_engine.py": {_AI_STUDIO + "{model}:generateContent"},
    "server/routes/external_ai_helpers.py": {_AI_STUDIO + ":streamGenerateContent?alt=sse&key="},
    "server/routes/external_ai_nonstream.py": {"/models/:generateContent"},
    # The frozen Stable engine (CLAUDE.md sec-16: read-only, retires at Sprint 13).
    "server/engine/llm_oneshot.py": {_AI_STUDIO + ":generateContent?key="},
    "server/engine/providers/gemini.py": {_AI_STUDIO + ":streamGenerateContent?alt=sse&key="},
    "server/engine/web_search_proxy.py": {_AI_STUDIO + ":streamGenerateContent?alt=sse&key="},
}
_METHOD_SUFFIXES = (":generateContent", ":streamGenerateContent", ":countTokens")
_BUILDER_PRIVATE = {"HOST", "_API", "_HOST_NAME"}


def _folded(node) -> str:
    """The constant text of a str literal, an f-string (placeholders dropped)
    or a ``+`` chain of those; ``""`` for anything else."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_folded(v) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _folded(node.left) + _folded(node.right)
    return ""


def _folded_nodes(node) -> set:
    """ids of the nodes ``_folded`` read under ``node`` (not ``node`` itself),
    so each is judged once, as part of the whole; a placeholder's own
    expression is not read by the fold and is still judged on its own."""
    used: set = set()
    if isinstance(node, ast.JoinedStr):
        for v in node.values:
            if isinstance(v, ast.Constant):
                used.add(id(v))
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        for side in (node.left, node.right):
            if isinstance(side, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                used.add(id(side))
                used |= _folded_nodes(side)
    return used


def _vertex_url_pieces(source: str) -> list[tuple[str, str]]:
    """Every piece of a hand-built Vertex URL: ``("host", text)`` for a
    string naming the host (whole, ``+``-joined or split around an f-string
    placeholder, any case), ``("method", text)`` for a ``:method`` suffix,
    ``("reuse", name)`` for the builder's own host constants used elsewhere.
    Docstrings and comments are prose and never count."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)  # an old escape elsewhere
        tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant):
                docstrings.add(id(body[0].value))
    aliases = {"vertex_url"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for name in node.names:
                if name.name.split(".")[-1] == "vertex_url":
                    aliases.add((name.asname or name.name).split(".")[-1])
    found: list[tuple[str, str]] = []
    inner = set()  # parts of a folded expression already judged as a whole
    for node in ast.walk(tree):
        if id(node) in docstrings or id(node) in inner:
            continue
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            text = _folded(node)
            if not text:
                continue
            inner.update(_folded_nodes(node))
            if "aiplatform" in text.lower():
                found.append(("host", text))
            elif any(s in text for s in _METHOD_SUFFIXES):
                found.append(("method", text))
        elif isinstance(node, ast.Attribute) and node.attr in _BUILDER_PRIVATE and (
                (isinstance(node.value, ast.Name) and node.value.id in aliases)
                or (isinstance(node.value, ast.Attribute) and node.value.attr == "vertex_url")):
            found.append(("reuse", f"vertex_url.{node.attr}"))
        elif isinstance(node, ast.ImportFrom) and (node.module or "").endswith("vertex_url"):
            found.extend(("reuse", f"vertex_url.{n.name}") for n in node.names
                         if n.name in _BUILDER_PRIVATE or n.name == "*")
    return found


def _host_literals(source: str) -> list[str]:
    return [text for kind, text in _vertex_url_pieces(source) if kind == "host"]


def test_the_guard_catches_a_host_literal_and_ignores_prose():
    bad = 'URL = "https://aiplatform.googleapis.com/v1/projects/x"\n'
    assert _host_literals(bad)
    assert _host_literals('def f(m):\n    return f"https://aiplatform.googleapis.com/{m}"\n')
    prose = ('"""aiplatform.googleapis.com in a docstring"""\n'
             "# aiplatform.googleapis.com in a comment\n"
             "def f():\n    \"\"\"aiplatform.googleapis.com\"\"\"\n    return 1\n")
    assert _vertex_url_pieces(prose) == []


@pytest.mark.parametrize("source,kind", [
    ('U = "https://aiplat" + "form.googleapis.com/v1/x"\n', "host"),          # concatenated
    ('U = "https://aiplatform." + "googleapis.com/v1/x"\n', "host"),
    ('def f(d):\n    return f"https://aiplatform{d}googleapis.com/v1"\n', "host"),  # split f-string
    ('def f(r):\n    return f"https://{r}-AIPLATFORM.googleapis.com"\n', "host"),   # regional, capitals
    ("from server.engine_rebuild import vertex_url\n"
     'def f(m):\n    return f"{vertex_url.HOST}/v1/publishers/google/models/{m}"\n', "reuse"),
    ("from server.engine_rebuild import vertex_url as vu\nU = vu._API\n", "reuse"),
    ("from server.engine_rebuild.vertex_url import HOST\n", "reuse"),
    ("import server.engine_rebuild.vertex_url\nU = server.engine_rebuild.vertex_url.HOST\n", "reuse"),
    ('def f(base, m):\n    return f"{base}/{m}:streamGenerateContent"\n', "method"),
    ('def f(base, m):\n    return base + "/" + m + ":" + "countTokens"\n', "method"),
])
def test_the_guard_catches_every_way_to_hand_build_the_url(source, kind):
    assert kind in [k for k, _t in _vertex_url_pieces(source)], source


def test_the_guard_lets_the_builders_public_helpers_through():
    ok = ("from server.engine_rebuild import vertex_url\n"
          "from server.engine_rebuild.vertex_url import clean_project, VertexRouteError\n"
          'def f(m, p):\n    return vertex_url.method_url(m, "generateContent", project=p)\n'
          "P = vertex_url.MODEL_PREFIX\n")
    assert _vertex_url_pieces(ok) == []


def test_no_shipping_file_builds_its_own_vertex_url():
    offenders = []
    for path in sorted((REPO / "server").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        for kind, text in _vertex_url_pieces(path.read_text(encoding="utf-8")):
            allowed = _ALLOWED_METHODS if kind == "method" else _ALLOWED
            if rel == "server/engine_rebuild/vertex_url.py" and kind == "reuse":
                continue
            if text not in allowed.get(rel, set()):
                offenders.append((rel, kind, text))
    assert offenders == []


# ===========================================================================
# 10. Review fixes (2026-10-27): CQ 2-5, spec 1-4 and 6
# ===========================================================================

_US_CENTRAL_404 = ("Publisher Model `projects/1/locations/us-central1/publishers/"
                   "google/models/x` was not found")


@pytest.mark.parametrize("body", [
    b'{"error": {"details": 5}}',                       # details not a list (CQ 2)
    b'{"error": {"details": true}}',
    b'{"error": {"details": "RESOURCE_EXHAUSTED"}}',
    b'{"error": {"details": {"reason": "X"}}}',
    b'{"error": {"details": [null, 1, [], {"reason": {"x": 1}}, {"reason": ["Y"]}]}}',
    b'{"error": {"status": ["A"], "message": {"m": 1}, "code": []}}',
    b'{"error": {"status": 5, "details": [{"reason": 7}]}}',
    b"<html><body><h1>502 Bad Gateway</h1></body></html>",
    b"   ",
    ("[" * 100000 + "]" * 100000).encode(),             # nested past Python's limit
    json.dumps({"error": {"message": "w " * 1_000_000}}).encode(),   # 2 MB
    json.dumps({"error": {"details": [{"reason": "R"}] * 10000}}).encode(),
], ids=lambda b: f"{len(b)}B-{b[:24]!r}")
def test_the_formatter_never_raises_on_any_body_shape(body):
    v = google_http_error(400, body)
    assert v.code == "http_400" and v.retriable is False
    assert v.message.startswith("Google refused the request (HTTP 400")
    assert len(v.message) < 900


@pytest.mark.parametrize("status", ["abc", None, True, 10 ** 30, -1, 3.5, b"404"])
def test_the_formatter_never_raises_on_an_odd_status(status):
    v = google_http_error(status, b'{"error": {"details": 5}}')
    assert v.retriable is False and isinstance(v.message, str)


def test_long_and_key_shaped_reason_strings_are_dropped_not_echoed():
    long = google_http_error(400, json.dumps({"error": {"status": "A" * 200_000}}))
    assert len(long.message) < 200 and long.reasons == ()
    keyed = google_http_error(400, json.dumps({"error": {
        "status": FAKE_KEY, "details": [{"reason": FAKE_KEY.lower()},
                                        {"reason": "sk-" + "a" * 20}]}}))
    assert keyed.reasons == ()
    assert FAKE_KEY.upper() not in keyed.message and FAKE_KEY not in keyed.message
    assert "AIZA" not in keyed.message
    # the harmless neighbour: a real reason code in lower case is kept, upper-cased
    kept = google_http_error(429, json.dumps({"error": {
        "status": " resource_exhausted ", "details": [{"reason": "RATE_LIMIT_EXCEEDED"}]}}))
    assert kept.reasons == ("RESOURCE_EXHAUSTED", "RATE_LIMIT_EXCEEDED")


def test_a_key_in_googles_words_is_scrubbed_whole_even_past_the_cap():
    text = " " * 5000 + FAKE_KEY + " tail"
    v = google_http_error(400, json.dumps({"error": {"message": text}}))
    assert "AIzaSy" not in v.message and "[key removed]" in v.message


def test_an_odd_body_through_the_bridge_ends_the_turn_in_plain_words(monkeypatch):
    from server.engine_rebuild import api_client
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    _wire(monkeypatch, [_Resp(400, body=b'{"error": {"details": 5}}')])
    events = _run(_drain(api_client.stream_api_call(_ctx())))
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors and errors[-1].code == "http_400"
    assert "Google refused the request" in errors[-1].message


# -- spec 4: an unlocated model, a project already set ------------------------

def test_the_us_central1_404_with_a_project_set_names_the_region_not_the_setting():
    # vertexglobal G3, the LA 2026-11-17: the "project was not used" words are
    # gone; with a project set (a us-central1-default row) the 404 never asks
    # for the project the person already has
    body = _google_body(404, "NOT_FOUND", _US_CENTRAL_404)
    set_ = google_http_error(404, body, project_set=True)
    assert "Add your Google Cloud project" not in set_.message
    assert "was not used" not in set_.message
    unset = google_http_error(404, body)
    assert "Add your Google Cloud project to this agent's key in Settings" in unset.message


@pytest.mark.parametrize("project,asks", [("my-proj-1", False), ("", True)])
def test_the_bridge_tells_the_two_404_cases_apart(monkeypatch, project, asks):
    seen = _wire(monkeypatch, [_Resp(404, body=_google_body(404, "NOT_FOUND", _US_CENTRAL_404))])
    with pytest.raises(TurnError) as caught:
        # a row-less id (gemini-5-argon now inherits Argon's global row as
        # its successor, so it no longer stands for "unlocated" here)
        _stream(_ctx(model="publishers/google/models/gemini-9-unknown", project=project))
    assert ("Add your Google Cloud project" in caught.value.message) is asks
    # vertexglobal G1, the LA 2026-11-17: with a project the call went global
    assert ("/locations/global/" in seen[0][0]) is not asks


# -- spec 1 + CQ 4: the reviewer call carries its project ---------------------

class _A3Client:
    def __init__(self, seen, status, text):
        self._seen, self._status, self._text = seen, status, text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def post(self, url, headers=None, json=None):
        self._seen.append(url)
        resp = type("R", (), {})()
        resp.status_code, resp.text = self._status, self._text
        resp.json = lambda: {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        return resp


def _review(monkeypatch, project, status=200, text=""):
    from server.engine_rebuild.confinement import a3_client
    seen: list = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _A3Client(seen, status, text))
    reviewer = a3_client.ResolvedReviewer("rev", ARGON, "r-key", Provider.VERTEX, "",
                                          "Rev", vertex_project=project)
    return seen, _run(a3_client._default_transport(reviewer, "system", "payload"))


def test_the_reviewer_call_posts_to_its_records_project(monkeypatch):
    seen, text = _review(monkeypatch, "rev-proj-1")
    assert seen == [LOCATED.format(p="rev-proj-1", m=ARGON) + ":generateContent"]
    assert text == "{}"


def test_the_reviewer_with_no_project_is_refused_before_any_call(monkeypatch):
    with pytest.raises(vertex_url.VertexRouteError):
        seen, _t = _review(monkeypatch, "")


def test_a_reviewer_error_is_plain_words_naming_its_project(monkeypatch):
    raw = json.dumps({"error": {"code": 403, "status": "PERMISSION_DENIED",
                                "message": f"denied {FAKE_KEY}"}})
    with pytest.raises(RuntimeError) as caught:
        _review(monkeypatch, "rev-proj-1", status=403, text=raw)
    msg = str(caught.value)
    assert "rev-proj-1" in msg and "global" in msg and "PERMISSION_DENIED" in msg
    assert FAKE_KEY not in msg and "denied" not in msg


def test_web_search_errors_on_vertex_name_the_project(monkeypatch):
    from server.engine_rebuild.providers import gemini_grounding as gg
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    class _Err(_GClient):
        def post(self, url, headers=None, json=None):
            self._seen.append(url)
            resp = type("R", (), {})()
            resp.status_code = 404
            resp.text = _google_body(404, "NOT_FOUND", f"nope {FAKE_KEY}").decode()
            return resp

    monkeypatch.setattr(gg, "_http_client_factory", lambda: _Err([]))
    ctx = type("Ctx", (), {"model": ARGON, "agent_id": "a", "api_key": "k-test",
                           "vertex_project": "my-proj-1", "vertex_route": True})()
    with pytest.raises(WebSearchProviderError) as caught:
        gg.gemini_grounding_handler("q", ctx)
    msg = str(caught.value)
    assert "my-proj-1" in msg and "global" in msg and "NOT_FOUND" in msg
    assert FAKE_KEY not in msg


# -- spec 2: the route puts the turn's Vertex fields on the ToolContext -------

def _route_tool_ctx(monkeypatch, tmp_path, record):
    import server.routes.stream_request_parser as parser_mod
    from server.routes import engine_rebuild_stream as route

    class _Stop(BaseException):
        pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(route.state, "relay_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda _d: dict(record))
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda _m, *_a: False)
    monkeypatch.setattr(route, "_resolve_agent_config", lambda _d: dict(record))
    monkeypatch.setattr(route, "_resolve_handoff_context", lambda *_a: (None, None, None))
    monkeypatch.setattr(route, "_resolve_web_search_delegate", lambda *_a: (None, True))
    monkeypatch.setattr(route, "ToolResultStorage", lambda **_k: None)
    seen: dict = {}

    def _capture(**kwargs):
        seen.update(kwargs)
        raise _Stop

    monkeypatch.setattr(route, "ToolContext", _capture)
    with pytest.raises(_Stop):
        route._stream(None, {"message": "hi", "agent_id": "a1", "auto_approve": True})
    return seen


def test_the_route_gives_web_search_the_turns_project_and_route(monkeypatch, tmp_path):
    seen = _route_tool_ctx(monkeypatch, tmp_path, {
        "provider": "vertex", "model": ARGON, "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    assert seen["api_key"] == "rec-key"
    assert (seen["vertex_project"], seen["vertex_route"]) == ("rec-proj-1", True)


def test_the_route_gives_a_bare_flash_vertex_turn_the_vertex_route(monkeypatch, tmp_path):
    seen = _route_tool_ctx(monkeypatch, tmp_path, {
        "provider": "vertex", "model": "gemini-3.5-flash", "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    # vertexglobal G5, the LA 2026-11-17: the turn's project rides along
    assert (seen["vertex_project"], seen["vertex_route"]) == ("rec-proj-1", True)


def test_the_route_gives_an_ai_studio_turn_no_project(monkeypatch, tmp_path):
    seen = _route_tool_ctx(monkeypatch, tmp_path, {
        "provider": "google", "model": FLASH, "api_key": "rec-key",
        "vertex_project": "rec-proj-1"})
    assert (seen["vertex_project"], seen["vertex_route"]) == ("", False)


# -- spec 3: a probe with no project is called exactly as before --------------

def test_the_probe_route_sends_no_project_argument_when_there_is_none(monkeypatch):
    out = _probe_handler(monkeypatch, {"api_key": "k", "model": "m1"}, old_signature=True)
    assert out["call"] == ("k", "m1") and "error" not in out
    out = _probe_handler(monkeypatch, {"api_key": "k", "model": ARGON,
                                       "vertex_project": "my-proj-1"})
    assert out["call"] == ("k", ARGON, "my-proj-1")


# -- spec 6: a hand-saved regional Vertex host ---------------------------------

@pytest.mark.parametrize("base,want", [
    ("https://us-central1-aiplatform.googleapis.com/v1", True),
    ("https://US-Central1-AIPlatform.GoogleAPIs.com/v1", True),
    ("https://europe-west4-aiplatform.googleapis.com", True),
    ("https://aiplatform.googleapis.com./v1", True),
    ("https://evil.us-aiplatform.googleapis.com/v1", False),
    ("https://notaiplatform.googleapis.com/v1", False),
    ("https://us-central1-aiplatform.googleapis.com.evil.test/v1", False),
    ("https://-aiplatform.googleapis.com/v1", False),
])
def test_a_regional_vertex_host_counts_as_a_vertex_address(base, want):
    assert vertex_url.is_vertex_address(base) is want


def test_a_google_record_on_a_regional_host_is_told_to_re_add(monkeypatch):
    _c, _k, err = _parse(monkeypatch, {
        "provider": "google", "model": ARGON_VERTEX, "api_key": "rec-key",
        "base_url": "https://US-Central1-aiplatform.googleapis.com/v1"})
    assert err["error"] == "vertex_agent_needed" and "Re-add this agent" in err["message"]


# -- CQ 5: one key-shape list, the union of the three it replaced -------------

# The three lists as they stood before the merge (data, not shipping code).
_OLD_KEY_LISTS = {
    "key_check": r"(sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|xai-[A-Za-z0-9]{12,})",
    "audit_log": (r"(sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{20,}|xai-[A-Za-z0-9_-]{16,}"
                  r"|ghp_[A-Za-z0-9_]{20,}|hf_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})"),
    "gemini_client_errors": r"AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-.]{20,}",
}
_KEY_SAMPLES = [
    "sk-" + "a" * 12, "sk-ant-" + "B_-" * 6, "sk-" + "a" * 16,
    "AIza" + "b" * 20, "AIzaSy" + "Q-_" * 11,
    "xai-" + "c" * 12, "xai-" + "c_-" * 6,
    "ghp_" + "d" * 20, "hf_" + "e" * 20, "AKIA" + "F" * 16,
    "AQ." + "Ab.-_" * 4,
]


def test_every_sample_is_a_shape_one_of_the_old_lists_caught():
    for sample in _KEY_SAMPLES:
        assert any(re.fullmatch(p, sample) for p in _OLD_KEY_LISTS.values()), sample
    # and every old list's own shapes are sampled
    for name, pattern in _OLD_KEY_LISTS.items():
        heads = {h.split("[")[0].lstrip("(|").replace("\\", "")
                 for h in pattern.split("|")}
        assert all(any(s.startswith(h) for s in _KEY_SAMPLES) for h in heads), name


@pytest.mark.parametrize("sample", _KEY_SAMPLES)
def test_the_one_list_still_catches_every_old_shape(sample):
    from server.engine_rebuild.key_shapes import KEY_SHAPES
    assert KEY_SHAPES.fullmatch(sample), sample
    text = f"x {sample} y"
    new = " ".join(m.group(0) for m in KEY_SHAPES.finditer(text))
    for name, pattern in _OLD_KEY_LISTS.items():
        for old in re.finditer(pattern, text):
            assert old.group(0) in new, name


@pytest.mark.parametrize("sample", _KEY_SAMPLES)
def test_every_scrubber_removes_every_shape(sample):
    from server.engine_rebuild.capabilities.key_check import scrub
    from server.engine_rebuild.confinement.audit_log import _scrub
    assert sample not in scrub(f"key {sample} end", "")
    assert sample not in _scrub(f"key {sample} end")
    words = google_http_error(400, json.dumps({"error": {"message": f"key {sample} end"}})).message
    assert sample not in words and "key" in words


def _key_patterns(source: str) -> list[str]:
    tree = ast.parse(source)
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and re.search(r"(AIza|sk-|xai-|ghp_|hf_|AKIA|AQ\\\.)\[", n.value)]


def test_the_key_list_guard_catches_a_private_list():
    assert _key_patterns('P = re.compile(r"AIza[0-9A-Za-z_-]{20,}")\n')
    assert _key_patterns('P = r"(sk-[A-Za-z0-9]{8,})"\n')
    assert _key_patterns('P = r"AQ\\.[0-9a-z]{20,}"\n')
    assert _key_patterns('HINT = "use an AI Studio (AIza...) key"\n') == []


def test_no_other_shipping_file_keeps_its_own_key_list():
    offenders = []
    for root in ("server/engine_rebuild", "server/routes"):
        for path in sorted((REPO / root).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if rel == "server/engine_rebuild/key_shapes.py":
                continue
            offenders += [(rel, p) for p in _key_patterns(path.read_text(encoding="utf-8"))]
    assert offenders == []
