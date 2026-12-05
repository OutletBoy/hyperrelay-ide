"""reasonday-d2 -- the old external-AI routes choose a request's shape from
the profile and the route, never from pieces of the model's name.

Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-d2-external-ai-request-shape-reads-the-profile.md
(part of 2026-11-17-reasonday-every-model-gets-its-reasoning-level-the-day-it-ships.md, rule A4).

The ORACLE is the old name code, copied below as it stood on master 62d511069
(``_old_*``). Every manifest row of openai, google and deepseek is run through
the new shape and the old code; where they differ, the row is in a NAMED
change set with its reason, and the test asserts the difference set is
exactly that set -- so a row that drifts later fails here by name.

The PERMANENT ENFORCER (LESSONS 321) is
``test_no_capability_entry_decides_reasoning_by_name``: no ``class:
capability`` entry of ``tests/anymodel_name_checks_allowed.json`` may give a
reason about reasoning, effort, thinking or a request's thinking shape -- nor,
since reasonday-d3, one that shows, hides or fills an on-screen control by name.
"""
from __future__ import annotations

import inspect
import json
import logging
import re
from pathlib import Path

import pytest

from server.engine_rebuild import request_shape
from server.engine_rebuild.capabilities import resolver
from server.engine_rebuild.capabilities.manifest import load_manifest

_ROOT = Path(__file__).resolve().parents[1]
_ALLOWED = _ROOT / "tests" / "anymodel_name_checks_allowed.json"


@pytest.fixture(autouse=True)
def _quiet_floor_notices():
    """The resolver logs one line per unknown model; not under test here."""
    logging.disable(logging.INFO)
    yield
    logging.disable(logging.NOTSET)


# ===========================================================================
# The oracle: the old name code, copied verbatim from master 62d511069
# ===========================================================================

def _old_nonstream_wire(model):
    """server/routes/external_ai_nonstream.py (x3: build, read, tool re-call)."""
    if model.startswith('gpt-5') or model.startswith('gpt-4.1') or model.startswith('o3') or model.startswith('o4'):
        return ("/responses", None)
    return ("/chat/completions", "max_tokens")


def _old_stream_gemini_thinking(model, agent_params):
    """server/routes/external_ai.py, the streaming route's thinking config."""
    thinking_config = {"include_thoughts": True}
    if 'gemini-2.5' in model.lower() or 'gemini-2' in model.lower():
        thinking_config['thinking_budget_token_count'] = -1
    elif 'gemini-3' in model.lower():
        level = agent_params.get('thinking_level', 'high').upper()
        thinking_config['thinking_level'] = level
    return thinking_config


_OLD_REASONER_TOOL_GAP_PREFIXES = ("deepseek-reasoner", "deepseek-r1")


def _old_tool_gap(model):
    """server/engine_rebuild/agent_capabilities.py + deepseek_stream._is_reasoner."""
    return any(model.lower().startswith(p) for p in _OLD_REASONER_TOOL_GAP_PREFIXES)


def _rows(*families):
    return sorted(k for k in load_manifest().entries
                  if resolver.route_and_id(k)[0] in families)


# ===========================================================================
# The OpenAI-shaped wire (endpoint + token field)
# ===========================================================================

# Rows whose wire changes, and why: the IDE's own OpenAI bridge runs EVERY
# OpenAI model on the Responses API (api_client._pick_bridge), so the old
# route now agrees with it; the old name list sent these to chat completions
# with ``max_tokens``, which the o1 family refuses on that endpoint.
_WIRE_CHANGED_TO_RESPONSES = frozenset({
    "gpt-", "gpt-4-turbo", "gpt-4o", "gpt-4o-mini", "o1", "o1-mini", "o1-preview",
})


def _wire(provider):
    w = request_shape.openai_wire(provider)
    return (w.path, w.token_field)


def test_every_openai_row_on_its_route_matches_the_old_wire_or_a_named_change():
    rows = _rows("openai")
    assert len(rows) >= 15, rows
    changed = {m for m in rows if _wire("openai") != _old_nonstream_wire(m)}
    assert changed == _WIRE_CHANGED_TO_RESPONSES
    for m in rows:
        assert _wire("openai") == ("/responses", None), m


def test_every_deepseek_row_on_its_route_matches_the_old_wire():
    rows = _rows("deepseek")
    assert {"deepseek-chat", "deepseek-reasoner", "deepseek-r1"} <= set(rows)
    for m in rows:
        assert _wire("deepseek") == _old_nonstream_wire(m) == ("/chat/completions", "max_tokens"), m


@pytest.mark.parametrize("model", ["gpt-6", "o5", "gpt-7-turbo-preview"])
def test_an_invented_openai_model_gets_its_routes_wire(model):
    # the old list sent gpt-6 and o5 to chat completions; the route decides now
    assert _old_nonstream_wire(model) == ("/chat/completions", "max_tokens")
    assert _wire("openai") == ("/responses", None)


@pytest.mark.parametrize("provider", ["openai_compat", "ollama", "lmstudio", "deepseek", "xai", "mistral", ""])
@pytest.mark.parametrize("model", ["gpt-5", "o3-mini", "gpt-4.1", "acme-local-7b"])
def test_a_compatible_endpoint_naming_a_gpt_model_gets_its_own_routes_answer(provider, model):
    """The old list sent ``gpt-5`` on ANY provider to ``{base_url}/responses``;
    a compatible server takes chat completions (as the IDE's own bridge sends
    it, api_client._LOCAL_COMPAT_PROVIDERS), never OpenAI's Responses API."""
    assert _wire(provider) == ("/chat/completions", "max_tokens")


@pytest.mark.parametrize("provider", ["OpenAI", " openai ", "OPENAI"])
def test_the_route_name_is_read_case_and_space_blind(provider):
    assert _wire(provider) == ("/responses", None)


@pytest.mark.parametrize("provider", [None, 7, ["openai"]])
def test_a_malformed_provider_is_the_default_wire_not_a_crash(provider):
    assert _wire(provider) == ("/chat/completions", "max_tokens")


def test_the_wire_agrees_with_the_ides_own_bridge_choice():
    """Parity by construction: the provider whose own bridge is the Responses
    API is the one the old route sends to /responses."""
    src = inspect.getsource(__import__("server.engine_rebuild.api_client", fromlist=["_pick_bridge"])._pick_bridge)
    openai_arm = src.split("if provider == Provider.OPENAI:", 1)[1].split("if provider ==", 1)[0]
    assert "stream_responses" in openai_arm
    assert request_shape.RESPONSES_ROUTE == "openai"


# -- the body and the reply, per wire ---------------------------------------

_MSGS = [{"role": "system", "content": "SYS"},
         {"role": "user", "content": "hi"},
         {"role": "assistant", "content": "yo"}]


def test_the_responses_body_is_the_old_flattened_input_with_no_token_field():
    body = request_shape.openai_body(request_shape.openai_wire("openai"), "gpt-6", "SYS", _MSGS)
    assert body == {"model": "gpt-6", "input": "[SYSTEM]\nSYS\n\n[USER]\nhi\n\n[ASSISTANT]\nyo"}


def test_the_responses_body_skips_empty_turns_and_reads_a_missing_role_as_user():
    """Review nit N2 (lander fold): the old streaming code skipped a turn with
    no content and never crashed on a turn with no role."""
    msgs = [{"role": "assistant", "content": ""}, {"content": "q"}, {"role": "user", "content": None}]
    body = request_shape.openai_body(request_shape.openai_wire("openai"), "gpt-6", "SYS", msgs)
    assert body["input"] == "[SYSTEM]\nSYS\n\n[USER]\nq"


def test_the_chat_body_is_the_old_messages_with_max_tokens():
    body = request_shape.openai_body(request_shape.openai_wire("deepseek"), "deepseek-chat", "SYS", _MSGS)
    assert body == {"model": "deepseek-chat", "messages": _MSGS, "max_tokens": 4096}


def test_a_tool_recall_on_the_responses_wire_rebuilds_input_not_messages():
    """The old re-call wrote ``messages`` onto a Responses body (a field that
    API does not take); the rebuilt body carries the new turns in ``input``."""
    wire = request_shape.openai_wire("openai")
    more = _MSGS + [{"role": "user", "content": "SYSTEM_TOOL_OUTPUT:x"}]
    body = request_shape.openai_body(wire, "gpt-5", "SYS", more)
    assert "messages" not in body and body["input"].endswith("[USER]\nSYSTEM_TOOL_OUTPUT:x")


@pytest.mark.parametrize("result,text", [
    ({"output_text": "A"}, "A"),
    ({"output": [{"content": [{"text": "B"}]}]}, "B"),
    ({"output": [{"content": []}]}, "{'content': []}"),
    ({"output": ["raw"]}, "raw"),
    ({"output": []}, "[]"),
    ({}, "No response"),
])
def test_the_responses_reply_is_read_as_before(result, text):
    assert request_shape.openai_reply_text(request_shape.openai_wire("openai"), result) == text


@pytest.mark.parametrize("result,text", [
    ({"choices": [{"message": {"content": "C"}}]}, "C"),
    ({}, "No response"),
])
def test_the_chat_reply_is_read_as_before(result, text):
    assert request_shape.openai_reply_text(request_shape.openai_wire("ollama"), result) == text


# ===========================================================================
# The Gemini thinking config (both routes, one function)
# ===========================================================================

# Rows whose thinking config changes, and why (the profile, never the name):
# gemini-2.0-flash does not think (its row), so it is no longer sent a
# budget; gemini-4-argon takes levels (its row), which the old "gemini-3"
# piece never matched, so it is now sent the asked level; carbonrow (2026-11-18)
# gives gemini-4-carbon, -hydrogen and -neon their own level rows, the same change.
_THINKING_CHANGED = frozenset({"gemini-2.0-flash", "gemini-4-argon", "gemini-4-carbon",
                               "gemini-4-hydrogen", "gemini-4-neon"})


def _asks(model):
    """No level asked, then every level the row declares."""
    levels = resolver.resolve(model, {}).thinking_levels
    return [{}] + [{"thinking_level": lv} for lv in levels]


def _new(model, ask):
    return request_shape.gemini_thinking_config(model, {"thinking_enabled": True, **ask})


def test_every_google_row_matches_the_old_thinking_config_or_a_named_change():
    rows = _rows("google")
    assert len(rows) >= 15, rows
    changed = {m for m in rows for ask in _asks(m)
               if _new(m, ask) != _old_stream_gemini_thinking(m, ask)}
    assert changed == _THINKING_CHANGED


def test_the_named_thinking_changes_are_what_the_rows_say():
    assert _new("gemini-2.0-flash", {}) == {"include_thoughts": True}
    assert _new("gemini-4-argon", {}) == {"include_thoughts": True, "thinking_level": "HIGH"}
    assert _new("gemini-4-argon", {"thinking_level": "low"}) == \
        {"include_thoughts": True, "thinking_level": "LOW"}


@pytest.mark.parametrize("model", _rows("google", "openai", "deepseek") + ["gemini-5", "acme-x"])
def test_thinking_off_sends_no_thinking_config(model):
    assert request_shape.gemini_thinking_config(model, {}) is None
    assert request_shape.gemini_thinking_config(model, {"thinking_enabled": False}) is None


@pytest.mark.parametrize("model", ["gemini-5", "gemini-5-pro", "gemini-5-flash-neverseen"])
def test_an_invented_gemini_model_gets_its_routes_level(model):
    # the old pieces matched none of these: no level was sent
    assert "thinking_level" not in _old_stream_gemini_thinking(model, {})
    assert _new(model, {}) == {"include_thoughts": True, "thinking_level": "HIGH"}
    assert _new(model, {"thinking_level": "low"}) == {"include_thoughts": True, "thinking_level": "LOW"}


def test_a_none_or_junk_level_is_the_old_default_not_a_crash():
    # the old streaming code raised on a stored None (None.upper())
    for junk in (None, "", 7, "max"):
        assert _new("gemini-3-pro", {"thinking_level": junk}) == \
            {"include_thoughts": True, "thinking_level": "HIGH"}, junk


def test_a_malformed_agent_params_is_no_thinking_not_a_crash():
    for params in (None, "x", 3, []):
        assert request_shape.gemini_thinking_config("gemini-3-pro", params) is None


def test_a_model_with_no_row_on_a_route_with_no_knob_gets_no_thinking_and_the_default_field():
    """Its request takes the chat wire (no thinking field on that wire), and
    if it is sent on the Gemini path its config is includeThoughts alone --
    what the IDE's own Gemini bridge sends when no knob is known."""
    assert _wire("ollama") == ("/chat/completions", "max_tokens")
    body = request_shape.openai_body(request_shape.openai_wire("ollama"), "acme-local-7b", "S", _MSGS)
    assert not {"reasoning", "reasoning_effort", "thinking", "thinking_config"} & set(body)
    assert _new("acme-local-7b", {}) == {"include_thoughts": True}


# ===========================================================================
# Streaming and non-streaming agree: one function, no name pieces left
# ===========================================================================

def _route_sources():
    from server.routes import external_ai, external_ai_nonstream
    return {
        "stream": inspect.getsource(external_ai._post_external_ai_stream),
        "nonstream": inspect.getsource(external_ai_nonstream.handle_external_ai_nonstream),
    }


def test_both_routes_build_the_gemini_thinking_config_from_one_function():
    for name, src in _route_sources().items():
        assert "request_shape.gemini_thinking_config(" in src, name
        assert "thinking_budget_token_count" not in src, name


def test_the_nonstream_route_reads_the_wire_from_request_shape():
    src = _route_sources()["nonstream"]
    assert src.count("request_shape.openai_wire(provider_type)") == 1
    assert "request_shape.openai_body(" in src and "request_shape.openai_reply_text(" in src


@pytest.mark.parametrize("route,piece", [
    ("nonstream", "gpt-5"), ("nonstream", "gpt-4.1"), ("nonstream", "o3"), ("nonstream", "o4"),
    ("nonstream", "gemini-2"), ("nonstream", "gemini-2.5"), ("nonstream", "gemini-3"),
    # the streaming route keeps its provider-routing guess ('o1'/'o3' in the id:
    # a `routing` entry, not reasoning); only its shape pieces must be gone
    ("stream", "gemini-2"), ("stream", "gemini-2.5"), ("stream", "gemini-3"),
])
def test_no_route_shape_piece_is_left(route, piece):
    src = _route_sources()[route]
    assert f"'{piece}'" not in src and f'"{piece}"' not in src, (route, piece)


def test_streaming_and_nonstreaming_agree_for_every_row():
    """Both routes hand the agent's own parameters to the SAME function (one
    object, imported by both), so for every row and every asked level the two
    doors send the same thinking config by construction."""
    from server.routes import external_ai, external_ai_nonstream
    assert external_ai.request_shape is request_shape
    assert external_ai_nonstream.request_shape is request_shape
    for name, src in _route_sources().items():
        assert "request_shape.gemini_thinking_config(model, agent_params)" in src, name


# ===========================================================================
# fix1: the streaming route's OpenAI path (external_ai_helpers.stream_openai_response)
# ===========================================================================

def _old_stream_openai_wire(model):
    """server/routes/external_ai_helpers.py stream_openai_response, master 62d511069:
    the Responses API for 'gpt-5.1' / 'gpt-5.2' in the name, else chat
    completions with no token field; ALWAYS api.openai.com."""
    m = model.lower()
    if 'gpt-5.1' in m or 'gpt-5.2' in m:
        return "https://api.openai.com/v1/responses"
    return "https://api.openai.com/v1/chat/completions"


def _old_stream_reasoning(model, agent_params):
    """The same function's reasoning object (Responses path only)."""
    if _old_stream_openai_wire(model).endswith("/chat/completions"):
        return None
    effort = agent_params.get('reasoning_effort', 'low')
    if effort not in ['none', 'low', 'medium', 'high', 'xhigh']:
        effort = 'low'
    return {"effort": effort, "summary": "auto"}


# Rows whose reasoning object differs from the old name code on the same
# ask, and why: the old code sent the asked word unchecked; the profile now
# sends the nearest level the row declares (gpt-5.1 declares no xhigh).
# Rows the old code sent to chat completions with no reasoning object, and
# which the profile says reason, now get one (any row not named gpt-5.1/5.2).
_OLD_ASKS = ("none", "low", "medium", "high", "xhigh", None, "junk")


@pytest.fixture
def _no_env_overrides(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    monkeypatch.delenv("HYPERRELAY_DISABLE_THINKING", raising=False)


def _params(ask):
    return {} if ask is None else {"reasoning_effort": ask}


def test_every_openai_row_on_the_streaming_route_takes_the_nonstreaming_wire():
    """Streaming and non-streaming agree: one wire per route; the old
    streaming list (gpt-5.1 / gpt-5.2) and the old non-streaming list
    (gpt-5 / gpt-4.1 / o3 / o4) disagreed on 13 of the openai rows."""
    rows = _rows("openai")
    old_disagree = {m for m in rows
                    if _old_stream_openai_wire(m).endswith("/responses")
                    != (_old_nonstream_wire(m)[0] == "/responses")}
    assert len(old_disagree) >= 10, old_disagree
    wire = request_shape.openai_wire("openai")
    for m in rows:
        assert request_shape.openai_url(wire, "openai", None) == "https://api.openai.com/v1/responses", m


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("ask", _OLD_ASKS)
def test_the_rows_the_old_stream_named_keep_their_reasoning_or_a_named_change(ask):
    named = [m for m in _rows("openai") if "gpt-5.1" in m or "gpt-5.2" in m]
    assert set(named) == {"gpt-5.1", "gpt-5.2"}
    for m in named:
        new = request_shape.openai_reasoning(m, _params(ask))
        old = _old_stream_reasoning(m, _params(ask))
        if (m, ask) == ("gpt-5.1", "xhigh"):
            # gpt-5.1's row declares no xhigh: the nearest level it takes
            assert new == {"effort": "high", "summary": "auto"}
            continue
        assert new == old, (m, ask)


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("model", _rows("openai"))
def test_every_openai_row_gets_a_reasoning_object_exactly_when_its_profile_reasons(model):
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.profile_reasoning import takes_reasoning_effort
    got = request_shape.openai_reasoning(model, {})
    assert (got is not None) is takes_reasoning_effort(get_model_config(model)), model
    if got is not None:
        assert got["summary"] == "auto"


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("model", ["gpt-4o", "gpt-4.1", "o1-mini", "o5", "acme-local-7b"])
def test_a_model_whose_profile_does_not_reason_gets_no_reasoning_object(model):
    # gpt-4o / gpt-4.1: no thinking; o1-mini: declares only 'none'; o5 and
    # an unknown id: the safe floor
    assert request_shape.openai_reasoning(model, {"reasoning_effort": "high"}) is None


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("model", ["gpt-6", "gpt-7-turbo-preview"])
def test_an_invented_gpt_gets_its_profiles_reasoning(model):
    assert request_shape.openai_reasoning(model, {"reasoning_effort": "medium"}) == {
        "effort": "medium", "summary": "auto"}


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("params", [None, "high", 7, ["high"], {"reasoning_effort": None},
                                    {"reasoning_effort": 3}, {"reasoning_effort": " HIGH "}])
def test_malformed_agent_params_never_crash(params):
    got = request_shape.openai_reasoning("gpt-5.2", params)
    assert got["effort"] in {"low", "high"}


def test_the_server_thinking_switch_wins(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    assert request_shape.openai_reasoning("gpt-5.2", {"reasoning_effort": "high"}) is None


@pytest.mark.parametrize("provider", ["openai_compat", "ollama", "lmstudio", "deepseek", "xai", ""])
@pytest.mark.parametrize("model", ["gpt-5.1", "gpt-5.2", "gpt-4o"])
def test_a_compatible_agent_naming_a_gpt_model_is_sent_to_its_own_base_url(provider, model):
    """The old streaming path posted every GPT-named model to api.openai.com,
    whatever the agent's base_url said."""
    wire = request_shape.openai_wire(provider)
    url = request_shape.openai_url(wire, provider, "http://localhost:8080/v1/")
    assert url == "http://localhost:8080/v1/chat/completions"
    assert "api.openai.com" not in url


@pytest.mark.parametrize("provider", ["openai_compat", "ollama", "deepseek", "", None])
@pytest.mark.parametrize("base_url", [None, "", "   ", 7])
def test_a_compatible_agent_with_no_base_url_is_refused_not_sent_to_openai(provider, base_url):
    wire = request_shape.openai_wire(provider)
    assert request_shape.openai_url(wire, provider, base_url) is None


def test_the_openai_route_honours_a_base_url_too():
    wire = request_shape.openai_wire("openai")
    assert request_shape.openai_url(wire, "openai", "https://proxy.example/v1") == "https://proxy.example/v1/responses"


@pytest.mark.parametrize("key,auth", [("sk-fake", "Bearer sk-fake"), ("", None), (None, None)])
def test_the_auth_header_is_sent_only_with_a_key(key, auth):
    headers = request_shape.openai_headers(key)
    assert headers.get("Authorization") == auth
    assert headers["Content-Type"] == "application/json"


class _FakeStream:
    def __init__(self, lines):
        self._lines = [ln.encode("utf-8") for ln in lines]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def __iter__(self):
        return iter(self._lines)


def _capture_stream(monkeypatch, provider, model, base_url=None, params=None, key="sk-fake"):
    """Run the streaming helper exactly as the route calls it, with urlopen
    replaced: no network call. Returns (sent requests, events, reply)."""
    from server.routes import external_ai_helpers as helpers
    sent, events = [], []

    def fake_urlopen(req, **_k):
        sent.append(req)
        if req.full_url.endswith("/responses"):
            return _FakeStream(['data: {"type": "response.output_text.delta", "delta": "hi"}'])
        return _FakeStream(['data: {"choices": [{"delta": {"content": "hi"}}]}', "data: [DONE]"])

    monkeypatch.setattr(helpers.urllib.request, "urlopen", fake_urlopen)
    wire = request_shape.openai_wire(provider)
    reply = helpers.stream_openai_response(
        api_key=key, model=model, messages=[{"role": "user", "content": "q"}],
        system_prompt="SYS", send_event=lambda t, d: events.append((t, d)),
        agent_params=params, wire=wire, url=request_shape.openai_url(wire, provider, base_url))
    return sent, events, reply


@pytest.mark.usefixtures("_no_env_overrides")
@pytest.mark.parametrize("model", _rows("openai") + ["gpt-6", "o5"])
def test_streaming_and_nonstreaming_send_the_same_wire_and_input_for_every_row(monkeypatch, model):
    sent, _events, reply = _capture_stream(monkeypatch, "openai", model, params={"reasoning_effort": "low"})
    assert reply == "hi"
    (req,) = sent
    body = json.loads(req.data)
    wire = request_shape.openai_wire("openai")
    assert req.full_url == "https://api.openai.com/v1" + wire.path
    nonstream = request_shape.openai_body(wire, model, "SYS", [{"role": "user", "content": "q"}])
    assert body["input"] == nonstream["input"] and body["model"] == model
    assert body.get("reasoning") == request_shape.openai_reasoning(model, {"reasoning_effort": "low"})


@pytest.mark.parametrize("provider", ["openai_compat", "ollama"])
def test_streaming_a_gpt_model_through_a_compatible_agent_posts_to_its_base_url(monkeypatch, provider):
    sent, _events, reply = _capture_stream(monkeypatch, provider, "gpt-5.2", base_url="http://localhost:1234/v1", key="")
    assert reply == "hi"
    (req,) = sent
    assert req.full_url == "http://localhost:1234/v1/chat/completions"
    assert req.get_header("Authorization") is None
    assert "reasoning" not in json.loads(req.data)


def test_streaming_with_no_endpoint_is_an_error_event_and_no_network_call(monkeypatch):
    sent, events, reply = _capture_stream(monkeypatch, "openai_compat", "gpt-5.2", base_url=None)
    assert sent == [] and reply == ""
    assert events and events[0][0] == "error"
    assert "base_url" in events[0][1]["message"]


def test_the_streaming_route_hands_the_wire_url_and_params_to_the_helper():
    src = _route_sources()["stream"]
    assert src.count("request_shape.openai_wire(provider_type)") == 1
    assert "request_shape.openai_url(" in src
    call = src.split("stream_openai_response(", 1)[1].split(")", 1)[0]
    for arg in ("agent_params=agent_params", "wire=", "url="):
        assert arg in call, arg


@pytest.mark.parametrize("piece", ["gpt-5.1", "gpt-5.2", "gpt-5", "api.openai.com"])
def test_no_shape_piece_is_left_in_the_streaming_openai_helper(piece):
    from server.routes import external_ai_helpers as helpers
    src = inspect.getsource(helpers.stream_openai_response) + inspect.getsource(helpers._stream_openai_responses_api)
    assert piece not in src, piece


# ===========================================================================
# fix1: the dead name list AgentManager.has_native_thinking is deleted
# ===========================================================================

def test_has_native_thinking_is_gone_and_nothing_calls_it():
    from server.agent_manager import AgentManager
    assert not hasattr(AgentManager, "has_native_thinking")
    hits = []
    for pattern in ("server/**/*.py", "js/**/*.js", "*.html", "*.py"):
        for path in _ROOT.glob(pattern):
            if "has_native_thinking" in path.read_text(encoding="utf-8", errors="ignore"):
                hits.append(str(path.relative_to(_ROOT)))
    assert hits == [], hits


# ===========================================================================
# The DeepSeek reasoner tool gap reads the profile's tool_calling axis
# ===========================================================================

def test_the_tool_gap_name_list_is_gone():
    from server.engine_rebuild import agent_capabilities, deepseek_stream
    assert not hasattr(agent_capabilities, "REASONER_TOOL_GAP_PREFIXES")
    assert not hasattr(deepseek_stream, "_REASONER_MODEL_PREFIXES")


@pytest.mark.parametrize("model", _rows("deepseek"))
def test_every_deepseek_row_keeps_its_old_tool_gap(model):
    from server.engine_rebuild import deepseek_stream
    assert deepseek_stream._drops_tools(model) is _old_tool_gap(model), model


@pytest.mark.parametrize("model", ["DeepSeek-Reasoner", "deepseek-reasoner-20250120", "deepseek-r1-0528"])
def test_a_spelling_or_snapshot_of_a_reasoner_row_keeps_the_gap(model):
    from server.engine_rebuild import deepseek_stream
    assert deepseek_stream._drops_tools(model) is True


@pytest.mark.parametrize("model", ["deepseek-chat", "deepseek-v4", "deepseek-coder", "", None])
def test_a_tool_calling_or_unknown_deepseek_id_is_not_dropped_by_name(model):
    from server.engine_rebuild import agent_capabilities, deepseek_stream
    assert deepseek_stream._drops_tools(model) is (not agent_capabilities.model_supports_tool_calling(model))


def test_the_wire_drop_and_the_offer_agree_on_every_row_and_variant():
    """ADR-026, now by construction: the wire drops tools exactly where the
    offering side says the model cannot call them -- including a variant of
    a reasoner row (``deepseek-r1-lite``), which the old prefix dropped while
    the offering side offered it a delegate (the drift ADR-026 forbids)."""
    from server.engine_rebuild import agent_capabilities, deepseek_stream
    for m in _rows("deepseek") + ["deepseek-r1-lite", "deepseek-reasoner-v2", "deepseek-r1-distill-llama-70b"]:
        assert deepseek_stream._drops_tools(m) is (not agent_capabilities.model_supports_tool_calling(m)), m


def test_a_reasoner_asked_to_call_a_tool_drops_it_with_todays_words(caplog):
    from server.engine_rebuild import deepseek_stream
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    tool = {"name": "read_file", "description": "d", "parameters": {"type": "object"}}

    def ctx(model):
        return TurnContext(
            messages=({"role": "user", "content": "hi"},), system_blocks=(),
            enabled_tools=(tool,), model_config=get_model_config(model),
            thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
            effort_level=EffortLevel.HIGH, api_key="")
    logging.disable(logging.NOTSET)
    with caplog.at_level(logging.INFO, logger=deepseek_stream._log.name):
        assert "tools" not in deepseek_stream._build_payload(ctx("deepseek-reasoner"))
    assert ("DeepSeek reasoner (deepseek-reasoner) does not support function calling "
            "-- dropping 1 tool schema(s) for this turn") in caplog.text
    assert deepseek_stream._build_payload(ctx("deepseek-chat"))["tools"][0]["function"]["name"] == "read_file"


# ===========================================================================
# The PERMANENT ENFORCER (LESSONS 321)
# ===========================================================================

# A reason that speaks of reasoning, effort, thinking (think, thought), a
# reasoner, or a request's shape (the thinking config and token field) marks a
# name check that decides reasoning. Such a check reads the resolved profile
# (CLAUDE.md sec-4.6); it never earns a place on the allowed list.
_REASONING_WORDS = re.compile(r"reason|effort|think|thought|request shape", re.IGNORECASE)
# reasonday-d3: a capability entry that shows, hides or fills an ON-SCREEN
# control by name is the same class -- the agent panel's capability controls
# ARE the reasoning, effort and thinking knobs, and the screen reads the same
# resolved descriptor the engine sends by (GET .../agent-capabilities). The old
# reason "UI controls shown or hidden by model-name pieces" named no reasoning
# word, so the enforcer above could not see it.
_SCREEN_CONTROL_WORDS = re.compile(
    r"\bUI\b|\bcontrols?\b|shown or hidden|\bpicker\b|\bdropdown\b|\bslider\b|\btoggle\b",
    re.IGNORECASE)


def _reasoning_capability_entries(entries):
    return [e for e in entries
            if e.get("class") == "capability"
            and (_REASONING_WORDS.search(str(e.get("reason", "")))
                 or _SCREEN_CONTROL_WORDS.search(str(e.get("reason", ""))))]


def test_no_capability_entry_decides_reasoning_by_name():
    entries = json.loads(_ALLOWED.read_text(encoding="utf-8"))["entries"]
    hits = _reasoning_capability_entries(entries)
    assert not hits, (
        "these allowed name checks decide reasoning by a model NAME; read the "
        "resolved capability profile instead and drop the entry: "
        + "; ".join(f"{e['file']} {e['scope']} {e['text']!r} ({e['reason']})" for e in hits))


@pytest.mark.parametrize("reason", [
    "which models think natively, by name",
    "request shape (thinking config, token field) chosen by model-name pieces",
    "the DeepSeek reasoner tool gap, by name prefix",
    "Claude EFFORT tiers by prefix",
    "a thought bubble shown by name",
    "UI controls shown or hidden by model-name pieces",
    "the settings panel's level dropdown filled by name",
    "an effort picker shown for one model by name",
])
def test_negative_the_enforcer_catches_each_reasoning_reason(reason):
    entry = {"class": "capability", "reason": reason}
    assert _reasoning_capability_entries([entry]) == [entry]


@pytest.mark.parametrize("entry", [
    {"class": "capability", "reason": "per-model tokenizer inflation factor keyed by Claude model name"},
    {"class": "capability", "reason": "fast mode eligibility by the claude- prefix"},
    {"class": "routing", "reason": "provider guessed from a reasoning-free family name"},
    {"class": "default-model", "reason": "a named fallback model id when none is given"},
    {"class": "capability", "reason": "older-tier models (by name) get the strict protocol prompt"},
    {"class": "routing", "reason": "UI controls shown or hidden by model-name pieces"},
    {"class": "names-a-model", "reason": "picker presets the user chooses from (plan fold 2)"},
])
def test_negative_the_enforcer_passes_non_reasoning_and_non_capability_entries(entry):
    assert _reasoning_capability_entries([entry]) == []


# ===========================================================================
# reasonday-d3 fix 1 -- Claude effort reads the profile, and the profile
# matches the API reference (plan revision 2026-11-18)
# ===========================================================================
# The claude-api reference (shared/models.md: "Claude Haiku 4.5 ... no `effort`
# parameter"; shared/model-migration.md: "Sonnet 4.5 had no `effort`
# parameter"; effort began with Opus 4.5), read 2026-11-18: Opus 4 / 4.1,
# Sonnet 4 / 4.5 and Haiku 4 / 4.5 take no effort level. Opus 4.5 and newer,
# Sonnet 4.6 and newer, and a new Claude continuing the newest line do.
#
# Opus 4.1 is NOT in the request set: it was retired 2026-08-05 and has no row
# on purpose (tests/test_modelsense.py _RETIRED_FROM_THE_PICKER); like any
# in-between unknown Claude it gets the anthropic route's knob (reasonday-a),
# and a request to it is refused as retired whatever it carries. The Opus 4 row
# is proven here by its own id and its dated snapshot; Opus 4.1 stays in the
# helper's parity set below (the helper answers what the profile answers).

_RETIRED_ROWLESS = ("claude-opus-4-1", "claude-opus-4-1-20250805")
_NO_EFFORT_CLAUDE = ("claude-opus-4", "claude-opus-4-20250514",
                     "claude-sonnet-4-5", "claude-sonnet-4-5-20250929", "claude-sonnet-4.5",
                     "claude-sonnet-4", "claude-haiku-4-5", "claude-haiku-4-5-20251001",
                     "claude-haiku-4")
_EFFORT_CLAUDE = ("claude-opus-4-5", "claude-opus-4.5", "claude-sonnet-4-6",
                  "claude-opus-5-5", "claude-opus-6")


def _claude_send(model, ask="high"):
    """The Anthropic request the rebuild engine builds for *model* at *ask*:
    the stream route's own parser, the engine's turn context, the bridge's
    own params builder."""
    from server.engine_rebuild import anthropic_stream
    from server.engine_rebuild.turn_handler import TurnContext
    from server.routes.stream_request_parser import parse_stream_request
    config, _key, err = parse_stream_request(
        {"message": "hi", "provider": "anthropic", "model": model,
         "api_key": "k-test", "effort_level": ask})
    assert not err, err
    ctx = TurnContext(
        messages=config.messages, system_blocks=(), enabled_tools=config.enabled_tools,
        model_config=config.model_config, thinking_spec=config.thinking_spec,
        effort_level=config.effort_level, session_id=None, api_key="", base_url="")
    return anthropic_stream._build_request_params(ctx)


@pytest.fixture
def _no_effort_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
                 "HYPERRELAY_MAX_THINKING_TOKENS", "HYPERRELAY_DISABLE_THINKING"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("model", _NO_EFFORT_CLAUDE + _EFFORT_CLAUDE)
def test_older_claude_rows_send_no_effort(_no_effort_env, model):
    """An older Claude (no effort parameter in the API reference) is sent no
    effort level and its profile says so; Opus 4.5 and newer, Sonnet 4.6 and
    newer and an invented claude-opus-6 still are."""
    takes = model in _EFFORT_CLAUDE
    profile = resolver.resolve(model, {"provider": "anthropic"})
    assert bool(profile.effort_supported) is takes, (model, profile.effort_supported)
    if not takes:
        assert not profile.effort_tiers, (model, profile.effort_tiers)
    sent = _claude_send(model).get("output_config", {}).get("effort")
    assert (sent == "high") if takes else (sent is None), (model, sent)


def _helper_send(monkeypatch, model):
    """What the old Claude streaming helper would post for *model* with
    thinking on: the request is captured at urlopen, no network call."""
    import urllib.request as _ur
    from server.routes import external_ai_helpers as helpers
    seen = {}

    def _capture(req, *a, **k):
        seen["body"] = json.loads(req.data.decode("utf-8"))
        seen["headers"] = {k.lower(): v for k, v in req.header_items()}
        raise OSError("captured, not sent")

    monkeypatch.setattr(_ur, "urlopen", _capture)
    helpers._stream_claude_internal(
        "sk-fake", model, [{"role": "user", "content": "hi"}], "SYS", lambda *a, **k: None,
        {"extended_thinking_enabled": True, "reasoning_effort": "medium", "max_tokens": 4096})
    return seen


@pytest.mark.parametrize("model", _NO_EFFORT_CLAUDE + _EFFORT_CLAUDE + _RETIRED_ROWLESS
                         + ("claude-zzz", "", None))
def test_helper_effort_matches_profile(monkeypatch, model):
    """The old helper sends effort (field and beta) exactly when the resolved
    profile says the model takes it: an empty or missing id is the floor (no
    effort), an unknown Claude id is the claude- row."""
    from server.routes import external_ai_helpers as helpers
    takes = bool(resolver.resolve(model or "", {"provider": "anthropic"}).effort_supported)
    assert helpers._claude_takes_effort(model) is takes, model
    seen = _helper_send(monkeypatch, model or "")
    assert ("output_config" in seen["body"]) is takes, (model, seen["body"].get("output_config"))
    assert ("effort-2025-11-24" in seen["headers"].get("anthropic-beta", "")) is takes, model


def test_helper_sends_no_effort_when_the_resolver_raises(monkeypatch):
    """A resolver failure is the safe floor: no effort field, no beta."""
    from server.engine_rebuild.capabilities import resolver as real
    from server.routes import external_ai_helpers as helpers

    def _boom(*a, **k):
        raise RuntimeError("manifest unreadable")

    monkeypatch.setattr(real, "resolve", _boom)
    assert helpers._claude_takes_effort("claude-opus-5-5") is False
    seen = _helper_send(monkeypatch, "claude-opus-5-5")
    assert "output_config" not in seen["body"]
