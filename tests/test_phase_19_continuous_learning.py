"""
Phase 19: Continuous Learning Store — Unit Tests
=================================================
Target: 50+ tests across 12 test classes.
Covers: paths, load/init, validation, ID generation, mutations,
        atomic save, audit CRUD, audit rotation, rollback,
        approval gating, prompt injection, tag validation.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from server.engine.learning_store import (
    AUDIT_LOG_FILENAME,
    LEARNING_FILENAME,
    LEARNING_VERSION,
    MAX_AUDIT_ENTRIES,
    MAX_LEARNING_ITEMS,
    MAX_TAGS_PER_ITEM,
    MAX_TEXT_LENGTH,
    MAX_TITLE_LENGTH,
    TAG_PATTERN,
    VALID_LEARNING_ACTIONS,
    VALID_LEARNING_SOURCES,
    append_audit_entry,
    apply_learning_mutation,
    create_audit_entry,
    find_audit_entry_by_ts,
    generate_learning_id,
    get_default_learning,
    get_learning_for_injection,
    load_audit_entries,
    load_or_init_learning,
    patch_learning,
    resolve_learning_audit_path,
    resolve_learning_path,
    rollback_mutation,
    rotate_audit_log,
    save_learning,
    validate_learning_item,
    validate_mutation,
    validate_tag,
)


@pytest.fixture
def tmp_project(tmp_path):
    """Create a temporary project directory for testing."""
    project_root = tmp_path / "test_project"
    project_root.mkdir()
    return str(project_root)


@pytest.fixture
def tmp_relay(tmp_path):
    """Create a temporary relay directory for testing."""
    relay_dir = tmp_path / "relay"
    relay_dir.mkdir()
    return str(relay_dir)


@pytest.fixture
def sample_learning():
    """Return a sample learning store with 3 items."""
    return {
        "version": 3,
        "updated_at": "2026-02-07T12:00:00+00:00",
        "items": [
            {
                "id": "learn_000001",
                "title": "Python: pathlib pitfalls",
                "text": "Use resolve() before relative_to().",
                "tags": ["python", "filesystem"],
                "source": "user",
                "enabled": True,
                "created_at": "2026-02-07T10:00:00+00:00",
                "updated_at": "2026-02-07T10:00:00+00:00",
            },
            {
                "id": "learn_000002",
                "title": "Testing: mock HTTP calls",
                "text": "Always use responses or httpretty to avoid flaky tests.",
                "tags": ["testing"],
                "source": "ai",
                "enabled": True,
                "created_at": "2026-02-07T11:00:00+00:00",
                "updated_at": "2026-02-07T11:00:00+00:00",
            },
            {
                "id": "learn_000003",
                "title": "Disabled item",
                "text": "This item is disabled.",
                "tags": [],
                "source": "user",
                "enabled": False,
                "created_at": "2026-02-07T12:00:00+00:00",
                "updated_at": "2026-02-07T12:00:00+00:00",
            },
        ],
    }


# ================================================================
# TestLearningPaths
# ================================================================
class TestLearningPaths:
    """Test path resolution for learning store and audit log."""

    def test_resolve_path_project_preferred(self, tmp_project, tmp_relay):
        path, loc = resolve_learning_path(tmp_project, tmp_relay)
        assert loc == "project"
        assert LEARNING_FILENAME in path
        assert ".pinpals" in path

    def test_resolve_path_workspace_fallback(self, tmp_relay):
        path, loc = resolve_learning_path(None, tmp_relay, project_id="abc123")
        assert loc == "workspace"
        assert "abc123" in path

    def test_resolve_path_relay_fallback(self, tmp_relay):
        path, loc = resolve_learning_path(None, tmp_relay)
        assert loc == "relay"
        assert LEARNING_FILENAME in path

    def test_audit_path_project(self, tmp_project):
        path = resolve_learning_audit_path(tmp_project)
        assert AUDIT_LOG_FILENAME in path
        assert ".pinpals" in path

    def test_audit_path_none_fallback(self):
        path = resolve_learning_audit_path(None)
        assert AUDIT_LOG_FILENAME in path


# ================================================================
# TestLoadOrInit
# ================================================================
class TestLoadOrInit:
    """Test loading and initializing the learning store."""

    def test_fresh_init(self, tmp_project, tmp_relay):
        data, path, loc = load_or_init_learning(tmp_project, tmp_relay)
        assert data["version"] == LEARNING_VERSION
        assert data["items"] == []
        assert os.path.isfile(path)

    def test_existing_load(self, tmp_project, tmp_relay):
        # Write a store first
        data, path, _ = load_or_init_learning(tmp_project, tmp_relay)
        data["items"].append({"id": "learn_000001", "title": "Test", "text": "Hello"})
        data["version"] = 5
        save_learning(data, path)

        # Reload
        loaded, _, _ = load_or_init_learning(tmp_project, tmp_relay)
        assert loaded["version"] == 5
        assert len(loaded["items"]) == 1

    def test_corrupt_fallback(self, tmp_project, tmp_relay):
        # Write corrupt JSON
        pinpals = os.path.join(tmp_project, ".pinpals")
        os.makedirs(pinpals, exist_ok=True)
        corrupt_path = os.path.join(pinpals, LEARNING_FILENAME)
        with open(corrupt_path, "w") as f:
            f.write("{{{corrupted")

        data, path, _ = load_or_init_learning(tmp_project, tmp_relay)
        assert data["version"] == LEARNING_VERSION
        assert data["items"] == []
        # Corrupt backup should exist
        assert os.path.isfile(corrupt_path + ".corrupt")


# ================================================================
# TestValidation
# ================================================================
class TestValidation:
    """Test item and mutation validation."""

    def test_valid_new_item(self):
        ok, err = validate_learning_item({"title": "Test", "text": "Content"}, is_new=True)
        assert ok
        assert err == ""

    def test_missing_title_new(self):
        ok, err = validate_learning_item({"text": "Content"}, is_new=True)
        assert not ok
        assert "title" in err.lower()

    def test_missing_text_new(self):
        ok, err = validate_learning_item({"title": "Test"}, is_new=True)
        assert not ok
        assert "text" in err.lower()

    def test_title_too_long(self):
        ok, err = validate_learning_item({"title": "x" * (MAX_TITLE_LENGTH + 1), "text": "ok"}, is_new=True)
        assert not ok
        assert "maximum length" in err.lower()

    def test_text_too_long(self):
        ok, err = validate_learning_item({"title": "ok", "text": "x" * (MAX_TEXT_LENGTH + 1)}, is_new=True)
        assert not ok
        assert "maximum length" in err.lower()

    def test_valid_patch_partial(self):
        ok, err = validate_learning_item({"title": "Updated"}, is_new=False)
        assert ok

    def test_invalid_tags_type(self):
        ok, err = validate_learning_item({"title": "T", "text": "C", "tags": "not-a-list"}, is_new=True)
        assert not ok
        assert "list" in err.lower()

    def test_too_many_tags(self):
        ok, err = validate_learning_item({
            "title": "T", "text": "C",
            "tags": [f"tag{i}" for i in range(MAX_TAGS_PER_ITEM + 1)]
        }, is_new=True)
        assert not ok
        assert "maximum count" in err.lower()


# ================================================================
# TestGenerateId
# ================================================================
class TestGenerateId:
    """Test sequential ID generation."""

    def test_first_id(self):
        assert generate_learning_id([]) == "learn_000001"

    def test_sequential(self):
        items = [{"id": "learn_000001"}, {"id": "learn_000002"}]
        assert generate_learning_id(items) == "learn_000003"

    def test_gap_filling(self):
        items = [{"id": "learn_000001"}, {"id": "learn_000003"}]
        assert generate_learning_id(items) == "learn_000002"

    def test_non_standard_ids_ignored(self):
        items = [{"id": "bad_id"}, {"id": "learn_000001"}]
        assert generate_learning_id(items) == "learn_000002"


# ================================================================
# TestApplyOp
# ================================================================
class TestApplyOp:
    """Test create, update, delete mutations."""

    def test_create_success(self, sample_learning):
        params = {"item": {"title": "New Item", "text": "New content", "tags": ["python"]}}
        updated, audit, ok, err = apply_learning_mutation(sample_learning, "create", params, "user")
        assert ok
        assert len(updated["items"]) == 4
        assert updated["items"][-1]["title"] == "New Item"
        assert updated["version"] == 4
        assert audit["action"] == "create"

    def test_create_with_ai_source(self, sample_learning):
        params = {"item": {"title": "AI tip", "text": "Content", "tags": []}}
        updated, audit, ok, err = apply_learning_mutation(sample_learning, "create", params, "ai")
        assert ok
        assert updated["items"][-1]["source"] == "ai"

    def test_update_title(self, sample_learning):
        params = {"id": "learn_000001", "patch": {"title": "Updated Title"}}
        updated, audit, ok, err = apply_learning_mutation(sample_learning, "update", params, "user")
        assert ok
        assert updated["items"][0]["title"] == "Updated Title"
        assert audit["action"] == "update"
        assert audit["before"]["title"] == "Python: pathlib pitfalls"

    def test_update_tags(self, sample_learning):
        params = {"id": "learn_000001", "patch": {"tags": ["python", "path"]}}
        updated, _, ok, _ = apply_learning_mutation(sample_learning, "update", params, "user")
        assert ok
        assert updated["items"][0]["tags"] == ["python", "path"]

    def test_update_nonexistent(self, sample_learning):
        params = {"id": "learn_999999", "patch": {"title": "Nope"}}
        _, _, ok, err = apply_learning_mutation(sample_learning, "update", params, "user")
        assert not ok
        assert "not found" in err.lower()

    def test_delete_success(self, sample_learning):
        params = {"id": "learn_000002"}
        updated, audit, ok, err = apply_learning_mutation(sample_learning, "delete", params, "user")
        assert ok
        assert len(updated["items"]) == 2
        assert audit["action"] == "delete"
        assert audit["before"]["id"] == "learn_000002"
        assert audit["after"] is None

    def test_delete_nonexistent(self, sample_learning):
        params = {"id": "learn_999999"}
        _, _, ok, err = apply_learning_mutation(sample_learning, "delete", params, "user")
        assert not ok
        assert "not found" in err.lower()

    def test_create_missing_item(self, sample_learning):
        params = {}
        _, _, ok, err = apply_learning_mutation(sample_learning, "create", params, "user")
        assert not ok
        assert "item" in err.lower()

    def test_invalid_action(self, sample_learning):
        _, _, ok, err = apply_learning_mutation(sample_learning, "invalid", {}, "user")
        assert not ok
        assert "action" in err.lower()

    def test_does_not_mutate_input(self, sample_learning):
        original = deepcopy(sample_learning)
        params = {"item": {"title": "New", "text": "Content"}}
        apply_learning_mutation(sample_learning, "create", params, "user")
        assert sample_learning == original


# ================================================================
# TestAtomicSave
# ================================================================
class TestAtomicSave:
    """Test atomic write behavior."""

    def test_save_creates_file(self, tmp_project):
        path = os.path.join(tmp_project, ".pinpals", LEARNING_FILENAME)
        data = get_default_learning()
        save_learning(data, path)
        assert os.path.isfile(path)

    def test_save_increments_nothing(self, tmp_project):
        """save_learning does not increment version — mutation does."""
        path = os.path.join(tmp_project, ".pinpals", LEARNING_FILENAME)
        data = get_default_learning()
        save_learning(data, path)
        with open(path) as f:
            loaded = json.load(f)
        assert loaded["version"] == LEARNING_VERSION

    def test_no_tmp_files_left(self, tmp_project):
        path = os.path.join(tmp_project, ".pinpals", LEARNING_FILENAME)
        data = get_default_learning()
        save_learning(data, path)
        parent = os.path.dirname(path)
        tmp_files = [f for f in os.listdir(parent) if f.endswith(".tmp")]
        assert len(tmp_files) == 0


# ================================================================
# TestAuditCRUD
# ================================================================
class TestAuditCRUD:
    """Test audit entry creation, append, load, and search."""

    def test_create_entry(self):
        entry = create_audit_entry("create", "learn_000001", None, {"id": "learn_000001"}, "user")
        assert entry["action"] == "create"
        assert entry["item_id"] == "learn_000001"
        assert entry["before"] is None
        assert entry["after"]["id"] == "learn_000001"
        assert "sha256:" in entry["fingerprint"]
        assert "sha256:" in entry["before_hash"]
        assert "sha256:" in entry["after_hash"]

    def test_append_and_load(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        entry1 = create_audit_entry("create", "learn_000001", None, {"id": "learn_000001"}, "user")
        entry2 = create_audit_entry("update", "learn_000001", {"id": "learn_000001"}, {"id": "learn_000001", "title": "Updated"}, "user")
        append_audit_entry(entry1, audit_path)
        append_audit_entry(entry2, audit_path)

        entries = load_audit_entries(audit_path)
        assert len(entries) == 2
        # Newest first
        assert entries[0]["action"] == "update"
        assert entries[1]["action"] == "create"

    def test_find_by_ts(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        entry = create_audit_entry("create", "learn_000001", None, {"id": "learn_000001"}, "user")
        append_audit_entry(entry, audit_path)

        found = find_audit_entry_by_ts(audit_path, entry["ts"])
        assert found is not None
        assert found["item_id"] == "learn_000001"

    def test_find_by_ts_not_found(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        entry = create_audit_entry("create", "learn_000001", None, {"id": "learn_000001"}, "user")
        append_audit_entry(entry, audit_path)

        found = find_audit_entry_by_ts(audit_path, "1999-01-01T00:00:00+00:00")
        assert found is None

    def test_load_empty(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        entries = load_audit_entries(audit_path)
        assert entries == []

    def test_newest_first_order(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        for i in range(5):
            entry = create_audit_entry("create", f"learn_{i:06d}", None, {"id": f"learn_{i:06d}"}, "user")
            append_audit_entry(entry, audit_path)

        entries = load_audit_entries(audit_path, limit=3)
        assert len(entries) == 3
        # Most recent (last appended) should be first
        assert entries[0]["item_id"] == "learn_000004"


# ================================================================
# TestAuditRotation
# ================================================================
class TestAuditRotation:
    """Test audit log rotation."""

    def test_under_limit_noop(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        for i in range(5):
            entry = create_audit_entry("create", f"learn_{i:06d}", None, {"id": f"learn_{i:06d}"}, "user")
            append_audit_entry(entry, audit_path)

        archived = rotate_audit_log(audit_path)
        assert archived == 0

    def test_over_limit_archives(self, tmp_project):
        audit_path = resolve_learning_audit_path(tmp_project)
        # Write MAX_AUDIT_ENTRIES + 50 entries
        count = MAX_AUDIT_ENTRIES + 50
        for i in range(count):
            line = json.dumps({"ts": f"2026-01-01T{i:06d}", "action": "create", "item_id": f"learn_{i:06d}"})
            os.makedirs(os.path.dirname(audit_path), exist_ok=True)
            with open(audit_path, "a") as f:
                f.write(line + "\n")

        archived = rotate_audit_log(audit_path)
        assert archived == 50

        # Verify main log has exactly MAX_AUDIT_ENTRIES
        with open(audit_path) as f:
            lines = f.readlines()
        assert len(lines) == MAX_AUDIT_ENTRIES

        # Verify archive directory exists
        archive_dir = os.path.join(os.path.dirname(audit_path), "learning_audit_archive")
        assert os.path.isdir(archive_dir)


# ================================================================
# TestRollback
# ================================================================
class TestRollback:
    """Test deterministic rollback of mutations."""

    def test_rollback_create(self, sample_learning):
        # Create an item
        params = {"item": {"title": "To Rollback", "text": "Content"}}
        updated, audit, ok, _ = apply_learning_mutation(sample_learning, "create", params, "user")
        assert ok
        assert len(updated["items"]) == 4

        # Rollback the create
        rolled_back, rb_audit, ok, _ = rollback_mutation(updated, audit)
        assert ok
        assert len(rolled_back["items"]) == 3
        assert rb_audit["action"] == "rollback"

    def test_rollback_update(self, sample_learning):
        params = {"id": "learn_000001", "patch": {"title": "Changed"}}
        updated, audit, ok, _ = apply_learning_mutation(sample_learning, "update", params, "user")
        assert ok
        assert updated["items"][0]["title"] == "Changed"

        rolled_back, _, ok, _ = rollback_mutation(updated, audit)
        assert ok
        assert rolled_back["items"][0]["title"] == "Python: pathlib pitfalls"

    def test_rollback_delete(self, sample_learning):
        params = {"id": "learn_000002"}
        updated, audit, ok, _ = apply_learning_mutation(sample_learning, "delete", params, "user")
        assert ok
        assert len(updated["items"]) == 2

        rolled_back, _, ok, _ = rollback_mutation(updated, audit)
        assert ok
        assert len(rolled_back["items"]) == 3

    def test_rollback_of_rollback_fails(self, sample_learning):
        params = {"item": {"title": "Temp", "text": "Content"}}
        updated, audit, _, _ = apply_learning_mutation(sample_learning, "create", params, "user")
        rolled_back, rb_audit, _, _ = rollback_mutation(updated, audit)

        _, _, ok, err = rollback_mutation(rolled_back, rb_audit)
        assert not ok
        assert "cannot rollback a rollback" in err.lower()


# ================================================================
# TestApprovalGating
# ================================================================
class TestApprovalGating:
    """Test that learning_write is properly gated."""

    def test_in_high_risk_tools(self):
        from server.engine.loop import AgentLoop
        assert "learning_write" in AgentLoop.HIGH_RISK_TOOLS

    def test_in_always_approval_tools(self):
        from server.engine.loop import AgentLoop
        assert "learning_write" in AgentLoop.ALWAYS_APPROVAL_TOOLS

    def test_tool_schema_exists(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool_names = [t["name"] for t in HYPERRELAY_TOOLS]
        assert "learning_write" in tool_names

    def test_tool_schema_has_required_fields(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "learning_write")
        params = tool["parameters"]["properties"]
        assert "action" in params
        assert "title" in params
        assert "text" in params
        assert "tags" in params
        assert "item_id" in params
        assert "reason" in params


# ================================================================
# TestInjection
# ================================================================
class TestInjection:
    """Test prompt injection formatting."""

    def test_format_output(self, sample_learning):
        text = get_learning_for_injection(sample_learning)
        assert "<learning_reference>" in text
        assert "</learning_reference>" in text
        assert "pathlib" in text

    def test_disabled_items_excluded(self, sample_learning):
        text = get_learning_for_injection(sample_learning)
        assert "Disabled item" not in text

    def test_empty_returns_empty(self):
        empty = get_default_learning()
        text = get_learning_for_injection(empty)
        assert text == ""

    def test_token_budget_respected(self, sample_learning):
        # Add many items to exceed budget
        for i in range(50):
            sample_learning["items"].append({
                "id": f"learn_{i+100:06d}",
                "title": f"Long item {i}",
                "text": "x" * 200,
                "tags": ["test"],
                "source": "user",
                "enabled": True,
                "created_at": f"2026-02-07T{i:02d}:00:00+00:00",
                "updated_at": f"2026-02-07T{i:02d}:00:00+00:00",
            })
        text = get_learning_for_injection(sample_learning, max_tokens=500)
        # Should be truncated — not all 52 items included
        assert text.count("- [") < 52

    def test_newest_first_priority(self):
        learning = {
            "version": 1,
            "updated_at": "2026-02-07T12:00:00+00:00",
            "items": [
                {"id": "learn_000001", "title": "Old", "text": "Old content", "tags": [], "source": "user", "enabled": True, "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"},
                {"id": "learn_000002", "title": "New", "text": "New content", "tags": [], "source": "user", "enabled": True, "created_at": "2026-02-07T12:00:00+00:00", "updated_at": "2026-02-07T12:00:00+00:00"},
            ],
        }
        text = get_learning_for_injection(learning)
        # New should appear before Old in the output
        new_pos = text.find("New")
        old_pos = text.find("Old")
        assert new_pos < old_pos


# ================================================================
# TestTagValidation
# ================================================================
class TestTagValidation:
    """Test tag validation rules."""

    def test_valid_tag(self):
        assert validate_tag("python") is True
        assert validate_tag("web-dev") is True
        assert validate_tag("a1b2") is True

    def test_invalid_uppercase(self):
        assert validate_tag("Python") is False

    def test_invalid_chars(self):
        assert validate_tag("my tag") is False
        assert validate_tag("tag!") is False
        assert validate_tag("tag.name") is False

    def test_empty_tag(self):
        assert validate_tag("") is False

    def test_starts_with_hyphen(self):
        assert validate_tag("-bad") is False

    def test_non_string(self):
        assert validate_tag(123) is False
        assert validate_tag(None) is False


# ================================================================
# TestConcurrency
# ================================================================
class TestConcurrency:
    """Test optimistic concurrency control."""

    def test_version_match_succeeds(self, sample_learning):
        params = {"item": {"title": "New", "text": "Content"}}
        _, _, ok, _ = patch_learning(sample_learning, "create", params, expected_version=3)
        assert ok

    def test_version_mismatch_fails(self, sample_learning):
        params = {"item": {"title": "New", "text": "Content"}}
        _, _, ok, err = patch_learning(sample_learning, "create", params, expected_version=1)
        assert not ok
        assert "version_conflict" in err

    def test_no_version_check_succeeds(self, sample_learning):
        params = {"item": {"title": "New", "text": "Content"}}
        _, _, ok, _ = patch_learning(sample_learning, "create", params, expected_version=None)
        assert ok


# ================================================================
# TestItemLimit
# ================================================================
class TestItemLimit:
    """Test max item limit enforcement."""

    def test_at_limit_rejects_create(self):
        learning = get_default_learning()
        learning["items"] = [
            {"id": f"learn_{i:06d}", "title": f"Item {i}", "text": "Content", "tags": [], "source": "user", "enabled": True, "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"}
            for i in range(1, MAX_LEARNING_ITEMS + 1)
        ]
        params = {"item": {"title": "Overflow", "text": "Content"}}
        _, _, ok, err = apply_learning_mutation(learning, "create", params, "user")
        assert not ok
        assert "maximum" in err.lower()

    def test_under_limit_allows_create(self):
        learning = get_default_learning()
        learning["items"] = [
            {"id": f"learn_{i:06d}", "title": f"Item {i}", "text": "Content", "tags": [], "source": "user", "enabled": True, "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"}
            for i in range(1, MAX_LEARNING_ITEMS)
        ]
        params = {"item": {"title": "Last Slot", "text": "Content"}}
        _, _, ok, _ = apply_learning_mutation(learning, "create", params, "user")
        assert ok
