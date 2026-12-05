"""Epic B Slice B2 -- roster migration tripwires.

Roster-parity contract (spec Sec 11.2): an OLD fused-shape record loads and
resolves bit-identical to today. Oracle for parity = pre-B2 load behavior;
oracle for the new fields = this plan's defaults table.
"""
from __future__ import annotations

import json

import pytest

from server.agent_manager import AgentManager


OLD_SHAPE_RECORD = {
    # a pre-Epic-B record, verbatim shape of agent_manager.add_agent:689-703
    "id": "agent-old-1",
    "name": "Old Agent",
    "slug": "oldie",
    "provider": "openai",
    "model": "gpt-5",
    "api_key": "sk-legacy-key-000111",
    "identity_profile_id": "default",
    "base_url": "https://api.openai.com/v1",
    "color": "text-gray-400",
    "bg_color": "bg-gray-500",
    "icon": "fa-robot",
    "enabled": True,
    "parameters": {"temperature": 0.7},
}


@pytest.fixture()
def manager_with_old_roster(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(
        json.dumps({"agents": [dict(OLD_SHAPE_RECORD)]}), encoding="utf-8"
    )
    return AgentManager(str(relay))


def test_old_record_loads_and_gains_defaults(manager_with_old_roster):
    """TRIPWIRE (roster-parity, field half): the old record loads; every legacy
    field is byte-identical; the two NEW fields appear with empty defaults."""
    agents = manager_with_old_roster.list_agents(redact_keys=False)
    assert len(agents) == 1
    rec = agents[0]
    for key, value in OLD_SHAPE_RECORD.items():
        assert rec[key] == value, key
    assert rec["capability_overrides"] == {}
    assert rec["detection"] == {}


def test_old_record_resolves_bit_identical(manager_with_old_roster):
    """TRIPWIRE (roster-parity, resolution half): the migrated record resolves
    through the B1 capability layer identically to the same model resolved
    from a fresh record -- migration must be capability-neutral."""
    from server.engine_rebuild.capabilities import resolve

    rec = manager_with_old_roster.list_agents(redact_keys=False)[0]
    migrated = resolve("gpt-5", rec)
    fresh = resolve("gpt-5", {"provider": "openai", "model": "gpt-5",
                              "api_key": "k", "capability_overrides": {},
                              "detection": {}})
    assert migrated == type(migrated)(**{**migrated.__dict__})  # self-consistent
    for axis in ("context_window", "native_search", "thinking_supported",
                 "vision", "temperature_max"):
        assert getattr(migrated, axis) == getattr(fresh, axis), axis


def test_migration_does_not_rewrite_disk_until_save(manager_with_old_roster, tmp_path):
    """Lazy = in-memory defaults on load; the file on disk is untouched until a
    normal save event (no surprise rewrite of a user's roster on read paths)."""
    raw = json.loads((tmp_path / "relay" / "roster.json").read_text(encoding="utf-8"))
    assert "capability_overrides" not in raw["agents"][0]


def test_new_agent_gets_fields_at_add(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    mgr = AgentManager(str(relay))
    ok, msg = mgr.add_agent({
        "id": "agent-new-1", "name": "New Agent", "provider": "openai",
        "model": "gpt-5", "api_key": "sk-x", "identity_profile_id": "default",
    })
    assert ok, msg
    rec = mgr.list_agents(redact_keys=False)[0]
    assert rec["capability_overrides"] == {}
    assert rec["detection"] == {}


def test_add_agent_keyless_generalized(tmp_path, monkeypatch):
    """add_agent's api_key requirement keys on KEYLESS_PROVIDERS (B0) plus the
    claude_code precedent -- not a hardcoded claude_code-only special case."""
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "KEYLESS_PROVIDERS", frozenset({"openai_compat"}))

    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    mgr = AgentManager(str(relay))
    ok, msg = mgr.add_agent({
        "id": "agent-local-1", "name": "Local Llama", "provider": "openai_compat",
        "model": "llama3", "api_key": "", "identity_profile_id": "default",
        "base_url": "http://localhost:8080/v1",
    })
    assert ok, msg


def test_add_agent_cloud_still_requires_key(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    mgr = AgentManager(str(relay))
    ok, msg = mgr.add_agent({
        "id": "agent-cloud-1", "name": "Cloudy", "provider": "openai",
        "model": "gpt-5", "api_key": "", "identity_profile_id": "default",
    })
    assert not ok
    assert "api_key" in msg


def test_new_fields_carry_no_redactable_material(manager_with_old_roster):
    """detection/capability_overrides never store key material; redaction path
    stays byte-identical (list_agents :421-426 untouched by B2)."""
    rec = manager_with_old_roster.list_agents(redact_keys=True)[0]
    assert rec["api_key"] == "sk-l***0111"
    assert rec["capability_overrides"] == {}
    assert rec["detection"] == {}
