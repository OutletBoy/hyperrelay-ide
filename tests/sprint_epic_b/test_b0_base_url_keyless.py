"""Epic B Slice B0 tripwires -- base_url threading + keyless header rule.

Oracle = the B0 plan/spec truth table (ADR-022: never the code under test).
"""
from __future__ import annotations

import inspect

from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.agent_loop import AgentLoopConfig


def test_turn_context_has_base_url_defaulting_empty():
    """TurnContext carries base_url, default '' (parity with api_key threading)."""
    fields = TurnContext.__dataclass_fields__
    assert "base_url" in fields
    assert fields["base_url"].default == ""


def test_agent_loop_config_has_base_url_defaulting_empty():
    fields = AgentLoopConfig.__dataclass_fields__
    assert "base_url" in fields
    assert fields["base_url"].default == ""


def test_turn_context_construction_threads_base_url_from_config():
    """agent_loop's TurnContext(...) construction passes base_url=config.base_url.

    Source-introspection tripwire (no JS-style runner needed): the construction
    site must thread the field, else base_url dies between config and bridges.
    """
    import server.engine_rebuild.agent_loop as agent_loop_mod
    src = inspect.getsource(agent_loop_mod)
    assert "base_url=config.base_url" in src


# ---------------------------------------------------------------------------
# Task 2 -- parser resolves base_url + KEYLESS_PROVIDERS gate
# ---------------------------------------------------------------------------


def test_parser_resolves_base_url_from_agent_config(monkeypatch):
    """base_url follows the same request-then-roster fallback as api_key."""
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {
            "provider": "openai", "model": "gpt-5",
            "api_key": "sk-test", "base_url": "http://localhost:11434/v1",
        },
    )
    config, api_key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err is None
    assert config.base_url == "http://localhost:11434/v1"


def test_parser_empty_key_still_rejected_for_cloud_provider(monkeypatch):
    """Cloud providers keep the hard empty-key 400 (spec Sec 9 keyless rule)."""
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {"provider": "openai", "model": "gpt-5", "api_key": ""},
    )
    config, api_key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err == {"error": "missing_field", "field": "api_key"}


def test_parser_keyless_allowed_for_keyless_provider_class(monkeypatch):
    """A provider in KEYLESS_PROVIDERS passes with an empty key.

    B0 ships the set EMPTY; the test injects a member to prove the GATE works
    (B4/B6 add real members: openai_compat / ollama / lmstudio).
    """
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(
        parser_mod, "KEYLESS_PROVIDERS", frozenset({"openai_compat"}),
    )
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda data: {
            "provider": "openai_compat", "model": "llama3",
            "api_key": "", "base_url": "http://localhost:8080/v1",
        },
    )
    # A local (web-INCAPABLE) model would otherwise drive the delegated-web-
    # search resolution, which touches the un-bootstrapped ``state`` singleton
    # in this bare-import test. Short-circuit that incidental path -- it is
    # downstream of and irrelevant to the keyless-gate contract under test.
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, record=None: False)
    config, api_key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err is None
    assert api_key == ""


def test_keyless_providers_armed_with_the_three_local_classes():
    """B0 shipped this gate EMPTY (behavior change zero); B6-a1 ARMED it with the
    three local classes it always named as the future members. Updated in place
    (not deleted) so the B0 file's KEYLESS view stays honest; the full keyless-wire
    contract lives in test_b6_a1_keyless_wire.py."""
    import server.routes.stream_request_parser as parser_mod
    assert parser_mod.KEYLESS_PROVIDERS == frozenset({"ollama", "lmstudio", "openai_compat"})


# ---------------------------------------------------------------------------
# Task 3 -- httpx chat bridges: effective-URL fallback + conditional auth header
# ---------------------------------------------------------------------------


def _chat_url_helper(mod_name, const_name, helper_name):
    import importlib
    mod = importlib.import_module(mod_name)
    return mod, getattr(mod, const_name), getattr(mod, helper_name)


def test_openai_effective_url_defaults_to_constant():
    mod, const, helper = _chat_url_helper(
        "server.engine_rebuild.openai_stream", "_OPENAI_CHAT_URL", "_effective_chat_url")
    assert helper("") == const
    assert helper(None) == const


def test_openai_effective_url_honors_override():
    _, _, helper = _chat_url_helper(
        "server.engine_rebuild.openai_stream", "_OPENAI_CHAT_URL", "_effective_chat_url")
    assert helper("http://localhost:11434/v1") == "http://localhost:11434/v1/chat/completions"
    # trailing slash normalized -- never a double slash
    assert helper("http://localhost:11434/v1/") == "http://localhost:11434/v1/chat/completions"


def test_xai_effective_url_defaults_and_overrides():
    mod, const, helper = _chat_url_helper(
        "server.engine_rebuild.xai_stream", "_XAI_CHAT_URL", "_effective_chat_url")
    assert helper("") == const
    assert helper("http://box:1234/v1") == "http://box:1234/v1/chat/completions"


def test_deepseek_effective_url_defaults_and_overrides():
    mod, const, helper = _chat_url_helper(
        "server.engine_rebuild.deepseek_stream", "_DEEPSEEK_CHAT_URL", "_effective_chat_url")
    assert helper("") == const
    assert helper("http://box:9000/v1") == "http://box:9000/v1/chat/completions"


def test_auth_header_omitted_when_key_empty():
    """Keyless request = NO Authorization header at all (never 'Bearer ')."""
    from server.engine_rebuild.openai_stream import _build_headers as oai_headers
    from server.engine_rebuild.xai_stream import _build_headers as xai_headers
    from server.engine_rebuild.deepseek_stream import _build_headers as ds_headers
    for build in (oai_headers, xai_headers, ds_headers):
        h = build("")
        assert "Authorization" not in h
        h = build("sk-real")
        assert h["Authorization"] == "Bearer sk-real"


# ---------------------------------------------------------------------------
# Task 4 -- SDK bridges: anthropic + google base_url
# ---------------------------------------------------------------------------


def test_anthropic_client_threads_base_url():
    """Source tripwire: the AsyncAnthropic constructor passes base_url when set.

    CONTRACT (plan Step 4.3): the constructor receives base_url ONLY when it is
    set. Implemented as conditional-kwargs (compact_service house style), so the
    emitted text is the dict form ``{"base_url": context.base_url}`` gated by an
    ``if context.base_url`` guard -- asserted here on the whitespace-stripped src.
    """
    import inspect
    import server.engine_rebuild.anthropic_stream as mod
    src = inspect.getsource(mod).replace(" ", "")
    assert '"base_url":context.base_url' in src
    assert "ifcontext.base_url" in src


def test_google_client_threads_base_url():
    """Source tripwire: genai.Client receives http_options base_url when set.
    (stopkill / stopkill-b: the client is built in google_connection now; the
    bridge threads the record's address into it.)"""
    import inspect
    import server.engine_rebuild.google_connection as conn
    import server.engine_rebuild.google_stream as mod
    assert 'new_client(api_key, getattr(context, "base_url", "")' in inspect.getsource(mod)
    src = inspect.getsource(conn)
    assert "base_url" in src
    assert "HttpOptions" in src or "http_options" in src


# ---------------------------------------------------------------------------
# Task 5 -- Responses path + (micro)compaction: agent override beats the table
# ---------------------------------------------------------------------------


def test_responses_resolve_base_url_prefers_agent_override():
    from server.engine_rebuild.responses_stream import _resolve_base_url
    from server.engine_rebuild.model_router import Provider
    # agent override wins regardless of provider table
    assert _resolve_base_url(Provider.XAI, "http://box:1234/v1") == "http://box:1234/v1"
    # empty override -> today's table behavior (xAI/OpenAI resolve; others raise)
    assert _resolve_base_url(Provider.XAI, "")  # truthy table value


def test_compaction_dispatch_signature_accepts_base_url():
    """Both (micro)compact OpenAI-compatible dispatch fns accept base_url and
    prefer it over their static _BASE_URLS tables (source tripwire).

    CONTRACT: agent override outranks the static table; empty override =
    today's behavior. B0 threads the parameter; the compaction entry-point
    caller wiring is DEFERRED (compact()/microcompact_messages() hold no agent
    record today) -- the call site passes "" explicitly.
    """
    import inspect
    import server.engine_rebuild.compact_service as compact_mod
    import server.engine_rebuild.microcompact_service as micro_mod
    for mod in (compact_mod, micro_mod):
        src = inspect.getsource(mod)
        assert "agent_base_url" in src
        assert "agent_base_url or _BASE_URLS.get(provider)" in src


# ---------------------------------------------------------------------------
# Task 6 -- route-layer binding parity check
# ---------------------------------------------------------------------------


def test_stream_route_preserves_base_url_alongside_api_key_rebind():
    """base_url survives the route to agent_loop unmodified (plan Step 6.2 end-state).

    The parser returns api_key SEPARATELY, so the route re-binds it onto the
    loop config via ``dataclasses.replace(config, ..., api_key=api_key)``.
    base_url is NOT returned separately -- it rides INSIDE the config the parser
    built (Task 2d), and ``dataclasses.replace`` preserves every field it is not
    given, so base_url is threaded to agent_loop WITHOUT the route re-binding it.
    That is the plan's Step-6.2 accepted outcome ("base_url rides in config;
    route never re-binds it"), NOT the blunt api_key==base_url source-count the
    plan's illustrative snippet suggested -- forcing that count would require a
    no-op ``base_url=config.base_url`` re-bind plus a dead ToolContext field
    (delegate-search is cloud-only and out of B0 scope), which contradicts the
    plan's own stated end-state (universal-test-discipline sec 9 plan-defect
    correction, recorded in the B0 handback).

    Regression guard: (1) the route threads the config via ``replace`` and
    re-binds api_key from the parse result; (2) AgentLoopConfig still carries
    base_url, so replace preserves it end-to-end. If the route ever rebuilds the
    config from scratch, base_url threading must be re-audited here.
    """
    import dataclasses
    import inspect

    import server.routes.engine_rebuild_stream as route_mod
    from server.engine_rebuild.agent_loop import AgentLoopConfig

    src = inspect.getsource(route_mod)
    assert "replace(" in src, "route must thread the parsed config via dataclasses.replace"
    # keypool-a2 moved the re-bind into stream_turn_binding.bind_turn_key (sec-9);
    # the route hands it the parse result's key, the helper re-binds via replace.
    import server.routes.stream_turn_binding as binding_mod
    assert "bind_turn_key(" in src and "), api_key)" in src, \
        "route re-binds api_key from the parse result"
    assert "replace(config, api_key=api_key)" in inspect.getsource(binding_mod)

    # dataclasses.replace preserves every field it is not given -> a base_url set
    # by the parser survives the api_key-only rebind. base_url must exist as a
    # field for that preservation to carry it to agent_loop.
    fields = {f.name for f in dataclasses.fields(AgentLoopConfig)}
    assert "base_url" in fields, "AgentLoopConfig lost base_url (Task 1 regression)"
