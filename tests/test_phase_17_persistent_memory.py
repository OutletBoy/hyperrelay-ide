"""
Phase 17: Persistent Memory — Unit Tests
=========================================
Tests for the governed persistent memory module including:
- Schema defaults and ID generation
- Path resolution
- Load/init (including corrupt file recovery)
- Atomic save
- Validation (items and mutations)
- Mutation application (create, update, delete)
- Audit entry creation and append
- Audit log loading and rotation
- Rollback (deterministic inverse)
- Optimistic concurrency (patch_memories)
- Prompt injection (token budget, constraint priority)
- Tool integration (TOOL_TYPES, HIGH_RISK_TOOLS, ALWAYS_APPROVAL_TOOLS)
- Tool schema presence in HYPERRELAY_TOOLS
"""

import json
import os
import shutil
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

# ================================================================
# Module Under Test
# ================================================================
from server.engine.persistent_memory import (
    AUDIT_LOG_FILENAME,
    MAX_AUDIT_ENTRIES,
    MAX_MEMORY_ITEMS,
    MAX_MEMORY_TEXT_LENGTH,
    MEMORIES_FILENAME,
    MEMORIES_VERSION,
    VALID_MEMORY_ACTIONS,
    VALID_MEMORY_CATEGORIES,
    VALID_MEMORY_SOURCES,
    append_audit_entry,
    apply_memory_mutation,
    create_audit_entry,
    find_audit_entry_by_ts,
    generate_memory_id,
    get_default_memories,
    get_memories_for_injection,
    load_audit_entries,
    load_or_init_memories,
    patch_memories,
    resolve_audit_path,
    resolve_memories_path,
    rollback_mutation,
    rotate_audit_log,
    save_memories,
    validate_memory_item,
    validate_mutation,
)


class TestDefaults(unittest.TestCase):
    """Test default schema and ID generation."""

    def test_default_schema_structure(self):
        defaults = get_default_memories()
        self.assertEqual(defaults["version"], MEMORIES_VERSION)
        self.assertIsInstance(defaults["items"], list)
        self.assertEqual(len(defaults["items"]), 0)
        self.assertIn("updated_at", defaults)

    def test_generate_memory_id_format(self):
        mid = generate_memory_id()
        self.assertTrue(mid.startswith("mem_"))
        self.assertEqual(len(mid), 12)  # mem_ + 8 hex chars

    def test_generate_memory_id_uniqueness(self):
        ids = {generate_memory_id() for _ in range(100)}
        self.assertEqual(len(ids), 100)

    def test_valid_categories_frozen(self):
        self.assertIsInstance(VALID_MEMORY_CATEGORIES, frozenset)
        self.assertIn("user_preference", VALID_MEMORY_CATEGORIES)
        self.assertIn("project_fact", VALID_MEMORY_CATEGORIES)
        self.assertIn("workflow", VALID_MEMORY_CATEGORIES)
        self.assertIn("constraint", VALID_MEMORY_CATEGORIES)


class TestPathResolution(unittest.TestCase):
    """Test storage path resolution logic."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.relay_dir = os.path.join(self.tmpdir, "relay")
        os.makedirs(self.relay_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_project_root_preferred(self):
        path, loc = resolve_memories_path(self.tmpdir, self.relay_dir)
        self.assertEqual(loc, "project")
        self.assertIn(".pinpals", path)
        self.assertTrue(path.endswith(MEMORIES_FILENAME))

    def test_workspace_fallback(self):
        path, loc = resolve_memories_path(None, self.relay_dir, project_id="abc123")
        self.assertEqual(loc, "workspace")
        self.assertIn("abc123", path)

    def test_relay_fallback(self):
        path, loc = resolve_memories_path(None, self.relay_dir)
        self.assertEqual(loc, "relay")
        self.assertIn(self.relay_dir, path)

    def test_audit_path_resolution(self):
        audit_path = resolve_audit_path(self.tmpdir)
        self.assertIn(AUDIT_LOG_FILENAME, audit_path)
        self.assertIn(".pinpals", audit_path)


class TestLoadInit(unittest.TestCase):
    """Test load/init with fresh and existing data."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.relay_dir = os.path.join(self.tmpdir, "relay")
        os.makedirs(self.relay_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_init_creates_default(self):
        data, path, loc = load_or_init_memories(self.tmpdir, self.relay_dir)
        self.assertEqual(data["version"], MEMORIES_VERSION)
        self.assertEqual(len(data["items"]), 0)
        self.assertTrue(os.path.isfile(path))

    def test_load_existing(self):
        # Create a file first
        data, path, _ = load_or_init_memories(self.tmpdir, self.relay_dir)
        # Modify and save
        data["items"].append({"id": "mem_00000001", "category": "project_fact", "text": "test"})
        save_memories(data, path)
        # Reload
        data2, _, _ = load_or_init_memories(self.tmpdir, self.relay_dir)
        self.assertEqual(len(data2["items"]), 1)
        self.assertEqual(data2["items"][0]["text"], "test")

    def test_corrupt_file_recovery(self):
        pinpals_dir = os.path.join(self.tmpdir, ".pinpals")
        os.makedirs(pinpals_dir, exist_ok=True)
        corrupt_path = os.path.join(pinpals_dir, MEMORIES_FILENAME)
        with open(corrupt_path, "w") as f:
            f.write("{invalid json!!!}")

        data, path, _ = load_or_init_memories(self.tmpdir, self.relay_dir)
        self.assertEqual(data["version"], MEMORIES_VERSION)
        self.assertEqual(len(data["items"]), 0)
        # Corrupt backup should exist
        self.assertTrue(os.path.isfile(corrupt_path + ".corrupt"))


class TestAtomicSave(unittest.TestCase):
    """Test atomic write behavior."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.pinpals_dir = os.path.join(self.tmpdir, ".pinpals")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_save_creates_parent_dirs(self):
        path = os.path.join(self.pinpals_dir, MEMORIES_FILENAME)
        data = get_default_memories()
        save_memories(data, path)
        self.assertTrue(os.path.isfile(path))

    def test_save_no_tmp_file_remains(self):
        path = os.path.join(self.pinpals_dir, MEMORIES_FILENAME)
        data = get_default_memories()
        save_memories(data, path)
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_save_valid_json(self):
        path = os.path.join(self.pinpals_dir, MEMORIES_FILENAME)
        data = get_default_memories()
        data["items"] = [{"id": "mem_12345678", "category": "workflow", "text": "hello"}]
        save_memories(data, path)
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        self.assertEqual(loaded["items"][0]["text"], "hello")


class TestValidation(unittest.TestCase):
    """Test memory item and mutation validation."""

    def test_valid_item(self):
        item = {
            "id": "mem_abcdef01",
            "category": "user_preference",
            "text": "Use tabs for indentation",
            "enabled": True,
            "source": {"type": "ui"},
        }
        ok, err = validate_memory_item(item)
        self.assertTrue(ok)
        self.assertEqual(err, "")

    def test_invalid_id_format(self):
        item = {"id": "bad_id", "category": "user_preference", "text": "ok"}
        ok, err = validate_memory_item(item)
        self.assertFalse(ok)
        self.assertIn("mem_", err)

    def test_invalid_category(self):
        item = {"id": "mem_abcdef01", "category": "invalid_cat", "text": "ok"}
        ok, err = validate_memory_item(item)
        self.assertFalse(ok)
        self.assertIn("category", err)

    def test_empty_text(self):
        item = {"id": "mem_abcdef01", "category": "user_preference", "text": ""}
        ok, err = validate_memory_item(item)
        self.assertFalse(ok)
        self.assertIn("text", err)

    def test_text_too_long(self):
        item = {"id": "mem_abcdef01", "category": "user_preference", "text": "x" * (MAX_MEMORY_TEXT_LENGTH + 1)}
        ok, err = validate_memory_item(item)
        self.assertFalse(ok)
        self.assertIn("exceeds", err)

    def test_invalid_source_type(self):
        item = {"id": "mem_abcdef01", "category": "user_preference", "text": "ok", "source": {"type": "alien"}}
        ok, err = validate_memory_item(item)
        self.assertFalse(ok)
        self.assertIn("source.type", err)

    def test_mutation_create_valid(self):
        memories = get_default_memories()
        ok, err = validate_mutation(memories, "create", {"category": "project_fact", "text": "Python 3.11"})
        self.assertTrue(ok)

    def test_mutation_create_invalid_action(self):
        memories = get_default_memories()
        ok, err = validate_mutation(memories, "merge", {})
        self.assertFalse(ok)
        self.assertIn("action", err)

    def test_mutation_create_at_limit(self):
        memories = get_default_memories()
        memories["items"] = [{"id": f"mem_{i:08x}", "category": "project_fact", "text": f"item {i}"} for i in range(MAX_MEMORY_ITEMS)]
        ok, err = validate_mutation(memories, "create", {"category": "project_fact", "text": "overflow"})
        self.assertFalse(ok)
        self.assertIn("maximum", err)

    def test_mutation_update_missing_id(self):
        memories = get_default_memories()
        ok, err = validate_mutation(memories, "update", {"text": "new text"})
        self.assertFalse(ok)
        self.assertIn("memory_id", err)

    def test_mutation_delete_nonexistent(self):
        memories = get_default_memories()
        ok, err = validate_mutation(memories, "delete", {"memory_id": "mem_00000000"})
        self.assertFalse(ok)
        self.assertIn("not found", err)


class TestMutations(unittest.TestCase):
    """Test apply_memory_mutation for create, update, delete."""

    def test_create_mutation(self):
        memories = get_default_memories()
        updated, audit, ok, err = apply_memory_mutation(
            memories, "create",
            {"category": "user_preference", "text": "Always use dark mode"},
            actor="user",
        )
        self.assertTrue(ok)
        self.assertEqual(len(updated["items"]), 1)
        self.assertEqual(updated["items"][0]["text"], "Always use dark mode")
        self.assertEqual(updated["items"][0]["category"], "user_preference")
        self.assertTrue(updated["items"][0]["id"].startswith("mem_"))
        self.assertIsNone(audit["before"])
        self.assertIsNotNone(audit["after"])
        self.assertEqual(updated["version"], MEMORIES_VERSION + 1)

    def test_create_does_not_mutate_input(self):
        memories = get_default_memories()
        original_version = memories["version"]
        updated, _, ok, _ = apply_memory_mutation(
            memories, "create",
            {"category": "project_fact", "text": "test"},
            actor="user",
        )
        self.assertTrue(ok)
        self.assertEqual(memories["version"], original_version)
        self.assertEqual(len(memories["items"]), 0)

    def test_update_mutation(self):
        memories = get_default_memories()
        memories["items"] = [{
            "id": "mem_aabbccdd",
            "category": "user_preference",
            "text": "old text",
            "enabled": True,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }]
        updated, audit, ok, err = apply_memory_mutation(
            memories, "update",
            {"memory_id": "mem_aabbccdd", "text": "new text", "category": "constraint"},
            actor="user",
        )
        self.assertTrue(ok)
        self.assertEqual(updated["items"][0]["text"], "new text")
        self.assertEqual(updated["items"][0]["category"], "constraint")
        self.assertEqual(audit["before"]["text"], "old text")
        self.assertEqual(audit["after"]["text"], "new text")

    def test_delete_mutation(self):
        memories = get_default_memories()
        memories["items"] = [{
            "id": "mem_deadbeef",
            "category": "workflow",
            "text": "to be deleted",
            "enabled": True,
        }]
        updated, audit, ok, err = apply_memory_mutation(
            memories, "delete",
            {"memory_id": "mem_deadbeef"},
            actor="user",
        )
        self.assertTrue(ok)
        self.assertEqual(len(updated["items"]), 0)
        self.assertIsNotNone(audit["before"])
        self.assertIsNone(audit["after"])

    def test_create_strips_text(self):
        memories = get_default_memories()
        updated, _, ok, _ = apply_memory_mutation(
            memories, "create",
            {"category": "project_fact", "text": "  spaces around  "},
            actor="user",
        )
        self.assertTrue(ok)
        self.assertEqual(updated["items"][0]["text"], "spaces around")


class TestAudit(unittest.TestCase):
    """Test audit entry creation, append, load, and find."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.audit_path = os.path.join(self.tmpdir, AUDIT_LOG_FILENAME)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_create_audit_entry_structure(self):
        entry = create_audit_entry(
            action="create",
            memory_id="mem_12345678",
            before=None,
            after={"id": "mem_12345678", "text": "test"},
            actor="ai",
            session_id="sess_001",
        )
        self.assertEqual(entry["action"], "create")
        self.assertEqual(entry["memory_id"], "mem_12345678")
        self.assertIsNone(entry["before"])
        self.assertIsNotNone(entry["after"])
        self.assertEqual(entry["actor"], "ai")
        self.assertIn("fingerprint", entry)
        self.assertTrue(entry["fingerprint"].startswith("sha256:"))

    def test_append_and_load(self):
        entry1 = create_audit_entry("create", "mem_00000001", None, {"text": "a"}, "user")
        entry2 = create_audit_entry("update", "mem_00000001", {"text": "a"}, {"text": "b"}, "user")
        append_audit_entry(entry1, self.audit_path)
        append_audit_entry(entry2, self.audit_path)

        entries = load_audit_entries(self.audit_path, limit=50)
        self.assertEqual(len(entries), 2)
        # Most recent first
        self.assertEqual(entries[0]["action"], "update")
        self.assertEqual(entries[1]["action"], "create")

    def test_load_with_limit(self):
        for i in range(10):
            entry = create_audit_entry("create", f"mem_{i:08x}", None, {"text": f"item {i}"}, "user")
            append_audit_entry(entry, self.audit_path)

        entries = load_audit_entries(self.audit_path, limit=3)
        self.assertEqual(len(entries), 3)

    def test_find_by_ts(self):
        entry = create_audit_entry("create", "mem_11111111", None, {"text": "findme"}, "user")
        append_audit_entry(entry, self.audit_path)

        found = find_audit_entry_by_ts(self.audit_path, entry["ts"])
        self.assertIsNotNone(found)
        self.assertEqual(found["memory_id"], "mem_11111111")

    def test_find_by_ts_not_found(self):
        found = find_audit_entry_by_ts(self.audit_path, "2099-01-01T00:00:00+00:00")
        self.assertIsNone(found)

    def test_load_empty_file(self):
        entries = load_audit_entries(self.audit_path)
        self.assertEqual(entries, [])


class TestAuditRotation(unittest.TestCase):
    """Test audit log rotation when exceeding MAX_AUDIT_ENTRIES."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.audit_path = os.path.join(self.tmpdir, AUDIT_LOG_FILENAME)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_no_rotation_under_limit(self):
        for i in range(10):
            entry = create_audit_entry("create", f"mem_{i:08x}", None, {"text": f"item {i}"}, "user")
            append_audit_entry(entry, self.audit_path)
        rotate_audit_log(self.audit_path)
        entries = load_audit_entries(self.audit_path, limit=MAX_AUDIT_ENTRIES + 10)
        self.assertEqual(len(entries), 10)

    @unittest.skipIf(os.environ.get("SKIP_SLOW_TESTS"), "Slow rotation test")
    def test_rotation_over_limit(self):
        # Write MAX_AUDIT_ENTRIES + 50 entries
        total = MAX_AUDIT_ENTRIES + 50
        for i in range(total):
            line = json.dumps({"ts": f"2026-01-01T{i:06d}", "action": "create", "memory_id": f"mem_{i:08x}"})
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

        rotate_audit_log(self.audit_path)

        # After rotation, main log should have MAX_AUDIT_ENTRIES
        with open(self.audit_path, "r") as f:
            remaining = f.readlines()
        self.assertEqual(len(remaining), MAX_AUDIT_ENTRIES)

        # Archive should exist
        archive_dir = os.path.join(self.tmpdir, "memory_audit_archive")
        self.assertTrue(os.path.isdir(archive_dir))


class TestRollback(unittest.TestCase):
    """Test deterministic rollback."""

    def _base_memories_with_item(self):
        memories = get_default_memories()
        memories["items"] = [{
            "id": "mem_aabbccdd",
            "category": "user_preference",
            "text": "original",
            "enabled": True,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }]
        return memories

    def test_rollback_create(self):
        """Rolling back a create should delete the created item."""
        memories = self._base_memories_with_item()
        audit_entry = {
            "action": "create",
            "memory_id": "mem_aabbccdd",
            "before": None,
            "after": memories["items"][0],
            "ts": "2026-01-01T00:00:00+00:00",
        }
        updated, rollback_audit, ok, err = rollback_mutation(memories, audit_entry)
        self.assertTrue(ok)
        self.assertEqual(len(updated["items"]), 0)
        self.assertEqual(rollback_audit["action"], "rollback")

    def test_rollback_update(self):
        """Rolling back an update should restore the before snapshot."""
        memories = self._base_memories_with_item()
        memories["items"][0]["text"] = "modified"
        audit_entry = {
            "action": "update",
            "memory_id": "mem_aabbccdd",
            "before": {"id": "mem_aabbccdd", "text": "original", "category": "user_preference", "enabled": True},
            "after": {"id": "mem_aabbccdd", "text": "modified", "category": "user_preference", "enabled": True},
            "ts": "2026-01-01T00:00:00+00:00",
        }
        updated, rollback_audit, ok, err = rollback_mutation(memories, audit_entry)
        self.assertTrue(ok)
        self.assertEqual(updated["items"][0]["text"], "original")

    def test_rollback_delete(self):
        """Rolling back a delete should recreate the item."""
        memories = get_default_memories()  # Empty
        audit_entry = {
            "action": "delete",
            "memory_id": "mem_aabbccdd",
            "before": {"id": "mem_aabbccdd", "text": "deleted", "category": "workflow", "enabled": True},
            "after": None,
            "ts": "2026-01-01T00:00:00+00:00",
        }
        updated, rollback_audit, ok, err = rollback_mutation(memories, audit_entry)
        self.assertTrue(ok)
        self.assertEqual(len(updated["items"]), 1)
        self.assertEqual(updated["items"][0]["text"], "deleted")

    def test_rollback_of_rollback_rejected(self):
        """Rollback of a rollback should be rejected."""
        memories = get_default_memories()
        audit_entry = {"action": "rollback", "memory_id": "mem_aabbccdd"}
        _, _, ok, err = rollback_mutation(memories, audit_entry)
        self.assertFalse(ok)
        self.assertIn("Cannot rollback a rollback", err)

    def test_rollback_nonexistent_item(self):
        """Rollback of create when item no longer exists should fail."""
        memories = get_default_memories()  # Empty
        audit_entry = {
            "action": "create",
            "memory_id": "mem_nonexist",
            "before": None,
            "after": {"id": "mem_nonexist", "text": "gone"},
            "ts": "2026-01-01T00:00:00+00:00",
        }
        _, _, ok, err = rollback_mutation(memories, audit_entry)
        self.assertFalse(ok)
        self.assertIn("no longer exists", err)


class TestPatchMemories(unittest.TestCase):
    """Test high-level patch with optimistic concurrency."""

    def test_concurrency_check_passes(self):
        memories = get_default_memories()
        updated, audit, ok, err = patch_memories(
            memories, "create",
            {"category": "project_fact", "text": "test"},
            expected_version=MEMORIES_VERSION,
            actor="user",
        )
        self.assertTrue(ok)

    def test_concurrency_check_fails(self):
        memories = get_default_memories()
        _, _, ok, err = patch_memories(
            memories, "create",
            {"category": "project_fact", "text": "test"},
            expected_version=999,
            actor="user",
        )
        self.assertFalse(ok)
        self.assertIn("version_conflict", err)

    def test_no_concurrency_check(self):
        memories = get_default_memories()
        _, _, ok, _ = patch_memories(
            memories, "create",
            {"category": "workflow", "text": "no version check"},
            expected_version=None,
            actor="user",
        )
        self.assertTrue(ok)


class TestPromptInjection(unittest.TestCase):
    """Test prompt injection formatting and token budget."""

    def test_empty_memories(self):
        memories = get_default_memories()
        result = get_memories_for_injection(memories)
        self.assertEqual(result, "")

    def test_single_memory(self):
        memories = get_default_memories()
        memories["items"] = [{
            "id": "mem_00000001",
            "category": "user_preference",
            "text": "Always use TypeScript",
            "enabled": True,
        }]
        result = get_memories_for_injection(memories)
        self.assertIn("<memories>", result)
        self.assertIn("</memories>", result)
        self.assertIn("user_preference", result)
        self.assertIn("Always use TypeScript", result)

    def test_disabled_items_excluded(self):
        memories = get_default_memories()
        memories["items"] = [
            {"id": "mem_00000001", "category": "user_preference", "text": "included", "enabled": True},
            {"id": "mem_00000002", "category": "project_fact", "text": "excluded", "enabled": False},
        ]
        result = get_memories_for_injection(memories)
        self.assertIn("included", result)
        self.assertNotIn("excluded", result)

    def test_constraints_never_removed(self):
        memories = get_default_memories()
        items = [{"id": f"mem_{i:08x}", "category": "constraint", "text": f"constraint {i}", "enabled": True}
                 for i in range(5)]
        memories["items"] = items
        result = get_memories_for_injection(memories, max_tokens=50)
        # All constraints should appear even with tight budget
        for i in range(5):
            self.assertIn(f"constraint {i}", result)

    def test_token_budget_truncates_oldest(self):
        memories = get_default_memories()
        items = []
        for i in range(50):
            items.append({
                "id": f"mem_{i:08x}",
                "category": "project_fact",
                "text": f"fact number {i} " + "x" * 200,
                "enabled": True,
                "created_at": f"2026-01-{i+1:02d}T00:00:00+00:00",
            })
        memories["items"] = items
        result = get_memories_for_injection(memories, max_tokens=500)
        # Should not contain all 50 items
        count = result.count("[project_fact]")
        self.assertLess(count, 50)
        self.assertGreater(count, 0)


class TestToolIntegration(unittest.TestCase):
    """Test that memory_write is properly registered in the tool system."""

    def test_memory_write_in_tool_types(self):
        from server.engine.tools import ToolExecutor, ToolType
        self.assertIn("memory_write", ToolExecutor.TOOL_TYPES)
        self.assertEqual(ToolExecutor.TOOL_TYPES["memory_write"], ToolType.CONTROL)

    def test_memory_write_in_high_risk_tools(self):
        from server.engine.loop import AgentLoop
        self.assertIn("memory_write", AgentLoop.HIGH_RISK_TOOLS)

    def test_memory_write_in_always_approval_tools(self):
        from server.engine.loop import AgentLoop
        self.assertIn("memory_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)

    def test_memory_write_in_hyperrelay_tools(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool_names = [t["name"] for t in HYPERRELAY_TOOLS]
        self.assertIn("memory_write", tool_names)

    def test_memory_write_tool_schema(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "memory_write")
        params = tool["parameters"]["properties"]
        self.assertIn("action", params)
        self.assertIn("category", params)
        self.assertIn("text", params)
        self.assertIn("memory_id", params)
        self.assertEqual(params["action"]["enum"], ["create", "update", "delete"])
        self.assertEqual(sorted(params["category"]["enum"]),
                         sorted(list(VALID_MEMORY_CATEGORIES)))


class TestApprovalLogic(unittest.TestCase):
    """Test that _tool_requires_approval behaves correctly for memory_write."""

    def test_memory_write_requires_approval_even_with_auto_approve(self):
        """memory_write must ALWAYS require approval regardless of auto_approve."""
        from server.engine.loop import AgentLoop
        # auto_approve=True: memory_write should still require approval
        self.assertIn("memory_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)
        # Other high-risk tools should NOT be in ALWAYS_APPROVAL_TOOLS
        self.assertNotIn("delete_file", AgentLoop.ALWAYS_APPROVAL_TOOLS)
        self.assertNotIn("run_terminal", AgentLoop.ALWAYS_APPROVAL_TOOLS)


class TestConstants(unittest.TestCase):
    """Test that constants are within reasonable bounds."""

    def test_max_memory_items(self):
        self.assertEqual(MAX_MEMORY_ITEMS, 100)

    def test_max_audit_entries(self):
        self.assertEqual(MAX_AUDIT_ENTRIES, 1000)

    def test_max_text_length(self):
        self.assertEqual(MAX_MEMORY_TEXT_LENGTH, 5000)

    def test_valid_actions(self):
        self.assertEqual(VALID_MEMORY_ACTIONS, frozenset({"create", "update", "delete"}))

    def test_valid_sources(self):
        self.assertEqual(VALID_MEMORY_SOURCES, frozenset({"tool", "ui", "rollback"}))


if __name__ == "__main__":
    unittest.main()
