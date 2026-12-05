"""
Unit tests for HeartbeatV2Config — frozen dataclass parsing, defaults, edge cases.

Phase 2: docs/implementation-plans/T3-core-features/3-3-3/heartbeat-phase2-config-preemption.md
"""
import dataclasses
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.engine.heartbeat.config import DEFAULT_HEARTBEAT_PROMPT, HeartbeatV2Config


class TestFromDictDefaults:
    """Verify sensible defaults when fields are missing."""

    def test_minimal_input(self):
        cfg = HeartbeatV2Config.from_dict("agent1", {})
        assert cfg.agent_id == "agent1"
        assert cfg.chat_file == "default.json"
        assert cfg.interval_seconds == 1800
        assert cfg.prompt == DEFAULT_HEARTBEAT_PROMPT
        assert cfg.active_hours is None
        assert cfg.owner_agent_id == "agent1"
        assert cfg.owner_agent_slug == ""

    def test_none_data(self):
        cfg = HeartbeatV2Config.from_dict("agent1", None)
        assert cfg.agent_id == "agent1"
        assert cfg.interval_seconds == 1800

    def test_empty_agent_id_raises(self):
        with pytest.raises(ValueError, match="non-empty agent_id"):
            HeartbeatV2Config.from_dict("", {})

    def test_whitespace_agent_id_raises(self):
        with pytest.raises(ValueError, match="non-empty agent_id"):
            HeartbeatV2Config.from_dict("   ", {})


class TestFromDictAllFields:
    """Verify all fields parsed correctly from a full dict."""

    def test_full_dict(self):
        data = {
            "chat_file": "heartbeat.json",
            "interval_minutes": 15,
            "prompt": "Custom prompt.",
            "active_hours": {"start": "08:00", "end": "22:00"},
            "owner_agent_id": "owner1",
            "owner_agent_slug": "my-agent",
        }
        cfg = HeartbeatV2Config.from_dict("agent1", data)
        assert cfg.agent_id == "agent1"
        assert cfg.chat_file == "heartbeat.json"
        assert cfg.interval_seconds == 900  # 15 * 60
        assert cfg.prompt == "Custom prompt."
        assert cfg.active_hours == {"start": "08:00", "end": "22:00"}
        assert cfg.owner_agent_id == "owner1"
        assert cfg.owner_agent_slug == "my-agent"


class TestIntervalParsing:
    """Verify interval_minutes and interval_seconds parsing + clamping."""

    def test_interval_minutes_conversion(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_minutes": 15})
        assert cfg.interval_seconds == 900

    def test_interval_seconds_direct(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_seconds": 600})
        assert cfg.interval_seconds == 600

    def test_interval_seconds_takes_precedence(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_seconds": 600, "interval_minutes": 99})
        assert cfg.interval_seconds == 600

    def test_interval_minimum_clamp(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_seconds": 1})
        assert cfg.interval_seconds == 10  # Clamped to minimum

    def test_interval_minutes_minimum_clamp(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_minutes": 0})
        assert cfg.interval_seconds == 10  # 0 * 60 = 0, clamped to 10

    def test_interval_bad_type_defaults(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_minutes": "bad"})
        assert cfg.interval_seconds == 1800  # Fallback to default

    def test_interval_none_defaults(self):
        cfg = HeartbeatV2Config.from_dict("a", {"interval_minutes": None})
        assert cfg.interval_seconds == 1800


class TestPromptFallback:
    """Verify prompt parsing and fallback."""

    def test_empty_prompt_falls_back(self):
        cfg = HeartbeatV2Config.from_dict("a", {"prompt": ""})
        assert cfg.prompt == DEFAULT_HEARTBEAT_PROMPT

    def test_none_prompt_falls_back(self):
        cfg = HeartbeatV2Config.from_dict("a", {"prompt": None})
        assert cfg.prompt == DEFAULT_HEARTBEAT_PROMPT

    def test_whitespace_prompt_falls_back(self):
        cfg = HeartbeatV2Config.from_dict("a", {"prompt": "   "})
        assert cfg.prompt == DEFAULT_HEARTBEAT_PROMPT

    def test_custom_prompt_preserved(self):
        cfg = HeartbeatV2Config.from_dict("a", {"prompt": "Do the thing."})
        assert cfg.prompt == "Do the thing."


class TestActiveHoursParsing:
    """Verify active_hours validation."""

    def test_valid_dict(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": {"start": "08:00", "end": "22:00"}})
        assert cfg.active_hours == {"start": "08:00", "end": "22:00"}

    def test_non_dict_becomes_none(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": "always"})
        assert cfg.active_hours is None

    def test_list_becomes_none(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": [8, 22]})
        assert cfg.active_hours is None

    def test_empty_dict_becomes_none(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": {}})
        assert cfg.active_hours is None

    def test_missing_end_becomes_none(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": {"start": "08:00"}})
        assert cfg.active_hours is None

    def test_empty_start_becomes_none(self):
        cfg = HeartbeatV2Config.from_dict("a", {"active_hours": {"start": "", "end": "22:00"}})
        assert cfg.active_hours is None


class TestChatFileNormalization:
    """Verify chat_file key alias and defaults."""

    def test_chat_file_key(self):
        cfg = HeartbeatV2Config.from_dict("a", {"chat_file": "heartbeat.json"})
        assert cfg.chat_file == "heartbeat.json"

    def test_chat_key_alias(self):
        cfg = HeartbeatV2Config.from_dict("a", {"chat": "custom.json"})
        assert cfg.chat_file == "custom.json"

    def test_chat_file_takes_precedence(self):
        cfg = HeartbeatV2Config.from_dict("a", {"chat_file": "a.json", "chat": "b.json"})
        assert cfg.chat_file == "a.json"

    def test_default_when_missing(self):
        cfg = HeartbeatV2Config.from_dict("a", {})
        assert cfg.chat_file == "default.json"

    def test_none_defaults(self):
        cfg = HeartbeatV2Config.from_dict("a", {"chat_file": None})
        assert cfg.chat_file == "default.json"


class TestToDict:
    """Verify serialization."""

    def test_roundtrip_preserves_values(self):
        original = HeartbeatV2Config(
            agent_id="a1",
            chat_file="hb.json",
            interval_seconds=900,
            prompt="Custom.",
            active_hours={"start": "08:00", "end": "22:00"},
            owner_agent_id="o1",
            owner_agent_slug="slug1",
        )
        d = original.to_dict()
        assert d["agent_id"] == "a1"
        assert d["chat_file"] == "hb.json"
        assert d["interval_seconds"] == 900
        assert d["interval_minutes"] == 15
        assert d["prompt"] == "Custom."
        assert d["active_hours"] == {"start": "08:00", "end": "22:00"}
        assert d["owner_agent_id"] == "o1"
        assert d["owner_agent_slug"] == "slug1"


class TestFrozenImmutability:
    """Verify the config is truly frozen."""

    def test_cannot_set_attribute(self):
        cfg = HeartbeatV2Config(agent_id="a")
        with pytest.raises(dataclasses.FrozenInstanceError):
            cfg.agent_id = "changed"

    def test_cannot_set_interval(self):
        cfg = HeartbeatV2Config(agent_id="a")
        with pytest.raises(dataclasses.FrozenInstanceError):
            cfg.interval_seconds = 999
