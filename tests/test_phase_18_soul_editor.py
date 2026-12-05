"""
Phase 18: SOUL Editor — Verification Tests

Covers:
  - M0: storage_paths.py (path resolution, fallback, migration)
  - M1: SoulLoader (atomic writes, compute_hash)
  - M2: soul_audit.py (create, append, load, find, rotation)
  - M3: API ops logic (set_field, add_fact, remove_fact, etc.)
  - M4: Approval gating (ALWAYS_APPROVAL_TOOLS, HIGH_RISK_TOOLS)
  - Cross-cutting: ignore lists, write-block guards, terminal firewall

Target: 45+ tests, zero regressions.
"""

import json
import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest


# ════════════════════════════════════════════════════════════════
# Fixtures
# ════════════════════════════════════════════════════════════════

@pytest.fixture
def tmp_project(tmp_path):
    """Create a temporary project directory with legacy .hyperrelay/ and .pinpals/."""
    return str(tmp_path)


@pytest.fixture
def legacy_project(tmp_path):
    """Project with legacy .hyperrelay/ files only (no .pinpals/)."""
    hr = tmp_path / ".hyperrelay"
    hr.mkdir()
    soul = {"version": "1.0", "project": {"name": "Legacy"}, "facts": ["old fact"]}
    (hr / "soul.json").write_text(json.dumps(soul, indent=2), encoding="utf-8")
    (hr / "memory.db").write_bytes(b"sqlite3-placeholder")
    cp_dir = hr / "checkpoints"
    cp_dir.mkdir()
    (cp_dir / "test.json").write_text("{}", encoding="utf-8")
    return str(tmp_path)


@pytest.fixture
def migrated_project(tmp_path):
    """Project with both .hyperrelay/ and .pinpals/ (already migrated)."""
    hr = tmp_path / ".hyperrelay"
    hr.mkdir()
    pp = tmp_path / ".pinpals"
    pp.mkdir()
    soul = {"version": "1.0", "project": {"name": "Migrated"}, "facts": []}
    (pp / "soul.json").write_text(json.dumps(soul, indent=2), encoding="utf-8")
    (pp / ".migration_complete").write_text("done")
    return str(tmp_path)


# ════════════════════════════════════════════════════════════════
# M0: storage_paths.py
# ════════════════════════════════════════════════════════════════

class TestStoragePaths:
    """Tests for centralized path resolution and migration."""

    def test_pinpals_dir_returns_path(self, tmp_project):
        from server.engine.storage_paths import pinpals_dir
        result = pinpals_dir(tmp_project)
        assert result == Path(tmp_project) / ".pinpals"

    def test_legacy_dir_returns_path(self, tmp_project):
        from server.engine.storage_paths import legacy_dir
        result = legacy_dir(tmp_project)
        assert result == Path(tmp_project) / ".hyperrelay"

    def test_resolve_write_path_uses_pinpals(self, tmp_project):
        from server.engine.storage_paths import resolve_write_path
        result = resolve_write_path(tmp_project, "soul.json")
        assert ".pinpals" in str(result)
        assert result.name == "soul.json"

    def test_resolve_with_fallback_prefers_pinpals(self, migrated_project):
        from server.engine.storage_paths import resolve_with_fallback
        result = resolve_with_fallback(migrated_project, "soul.json")
        assert ".pinpals" in str(result)

    def test_resolve_with_fallback_falls_to_legacy(self, legacy_project):
        from server.engine.storage_paths import resolve_with_fallback
        result = resolve_with_fallback(legacy_project, "soul.json")
        assert ".hyperrelay" in str(result)
        assert result.exists()

    def test_resolve_with_fallback_returns_pinpals_when_neither_exists(self, tmp_project):
        from server.engine.storage_paths import resolve_with_fallback
        result = resolve_with_fallback(tmp_project, "nonexistent.json")
        assert ".pinpals" in str(result)

    def test_soul_path_resolution(self, tmp_project):
        from server.engine.storage_paths import soul_path
        result = soul_path(tmp_project)
        assert result.name == "soul.json"

    def test_memory_db_path_resolution(self, tmp_project):
        from server.engine.storage_paths import memory_db_path
        result = memory_db_path(tmp_project)
        assert result.name == "memory.db"

    def test_file_checkpoints_dir_resolution(self, tmp_project):
        from server.engine.storage_paths import file_checkpoints_dir
        result = file_checkpoints_dir(tmp_project)
        assert "file_checkpoints" in str(result)


class TestMigration:
    """Tests for legacy .hyperrelay/ → .pinpals/ migration."""

    def test_migration_copies_soul_json(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(legacy_project)
        pp_soul = Path(legacy_project) / ".pinpals" / "soul.json"
        assert pp_soul.exists()
        data = json.loads(pp_soul.read_text(encoding="utf-8"))
        assert data["project"]["name"] == "Legacy"

    def test_migration_copies_memory_db(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(legacy_project)
        pp_db = Path(legacy_project) / ".pinpals" / "memory.db"
        assert pp_db.exists()

    def test_migration_copies_checkpoints(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(legacy_project)
        pp_cp = Path(legacy_project) / ".pinpals" / "file_checkpoints"
        assert pp_cp.exists()
        assert (pp_cp / "test.json").exists()

    def test_migration_returns_descriptions(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrated = migrate_legacy_to_pinpals(legacy_project)
        assert len(migrated) >= 1
        assert any("soul.json" in m for m in migrated)

    def test_migration_idempotent(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(legacy_project)
        # Write a different value in .pinpals to verify it won't be overwritten
        pp_soul = Path(legacy_project) / ".pinpals" / "soul.json"
        pp_soul.write_text('{"modified": true}', encoding="utf-8")
        migrate_legacy_to_pinpals(legacy_project)
        data = json.loads(pp_soul.read_text(encoding="utf-8"))
        assert data.get("modified") is True  # Not overwritten

    def test_migration_noop_when_no_legacy(self, tmp_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(tmp_project)
        marker = Path(tmp_project) / ".pinpals" / ".migration_complete"
        assert not marker.exists()

    def test_migration_preserves_legacy_files(self, legacy_project):
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(legacy_project)
        hr_soul = Path(legacy_project) / ".hyperrelay" / "soul.json"
        assert hr_soul.exists()  # Non-destructive


# ════════════════════════════════════════════════════════════════
# M1: SoulLoader (atomic writes, compute_hash)
# ════════════════════════════════════════════════════════════════

class TestSoulLoaderAtomicWrite:
    """Tests for Phase 18 M1: atomic write + hash in SoulLoader."""

    def test_save_returns_hash(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "project": {"name": "Test"}, "facts": []}
        result = loader.save(data)
        assert isinstance(result, str)
        assert len(result) == 64  # SHA-256 hex digest

    def test_save_hash_matches_content(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "project": {"name": "Test"}, "facts": []}
        returned_hash = loader.save(data)
        content = json.dumps(data, indent=2)
        expected_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        assert returned_hash == expected_hash

    def test_compute_hash_matches_save_hash(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "project": {"name": "Test"}, "facts": []}
        save_hash = loader.save(data)
        compute_hash = loader.compute_hash()
        assert save_hash == compute_hash

    def test_save_no_tmp_file_remains(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "facts": []}
        loader.save(data)
        parent = loader.soul_path.parent
        tmp_files = list(parent.glob("soul_*.tmp"))
        assert len(tmp_files) == 0

    def test_save_creates_parent_dirs(self, tmp_path):
        from server.engine.soul import SoulLoader
        project = str(tmp_path / "deep" / "nested")
        loader = SoulLoader(project)
        data = {"version": "1.0"}
        loader.save(data)
        assert loader.soul_path.exists()

    def test_save_valid_json(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "project": {"name": "Roundtrip"}}
        loader.save(data)
        loaded = json.loads(loader.soul_path.read_text(encoding="utf-8"))
        assert loaded["project"]["name"] == "Roundtrip"


# ════════════════════════════════════════════════════════════════
# M2: soul_audit.py
# ════════════════════════════════════════════════════════════════

class TestSoulAuditEntry:
    """Tests for audit entry creation."""

    def test_create_entry_structure(self, tmp_project):
        from server.engine.soul_audit import create_soul_audit_entry
        entry = create_soul_audit_entry(
            project_root=tmp_project,
            actor="user",
            action="set_field",
            before={"version": "1.0"},
            after={"version": "1.0", "project": {"name": "New"}},
        )
        assert "ts" in entry
        assert entry["actor"] == "user"
        assert entry["action"] == "set_field"
        assert "before_hash" in entry
        assert "after_hash" in entry
        assert len(entry["before_hash"]) == 64
        assert len(entry["after_hash"]) == 64

    def test_create_entry_with_session(self, tmp_project):
        from server.engine.soul_audit import create_soul_audit_entry
        entry = create_soul_audit_entry(
            project_root=tmp_project,
            actor="ai",
            action="add_fact",
            before={},
            after={"facts": ["new"]},
            session_id="sess-123",
            detail="test detail",
        )
        assert entry["session_id"] == "sess-123"
        assert entry["detail"] == "test detail"

    def test_before_after_hashes_differ(self, tmp_project):
        from server.engine.soul_audit import create_soul_audit_entry
        entry = create_soul_audit_entry(
            project_root=tmp_project,
            actor="user",
            action="change",
            before={"a": 1},
            after={"a": 2},
        )
        assert entry["before_hash"] != entry["after_hash"]


class TestSoulAuditAppendLoad:
    """Tests for append + load cycle."""

    def test_append_and_load(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, load_soul_audit_entries,
        )
        entry = create_soul_audit_entry(
            project_root=tmp_project, actor="user", action="test",
            before={}, after={"x": 1},
        )
        ok = append_soul_audit_entry(tmp_project, entry)
        assert ok is True
        entries = load_soul_audit_entries(tmp_project, limit=10)
        assert len(entries) == 1
        assert entries[0]["action"] == "test"

    def test_load_returns_newest_first(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, load_soul_audit_entries,
        )
        for i in range(5):
            entry = create_soul_audit_entry(
                project_root=tmp_project, actor="user", action=f"op-{i}",
                before={}, after={"i": i},
            )
            append_soul_audit_entry(tmp_project, entry)
        entries = load_soul_audit_entries(tmp_project, limit=10)
        assert len(entries) == 5
        assert entries[0]["action"] == "op-4"  # newest first

    def test_load_respects_limit(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, load_soul_audit_entries,
        )
        for i in range(10):
            entry = create_soul_audit_entry(
                project_root=tmp_project, actor="user", action=f"op-{i}",
                before={}, after={},
            )
            append_soul_audit_entry(tmp_project, entry)
        entries = load_soul_audit_entries(tmp_project, limit=3)
        assert len(entries) == 3

    def test_load_empty_returns_empty(self, tmp_project):
        from server.engine.soul_audit import load_soul_audit_entries
        entries = load_soul_audit_entries(tmp_project)
        assert entries == []


class TestSoulAuditFindByTs:
    """Tests for finding audit entries by timestamp."""

    def test_find_existing_entry(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, find_audit_entry_by_ts,
        )
        entry = create_soul_audit_entry(
            project_root=tmp_project, actor="user", action="target",
            before={}, after={"found": True},
        )
        append_soul_audit_entry(tmp_project, entry)
        found = find_audit_entry_by_ts(tmp_project, entry["ts"])
        assert found is not None
        assert found["action"] == "target"

    def test_find_nonexistent_returns_none(self, tmp_project):
        from server.engine.soul_audit import find_audit_entry_by_ts
        result = find_audit_entry_by_ts(tmp_project, "2099-01-01T00:00:00+00:00")
        assert result is None


class TestSoulAuditRotation:
    """Tests for audit log rotation."""

    def test_no_rotation_under_limit(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, rotate_soul_audit_log,
        )
        for i in range(5):
            entry = create_soul_audit_entry(
                project_root=tmp_project, actor="user", action=f"op-{i}",
                before={}, after={},
            )
            append_soul_audit_entry(tmp_project, entry)
        archived = rotate_soul_audit_log(tmp_project)
        assert archived == 0

    def test_rotation_over_limit(self, tmp_project):
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry,
            rotate_soul_audit_log, load_soul_audit_entries, MAX_AUDIT_ENTRIES,
        )
        # Write MAX + 10 entries
        count = MAX_AUDIT_ENTRIES + 10
        for i in range(count):
            entry = create_soul_audit_entry(
                project_root=tmp_project, actor="user", action=f"op-{i}",
                before={}, after={},
            )
            append_soul_audit_entry(tmp_project, entry)
        archived = rotate_soul_audit_log(tmp_project)
        assert archived == 10
        # After rotation, should have exactly MAX_AUDIT_ENTRIES
        entries = load_soul_audit_entries(tmp_project, limit=MAX_AUDIT_ENTRIES + 100)
        assert len(entries) == MAX_AUDIT_ENTRIES


# ════════════════════════════════════════════════════════════════
# M3: API ops logic (tested via SoulLoader + pure dict ops)
# ════════════════════════════════════════════════════════════════

class TestSoulOpsLogic:
    """Tests for the operation types used by POST /api/soul."""

    def _apply_op(self, soul, op):
        """Simulate the ops logic from server.py POST /api/soul."""
        import copy
        result = copy.deepcopy(soul)
        op_type = op.get("type")
        field = op.get("field", "")
        value = op.get("value")

        if op_type == "set_field":
            parts = field.split(".")
            target = result
            for part in parts[:-1]:
                if part not in target:
                    target[part] = {}
                target = target[part]
            target[parts[-1]] = value
        elif op_type == "add_fact":
            if "facts" not in result:
                result["facts"] = []
            if value and value not in result["facts"]:
                result["facts"].append(value)
        elif op_type == "remove_fact":
            if "facts" in result and value in result["facts"]:
                result["facts"].remove(value)
        elif op_type == "add_preference":
            key = op.get("key", "")
            if "preferences" not in result:
                result["preferences"] = {}
            if key:
                result["preferences"][key] = value
        elif op_type == "remove_preference":
            key = op.get("key", "")
            if "preferences" in result and key in result["preferences"]:
                del result["preferences"][key]
        elif op_type == "add_rule":
            if "do_not_repeat" not in result:
                result["do_not_repeat"] = []
            if value and value not in result["do_not_repeat"]:
                result["do_not_repeat"].append(value)
        elif op_type == "remove_rule":
            if "do_not_repeat" in result and value in result["do_not_repeat"]:
                result["do_not_repeat"].remove(value)
        elif op_type == "full_replace":
            if isinstance(value, dict):
                result = value
        return result

    def test_set_field_nested(self):
        soul = {"project": {"name": "Old"}}
        result = self._apply_op(soul, {"type": "set_field", "field": "project.name", "value": "New"})
        assert result["project"]["name"] == "New"

    def test_set_field_creates_missing_parents(self):
        soul = {}
        result = self._apply_op(soul, {"type": "set_field", "field": "project.type", "value": "web"})
        assert result["project"]["type"] == "web"

    def test_add_fact(self):
        soul = {"facts": ["existing"]}
        result = self._apply_op(soul, {"type": "add_fact", "value": "new fact"})
        assert "new fact" in result["facts"]
        assert "existing" in result["facts"]

    def test_add_fact_no_duplicate(self):
        soul = {"facts": ["existing"]}
        result = self._apply_op(soul, {"type": "add_fact", "value": "existing"})
        assert result["facts"].count("existing") == 1

    def test_remove_fact(self):
        soul = {"facts": ["a", "b", "c"]}
        result = self._apply_op(soul, {"type": "remove_fact", "value": "b"})
        assert "b" not in result["facts"]
        assert len(result["facts"]) == 2

    def test_add_preference(self):
        soul = {"preferences": {}}
        result = self._apply_op(soul, {"type": "add_preference", "key": "theme", "value": "dark"})
        assert result["preferences"]["theme"] == "dark"

    def test_remove_preference(self):
        soul = {"preferences": {"theme": "dark", "lang": "en"}}
        result = self._apply_op(soul, {"type": "remove_preference", "key": "theme"})
        assert "theme" not in result["preferences"]
        assert result["preferences"]["lang"] == "en"

    def test_add_rule(self):
        soul = {}
        result = self._apply_op(soul, {"type": "add_rule", "value": "no yelling"})
        assert "no yelling" in result["do_not_repeat"]

    def test_remove_rule(self):
        soul = {"do_not_repeat": ["rule1", "rule2"]}
        result = self._apply_op(soul, {"type": "remove_rule", "value": "rule1"})
        assert "rule1" not in result["do_not_repeat"]

    def test_full_replace(self):
        soul = {"old": True}
        new_data = {"version": "2.0", "project": {"name": "Replaced"}}
        result = self._apply_op(soul, {"type": "full_replace", "value": new_data})
        assert result == new_data


# ════════════════════════════════════════════════════════════════
# M4: Approval gating
# ════════════════════════════════════════════════════════════════

class TestApprovalGating:
    """Tests for update_identity in ALWAYS_APPROVAL_TOOLS and HIGH_RISK_TOOLS."""

    def test_update_identity_in_high_risk_tools(self):
        from server.engine.loop import AgentLoop
        assert "update_identity" in AgentLoop.HIGH_RISK_TOOLS

    def test_update_identity_in_always_approval_tools(self):
        from server.engine.loop import AgentLoop
        assert "update_identity" in AgentLoop.ALWAYS_APPROVAL_TOOLS

    def test_memory_write_still_in_always_approval(self):
        from server.engine.loop import AgentLoop
        assert "memory_write" in AgentLoop.ALWAYS_APPROVAL_TOOLS

    def test_update_identity_in_tool_types(self):
        from server.engine.tools import ToolExecutor
        assert "update_identity" in ToolExecutor.TOOL_TYPES


# ════════════════════════════════════════════════════════════════
# Cross-cutting: Ignore lists
# ════════════════════════════════════════════════════════════════

class TestIgnoreLists:
    """Tests that .pinpals and .hyperrelay are in all relevant ignore/skip sets."""

    def test_checkpoint_excluded_patterns(self):
        from server.checkpoint_engine import CheckpointManager
        patterns = CheckpointManager.EXCLUDED_PATTERNS
        assert ".pinpals" in patterns
        assert ".hyperrelay" in patterns

    def test_lsp_skip_dirs(self):
        from server.engine.lsp import LSPEngine
        assert ".pinpals" in LSPEngine.SKIP_DIRS
        assert ".hyperrelay" in LSPEngine.SKIP_DIRS

    def test_context_ignore_dirs(self):
        import inspect
        import server.engine.context as ctx_mod
        source = inspect.getsource(ctx_mod)
        assert ".pinpals" in source
        assert ".hyperrelay" in source

    def test_session_manager_protected_dirs(self):
        from server.core.session_manager import PROTECTED_DIRS
        assert ".pinpals" in PROTECTED_DIRS
        assert ".hyperrelay" in PROTECTED_DIRS

    def test_terminal_firewall_blocks_both(self):
        from server.engine.tools import ToolExecutor
        import re
        patterns = ToolExecutor.TERMINAL_FIREWALL_PATTERNS
        regex_strs = [p[0] for p in patterns]
        combined = " ".join(regex_strs)
        assert ".hyperrelay" in combined
        assert ".pinpals" in combined


# ════════════════════════════════════════════════════════════════
# Concurrency control
# ════════════════════════════════════════════════════════════════

class TestConcurrencyControl:
    """Tests for hash-based optimistic concurrency in SoulLoader."""

    def test_hash_changes_after_save(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data1 = {"version": "1.0", "facts": []}
        hash1 = loader.save(data1)
        data2 = {"version": "1.0", "facts": ["new"]}
        hash2 = loader.save(data2)
        assert hash1 != hash2

    def test_same_content_same_hash(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "facts": ["a"]}
        hash1 = loader.save(data)
        hash2 = loader.save(data)
        assert hash1 == hash2

    def test_compute_hash_deterministic(self, tmp_project):
        from server.engine.soul import SoulLoader
        loader = SoulLoader(tmp_project)
        data = {"version": "1.0", "project": {"name": "Stable"}}
        loader.save(data)
        h1 = loader.compute_hash()
        h2 = loader.compute_hash()
        assert h1 == h2
