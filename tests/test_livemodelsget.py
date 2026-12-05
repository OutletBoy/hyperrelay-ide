"""
livemodelsget: live-models moves from GET to POST (fire 47).

Plan: docs/PLANS/done/ide-phone/2026-09-23-livemodelsget-a-read-never-spends-or-writes.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-livemodelsget-implement.md

D3, both polarities:
  - POST /api/engine-rebuild/agent-capabilities/live-models (provider in the
    body) lists the mocked provider's models and writes the L2 cache.
  - GET on the same tail is 405 and reaches neither the listing call nor the
    cache write.

The "picker still fills" polarity (D3's third clause) is a JS/DOM concern and
lives in tests/settings_redesign/test_sf1b_roster_functions.js (every roster
provider, run with node), plus the 405-never-silently-empties test added
there per ADDENDUM 1(2).

No network, no real key: every provider call here is an injected fake
(ADAPTERS monkeypatched), never a real adapter or a saved credential.
"""
from __future__ import annotations

import json

import server.routes.engine_rebuild_agent_capabilities as route
from server.engine_rebuild.capabilities import roster_listing
from server.engine_rebuild.capabilities.adapters import DiscoveredModel

FAKE_KEY = "sk-fake-never-a-real-key-0000"


class _Sent:
    def __init__(self):
        self.status = None
        self.body = None


def _wire(monkeypatch, body=None, records=()):
    """Mirrors the _wire helper in tests/test_sf1b_roster_listing_and_azure.py
    -- kept local here so this file names its own D3 contract standalone."""
    sent = _Sent()

    def send(handler, data, status=200):
        sent.status, sent.body = status, data
    monkeypatch.setattr(route, "send_json_response", send)
    monkeypatch.setattr(route, "send_json_error",
                        lambda h, m, status=500: send(h, {"ok": False, "error": m}, status))
    monkeypatch.setattr(route, "read_json_body", lambda h: body)
    monkeypatch.setattr(route, "_saved_records", lambda: list(records))
    return sent


def _fake_discover(*ids):
    async def discover(key, base):
        assert key or base, "a credential must reach the adapter"
        return [DiscoveredModel(model_id=i, display_name=i.upper()) for i in ids]
    return discover


# ---------------------------------------------------------------------------
# D3, polarity 1: POST lists the mocked provider's models and writes the cache
# ---------------------------------------------------------------------------

def test_post_live_models_lists_the_mocked_provider_and_writes_the_cache(monkeypatch):
    sent = _wire(monkeypatch, body={"provider": "xai"},
                 records=[{"provider": "xai", "api_key": FAKE_KEY}])
    monkeypatch.setattr(roster_listing, "ADAPTERS",
                        {"xai": _fake_discover("grok-live-today")})
    written = []
    monkeypatch.setattr(route, "write_models",
                        lambda models, **k: written.append(list(models)))

    assert route.handle_post(object(), route._PREFIX + "live-models") is True

    assert sent.status == 200
    ids = [m["model_id"] for m in sent.body["models"]]
    assert ids == ["grok-live-today"], "the mocked live-only model must appear"
    assert FAKE_KEY not in json.dumps(sent.body)
    assert written and [m.model_id for m in written[0]] == ["grok-live-today"], (
        "POST live-models must write the L2 cache (on_discovered -> write_models)")


def test_post_live_models_requires_a_provider(monkeypatch):
    sent = _wire(monkeypatch, body={})
    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 400


def test_post_live_models_rejects_a_non_dict_body(monkeypatch):
    sent = _wire(monkeypatch, body=["not", "a", "dict"])
    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 400


def test_post_live_models_per_provider_adapter_failure_is_200_not_500(monkeypatch):
    """A single provider's adapter raising is caught INSIDE list_live_models
    (roster_listing._run_adapter) and reported as an un-ok source, never
    raised -- so this is a 200 with an honest failed source, not a 500."""
    sent = _wire(monkeypatch, body={"provider": "xai"},
                 records=[{"provider": "xai", "api_key": FAKE_KEY}])

    async def boom(key, base):
        raise ConnectionError("carries " + FAKE_KEY)
    monkeypatch.setattr(roster_listing, "ADAPTERS", {"xai": boom})
    written = []
    monkeypatch.setattr(route, "write_models", lambda *a, **k: written.append(1))

    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 200
    assert sent.body["models"] == [] and sent.body["sources"][0]["ok"] is False
    assert FAKE_KEY not in json.dumps(sent.body)
    assert not written, "no successful source means no cache write"


def test_post_live_models_unexpected_failure_is_500_never_leaks_the_key(monkeypatch):
    """A failure ABOVE the per-provider try/except (list_live_models itself
    raising) is the route's own last-resort sanitizer: 500, class name only."""
    sent = _wire(monkeypatch, body={"provider": "xai"},
                 records=[{"provider": "xai", "api_key": FAKE_KEY}])

    def boom(*a, **k):
        raise RuntimeError("carries " + FAKE_KEY)
    monkeypatch.setattr(roster_listing, "list_live_models", boom)
    written = []
    monkeypatch.setattr(route, "write_models", lambda *a, **k: written.append(1))

    assert route.handle_post(object(), route._PREFIX + "live-models") is True
    assert sent.status == 500
    assert FAKE_KEY not in json.dumps(sent.body)
    assert not written, "a failed listing must not reach the cache write"


# ---------------------------------------------------------------------------
# D3, polarity 2: GET is 405 and calls nothing
# ---------------------------------------------------------------------------

def test_get_live_models_is_405(monkeypatch):
    sent = _wire(monkeypatch)
    assert route.handle_get(object(), route._PREFIX + "live-models", {}) is True
    assert sent.status == 405


def test_get_live_models_calls_neither_the_listing_nor_the_cache_write(monkeypatch):
    sent = _wire(monkeypatch)
    called = []

    def _trap(*a, **k):
        called.append((a, k))

    monkeypatch.setattr(roster_listing, "list_live_models", _trap)
    monkeypatch.setattr(route, "write_models", _trap)
    assert route.handle_get(object(), route._PREFIX + "live-models", {}) is True
    assert sent.status == 405
    assert called == [], "a GET must reach neither list_live_models nor write_models"


def test_get_live_models_left_the_get_surface_entirely():
    """The originblind census (tests/test_originblind_cors.py::
    test_every_write_a_GET_can_reach_is_known_and_named) only walks
    handle_get/_get_* functions; a lingering _get_live_models would put the
    write straight back in that census under a different route's name."""
    assert not hasattr(route, "_get_live_models"), (
        "a _get_live_models function reintroduces the GET-reachable write "
        "the originblind census exists to catch")
    assert hasattr(route, "_post_live_models")
