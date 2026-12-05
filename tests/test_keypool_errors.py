"""keypool-a1: which provider answers are the KEY's own limit (rotate) and
which would fail on every key (end the reply), plus Retry-After and the
upstream body carried on TurnError from every bridge.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-rotation-in-the-engine.md
(decisions 1 and 3, fold 7). Every provider answer here is a recorded or
documented-shape body; no network call is made and every key is a fixture.
"""
from __future__ import annotations

import asyncio
import email.utils
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from server.engine_rebuild import key_pool_errors as kpe
from server.engine_rebuild.key_pool_errors import (
    CANNOT_REACH_MODEL, CREDIT, NOT_KEY_SPECIFIC, QUOTA, RATE, REFUSED,
    classify, retry_after_seconds,
)
from server.engine_rebuild.stream_events import TurnError

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0


def _err(status, body, code="api_error", message="", retriable=False, retry_after=None):
    if not isinstance(body, str):
        body = json.dumps(body)
    return TurnError(code=code, message=message or f"HTTP {status}", retriable=retriable,
                     upstream_body=body, status=status, retry_after_s=retry_after)


def _google(status, gstatus, message, details=()):
    return {"error": {"code": status, "message": message, "status": gstatus,
                      "details": list(details)}}


def _retry_info(seconds):
    return {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": seconds}


def _quota(*quota_ids):
    return {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaMetric": "generativelanguage.googleapis.com/x",
                            "quotaId": q, "quotaValue": "15"} for q in quota_ids]}


GOOGLE_RATE_WORDS = ("You exceeded your current quota, please check your plan and billing "
                     "details. For more information on this error, head to: "
                     "https://ai.google.dev/gemini-api/docs/rate-limits.")


# ======================================================== Retry-After parsing

def test_retry_after_header_in_seconds():
    assert retry_after_seconds({"retry-after": "17"}) == 17.0


def test_retry_after_header_fraction():
    assert retry_after_seconds({"Retry-After": "1.5"}) == 1.5


def test_retry_after_header_as_an_http_date():
    when = email.utils.formatdate(NOW + 90, usegmt=True)
    assert retry_after_seconds({"retry-after": when}, now=NOW) == pytest.approx(90, abs=1)


def test_retry_after_ms_header():
    assert retry_after_seconds({"retry-after-ms": "250"}) == 0.25


def test_google_retry_info_in_the_body():
    body = _google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS, [_retry_info("17s")])
    assert retry_after_seconds(None, json.dumps(body)) == 17.0


def test_google_retry_info_inside_the_sdk_message_wrapper():
    raw = json.dumps(_google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS, [_retry_info("2.5s")]))
    wrapped = json.dumps({"message": raw, "status": "Too Many Requests"})
    assert retry_after_seconds(None, wrapped) == 2.5


def test_header_and_body_together_take_the_longer_wait():
    body = json.dumps(_google(429, "RESOURCE_EXHAUSTED", "x", [_retry_info("40s")]))
    assert retry_after_seconds({"retry-after": "5"}, body) == 40.0


@pytest.mark.parametrize("value", ["soon", "-5", "nan", "inf", "", "1e999"])
def test_negative_junk_retry_after_is_ignored(value):
    assert retry_after_seconds({"retry-after": value}) is None


def test_a_huge_retry_after_is_capped_at_a_day():
    assert retry_after_seconds({"retry-after": "999999999"}) == kpe.MAX_RETRY_AFTER_S


def test_no_headers_no_body_is_none():
    assert retry_after_seconds(None, None) is None
    assert retry_after_seconds({}, "not json") is None


# ============================================================ classification

def _kind(err, provider):
    return classify(err, provider).kind


# ---- Anthropic (status codes: docs.anthropic.com/en/api/errors)

ANT_CREDIT = {"type": "error", "error": {"type": "invalid_request_error", "message":
              "Your credit balance is too low to access the Anthropic API. Please go to "
              "Plans & Billing to upgrade or purchase credits."}}


def test_anthropic_400_credit_balance_is_credit():
    assert _kind(_err(400, ANT_CREDIT), "anthropic") == CREDIT


def test_anthropic_429_rate_limit_is_rate():
    body = {"type": "error", "error": {"type": "rate_limit_error", "message":
            "This request would exceed the rate limit for your organization of 50 "
            "requests per minute."}}
    assert _kind(_err(429, body, retriable=True), "anthropic") == RATE


def test_anthropic_401_is_refused():
    body = {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    assert _kind(_err(401, body), "anthropic") == REFUSED


def test_anthropic_403_is_refused():
    body = {"type": "error", "error": {"type": "permission_error", "message":
            "Your API key does not have permission to use the specified resource."}}
    assert _kind(_err(403, body), "anthropic") == REFUSED


def test_negative_anthropic_400_bad_request_never_rotates():
    body = {"type": "error", "error": {"type": "invalid_request_error", "message":
            "messages: roles must alternate between \"user\" and \"assistant\""}}
    assert _kind(_err(400, body), "anthropic") == NOT_KEY_SPECIFIC


def test_negative_anthropic_404_model_never_rotates():
    body = {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-x"}}
    assert _kind(_err(404, body), "anthropic") == NOT_KEY_SPECIFIC


def test_anthropic_529_overloaded_is_not_key_specific_but_transient():
    body = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    verdict = classify(_err(529, body, retriable=True), "anthropic")
    assert verdict.kind == NOT_KEY_SPECIFIC and verdict.transient


# ---- OpenAI (platform.openai.com/docs/guides/error-codes)

def test_openai_429_insufficient_quota_is_credit_not_rate():
    body = {"error": {"message": "You exceeded your current quota, please check your plan and "
                      "billing details.", "type": "insufficient_quota", "param": None,
                      "code": "insufficient_quota"}}
    assert _kind(_err(429, body, retriable=True), "openai") == CREDIT


def test_openai_429_requests_per_minute_is_rate():
    body = {"error": {"message": "Rate limit reached for gpt-4o in organization org-x on "
                      "requests per min (RPM): Limit 500, Used 500, Requested 1.",
                      "type": "requests", "param": None, "code": "rate_limit_exceeded"}}
    assert _kind(_err(429, body, retriable=True), "openai") == RATE


def test_openai_429_requests_per_day_is_quota():
    body = {"error": {"message": "Rate limit reached for gpt-4o in organization org-x on "
                      "requests per day (RPD): Limit 200, Used 200, Requested 1.",
                      "type": "requests", "param": None, "code": "rate_limit_exceeded"}}
    assert _kind(_err(429, body, retriable=True), "openai") == QUOTA


def test_openai_401_invalid_key_is_refused():
    body = {"error": {"message": "Incorrect API key provided: sk-FIXT****.", "type":
                      "invalid_request_error", "param": None, "code": "invalid_api_key"}}
    assert _kind(_err(401, body), "openai") == REFUSED


def test_negative_openai_403_unsupported_region_never_rotates():
    body = {"error": {"code": "unsupported_country_region_territory", "message":
                      "Country, region, or territory not supported", "type": "request_forbidden"}}
    assert _kind(_err(403, body), "openai") == NOT_KEY_SPECIFIC


def test_negative_openai_404_model_not_found_never_rotates():
    body = {"error": {"message": "The model `gpt-9` does not exist or you do not have access to it.",
                      "type": "invalid_request_error", "code": "model_not_found"}}
    assert _kind(_err(404, body), "openai") == NOT_KEY_SPECIFIC


# ---- Google AI Studio (ai.google.dev/gemini-api/docs/troubleshooting)

def test_ai_studio_429_prepay_wallet_is_credit():
    body = _google(429, "RESOURCE_EXHAUSTED", "Your prepayment credits are depleted. Please go "
                   "to AI Studio to manage your project and billing.")
    assert _kind(_err(429, body, retriable=True), "google") == CREDIT


def test_ai_studio_recorded_free_tier_limit_zero_cannot_reach_the_model():
    """The live refusal recorded by argonrow (one call, 2026-10-25)."""
    rec = json.loads((ROOT / "docs/superpowers/handbacks/"
                      "2026-10-25-argonrow-free-key-refusal.json").read_text(encoding="utf-8"))
    raw = rec["provider_error"]["details"]["message"]
    assert _kind(_err(429, raw, retriable=False), "google") == CANNOT_REACH_MODEL


def test_ai_studio_429_per_minute_is_rate_with_its_retry_delay():
    body = _google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS,
                   [_quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier"), _retry_info("17s")])
    verdict = classify(_err(429, body, retriable=True), "google")
    assert verdict.kind == RATE and verdict.retry_after_s == 17.0


def test_negative_googles_rate_words_are_not_read_as_credit():
    """Google's ordinary 429 says "exceeded your current quota ... billing
    details" -- words key_check reads as credit. Here it stays a rate limit."""
    body = _google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS)
    assert _kind(_err(429, body, retriable=True), "google") == RATE


def test_ai_studio_429_per_day_is_quota():
    body = _google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS,
                   [_quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier")])
    assert _kind(_err(429, body, retriable=True), "google") == QUOTA


def test_ai_studio_403_service_blocked_is_refused():
    body = _google(403, "PERMISSION_DENIED", "Requests to this API are blocked.",
                   [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                     "reason": "API_KEY_SERVICE_BLOCKED"}])
    assert _kind(_err(403, body), "google") == REFUSED


def test_ai_studio_400_api_key_invalid_is_refused():
    body = _google(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.",
                   [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}])
    assert _kind(_err(400, body), "google") == REFUSED


def test_ai_studio_400_api_key_invalid_reason_alone_is_refused():
    body = _google(400, "INVALID_ARGUMENT", "Bad request.",
                   [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}])
    assert _kind(_err(400, body), "google") == REFUSED


def test_negative_ai_studio_400_bad_argument_never_rotates():
    body = _google(400, "INVALID_ARGUMENT", "Invalid value at 'contents[0].parts[0]'.")
    assert _kind(_err(400, body), "google") == NOT_KEY_SPECIFIC


def test_negative_ai_studio_400_unsupported_location_never_rotates():
    body = _google(400, "FAILED_PRECONDITION", "User location is not supported for the API use.")
    assert _kind(_err(400, body), "google") == NOT_KEY_SPECIFIC


def test_negative_ai_studio_404_never_rotates():
    body = _google(404, "NOT_FOUND", "models/gemini-9 is not found for API version v1beta.")
    assert _kind(_err(404, body), "google") == NOT_KEY_SPECIFIC


# ---- Vertex (cloud.google.com/vertex-ai/generative-ai/docs/error-code-429)

def test_vertex_429_resource_exhausted_is_rate():
    body = _google(429, "RESOURCE_EXHAUSTED", "Resource exhausted. Please try again later.")
    assert _kind(_err(429, body), "vertex") == RATE


def test_vertex_402_is_credit():
    assert _kind(_err(402, _google(402, "", "")), "vertex") == CREDIT   # the status alone


def test_vertex_403_billing_disabled_is_credit():
    body = _google(403, "PERMISSION_DENIED", "Permission denied on project p.",
                   [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "BILLING_DISABLED"}])
    assert _kind(_err(403, body), "vertex") == CREDIT    # Google's reason code alone


def test_vertex_403_billing_words_alone_are_credit():
    body = _google(403, "PERMISSION_DENIED", "This API method requires billing to be enabled.")
    assert _kind(_err(403, body), "vertex") == CREDIT


def test_vertex_403_service_disabled_is_refused():
    body = _google(403, "PERMISSION_DENIED", "Vertex AI API has not been used in project p.",
                   [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "SERVICE_DISABLED"}])
    assert _kind(_err(403, body), "vertex") == REFUSED


def test_negative_vertex_404_never_rotates():
    body = _google(404, "NOT_FOUND", "Publisher Model was not found.")
    assert _kind(_err(404, body), "vertex") == NOT_KEY_SPECIFIC


# ---- xAI (docs.x.ai/docs/key-information/debugging)

def test_xai_429_is_rate():
    body = {"code": "Some resource has been exhausted", "error": "Too many requests"}
    assert _kind(_err(429, body, retriable=True), "xai") == RATE


def test_xai_403_out_of_credits_is_credit():
    body = {"code": "The caller does not have permission to execute the specified operation",
            "error": "Your team has either used all available credits or reached its monthly "
                     "spending limit."}
    assert _kind(_err(403, body), "xai") == CREDIT


def test_xai_400_incorrect_key_is_refused():
    body = {"code": "Client specified an invalid argument",
            "error": "Incorrect API key provided: xa***. You can obtain an API key from "
                     "https://console.x.ai."}
    assert _kind(_err(400, body), "xai") == REFUSED


# ---- DeepSeek (api-docs.deepseek.com/quick_start/error_codes)

def test_deepseek_402_insufficient_balance_is_credit():
    body = {"error": {"message": "Insufficient Balance", "type": "unknown_error"}}
    assert _kind(_err(402, body), "deepseek") == CREDIT


def test_deepseek_401_is_refused():
    body = {"error": {"message": "Authentication Fails (no such user)", "type": "authentication_error"}}
    assert _kind(_err(401, body), "deepseek") == REFUSED


def test_deepseek_429_is_rate():
    assert _kind(_err(429, {"error": {"message": "Rate Limit Reached"}}, retriable=True),
                 "deepseek") == RATE


def test_negative_deepseek_422_never_rotates():
    assert _kind(_err(422, {"error": {"message": "Invalid Parameters"}}), "deepseek") == NOT_KEY_SPECIFIC


# ---- the safe floor and the odd shapes

def test_unknown_provider_rotates_on_a_429():
    verdict = classify(_err(429, "{}", retriable=True, retry_after=9.0), "groq")
    assert verdict.kind == RATE and verdict.retry_after_s == 9.0


@pytest.mark.parametrize("status", [401, 402, 403, 400, 404, 500])
def test_negative_unknown_provider_never_rotates_on_anything_else(status):
    assert _kind(_err(status, ANT_CREDIT), "groq") == NOT_KEY_SPECIFIC


@pytest.mark.parametrize("provider", ["", None, "unknown", 7])
def test_unknown_provider_names_never_crash(provider):
    assert _kind(_err(429, "{}"), provider) == RATE


def test_provider_named_in_any_vocabulary():
    from server.engine_rebuild.model_router import Provider
    body = _google(403, "PERMISSION_DENIED", "blocked",
                   [{"reason": "API_KEY_SERVICE_BLOCKED"}])
    for name in ("google", "google_ai_studio", Provider.GOOGLE):
        assert _kind(_err(403, body), name) == REFUSED


def test_a_mid_stream_rate_frame_with_no_status_is_rate():
    err = TurnError(code="stream_error", message="Rate limit reached for requests", retriable=False)
    assert _kind(err, "openai") == RATE


def test_a_mid_stream_quota_frame_with_no_status_is_credit():
    err = TurnError(code="stream_error", message="insufficient_quota", retriable=False)
    assert _kind(err, "openai") == CREDIT


def test_negative_a_mid_stream_frame_of_another_kind_never_rotates():
    err = TurnError(code="stream_error", message="The server had an error", retriable=False)
    assert _kind(err, "openai") == NOT_KEY_SPECIFIC


def test_a_rate_limited_code_with_no_status_is_rate():
    assert _kind(TurnError("rate_limited", "slow down", True), "openai") == RATE


def test_a_dropped_connection_is_not_key_specific_but_transient():
    verdict = classify(TurnError("connection_error", "reset", True), "openai")
    assert verdict.kind == NOT_KEY_SPECIFIC and verdict.transient


@pytest.mark.parametrize("err", [None, ValueError("x"), "a string"])
def test_odd_errors_never_crash(err):
    assert classify(err, "openai").kind == NOT_KEY_SPECIFIC


def test_a_huge_body_is_classified_without_crashing():
    body = json.dumps({"error": {"message": "insufficient_quota " + "x" * 2_000_000}})
    assert _kind(_err(429, body), "openai") == CREDIT


def test_key_specific_property():
    assert classify(_err(429, "{}"), "openai").key_specific
    assert not classify(_err(400, "{}"), "openai").key_specific


# ===================================================== TurnError's new fields

def test_turn_error_new_fields_default_to_none():
    err = TurnError("x", "y")
    assert err.status is None and err.retry_after_s is None


def test_turn_error_equality_and_hash_ignore_the_new_fields():
    a = TurnError("rate_limited", "m", True, status=429, retry_after_s=5.0)
    b = TurnError("rate_limited", "m", True)
    assert a == b and hash(a) == hash(b) and repr(a) == repr(b)


def test_negative_single_key_429_still_takes_todays_same_key_retry(monkeypatch):
    """A single-key send is unchanged: a retriable 429 carrying the new
    fields is still re-sent on the same key by _retry_on_transient."""
    from server.engine_rebuild import api_client
    monkeypatch.setattr(api_client.asyncio, "sleep", AsyncMock())
    calls = []

    async def fn(_ctx):
        calls.append(1)
        if len(calls) == 1:
            raise TurnError("rate_limited", "429", True, status=429, retry_after_s=3.0)
        if False:
            yield None

    async def run():
        return [ev async for ev in api_client._retry_on_transient(fn, object())]
    events = asyncio.run(run())
    assert len(calls) == 2
    assert not any(isinstance(e, TurnError) for e in events)


# ================================================ the bridges carry the fields

def _ctx(provider_value, model_id):
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=(), enabled_tools=(),
        model_config=ModelConfig(model_id=model_id, provider=Provider(provider_value),
                                 max_output_tokens=1024, supports_thinking=False,
                                 supports_vision=False, supports_effort=False,
                                 context_window=128_000),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None, api_key="fixture-key-not-real")


def _http_client(status, body, headers):
    """An httpx.AsyncClient stand-in whose stream answers ``status``."""
    response = MagicMock()
    response.status_code = status
    response.headers = httpx.Headers(headers)
    response.aread = AsyncMock(return_value=body.encode("utf-8"))
    stream = MagicMock()
    stream.__aenter__ = AsyncMock(return_value=response)
    stream.__aexit__ = AsyncMock(return_value=None)
    client = MagicMock()
    client.return_value.__aenter__ = AsyncMock(return_value=client.return_value)
    client.return_value.__aexit__ = AsyncMock(return_value=None)
    client.return_value.stream = MagicMock(return_value=stream)
    return client


def _drain(gen):
    async def run():
        async for _ev in gen:
            pass
    with pytest.raises(TurnError) as raised:
        asyncio.run(run())
    return raised.value


OPENAI_RPM = json.dumps({"error": {"message": "Rate limit reached", "code": "rate_limit_exceeded"}})


@pytest.mark.parametrize("module, fn, provider, model", [
    ("openai_stream", "stream_openai", "openai", "gpt-4o"),
    ("xai_stream", "stream_xai", "xai", "grok-4"),
    ("deepseek_stream", "stream_deepseek", "deepseek", "deepseek-chat"),
])
def test_http_bridge_429_carries_status_retry_after_and_body(module, fn, provider, model):
    import importlib
    mod = importlib.import_module(f"server.engine_rebuild.{module}")
    client = _http_client(429, OPENAI_RPM, {"retry-after": "7"})
    with patch(f"server.engine_rebuild.{module}.httpx.AsyncClient", client):
        err = _drain(getattr(mod, fn)(_ctx(provider, model)))
    assert err.status == 429 and err.retry_after_s == 7.0
    assert err.upstream_body == OPENAI_RPM
    assert err.retriable is True          # today's same-key retry is unchanged


def test_responses_bridge_error_carries_the_fields():
    from server.engine_rebuild.responses_stream_http import _raise_http_error
    with pytest.raises(TurnError) as raised:
        _raise_http_error(429, OPENAI_RPM, {"retry-after-ms": "1500"})
    err = raised.value
    assert err.status == 429 and err.retry_after_s == 1.5 and err.upstream_body == OPENAI_RPM
    assert err.retriable is True


def test_responses_bridge_still_accepts_two_arguments():
    from server.engine_rebuild.responses_stream_http import _raise_http_error
    with pytest.raises(TurnError) as raised:
        _raise_http_error(400, "{}")
    assert raised.value.status == 400 and raised.value.retry_after_s is None


def test_responses_stream_passes_the_headers(monkeypatch):
    """The Responses bridge's real call site hands the headers on."""
    import inspect
    from server.engine_rebuild import responses_stream
    src = inspect.getsource(responses_stream)
    assert ('_raise_http_error(response.status_code, body_text, getattr(response, "headers", None))'
            in src)


def test_vertex_bridge_429_carries_status_and_retry_after():
    from server.engine_rebuild.vertex_stream import stream_vertex
    body = json.dumps(_google(429, "RESOURCE_EXHAUSTED", "Resource exhausted.", [_retry_info("12s")]))
    client = _http_client(429, body, {})
    ctx = _ctx("vertex", "publishers/google/models/gemini-2.5-flash")
    with patch("server.engine_rebuild.vertex_stream.httpx.AsyncClient", client):
        err = _drain(stream_vertex(ctx))
    assert err.status == 429 and err.retry_after_s == 12.0 and "RESOURCE_EXHAUSTED" in err.upstream_body
    assert err.retriable is False           # Vertex's 429 rule (argonglobal) is unchanged


def test_vertex_bridge_reads_a_retry_after_header_too():
    from server.engine_rebuild.vertex_stream import stream_vertex
    body = json.dumps(_google(429, "RESOURCE_EXHAUSTED", "Resource exhausted."))
    client = _http_client(429, body, {"retry-after": "30"})
    ctx = _ctx("vertex", "publishers/google/models/gemini-2.5-flash")
    with patch("server.engine_rebuild.vertex_stream.httpx.AsyncClient", client):
        err = _drain(stream_vertex(ctx))
    assert err.retry_after_s == 30.0


def _genai_client_raising(exc):
    class _Models:
        async def generate_content_stream(self, **_k):
            raise exc

    class _Client:
        def __init__(self, **_k):
            self.aio = type("A", (), {"models": _Models()})()
    return _Client


def test_google_bridge_keeps_the_body_status_and_retry_delay(monkeypatch):
    from google.genai import errors as genai_errors
    from server.engine_rebuild import google_stream
    raw = json.dumps(_google(429, "RESOURCE_EXHAUSTED", GOOGLE_RATE_WORDS, [_retry_info("17s")]))
    exc = genai_errors.ClientError(429, {"message": raw, "status": "Too Many Requests"}, None)
    monkeypatch.setattr(google_stream.genai, "Client", _genai_client_raising(exc))
    err = _drain(google_stream.stream_google(_ctx("google", "gemini-2.5-flash")))
    assert err.status == 429 and err.retry_after_s == 17.0
    assert "RESOURCE_EXHAUSTED" in err.upstream_body
    assert err.retriable is True            # today's single-key retry is unchanged
    assert classify(err, "google").kind == RATE


def test_google_bridge_free_tier_refusal_is_still_final_for_one_key(monkeypatch):
    """Fold 7: the free-tier rule stays for a single key (not retried); the
    pool reads the classifier instead, which names the model it cannot reach."""
    from google.genai import errors as genai_errors
    from server.engine_rebuild import google_stream
    rec = json.loads((ROOT / "docs/superpowers/handbacks/"
                      "2026-10-25-argonrow-free-key-refusal.json").read_text(encoding="utf-8"))
    exc = genai_errors.ClientError(429, rec["provider_error"]["details"], None)
    monkeypatch.setattr(google_stream.genai, "Client", _genai_client_raising(exc))
    err = _drain(google_stream.stream_google(_ctx("google", "gemini-4-argon")))
    assert err.retriable is False
    assert classify(err, "google").kind == CANNOT_REACH_MODEL


def test_anthropic_retry_after_is_read_through_the_chained_sdk_error():
    """Anthropic's bridge is unchanged: the classifier reads the SDK error the
    TurnError is raised from (its status and retry-after header)."""
    import anthropic
    from server.engine_rebuild import anthropic_stream
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"type": "error", "error": {"type": "rate_limit_error", "message": "rate limit"}}
    resp = httpx.Response(429, headers={"retry-after": "21"}, json=body, request=req)
    exc = anthropic.RateLimitError("rate limit", response=resp, body=body)

    class _Stream:
        async def __aenter__(self):
            raise exc

        async def __aexit__(self, *a):
            return None

    client = MagicMock()
    client.messages.stream = MagicMock(return_value=_Stream())
    ctx = _ctx("anthropic", "claude-sonnet-4-5")
    err = _drain(anthropic_stream._stream_attempt(client, ctx, {}, 0))
    verdict = classify(err, "anthropic")
    assert verdict.kind == RATE and verdict.retry_after_s == 21.0 and verdict.status == 429


def test_anthropic_credit_400_is_read_through_the_chained_sdk_error():
    import anthropic
    from server.engine_rebuild import anthropic_stream
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(400, json=ANT_CREDIT, request=req)
    exc = anthropic.BadRequestError("credit", response=resp, body=ANT_CREDIT)

    class _Stream:
        async def __aenter__(self):
            raise exc

        async def __aexit__(self, *a):
            return None

    client = MagicMock()
    client.messages.stream = MagicMock(return_value=_Stream())
    err = _drain(anthropic_stream._stream_attempt(client, _ctx("anthropic", "claude-sonnet-4-5"), {}, 0))
    assert classify(err, "anthropic").kind == CREDIT
