"""sf-1b: live roster listing (every provider, Gemini credential-aware) and
Azure OpenAI as a provider on the existing ``openai`` path.

Plan: docs/PLANS/done/ide-phone/2026-09-19-pf3c-settings-feedback-wave-2-the-la-read-the-contact-sheet.md
(decisions 11-13). Dispatch done-tests 1-4, both polarities. No network: every
provider call is an injected fake or an httpx MockTransport.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from server.engine_rebuild.capabilities import roster_listing
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.capabilities.adapters import azure_openai
from server.engine_rebuild.utils.endpoint_url import join_endpoint

ROOT = Path(__file__).resolve().parents[1]
SECRET = "sk-SECRET-never-in-payload-1234"


def _dm(model_id: str, name: str = "") -> DiscoveredModel:
    return DiscoveredModel(model_id=model_id, display_name=name)


def _ok(*ids):
    async def discover(key, base):
        assert key or base, "a credential must reach the adapter"
        return [_dm(i, i.upper()) for i in ids]
    return discover


def _boom(exc=httpx.ConnectError):
    async def discover(key, base):
        raise exc("carries " + SECRET)
    return discover


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Done-test 1: every provider's live list populates (roster functions)
# ---------------------------------------------------------------------------

_CLOUD = ["anthropic", "openai", "xai", "deepseek"]
_LOCAL = ["ollama", "lmstudio", "openai_compat"]


@pytest.mark.parametrize("provider", _CLOUD + _LOCAL)
def test_every_provider_lists_live_from_saved_credential(provider):
    adapter_key, label = roster_listing._PROVIDER_SURFACES[provider]
    rec = {"provider": provider, "api_key": "" if provider in _LOCAL else SECRET,
           "base_url": "http://127.0.0.1:11434" if provider in _LOCAL else ""}
    out = _run(roster_listing.list_live_models(
        provider, [rec], adapters={adapter_key: _ok(f"{provider}-m1", f"{provider}-m2")}))
    assert out["live"] is True
    assert [m["model_id"] for m in out["models"]] == [f"{provider}-m1", f"{provider}-m2"]
    assert all(m["sources"] == [label] for m in out["models"])
    assert SECRET not in json.dumps(out)


@pytest.mark.parametrize("provider", _CLOUD)
def test_provider_failure_is_reported_never_raised_never_leaks_key(provider):
    adapter_key, _ = roster_listing._PROVIDER_SURFACES[provider]
    out = _run(roster_listing.list_live_models(
        provider, [{"provider": provider, "api_key": SECRET}],
        adapters={adapter_key: _boom()}))
    assert out["live"] is False and out["models"] == []
    assert out["sources"][0]["ok"] is False
    assert out["sources"][0]["error"] == "ConnectError"
    assert SECRET not in json.dumps(out)


def test_no_saved_credential_means_no_sources():
    out = _run(roster_listing.list_live_models(
        "xai", [{"provider": "anthropic", "api_key": SECRET}],
        adapters={"xai": _ok("grok-x")}))
    assert out == {"provider": "xai", "models": [], "sources": [], "live": False}


def test_cloud_adapter_never_receives_record_base_url():
    seen = []

    async def discover(key, base):
        seen.append(base)
        return []
    _run(roster_listing.list_live_models(
        "xai", [{"provider": "xai", "api_key": SECRET,
                 "base_url": "https://api.openai.com/v1"}],
        adapters={"xai": discover}))
    assert seen == [""]


def test_manifest_providers_all_have_a_listing_surface():
    """Every provider the Settings roster offers maps to a live surface, the
    Gemini pair, Azure, or the SDK-owned claude_code catalog -- none silently
    unlisted."""
    src = (ROOT / "js/components/settings/roster-cards.js").read_text(encoding="utf-8")
    import re
    block = src[src.index("var PROVIDERS = ["):]
    block = block[:block.index("];")]
    offered = set(re.findall(r"id: '([a-z_]+)'", block)) | (
        {"azure_openai"} if "AZURE_ID" in block else set())
    handled = (set(roster_listing._PROVIDER_SURFACES) | set(roster_listing.GEMINI_PROVIDERS)
               | {"azure_openai", "claude_code"})
    assert offered, "parsed no providers"
    assert offered <= handled, offered - handled


# ---------------------------------------------------------------------------
# Done-test 2: Gemini -- AI Studio unchanged, Vertex tagged, both = union
# ---------------------------------------------------------------------------

def _verify_ok(*ids):
    calls = []

    async def verify(key):
        calls.append(key)
        return {"models": [{"model_id": i, "display_name": i, "verified": True}
                           for i in ids] + [{"model_id": "unverified-x", "verified": False}]}
    verify.calls = calls
    return verify


def test_ai_studio_key_uses_ai_studio_path_only():
    verify = _verify_ok("gemini-v")
    out = _run(roster_listing.list_live_models(
        "google", [{"provider": "google", "api_key": "studio", "model": "gemini-2.5-pro"}],
        adapters={"google_ai_studio": _ok("gemini-2.5-pro")}, verify=verify))
    assert verify.calls == []
    assert out["models"] == [{"model_id": "gemini-2.5-pro", "display_name": "GEMINI-2.5-PRO",
                              "sources": [roster_listing.SOURCE_AI_STUDIO]}]


def test_vertex_credential_lists_verified_models_with_vertex_tag():
    verify = _verify_ok("gemini-3-pro", "gemini-2.5-flash")
    studio_calls = []

    async def studio(key, base):
        studio_calls.append(key)
        return []
    out = _run(roster_listing.list_live_models(
        "vertex", [{"provider": "vertex", "api_key": "vx",
                    "model": "publishers/google/models/gemini-2.5-flash"}],
        adapters={"google_ai_studio": studio}, verify=verify))
    assert studio_calls == [] and verify.calls == ["vx"]
    ids = [m["model_id"] for m in out["models"]]
    assert ids == ["gemini-2.5-flash", "gemini-3-pro"]
    assert "unverified-x" not in ids
    assert all(m["sources"] == [roster_listing.SOURCE_VERTEX] for m in out["models"])
    assert roster_listing.SOURCE_VERTEX.startswith("from Vertex, ")


def test_both_credentials_union_without_duplicates():
    verify = _verify_ok("gemini-2.5-pro", "gemini-vertex-only")
    records = [
        {"provider": "google", "api_key": "studio", "model": "gemini-2.5-pro"},
        {"provider": "vertex", "api_key": "vx", "model": "gemini-2.5-pro"},
    ]
    out = _run(roster_listing.list_live_models(
        "google", records,
        adapters={"google_ai_studio": _ok("gemini-2.5-pro", "gemini-studio-only")},
        verify=verify))
    ids = [m["model_id"] for m in out["models"]]
    # Negative polarity: a duplicate id appearing twice fails this line.
    assert len(ids) == len(set(ids)) == 3
    shared = next(m for m in out["models"] if m["model_id"] == "gemini-2.5-pro")
    assert shared["sources"] == [roster_listing.SOURCE_AI_STUDIO, roster_listing.SOURCE_VERTEX]
    assert {s["label"] for s in out["sources"]} == {
        roster_listing.SOURCE_AI_STUDIO, roster_listing.SOURCE_VERTEX}


def test_union_dedupes_vertex_prefixed_ids():
    u = roster_listing._Union()
    u.add("publishers/google/models/gemini-x", "", "a")
    u.add("gemini-x", "", "b")
    assert [m["model_id"] for m in u.models()] == ["gemini-x"]
    assert u.models()[0]["sources"] == ["a", "b"]


def test_google_record_key_failing_ai_studio_is_tried_on_vertex():
    verify = _verify_ok("gemini-2.5-flash")
    out = _run(roster_listing.list_live_models(
        "google", [{"provider": "google", "api_key": "vertex-class", "model": "gemini-2.5-flash"}],
        adapters={"google_ai_studio": _boom(httpx.HTTPStatusError.__base__)}, verify=verify))
    assert verify.calls == ["vertex-class"]
    assert [m["model_id"] for m in out["models"]] == ["gemini-2.5-flash"]


# ---------------------------------------------------------------------------
# Azure OpenAI -- endpoint hygiene, deployments, keys never offered to OpenAI
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [
    "https://res.openai.azure.com", "https://res.openai.azure.com/",
    "res.openai.azure.com/openai/v1/", "https://RES.openai.azure.com/openai"])
def test_normalize_endpoint_accepts_pasted_forms(raw):
    assert azure_openai.normalize_endpoint(raw) == "https://res.openai.azure.com"


@pytest.mark.parametrize("raw", [
    "", "http://res.openai.azure.com", "https://evil.example.com",
    "https://169.254.169.254", "https://res.openai.azure.com.evil.io"])
def test_normalize_endpoint_refuses_non_azure(raw):
    with pytest.raises(azure_openai.AzureEndpointError):
        azure_openai.normalize_endpoint(raw)


def test_chat_base_url_with_and_without_api_version():
    assert azure_openai.chat_base_url("res.openai.azure.com") == \
        "https://res.openai.azure.com/openai/v1"
    assert azure_openai.chat_base_url("res.openai.azure.com", "preview") == \
        "https://res.openai.azure.com/openai/v1?api-version=preview"
    with pytest.raises(azure_openai.AzureEndpointError):
        azure_openai.chat_base_url("res.openai.azure.com", "bad version")


def test_map_deployments_rejects_per_entry():
    raw = {"data": [{"id": "prod-4o", "model": "gpt-4o"}, {"id": ""}, "junk",
                    {"id": "mini"}, {"model": "no-id"}]}
    assert azure_openai.map_deployments(raw) == [
        {"deployment": "prod-4o", "model": "gpt-4o"}, {"deployment": "mini", "model": ""}]
    assert azure_openai.map_deployments("not a dict") == []


def test_list_deployments_request_shape_and_key_header():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("api-key")
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"id": "d1", "model": "gpt-4.1"}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await azure_openai.list_deployments("res.openai.azure.com", SECRET, client=c)
    rows = _run(go())
    assert rows == [{"deployment": "d1", "model": "gpt-4.1"}]
    assert seen["url"] == ("https://res.openai.azure.com/openai/deployments"
                           "?api-version=" + azure_openai.DEPLOYMENTS_API_VERSION)
    assert seen["key"] == SECRET and seen["auth"] is None
    assert SECRET not in seen["url"]


def test_list_deployments_raises_on_http_failure():
    async def go():
        t = httpx.MockTransport(lambda r: httpx.Response(401, json={}))
        async with httpx.AsyncClient(transport=t) as c:
            return await azure_openai.list_deployments("res.openai.azure.com", "k", client=c)
    with pytest.raises(httpx.HTTPStatusError):
        _run(go())


def test_azure_record_is_never_listed_as_openai():
    azure = {"provider": "openai", "api_key": "azure-key",
             "base_url": "https://res.openai.azure.com/openai/v1"}
    plain = {"provider": "openai", "api_key": "openai-key", "base_url": ""}
    assert roster_listing.is_azure_openai_record(azure)
    assert not roster_listing.is_azure_openai_record(plain)
    seen = []

    async def discover(key, base):
        seen.append(key)
        return []
    _run(roster_listing.list_live_models("openai", [azure, plain],
                                         adapters={"openai": discover}))
    assert seen == ["openai-key"]


# ---------------------------------------------------------------------------
# Done-test 3: an Azure chat turn is the openai bridge + base URL + api-version
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("base,path,want", [
    ("https://h/openai/v1", "/responses", "https://h/openai/v1/responses"),
    ("https://h/openai/v1?api-version=preview", "/responses",
     "https://h/openai/v1/responses?api-version=preview"),
    ("https://h/openai/v1/?api-version=v1", "/models",
     "https://h/openai/v1/models?api-version=v1"),
])
def test_join_endpoint_keeps_query_after_path(base, path, want):
    assert join_endpoint(base, path) == want


@pytest.mark.asyncio
async def test_azure_chat_turn_goes_through_openai_bridge_with_api_version(monkeypatch):
    import test_recordprovider_custom_endpoint as rp
    from server.engine_rebuild.model_router import Provider
    from server.engine_rebuild.openai_stream import stream_openai
    from server.engine_rebuild.responses_stream import stream_responses

    base = azure_openai.chat_base_url("res.openai.azure.com", "preview")
    client = rp._patch_both_http(monkeypatch)
    config, api_key, err = rp._parse(monkeypatch, provider="openai", model="my-prod-deploy",
                                     api_key=SECRET, base_url=base)
    assert err is None and config.model_config.provider is Provider.OPENAI
    routed = await rp._routed_fn(monkeypatch, rp._turn_from_parse(config, api_key))
    assert routed is stream_responses and routed is not stream_openai
    call = client.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://res.openai.azure.com/openai/v1/responses?api-version=preview"
    assert call["json"]["model"] == "my-prod-deploy"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"


# ---------------------------------------------------------------------------
# Done-test 3: usage fields map to telemetry; a missing field never crashes
# ---------------------------------------------------------------------------

def test_azure_usage_mapping_entry_resolves_to_real_reader():
    import importlib
    from server.engine_rebuild import cache_telemetry
    bridge, reader, status = cache_telemetry.USAGE_MAPPING_POSITIONS["azure_openai"]
    assert (bridge, reader) == ("responses_stream", "read_responses_cache_usage")
    assert status in ("DOCUMENTED", "PARTIAL")
    importlib.import_module(f"server.engine_rebuild.{bridge}")
    mod = importlib.import_module("server.engine_rebuild.cache_usage_mapping")
    assert callable(getattr(mod, reader))


def test_every_mapping_position_names_a_real_bridge_and_reader():
    import importlib
    from server.engine_rebuild import cache_telemetry
    mapping = importlib.import_module("server.engine_rebuild.cache_usage_mapping")
    for provider, (bridge, reader, _s) in cache_telemetry.USAGE_MAPPING_POSITIONS.items():
        mod = importlib.import_module(f"server.engine_rebuild.{bridge}")
        assert reader is None or hasattr(mapping, reader) or hasattr(mod, reader), provider


def test_azure_usage_payload_maps_cached_tokens():
    from server.engine_rebuild.cache_usage_mapping import read_responses_cache_usage
    got = read_responses_cache_usage({"input_tokens": 1200, "output_tokens": 40,
                                      "input_tokens_details": {"cached_tokens": 1024}})
    assert got is not None
    assert got.cache_read_tokens == 1024


@pytest.mark.parametrize("usage", [
    {"input_tokens": 1200, "output_tokens": 40},
    {"input_tokens": 1200, "input_tokens_details": None},
    {"input_tokens_details": {}},
    {}, None, "garbage"])
def test_azure_usage_missing_field_is_no_telemetry_not_a_crash(usage):
    from server.engine_rebuild.cache_usage_mapping import read_responses_cache_usage
    assert read_responses_cache_usage(usage) is None


# ---------------------------------------------------------------------------
# Routes: live-models (POST, moved off GET 2026-09-23) and azure-deployments (POST)
# ---------------------------------------------------------------------------

class _Sent:
    def __init__(self):
        self.status = None
        self.body = None


def _wire(monkeypatch, route, body=None, records=()):
    sent = _Sent()

    def send(handler, data, status=200):
        sent.status, sent.body = status, data
    monkeypatch.setattr(route, "send_json_response", send)
    monkeypatch.setattr(route, "send_json_error",
                        lambda h, m, status=500: send(h, {"ok": False, "error": m}, status))
    monkeypatch.setattr(route, "read_json_body", lambda h: body)
    monkeypatch.setattr(route, "_saved_records", lambda: list(records))
    return sent


def test_live_models_get_is_405_and_calls_nothing(monkeypatch):
    """live-models moved off GET 2026-09-23 (livemodelsget): it reaches saved
    keys and writes the L2 cache, so a GET answers 405 and never touches
    ``list_live_models`` / the cache writer."""
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route)
    called = []

    def _trap(*a, **k):
        called.append((a, k))

    monkeypatch.setattr(roster_listing, "list_live_models", _trap)
    monkeypatch.setattr(route, "write_models", _trap)
    assert route.handle_get(object(), route._PREFIX + "live-models", {}) is True
    assert sent.status == 405
    assert called == [], "GET must reach neither the listing call nor the cache write"


def test_live_models_route_requires_provider(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route, body={})
    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 400


def test_live_models_route_returns_listing(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route, body={"provider": "xai"},
                 records=[{"provider": "xai", "api_key": SECRET}])
    monkeypatch.setattr(roster_listing, "ADAPTERS", {"xai": _ok("grok-5")})
    written = []
    monkeypatch.setattr(route, "write_models",
                        lambda models, **k: written.append(list(models)))
    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 200
    assert [m["model_id"] for m in sent.body["models"]] == ["grok-5"]
    assert SECRET not in json.dumps(sent.body)
    assert written and [m.model_id for m in written[0]] == ["grok-5"], (
        "POST live-models must still write the L2 cache")


def test_azure_deployments_route_ok_and_key_never_echoed(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route, body={"endpoint": "res.openai.azure.com",
                                           "api_key": SECRET, "api_version": ""})

    async def fake(endpoint, key):
        assert key == SECRET
        return [{"deployment": "d1", "model": "gpt-4.1"}]
    monkeypatch.setattr(route.azure_openai, "list_deployments", fake)
    assert route.handle_post(object(), route._PREFIX + "azure-deployments") is True
    assert sent.status == 200 and sent.body["ok"] is True
    assert sent.body["chat_base_url"] == "https://res.openai.azure.com/openai/v1"
    assert sent.body["deployments"] == [{"deployment": "d1", "model": "gpt-4.1"}]
    assert SECRET not in json.dumps(sent.body)


def test_azure_deployments_route_failure_is_typed_fallback(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route, body={"endpoint": "res.openai.azure.com",
                                           "api_key": SECRET})

    async def fake(endpoint, key):
        raise httpx.ConnectError("boom " + SECRET)
    monkeypatch.setattr(route.azure_openai, "list_deployments", fake)
    route.handle_post(object(), route._PREFIX + "azure-deployments")
    assert sent.status == 200 and sent.body["ok"] is False
    assert sent.body["deployments"] == []
    assert "ConnectError" in sent.body["error"] and SECRET not in json.dumps(sent.body)


@pytest.mark.parametrize("body,fragment", [
    ({"endpoint": "https://evil.example.com", "api_key": "k"}, "Azure OpenAI endpoint"),
    ({"endpoint": "res.openai.azure.com"}, "API key"),
])
def test_azure_deployments_route_400s_in_plain_english(monkeypatch, body, fragment):
    import server.routes.engine_rebuild_agent_capabilities as route
    sent = _wire(monkeypatch, route, body=body)
    route.handle_post(object(), route._PREFIX + "azure-deployments")
    assert sent.status == 400 and fragment in sent.body["error"]


def test_azure_deployments_saved_key_only_from_an_azure_record(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route
    records = [{"id": "plain", "provider": "openai", "api_key": "openai-key", "base_url": ""},
               {"id": "az", "provider": "openai", "api_key": "azure-key",
                "base_url": "https://res.openai.azure.com/openai/v1"}]
    _wire(monkeypatch, route, records=records)
    assert route._azure_key({"key_from_agent": "az"}) == "azure-key"
    assert route._azure_key({"key_from_agent": "plain"}) == ""


# ---------------------------------------------------------------------------
# Done-test 4: snapshot row, manifest entry and guide entries are present
# ---------------------------------------------------------------------------

def test_snapshot_row_present():
    text = (ROOT / "docs/Master-Project-Guide/rebuild/integrations/"
            "provider-capability-snapshot.md").read_text(encoding="utf-8")
    assert "Azure OpenAI" in text and "sf-1b" in text


def test_manifest_invents_no_entry_for_azure_deployment_names():
    """The manifest is keyed by model-id PREFIX, not by provider. An Azure
    deployment name is user-chosen, so a prefix entry would either never match
    or misclassify a public id; the recordprovider ruling keeps a deployment at
    the UNKNOWN capability floor with only the provider corrected. This test
    fails the day someone adds an ``azure`` prefix without revisiting that."""
    from server.engine_rebuild.model_router import Provider, get_model_config
    data = json.loads((ROOT / "server/engine_rebuild/capabilities/manifest_data.json")
                      .read_text(encoding="utf-8"))
    assert not [k for k in data["entries"] if k.lower().startswith("azure")]
    assert get_model_config("azure-my-prod-deploy").provider is Provider.UNKNOWN


def test_rebuild_guide_entry_present():
    guide = ROOT / "docs/Master-Project-Guide/rebuild"
    hits = [p for p in guide.rglob("*.md")
            if "azure-deployments" in p.read_text(encoding="utf-8", errors="ignore")
            and "live-models" in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits, "no Rebuild guide documents the sf-1b routes"
