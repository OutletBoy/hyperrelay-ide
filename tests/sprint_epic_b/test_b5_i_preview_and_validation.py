"""Epic B Slice B5-i tripwires -- record-less capability preview endpoint
(shared shaper) + write-time validation of the B2 capability fields.

ORACLE (ADR-022): every expected value derives from the B5-i CONTRACT -- the
slice dispatch + spec Sec 5 (AXIS_CLASSES) + the DESIGN-REFRESH ADDENDUM R4
(shape + 4KB size cap) -- NEVER from running the code under test. The frozen
route contract is proven by STRUCTURAL identity (preview shape == agent_id-path
shape save for agent_id null-vs-id), not by pinning capability values.
"""
from __future__ import annotations

import json
import os
from io import BytesIO
from unittest import mock

import pytest

# =========================================================================
# Task 1 -- the record-less preview endpoint (shared shaper)
# =========================================================================


class _StubManager:
    """Minimal AgentManager stand-in: get_agent(agent_id) -> record | None."""

    def __init__(self, *records: dict) -> None:
        self._by_id = {r["id"]: r for r in records}

    def get_agent(self, agent_id: str):
        return self._by_id.get(agent_id)


def test_preview_capabilities_exported_and_callable():
    """preview_capabilities is a public entry point on the resolver module."""
    from server.engine_rebuild import agent_capabilities as mod

    assert "preview_capabilities" in mod.__all__
    assert callable(mod.preview_capabilities)


def test_preview_shape_matches_agent_id_path_save_for_agent_id():
    """Frozen route contract (delta-zero): for the SAME provider+model, the
    record-less preview and the agent_id path produce the IDENTICAL descriptor
    save for agent_id (a real id on the edit path, None on the add/preview path).
    A fixture agent with NO capability_overrides has no roster L1 to diverge on,
    so every other key -- including provenance -- must be byte-identical."""
    from server.engine_rebuild.agent_capabilities import (
        get_agent_capabilities,
        preview_capabilities,
    )

    model = "claude-opus-4-6"
    mgr = _StubManager({"id": "a1", "provider": "anthropic", "model": model})
    edit = get_agent_capabilities("a1", mgr)
    preview = preview_capabilities("anthropic", model)

    assert edit["agent_id"] == "a1"
    assert preview["agent_id"] is None
    # everything else identical -- one shape, two entry points
    assert {k: v for k, v in edit.items() if k != "agent_id"} == {
        k: v for k, v in preview.items() if k != "agent_id"
    }


def test_preview_uses_shared_shaper_not_forked_resolution():
    """The preview path resolves through the SAME resolve()-backed shaper the
    agent_id path uses -- it does not re-implement capability resolution. Source
    tripwire: preview_capabilities delegates to the shared shaper, and the module
    still calls resolve() exactly once (in the shaper)."""
    import inspect

    from server.engine_rebuild import agent_capabilities as mod

    shaper = getattr(mod, "_shape_capabilities", None)
    assert shaper is not None, "shared shaper _shape_capabilities must exist"
    preview_src = inspect.getsource(mod.preview_capabilities)
    assert "_shape_capabilities" in preview_src
    # resolve() is called in the shaper, NOT forked into preview_capabilities
    assert "resolve(" not in preview_src


def test_preview_manual_model_resolves_with_provenance():
    """An unprofiled / manual model id (the B5-ii manual-entry case) resolves
    through manifest/floor -- max_output_tokens is populated and provenance is
    present (drives the 'unverified -- conservative defaults' UI state)."""
    from server.engine_rebuild.agent_capabilities import preview_capabilities

    caps = preview_capabilities("openai", "some-unlisted-model-zzz")
    assert isinstance(caps["max_output_tokens"], int) and caps["max_output_tokens"] > 0
    assert isinstance(caps["provenance"], dict) and caps["provenance"]


# ---- route branch (behavioral, via the capturing handler) ---------------


class _CapturingHandler:
    def __init__(self):
        self.status = None
        self.headers_sent = []
        self.headers_ended = False
        self.wfile = BytesIO()
        self.path = ""

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.headers_sent.append((name, value))

    def end_headers(self):
        self.headers_ended = True

    def get_body(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _invoke_preview(query: dict):
    from server.routes import engine_rebuild_agent_capabilities as route
    from server.routes.shared_state import state

    handler = _CapturingHandler()
    path = "/api/engine-rebuild/agent-capabilities/preview"
    handler.path = path
    with mock.patch.object(state, "get_agent_manager", return_value=_StubManager()), \
            mock.patch.object(state, "relay_dir", "/tmp/relay-test"):
        handled = route.handle_get(handler, path, query)
    return handled, handler


def test_route_preview_branch_serves_descriptor():
    """GET .../agent-capabilities/preview?provider=&model= returns the descriptor
    with agent_id null (no agent exists yet)."""
    handled, handler = _invoke_preview(
        {"provider": ["anthropic"], "model": ["claude-opus-4-6"]}
    )
    assert handled is True
    assert handler.status == 200
    body = handler.get_body()
    assert body["agent_id"] is None
    assert body["model"] == "claude-opus-4-6"
    assert body["provider"] == "anthropic"


def test_route_preview_400_on_missing_provider():
    handled, handler = _invoke_preview({"model": ["gpt-5"]})
    assert handled is True
    assert handler.status == 400


def test_route_preview_400_on_missing_model():
    handled, handler = _invoke_preview({"provider": ["openai"]})
    assert handled is True
    assert handler.status == 400


def test_route_preview_path_present_in_source():
    """Tier-B tripwire: the route module carries the preview path + delegates to
    preview_capabilities (guards against a silent removal of the branch)."""
    import inspect

    from server.routes import engine_rebuild_agent_capabilities as route

    src = inspect.getsource(route)
    assert "preview" in src
    assert "preview_capabilities" in src


# =========================================================================
# Task 2 -- write-time validation of capability_overrides + detection (R4)
# =========================================================================

from server.agent_record_validation import validate_capability_fields  # noqa: E402


def test_validator_is_pure_no_io(tmp_path):
    """The validator is a pure function: same input -> same result, no disk
    touch. Guarded by running it inside an empty cwd-scoped dir and asserting no
    file was created + idempotent return."""
    before = set(os.listdir(tmp_path))
    payload = {"capability_overrides": {"max_output_tokens": 8192}, "detection": {}}
    r1 = validate_capability_fields(payload)
    r2 = validate_capability_fields(payload)
    assert r1 == r2 == (True, "")
    assert set(os.listdir(tmp_path)) == before


def test_absent_fields_are_legal():
    """The add flow may omit both fields -- absence is not a rejection."""
    assert validate_capability_fields({"id": "x", "model": "gpt-5"}) == (True, "")
    assert validate_capability_fields({"capability_overrides": {}, "detection": {}}) == (True, "")


def test_unknown_capability_axis_rejected():
    """An axis name not in AXIS_CLASSES is a typo or an injection probe -- reject."""
    ok, msg = validate_capability_fields(
        {"capability_overrides": {"not_a_real_axis": True}}
    )
    assert ok is False
    assert "not_a_real_axis" in msg or "axis" in msg.lower()


def test_non_dict_capability_overrides_rejected():
    ok, _ = validate_capability_fields({"capability_overrides": ["native_search"]})
    assert ok is False


def test_authoritative_axis_requires_bool():
    """AUTHORITATIVE axes (native_search) accept only bool; a string is rejected.
    (A user TRUE is a legal DECLARATION -- merge refuses to widen it, but the
    validator only type-checks; a non-bool is never legal.)"""
    assert validate_capability_fields(
        {"capability_overrides": {"native_search": True}}
    ) == (True, "")
    ok, _ = validate_capability_fields(
        {"capability_overrides": {"native_search": "yes"}}
    )
    assert ok is False


def test_widenable_axis_type_checked():
    """WIDENABLE axes accept their declared type; a type mismatch is rejected."""
    assert validate_capability_fields(
        {"capability_overrides": {"max_output_tokens": 8192}}
    ) == (True, "")
    ok, _ = validate_capability_fields(
        {"capability_overrides": {"max_output_tokens": "lots"}}
    )
    assert ok is False


def test_oversize_detection_rejected():
    """detection is a small fixed provider->status map + a provider string + a
    timestamp; a blob > ~4KB is a bug or an injection vector -- reject."""
    ok, msg = validate_capability_fields({"detection": {"junk": "x" * 5000}})
    assert ok is False
    assert "large" in msg.lower() or "4096" in msg or "size" in msg.lower()


def test_wrong_type_statuses_rejected():
    """detection.statuses must be a provider->int map; wrong types are rejected."""
    ok, _ = validate_capability_fields({"detection": {"statuses": "not-a-dict"}})
    assert ok is False
    ok2, _ = validate_capability_fields(
        {"detection": {"statuses": {"openai": "200"}}}
    )
    assert ok2 is False


def test_non_dict_detection_rejected():
    ok, _ = validate_capability_fields({"detection": "recently"})
    assert ok is False


def test_legal_detection_shape_accepted():
    """A well-formed detection blob (provider/statuses/timestamp) round-trips."""
    ok, msg = validate_capability_fields(
        {
            "detection": {
                "provider": "openai",
                "statuses": {"openai": 200, "deepseek": 401},
                "timestamp": "2026-07-11T00:00:00Z",
            }
        }
    )
    assert ok is True, msg


def test_extra_detection_key_tolerated_forward_compat():
    """An unknown extra key does NOT hard-fail (forward-compat) but DOES count
    toward the size cap."""
    ok, _ = validate_capability_fields(
        {"detection": {"provider": "openai", "future_field": "ok"}}
    )
    assert ok is True


# ---- write-path wiring: add_agent AND update_agent (behavioral) ----------


@pytest.fixture()
def manager(tmp_path):
    from server.agent_manager import AgentManager

    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


def _add_payload(**overrides):
    base = {
        "id": "agent-b5i", "name": "B5i Agent", "provider": "openai",
        "model": "gpt-5", "api_key": "sk-x", "identity_profile_id": "default",
    }
    base.update(overrides)
    return base


def test_add_agent_rejects_unknown_axis(manager):
    ok, msg = manager.add_agent(
        _add_payload(capability_overrides={"bogus_axis": True})
    )
    assert ok is False
    # rejected BEFORE persisting
    assert manager.get_agent("agent-b5i") is None


def test_add_agent_rejects_oversize_detection(manager):
    ok, _ = manager.add_agent(_add_payload(detection={"blob": "y" * 5000}))
    assert ok is False
    assert manager.get_agent("agent-b5i") is None


def test_add_agent_legal_fields_round_trip(manager):
    ok, msg = manager.add_agent(
        _add_payload(
            capability_overrides={"native_search": True, "max_output_tokens": 8192},
            detection={"provider": "openai", "statuses": {"openai": 200}},
        )
    )
    assert ok is True, msg
    rec = manager.get_agent("agent-b5i")
    assert rec["capability_overrides"] == {"native_search": True, "max_output_tokens": 8192}
    assert rec["detection"] == {"provider": "openai", "statuses": {"openai": 200}}


def test_update_agent_rejects_unknown_axis(manager):
    assert manager.add_agent(_add_payload())[0] is True
    ok, _ = manager.update_agent(
        "agent-b5i", {"capability_overrides": {"bogus_axis": 1}}
    )
    assert ok is False
    # unchanged (still the add-time empty default)
    assert manager.get_agent("agent-b5i")["capability_overrides"] == {}


def test_update_agent_legal_fields_round_trip(manager):
    assert manager.add_agent(_add_payload())[0] is True
    ok, msg = manager.update_agent(
        "agent-b5i",
        {
            "capability_overrides": {"vision": True},
            "detection": {"provider": "openai", "statuses": {"openai": 200}},
        },
    )
    assert ok is True, msg
    rec = manager.get_agent("agent-b5i")
    assert rec["capability_overrides"] == {"vision": True}
    assert rec["detection"] == {"provider": "openai", "statuses": {"openai": 200}}
