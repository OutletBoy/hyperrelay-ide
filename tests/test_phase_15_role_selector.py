"""
Phase 15 — Dynamic Role Selection — Verification Tests

Pure-function tests with zero I/O, zero network, zero heavy imports.
Tests cover:
  - RoleSelectionPolicy dataclass (frozen, defaults)
  - RoleSelectionDecision dataclass (frozen, fields)
  - resolve_role_selection_mode() extraction and validation
  - select_role() for manual mode
  - select_role() for auto mode (verify, edit, default intents)
  - Priority order: verify > edit > default (Invariant G)
  - Unknown role fallback
  - Integration: resolve → select → verify
"""

import pytest

from server.engine.role_selector import (
    RoleSelectionPolicy,
    RoleSelectionDecision,
    resolve_role_selection_mode,
    select_role,
    _VALID_MODES,
    _VERIFY_KEYWORDS,
)


# ═══════════════════════════════════════════════════════════════════
# RoleSelectionPolicy Dataclass
# ═══════════════════════════════════════════════════════════════════

class TestRoleSelectionPolicy:
    """Verify RoleSelectionPolicy is frozen with correct defaults."""

    def test_default_mode_is_manual(self):
        policy = RoleSelectionPolicy()
        assert policy.mode == "manual"

    def test_default_role_ids(self):
        policy = RoleSelectionPolicy()
        assert policy.edit_role_id == "architect"
        assert policy.verify_role_id == "qa_engineer"
        assert policy.default_role_id == "default"

    def test_explicit_mode_auto(self):
        policy = RoleSelectionPolicy(mode="auto")
        assert policy.mode == "auto"

    def test_custom_role_ids(self):
        policy = RoleSelectionPolicy(
            edit_role_id="coder",
            verify_role_id="tester",
            default_role_id="general",
        )
        assert policy.edit_role_id == "coder"
        assert policy.verify_role_id == "tester"
        assert policy.default_role_id == "general"

    def test_frozen(self):
        policy = RoleSelectionPolicy()
        with pytest.raises(AttributeError):
            policy.mode = "auto"  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════
# RoleSelectionDecision Dataclass
# ═══════════════════════════════════════════════════════════════════

class TestRoleSelectionDecision:
    """Verify RoleSelectionDecision is frozen with correct fields."""

    def test_fields(self):
        d = RoleSelectionDecision(role_id="architect", reason="test")
        assert d.role_id == "architect"
        assert d.reason == "test"

    def test_frozen(self):
        d = RoleSelectionDecision(role_id="default", reason="test")
        with pytest.raises(AttributeError):
            d.role_id = "qa_engineer"  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════
# resolve_role_selection_mode()
# ═══════════════════════════════════════════════════════════════════

class TestResolveRoleSelectionMode:
    """Verify extraction and validation of role_selection_mode."""

    def test_missing_key_returns_none(self):
        assert resolve_role_selection_mode({}) is None

    def test_none_value_returns_none(self):
        assert resolve_role_selection_mode({"role_selection_mode": None}) is None

    def test_valid_manual(self):
        assert resolve_role_selection_mode({"role_selection_mode": "manual"}) == "manual"

    def test_valid_auto(self):
        assert resolve_role_selection_mode({"role_selection_mode": "auto"}) == "auto"

    def test_case_insensitive(self):
        assert resolve_role_selection_mode({"role_selection_mode": "AUTO"}) == "auto"
        assert resolve_role_selection_mode({"role_selection_mode": "Manual"}) == "manual"

    def test_whitespace_stripped(self):
        assert resolve_role_selection_mode({"role_selection_mode": "  auto  "}) == "auto"

    def test_invalid_value_returns_none(self):
        assert resolve_role_selection_mode({"role_selection_mode": "dynamic"}) is None
        assert resolve_role_selection_mode({"role_selection_mode": ""}) is None

    def test_non_string_value(self):
        assert resolve_role_selection_mode({"role_selection_mode": 123}) is None
        assert resolve_role_selection_mode({"role_selection_mode": True}) is None


# ═══════════════════════════════════════════════════════════════════
# select_role() — MANUAL mode
# ═══════════════════════════════════════════════════════════════════

AVAILABLE = frozenset({"default", "architect", "qa_engineer"})


class TestSelectRoleManual:
    """MANUAL mode: always uses the configured role_id."""

    def test_manual_uses_configured_role(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="manual"),
            user_message="fix the bug",
            force_tool_use=True,
            active_file="main.py",
            available_role_ids=AVAILABLE,
            configured_role_id="architect",
        )
        assert d.role_id == "architect"
        assert "manual" in d.reason

    def test_manual_no_configured_role_uses_default(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="manual"),
            user_message="hello",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
            configured_role_id=None,
        )
        assert d.role_id == "default"
        assert "manual" in d.reason

    def test_manual_unknown_role_falls_back(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="manual"),
            user_message="hello",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
            configured_role_id="nonexistent_role",
        )
        assert d.role_id == "default"
        assert "fallback_unknown_role" in d.reason

    def test_manual_ignores_keywords(self):
        """Manual mode should NOT respond to verify keywords."""
        d = select_role(
            policy=RoleSelectionPolicy(mode="manual"),
            user_message="run tests and check coverage",
            force_tool_use=True,
            active_file="test.py",
            available_role_ids=AVAILABLE,
            configured_role_id="architect",
        )
        assert d.role_id == "architect"  # NOT qa_engineer


# ═══════════════════════════════════════════════════════════════════
# select_role() — AUTO mode: Verify Intent
# ═══════════════════════════════════════════════════════════════════

class TestSelectRoleAutoVerify:
    """AUTO mode: verify keywords trigger qa_engineer role."""

    def test_auto_test_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="Run the test suite",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"
        assert "verify keyword" in d.reason
        assert "test" in d.reason

    def test_auto_verify_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="verify this works correctly",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_auto_coverage_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="check the coverage report",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_auto_edge_case_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="think about edge cases",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_auto_regression_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="check for regression bugs",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_auto_unit_test_keyword(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="write a unit test for this",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_auto_verify_keyword_case_insensitive(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="RUN TESTS NOW",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"


# ═══════════════════════════════════════════════════════════════════
# select_role() — AUTO mode: Edit Intent
# ═══════════════════════════════════════════════════════════════════

class TestSelectRoleAutoEdit:
    """AUTO mode: edit intent triggers architect role."""

    def test_auto_force_tool_use(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="do something",
            force_tool_use=True,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "architect"
        assert "edit intent" in d.reason
        assert "force_tool_use" in d.reason

    def test_auto_active_file(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="look at this",
            force_tool_use=False,
            active_file="main.py",
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "architect"
        assert "active_file" in d.reason

    def test_auto_both_signals(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="edit this",
            force_tool_use=True,
            active_file="main.py",
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "architect"
        assert "force_tool_use" in d.reason
        assert "active_file" in d.reason


# ═══════════════════════════════════════════════════════════════════
# select_role() — AUTO mode: Default
# ═══════════════════════════════════════════════════════════════════

class TestSelectRoleAutoDefault:
    """AUTO mode: no intent signals → default role."""

    def test_auto_no_signals(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="Hello, how are you?",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "default"
        assert "no intent signals" in d.reason

    def test_auto_empty_message(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "default"


# ═══════════════════════════════════════════════════════════════════
# Priority Order: verify > edit > default (Invariant G)
# ═══════════════════════════════════════════════════════════════════

class TestPriorityOrder:
    """Verify takes precedence over edit when both signals present."""

    def test_verify_beats_edit(self):
        """Verify keyword + force_tool_use → verify wins."""
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="test this file after editing",
            force_tool_use=True,
            active_file="main.py",
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"
        assert "verify keyword" in d.reason

    def test_verify_beats_active_file(self):
        """Verify keyword + active_file → verify wins."""
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="verify the output is correct",
            force_tool_use=False,
            active_file="output.py",
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "qa_engineer"

    def test_edit_beats_default(self):
        """Active file but no verify keyword → edit wins over default."""
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="change the color to blue",
            force_tool_use=False,
            active_file="styles.css",
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "architect"


# ═══════════════════════════════════════════════════════════════════
# Unknown Role Fallback
# ═══════════════════════════════════════════════════════════════════

class TestUnknownRoleFallback:
    """When selected role is not in available_role_ids, fall back to default."""

    def test_auto_verify_unknown_role(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto", verify_role_id="nonexistent"),
            user_message="run tests please",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "default"
        assert "fallback_unknown_role" in d.reason

    def test_auto_edit_unknown_role(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto", edit_role_id="nonexistent"),
            user_message="edit this",
            force_tool_use=True,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert d.role_id == "default"
        assert "fallback_unknown_role" in d.reason

    def test_empty_available_roles_no_fallback(self):
        """When available_role_ids is empty, skip validation (fresh install)."""
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="run tests please",
            force_tool_use=False,
            active_file=None,
            available_role_ids=frozenset(),
        )
        assert d.role_id == "qa_engineer"  # No validation when empty


# ═══════════════════════════════════════════════════════════════════
# Constants Validation
# ═══════════════════════════════════════════════════════════════════

class TestConstants:
    """Validate module-level constants."""

    def test_valid_modes_frozenset(self):
        assert isinstance(_VALID_MODES, frozenset)
        assert _VALID_MODES == {"manual", "auto"}

    def test_verify_keywords_is_tuple(self):
        assert isinstance(_VERIFY_KEYWORDS, tuple)
        assert len(_VERIFY_KEYWORDS) > 0

    def test_all_keywords_have_space_or_multiword(self):
        """Keywords should include space or be multi-word to reduce false positives."""
        for kw in _VERIFY_KEYWORDS:
            assert " " in kw, f"Keyword '{kw}' missing space delimiter"


# ═══════════════════════════════════════════════════════════════════
# Determinism (Invariant A)
# ═══════════════════════════════════════════════════════════════════

class TestDeterminism:
    """Same input → same output, always."""

    def test_same_input_same_output(self):
        kwargs = dict(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="fix the login bug",
            force_tool_use=True,
            active_file="auth.py",
            available_role_ids=AVAILABLE,
        )
        d1 = select_role(**kwargs)
        d2 = select_role(**kwargs)
        assert d1.role_id == d2.role_id
        assert d1.reason == d2.reason

    def test_different_input_different_output(self):
        base = dict(
            policy=RoleSelectionPolicy(mode="auto"),
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        d1 = select_role(user_message="Hello", **base)
        d2 = select_role(user_message="Run tests please", **base)
        assert d1.role_id != d2.role_id


# ═══════════════════════════════════════════════════════════════════
# Integration: resolve → select → verify
# ═══════════════════════════════════════════════════════════════════

class TestIntegration:
    """End-to-end: resolve_role_selection_mode → RoleSelectionPolicy → select_role."""

    def test_full_pipeline_auto_verify(self):
        mode = resolve_role_selection_mode({"role_selection_mode": "auto"})
        assert mode == "auto"
        policy = RoleSelectionPolicy(mode=mode)
        decision = select_role(
            policy=policy,
            user_message="Run the test suite for edge cases",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert decision.role_id == "qa_engineer"

    def test_full_pipeline_auto_edit(self):
        mode = resolve_role_selection_mode({"role_selection_mode": "auto"})
        policy = RoleSelectionPolicy(mode=mode)
        decision = select_role(
            policy=policy,
            user_message="refactor this function",
            force_tool_use=True,
            active_file="app.py",
            available_role_ids=AVAILABLE,
        )
        assert decision.role_id == "architect"

    def test_full_pipeline_auto_default(self):
        mode = resolve_role_selection_mode({"role_selection_mode": "auto"})
        policy = RoleSelectionPolicy(mode=mode)
        decision = select_role(
            policy=policy,
            user_message="What is the weather today?",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert decision.role_id == "default"

    def test_full_pipeline_manual(self):
        mode = resolve_role_selection_mode({"role_selection_mode": "manual"})
        assert mode == "manual"
        policy = RoleSelectionPolicy(mode=mode)
        decision = select_role(
            policy=policy,
            user_message="run tests",
            force_tool_use=True,
            active_file="main.py",
            available_role_ids=AVAILABLE,
            configured_role_id="architect",
        )
        assert decision.role_id == "architect"  # manual ignores keywords

    def test_legacy_passthrough(self):
        """No role_selection_mode → None → no decision produced (legacy behavior)."""
        mode = resolve_role_selection_mode({"temperature": 0.7})
        assert mode is None

    def test_invalid_mode_legacy_passthrough(self):
        mode = resolve_role_selection_mode({"role_selection_mode": "dynamic"})
        assert mode is None


# ═══════════════════════════════════════════════════════════════════
# Reason String Quality
# ═══════════════════════════════════════════════════════════════════

class TestReasonStrings:
    """Ensure reason strings are informative and non-empty."""

    def test_manual_reason(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="manual"),
            user_message="x",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
            configured_role_id="default",
        )
        assert len(d.reason) > 0
        assert "manual" in d.reason

    def test_auto_verify_reason(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="test the function",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert "verify keyword" in d.reason

    def test_auto_edit_reason(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="do something",
            force_tool_use=True,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert "edit intent" in d.reason

    def test_auto_default_reason(self):
        d = select_role(
            policy=RoleSelectionPolicy(mode="auto"),
            user_message="hello",
            force_tool_use=False,
            active_file=None,
            available_role_ids=AVAILABLE,
        )
        assert "no intent signals" in d.reason
