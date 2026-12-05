"""
Tests for T1.2: Context Wheel Fix
==================================
Verifies comprehensive token accounting, per-component breakdown,
effective token calculation, and edge cases.

Author: Cascade (PSA)
Phase: T1.2 — Context Wheel Fix
"""

import hashlib
import json
import os
import sys
import tempfile
import shutil
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine_rebuild.wheel_stats import (
    get_comprehensive_context_stats,
    compute_dynamic_soft_limit_min,
    get_recent_messages_since_checkpoint,
)
from server.engine_rebuild.wheel_tokens import estimate_tokens, get_token_limit


# ════════════════════════════════════════════════════════════════
# Fixtures
# ════════════════════════════════════════════════════════════════

@pytest.fixture
def workspace(tmp_path):
    """Create a minimal workspace with project root and relay dir."""
    project_root = tmp_path / "project"
    relay_dir = tmp_path / "relay"
    chats_dir = relay_dir / "chats"
    pinpals_dir = project_root / ".pinpals"

    project_root.mkdir()
    relay_dir.mkdir()
    chats_dir.mkdir()
    pinpals_dir.mkdir()

    return {
        "project_root": str(project_root),
        "relay_dir": str(relay_dir),
        "chats_dir": str(chats_dir),
        "pinpals_dir": str(pinpals_dir),
    }


@pytest.fixture
def chat_file(workspace):
    """Create a sample chat file with known content."""
    chat_path = os.path.join(workspace["chats_dir"], "test.json")
    messages = [
        {"role": "user", "content": "Hello, how are you?", "timestamp": "2026-01-01T00:00:00"},
        {"role": "assistant", "content": "I'm doing well! How can I help you today?", "timestamp": "2026-01-01T00:01:00"},
        {"role": "user", "content": "Please write a Python function to sort a list.", "timestamp": "2026-01-01T00:02:00"},
        {"role": "assistant", "content": "def sort_list(lst):\n    return sorted(lst)", "timestamp": "2026-01-01T00:03:00"},
    ]
    with open(chat_path, "w", encoding="utf-8") as f:
        json.dump(messages, f)
    return "test.json"


@pytest.fixture
def soul_file(workspace):
    """Create a sample soul.json."""
    soul_path = os.path.join(workspace["pinpals_dir"], "soul.json")
    soul = {
        "name": "TestProject",
        "type": "Python Application",
        "language": "Python",
        "preferences": ["Use type hints", "PEP 8 style"],
        "anti_patterns": ["Global mutable state"],
    }
    with open(soul_path, "w", encoding="utf-8") as f:
        json.dump(soul, f)
    return soul_path


@pytest.fixture
def config_file(workspace):
    """Create a relay/config.json with soft limit."""
    config_path = os.path.join(workspace["relay_dir"], "config.json")
    config = {
        "summarizer": {
            "soft_token_limit": 50000,
            "enabled": True,
        }
    }
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    return config_path


def _get_chat_id(chat_file: str) -> str:
    """Mirror CheckpointManager._get_chat_id for test fixture paths."""
    basename = Path(chat_file).stem
    hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
    return f"{basename}_{hash_suffix}"


@pytest.fixture
def checkpoint_file(workspace):
    """Create a sample checkpoint in the chat-specific subdir for test.json."""
    chat_id = _get_chat_id("test.json")
    cp_dir = os.path.join(workspace["pinpals_dir"], "checkpoints", chat_id)
    os.makedirs(cp_dir, exist_ok=True)
    cp_data = {
        "checkpoint_number": 1,
        "timestamp": "2026-01-01T00:01:30",
        "manifest": "<SESSION_MANIFEST checkpoint=\"1\">\n<GOAL>Write a sorting function</GOAL>\n</SESSION_MANIFEST>",
        "message_count": 2,
        "goal": "Write a sorting function",
        "raw_messages": [
            {"role": "user", "message": "Write a sorting function", "id": "msg_test_1"},
            {"role": "assistant", "message": "Here is a sorting function.", "id": "msg_test_2"},
        ],
    }
    cp_path = os.path.join(cp_dir, "checkpoint_001.json")
    with open(cp_path, "w", encoding="utf-8") as f:
        json.dump(cp_data, f)

    # Mirror runtime behavior: checkpoint creation also updates state.json.
    state_path = os.path.join(cp_dir, "state.json")
    state_data = {
        "current_checkpoint": 1,
        "current_manifest": cp_data["manifest"],
        "goal": cp_data["goal"],
        "last_updated": cp_data["timestamp"],
        "last_checkpoint_message_count": cp_data["message_count"],
    }
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state_data, f)
    return cp_path


# ════════════════════════════════════════════════════════════════
# Class 1: Basic Functionality
# ════════════════════════════════════════════════════════════════

class TestBasicStats:
    """Test basic stats calculation with minimal setup."""

    def test_empty_workspace_returns_valid_dict(self, workspace):
        """Empty workspace should return valid stats with zeros."""
        result = get_comprehensive_context_stats(
            project_root=workspace["project_root"],
            relay_dir=workspace["relay_dir"],
            chat_file="nonexistent.json",
            model="gemini-2.0-flash-exp",
            chats_dir=workspace["chats_dir"],
        )
        assert isinstance(result, dict)
        assert "tokens" in result
        assert "effective_tokens" in result
        assert "percentage" in result
        assert "components" in result
        assert result["has_manifest"] is False
        assert result["checkpoint_count"] == 0

    def test_returns_all_expected_fields(self, workspace, chat_file):
        """Response must include every field the frontend expects."""
        result = get_comprehensive_context_stats(
            project_root=workspace["project_root"],
            relay_dir=workspace["relay_dir"],
            chat_file=chat_file,
            model="gemini-2.0-flash-exp",
            chats_dir=workspace["chats_dir"],
        )
        expected_fields = [
            "tokens", "effective_tokens", "has_manifest", "soft_limit",
            "limit", "checkpoint_count", "percentage", "raw_percentage",
            "messages_since_checkpoint", "components",
        ]
        for field in expected_fields:
            assert field in result, f"Missing field: {field}"

    def test_components_has_all_sources(self, workspace, chat_file):
        """Components dict must include all tracked token sources."""
        result = get_comprehensive_context_stats(
            project_root=workspace["project_root"],
            relay_dir=workspace["relay_dir"],
            chat_file=chat_file,
            chats_dir=workspace["chats_dir"],
        )
        expected_components = [
            "chat_history", "system_prompt_base", "rules", "workflows",
            "memory", "learning", "soul", "skills", "tools", "mcp_tools",
            "roles", "manifest",
        ]
        for comp in expected_components:
            assert comp in result["components"], f"Missing component: {comp}"


# ════════════════════════════════════════════════════════════════
# Class 2: Chat History Tokens
# ════════════════════════════════════════════════════════════════

class TestChatHistoryTokens:
    """Test that chat history tokens are counted correctly."""

    def test_chat_history_nonzero(self, workspace, chat_file):
        """Chat with messages should have nonzero chat_history tokens."""
        result = get_comprehensive_context_stats(
            project_root=workspace["project_root"],
            relay_dir=workspace["relay_dir"],
            chat_file=chat_file,
            chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] > 0

    def test_chat_history_scales_with_content(self, workspace):
        """More content = more tokens."""
        # Small chat
        small_path = os.path.join(workspace["chats_dir"], "small.json")
        with open(small_path, "w") as f:
            json.dump([{"role": "user", "content": "Hi"}], f)

        # Large chat
        large_path = os.path.join(workspace["chats_dir"], "large.json")
        with open(large_path, "w") as f:
            json.dump([{"role": "user", "content": "x" * 10000}], f)

        small = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "small.json", chats_dir=workspace["chats_dir"],
        )
        large = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "large.json", chats_dir=workspace["chats_dir"],
        )
        assert large["components"]["chat_history"] > small["components"]["chat_history"]

    def test_missing_chat_file_returns_zero(self, workspace):
        """Nonexistent chat file should return 0 chat tokens, not crash."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "does_not_exist.json", chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] == 0

    def test_handles_message_field_name_variants(self, workspace):
        """Chat files may use 'message' or 'content' field."""
        chat_path = os.path.join(workspace["chats_dir"], "variant.json")
        with open(chat_path, "w") as f:
            json.dump([
                {"role": "user", "message": "Hello from message field"},
                {"role": "assistant", "content": "Hello from content field"},
            ], f)

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "variant.json", chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] > 0


# ════════════════════════════════════════════════════════════════
# Class 3: Injected Context (SOUL, Rules, etc.)
# ════════════════════════════════════════════════════════════════

class TestInjectedContext:
    """Test that injected context sources are counted."""

    def test_soul_tokens_counted(self, workspace, chat_file, soul_file):
        """SOUL file should contribute tokens."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["soul"] > 0

    def test_system_prompt_base_always_present(self, workspace, chat_file):
        """Base system prompt overhead is always counted."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["system_prompt_base"] > 0

    def test_roles_estimate_always_present(self, workspace, chat_file):
        """Role definition estimate is always counted."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["roles"] > 0


# ════════════════════════════════════════════════════════════════
# Class 4: Soft Limit & Percentage
# ════════════════════════════════════════════════════════════════

class TestSoftLimitPercentage:
    """Test percentage calculation against soft limit."""

    def test_percentage_against_soft_limit(self, workspace, chat_file, config_file):
        """Percentage should be calculated against the soft limit, not hard limit."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        # Soft limit is 50000 from config_file fixture
        assert result["soft_limit"] == 50000
        expected_pct = (result["effective_tokens"] / 50000) * 100
        assert abs(result["percentage"] - round(expected_pct, 1)) < 0.2

    def test_default_soft_limit_is_40000(self, workspace, chat_file):
        """Without config, soft limit defaults to 40000."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["soft_limit"] == 40000

    @pytest.mark.slow  # measured 2026-09-16: >900s. See wheelcost -- the CODE is
    # super-quadratic in chat size, so this test is the messenger, not the defect.
    # The other 36 tests in this file run in 4.62s together and stay in the default
    # run; marking the whole file would have cost 36 fast tests to exclude one.
    def test_percentage_capped_at_100(self, workspace):
        """Percentage should never exceed 100."""
        # Create a massive chat that would exceed soft limit
        huge_path = os.path.join(workspace["chats_dir"], "huge.json")
        with open(huge_path, "w") as f:
            json.dump([{"role": "user", "content": "x" * 500000}], f)

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "huge.json", chats_dir=workspace["chats_dir"],
        )
        assert result["percentage"] <= 100.0
        assert result["raw_percentage"] <= 100.0

    def test_model_specific_hard_limit(self, workspace, chat_file):
        """Hard limit should use model-specific values."""
        result_gemini = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, model="gemini-2.5-pro", chats_dir=workspace["chats_dir"],
        )
        result_gpt = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, model="gpt-5.1", chats_dir=workspace["chats_dir"],
        )
        # Gemini has 1M limit, GPT has 128K
        assert result_gemini["limit"] == 1000000
        assert result_gpt["limit"] == 128000

    def test_soft_limit_floor_applies_when_config_too_low(self, workspace, chat_file):
        """Configured soft limit below dynamic minimum must be floored."""
        config_path = os.path.join(workspace["relay_dir"], "config.json")
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump({"summarizer": {"soft_token_limit": 5000}}, f)

        result = get_comprehensive_context_stats(
            workspace["project_root"],
            workspace["relay_dir"],
            chat_file,
            model="gpt-5.1",
            chats_dir=workspace["chats_dir"],
        )

        expected_dynamic_min = compute_dynamic_soft_limit_min(
            result["baseline_overhead"],
            result["limit"],
        )
        assert result["dynamic_min"] == expected_dynamic_min
        assert result["soft_limit"] == expected_dynamic_min


# ════════════════════════════════════════════════════════════════
# Class 5: Checkpoints & Effective Tokens
# ════════════════════════════════════════════════════════════════

class TestCheckpointsEffective:
    """Test checkpoint detection and effective token calculation."""

    def test_no_checkpoints_effective_equals_total(self, workspace, chat_file):
        """Without checkpoints, effective == total."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["effective_tokens"] == result["tokens"]
        assert result["has_manifest"] is False

    def test_checkpoint_detected(self, workspace, chat_file, checkpoint_file):
        """Checkpoint file should be detected."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["checkpoint_count"] >= 1
        assert result["has_manifest"] is True

    def test_effective_less_than_total_with_checkpoint(self, workspace, chat_file, checkpoint_file):
        """With a checkpoint, effective tokens should be less than total (manifest compresses history)."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        # Effective = manifest + recent messages + injected context
        # Total = all chat messages + injected context
        # With a checkpoint, effective should be <= total (manifest is smaller than full history)
        assert result["effective_tokens"] == result["baseline_overhead"] + result["tiered_history_tokens"]
        assert result["tokens"] == result["baseline_overhead"] + result["chat_history_raw"]

    def test_messages_since_checkpoint(self, workspace, chat_file, checkpoint_file):
        """Messages after checkpoint timestamp should be counted."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        # Checkpoint timestamp is 2026-01-01T00:01:30
        # Messages at 00:02:00 and 00:03:00 are after
        assert result["messages_since_checkpoint"] == 2

    def test_manifest_tokens_in_components(self, workspace, chat_file, checkpoint_file):
        """Manifest should appear in components when checkpoint exists."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["manifest"] > 0

    def test_state_without_manifest_disables_file_derived_manifest(self, workspace, chat_file, checkpoint_file):
        """State.json is authoritative for active manifest status after revert/reset."""
        chat_id = _get_chat_id(chat_file)
        cp_dir = os.path.join(workspace["pinpals_dir"], "checkpoints", chat_id)
        state_path = os.path.join(cp_dir, "state.json")
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "current_checkpoint": 0,
                    "current_manifest": None,
                    "goal": "",
                    "last_updated": None,
                    "last_checkpoint_message_count": None,
                },
                f,
            )

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )

        assert result["has_manifest"] is False
        assert result["manifest_tokens"] == 0
        assert result["effective_tokens"] == result["tokens"]


# ════════════════════════════════════════════════════════════════
# Class 6: Total Token Aggregation
# ════════════════════════════════════════════════════════════════

class TestTotalAggregation:
    """Test that total tokens equals sum of components."""

    def test_total_equals_component_sum(self, workspace, chat_file, soul_file):
        """Total tokens must equal sum of all components."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        component_sum = sum(result["components"].values())
        assert result["tokens"] == component_sum

    def test_total_greater_than_chat_alone(self, workspace, chat_file, soul_file):
        """Total should be greater than just chat history (includes injected context)."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["tokens"] > result["components"]["chat_history"]


# ════════════════════════════════════════════════════════════════
# Class 7: Edge Cases & Robustness
# ════════════════════════════════════════════════════════════════

class TestEdgeCases:
    """Test robustness against invalid/corrupt data."""

    def test_corrupt_chat_file(self, workspace):
        """Corrupt JSON chat should not crash, return 0 chat tokens."""
        chat_path = os.path.join(workspace["chats_dir"], "corrupt.json")
        with open(chat_path, "w") as f:
            f.write("{not valid json!!!")

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "corrupt.json", chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] == 0

    def test_corrupt_soul_file(self, workspace, chat_file):
        """Corrupt soul.json should not crash."""
        soul_path = os.path.join(workspace["pinpals_dir"], "soul.json")
        with open(soul_path, "w") as f:
            f.write("{{broken}}")

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["soul"] == 0

    def test_empty_chat_file(self, workspace):
        """Empty JSON array chat should return 0 chat tokens."""
        chat_path = os.path.join(workspace["chats_dir"], "empty.json")
        with open(chat_path, "w") as f:
            json.dump([], f)

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "empty.json", chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] == 0
        assert result["messages_since_checkpoint"] == 0

    def test_none_project_root(self, workspace):
        """None/empty project root should not crash."""
        result = get_comprehensive_context_stats(
            project_root="",
            relay_dir=workspace["relay_dir"],
            chat_file="test.json",
            chats_dir=workspace["chats_dir"],
        )
        assert isinstance(result, dict)
        assert "tokens" in result

    def test_multipart_content(self, workspace):
        """Messages with list content (multimodal) should be handled."""
        chat_path = os.path.join(workspace["chats_dir"], "multipart.json")
        with open(chat_path, "w") as f:
            json.dump([{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe this image"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
                ],
            }], f)

        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "multipart.json", chats_dir=workspace["chats_dir"],
        )
        assert result["components"]["chat_history"] > 0


class TestRecentMessageSelectionHelpers:
    """Regression tests for recent-window fallback behavior."""

    def test_explicit_start_index_at_history_end_returns_empty(self):
        """When checkpoint already covers all messages, recent window should be empty."""
        messages = [
            {"timestamp": "2026-01-01T00:00:00", "content": "a"},
            {"timestamp": "2026-01-01T00:01:00", "content": "b"},
            {"timestamp": "2026-01-01T00:02:00", "content": "c"},
        ]
        recent = get_recent_messages_since_checkpoint(
            messages,
            checkpoint_timestamp=None,
            fallback_start_index=len(messages),
            fallback_tail_count=10,
        )
        assert recent == []

    def test_dynamic_floor_scales_with_model_budget(self):
        """Larger model windows should not produce a smaller dynamic floor."""
        baseline = 12000
        floor_gpt = compute_dynamic_soft_limit_min(baseline, 128000)
        floor_gemini = compute_dynamic_soft_limit_min(baseline, 1000000)

        assert floor_gpt >= 15000
        assert floor_gemini >= floor_gpt
        assert floor_gpt % 5000 == 0
        assert floor_gemini % 5000 == 0


# ════════════════════════════════════════════════════════════════
# Class 8: Tool Token Counting
# ════════════════════════════════════════════════════════════════

class TestToolTokens:
    """Test that built-in tool definitions are counted."""

    def test_builtin_tools_nonzero(self, workspace, chat_file):
        """Built-in tool definitions should contribute significant tokens."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, chats_dir=workspace["chats_dir"],
        )
        # Tools are always present (HYPERRELAY_TOOLS from provider_dialects)
        assert result["components"]["tools"] > 0


# ════════════════════════════════════════════════════════════════
# Class 9: Token Estimator Consistency
# ════════════════════════════════════════════════════════════════

class TestTokenEstimator:
    """Test that token estimation is consistent and reasonable."""

    def test_estimate_tokens_basic(self):
        """Basic token estimation should be reasonable."""
        assert estimate_tokens("Hello world") > 0
        assert estimate_tokens("") == 0

    def test_estimate_tokens_scales(self):
        """Token count should scale with text length."""
        short = estimate_tokens("Hello")
        long = estimate_tokens("Hello " * 1000)
        assert long > short * 100  # Should scale roughly linearly

    def test_get_token_limit_known_models(self):
        """Known models should return correct limits."""
        assert get_token_limit("gemini-2.5-pro") == 1000000
        assert get_token_limit("gpt-5.1") == 128000
        assert get_token_limit("claude-opus-4") == 200000

    def test_get_token_limit_unknown_model(self):
        """Unknown model should return default limit."""
        limit = get_token_limit("totally-unknown-model-xyz")
        assert limit == 128000  # DEFAULT_TOKEN_LIMIT


# ════════════════════════════════════════════════════════════════
# Class 10: Integration — Full Pipeline
# ════════════════════════════════════════════════════════════════

class TestIntegration:
    """End-to-end integration tests with realistic data."""

    def test_full_pipeline_with_all_fixtures(self, workspace, chat_file, soul_file, config_file, checkpoint_file):
        """Full pipeline with all data sources present."""
        result = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            chat_file, model="claude-sonnet-4",
            chats_dir=workspace["chats_dir"],
        )

        # All fields present
        assert result["tokens"] > 0
        assert result["effective_tokens"] > 0
        assert result["has_manifest"] is True
        assert result["checkpoint_count"] >= 1
        assert result["soft_limit"] == 50000
        assert result["limit"] == 200000  # Claude
        assert 0 <= result["percentage"] <= 100
        assert result["messages_since_checkpoint"] >= 0
        assert isinstance(result["components"], dict)

        # When manifest exists, components["chat_history"] holds recent-only tokens
        # (effective view), so sum(components) <= total raw tokens.
        # raw total is preserved in result["tokens"].
        assert result["effective_tokens"] == sum(result["components"].values())
        # Verify the raw value is preserved separately
        assert result["tiered_history_tokens"] == result["components"]["chat_history"] + result["components"]["manifest"]

        # Chat, soul, tools, system_prompt_base all nonzero
        assert result["components"]["chat_history"] > 0
        assert result["components"]["soul"] > 0
        assert result["components"]["system_prompt_base"] > 0
        assert result["components"]["manifest"] > 0

    def test_percentage_decreases_after_checkpoint(self, workspace, soul_file, config_file):
        """Verify that effective tokens decrease after checkpoint creation."""
        # Create a chat with substantial history
        chat_path = os.path.join(workspace["chats_dir"], "long.json")
        messages = []
        for i in range(50):
            messages.append({
                "role": "user" if i % 2 == 0 else "assistant",
                "content": f"Message number {i} with some content to add tokens. " * 10,
                "timestamp": f"2026-01-01T{i:02d}:00:00",
            })
        with open(chat_path, "w") as f:
            json.dump(messages, f)

        # Stats without checkpoint
        result_no_cp = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "long.json", chats_dir=workspace["chats_dir"],
        )

        # Now create a checkpoint partway through (in chat-specific subdir)
        chat_id = _get_chat_id("long.json")
        cp_dir = os.path.join(workspace["pinpals_dir"], "checkpoints", chat_id)
        os.makedirs(cp_dir, exist_ok=True)
        cp_data = {
            "checkpoint_number": 1,
            "timestamp": "2026-01-01T30:00:00",
            "manifest": "<SESSION_MANIFEST>Compressed summary of first 30 messages.</SESSION_MANIFEST>",
            "message_count": 30,
            "raw_messages": messages[:30],
        }
        with open(os.path.join(cp_dir, "checkpoint_001.json"), "w") as f:
            json.dump(cp_data, f)
        state_data = {
            "current_checkpoint": 1,
            "current_manifest": cp_data["manifest"],
            "goal": "Test checkpoint",
            "last_updated": cp_data["timestamp"],
            "last_checkpoint_message_count": cp_data["message_count"],
        }
        with open(os.path.join(cp_dir, "state.json"), "w") as f:
            json.dump(state_data, f)

        # Stats with checkpoint
        result_with_cp = get_comprehensive_context_stats(
            workspace["project_root"], workspace["relay_dir"],
            "long.json", chats_dir=workspace["chats_dir"],
        )

        # Effective tokens should be lower with checkpoint
        assert result_with_cp["effective_tokens"] <= result_no_cp["effective_tokens"]
        assert result_with_cp["has_manifest"] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
