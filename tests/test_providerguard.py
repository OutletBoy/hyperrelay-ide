"""providerguard: a bad provider name is a plain error, never a crash.

Oracle: docs/PLANS/loop-cost-and-ops/2026-09-23-providerguard-a-bad-provider-name-is-a-plain-error.md

With a custom base_url the parser corrects the resolved provider from the
raw record (recordprovider). An unknown provider string there used to raise
an unhandled ValueError out of the route. D1: the route answers 400 with a
plain message naming the accepted providers (derived from the Provider
enum); a known provider is unchanged.

Both polarities run through the real route entry (handle_stream) with a
fake HTTP handler; no network, no port, no disk writes.
"""
from __future__ import annotations

import io
import json

import pytest

from server.engine_rebuild.model_router import Provider

_BASE_URL = "https://example.openai.azure.com/openai/v1"


class _FakeHandler:
    """Just enough of BaseHTTPRequestHandler for send_json_response."""

    def __init__(self):
        self.status = None
        self.headers_sent = {}
        self.wfile = io.BytesIO()

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.headers_sent[name] = value

    def end_headers(self):
        pass

    def body(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


class _PastParse(Exception):
    """Raised by the first step after a successful parse: the route got past it."""


def _route(monkeypatch, **fields):
    import server.routes.engine_rebuild_stream as stream_mod
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: None)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)

    def _stop(*a, **k):
        raise _PastParse()

    monkeypatch.setattr(stream_mod, "_resolve_handoff_context", _stop)
    body = {"message": "hi", "api_key": "sk-test", "base_url": _BASE_URL}
    body.update(fields)
    handler = _FakeHandler()
    return handler, stream_mod.handle_stream, body


def _accepted():
    return [p.value for p in Provider if p is not Provider.UNKNOWN]


def test_unknown_provider_with_base_url_is_a_400_naming_the_choices(monkeypatch):
    handler, handle_stream, body = _route(
        monkeypatch, provider="not-a-provider", model="azure-reviewer-1",
    )
    assert handle_stream(handler, body) is True
    assert handler.status == 400
    payload = handler.body()
    assert payload["error"] == "unknown_provider"
    assert payload["field"] == "provider"
    message = payload["message"]
    assert "not-a-provider" in message
    for name in _accepted():
        assert name in message
    assert "unknown," not in message and not message.endswith("unknown.")


def test_accepted_list_follows_the_enum(monkeypatch):
    """The named choices are derived, not copied: a new enum member shows up."""
    import server.routes.stream_request_parser as parser_mod

    names = parser_mod._accepted_provider_names()
    assert names == tuple(_accepted())


def test_known_provider_with_base_url_passes_the_parse(monkeypatch):
    handler, handle_stream, body = _route(
        monkeypatch, provider="openai", model="azure-reviewer-1",
    )
    with pytest.raises(_PastParse):
        handle_stream(handler, body)
    assert handler.status is None


def test_known_provider_config_is_unchanged(monkeypatch):
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: None)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    config, api_key, err = parser_mod.parse_stream_request({
        "message": "hi", "provider": "openai", "model": "azure-reviewer-1",
        "api_key": "sk-test", "base_url": _BASE_URL,
    })
    assert err is None
    assert config.model_config.provider is Provider.OPENAI
    assert api_key == "sk-test"
