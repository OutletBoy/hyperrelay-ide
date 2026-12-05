"""
Tests for AgentManager._validate_parameters -- Web Search domain filters.

The per-agent web_search_enabled / web_search_max_uses persistence was removed
in the Web Search Always-On Teardown (2026-06-02): web search is now always-on
for capable providers and capability-gated (no per-agent toggle or max-uses
stepper). The domain-filter params (web_search_allowed_domains /
web_search_blocked_domains) are NOT part of that removed control surface --
agent_manager still validates them and they are covered below.
"""

import os
import json
import pytest

from server.agent_manager import AgentManager


@pytest.fixture()
def manager(tmp_path):
    """Spin up an AgentManager backed by an empty temp relay dir."""
    relay_dir = str(tmp_path / "relay")
    os.makedirs(relay_dir, exist_ok=True)
    # Minimal roster + roles so __init__ doesn't crash
    (tmp_path / "relay" / "roster.json").write_text(
        json.dumps({"agents": [], "active_agent_id": None})
    )
    (tmp_path / "relay" / "roles.json").write_text(
        json.dumps({"roles": [], "active_role_id": "default"})
    )
    return AgentManager(relay_dir)


# -- Domain filters --------------------------------------------------------

class TestDomainFilters:
    def test_allowed_domains(self, manager):
        result = manager._validate_parameters(
            {"web_search_allowed_domains": ["example.com", "test.org"]},
            "anthropic", "claude-sonnet-4-20250514",
        )
        assert result["web_search_allowed_domains"] == ["example.com", "test.org"]

    def test_blocked_domains(self, manager):
        result = manager._validate_parameters(
            {"web_search_blocked_domains": ["spam.com"]},
            "anthropic", "claude-sonnet-4-20250514",
        )
        assert result["web_search_blocked_domains"] == ["spam.com"]

    def test_empty_strings_stripped(self, manager):
        result = manager._validate_parameters(
            {"web_search_allowed_domains": ["", "  ", "ok.com"]},
            "anthropic", "claude-sonnet-4-20250514",
        )
        assert result["web_search_allowed_domains"] == ["ok.com"]

    def test_non_list_ignored(self, manager):
        result = manager._validate_parameters(
            {"web_search_allowed_domains": "not-a-list"},
            "anthropic", "claude-sonnet-4-20250514",
        )
        assert "web_search_allowed_domains" not in result

    def test_cap_at_50(self, manager):
        domains = [f"d{i}.com" for i in range(100)]
        result = manager._validate_parameters(
            {"web_search_allowed_domains": domains},
            "anthropic", "claude-sonnet-4-20250514",
        )
        assert len(result["web_search_allowed_domains"]) == 50
