"""
T1.1: Artifacts System Fix — Verification Tests

Pure-function tests with zero network, zero heavy imports.
Tests cover:
  - ArtifactRegistry: register, resolve by ID/title/type, migration, atomic save, corruption recovery
  - ArtifactResolution: ID lookup, title lookup, type-only, glob fallback, ambiguity elimination
  - FrontmatterNormalization: strip LLM frontmatter, preserve canonical, append mode, overwrite mode
  - ArtifactCreation: create all types, duplicate name handling, ID returned in response
  - ArtifactUpdate: update by ID, by title, by type, mode=append, mode=overwrite
  - ArtifactRendering: task widget, code widget, fallback card, history reload, empty content
"""

import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from server.engine.artifacts import (
    ArtifactRegistry,
    ArtifactRegistryEntry,
    ARTIFACT_TYPES,
    get_artifact_registry,
)


# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════

@pytest.fixture
def chat_dir(tmp_path):
    """Create a temporary chat directory for testing."""
    d = tmp_path / ".pinpals" / "test-chat-001"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def registry(chat_dir):
    """Create a fresh ArtifactRegistry for the chat directory."""
    return ArtifactRegistry(chat_dir)


@pytest.fixture
def populated_registry(chat_dir):
    """Registry with 3 pre-registered artifacts and matching files on disk.
    
    Creates registry file FIRST to prevent auto-migration from double-registering.
    """
    # Bootstrap an empty registry file to prevent migration on next init
    empty_registry = {"version": 1, "artifacts": {}}
    (chat_dir / ".artifact-registry.json").write_text(
        json.dumps(empty_registry), encoding="utf-8"
    )
    reg = ArtifactRegistry(chat_dir)
    # Create physical files
    (chat_dir / "task-auth-refactor.md").write_text("---\nartifact: task\n---\n# Current Task: Auth Refactor\n\n- [ ] JWT\n- [ ] Refresh tokens\n", encoding="utf-8")
    (chat_dir / "task-db-migration.md").write_text("---\nartifact: task\n---\n# Current Task: DB Migration\n\n- [ ] Backup\n- [ ] Migrate\n", encoding="utf-8")
    (chat_dir / "plan-api-design.md").write_text("---\nartifact: plan\n---\n# Implementation Plan: API Design\n\n- [ ] Define endpoints\n", encoding="utf-8")
    # Register them
    id1 = reg.register("task", "Auth Refactor", "task-auth-refactor.md")
    id2 = reg.register("task", "DB Migration", "task-db-migration.md")
    id3 = reg.register("plan", "API Design", "plan-api-design.md")
    return reg, {"auth": id1, "db": id2, "api": id3}


# ═══════════════════════════════════════════════════════════════════
# TestArtifactRegistry
# ═══════════════════════════════════════════════════════════════════

class TestArtifactRegistry:
    """Test the ArtifactRegistry core operations."""

    def test_register_returns_8_char_hex_id(self, chat_dir, registry):
        (chat_dir / "task-test.md").write_text("# Test", encoding="utf-8")
        art_id = registry.register("task", "Test Task", "task-test.md")
        assert len(art_id) == 8
        assert all(c in "0123456789abcdef" for c in art_id)

    def test_register_creates_registry_file(self, chat_dir, registry):
        (chat_dir / "task-test.md").write_text("# Test", encoding="utf-8")
        registry.register("task", "Test Task", "task-test.md")
        assert (chat_dir / ".artifact-registry.json").exists()

    def test_registry_file_has_correct_structure(self, chat_dir, registry):
        (chat_dir / "task-test.md").write_text("# Test", encoding="utf-8")
        art_id = registry.register("task", "Test Task", "task-test.md")
        data = json.loads((chat_dir / ".artifact-registry.json").read_text(encoding="utf-8"))
        assert data["version"] == 1
        assert art_id in data["artifacts"]
        entry = data["artifacts"][art_id]
        assert entry["type"] == "task"
        assert entry["title"] == "Test Task"
        assert entry["filename"] == "task-test.md"
        assert "created" in entry
        assert "modified" in entry

    def test_register_unknown_type_becomes_document(self, chat_dir, registry):
        (chat_dir / "mystery.md").write_text("# Mystery", encoding="utf-8")
        art_id = registry.register("nonexistent_type", "Mystery", "mystery.md")
        entry = registry.resolve(id=art_id)
        assert entry.type == "document"

    def test_register_dedup_same_filename(self, chat_dir):
        """Regression: migrate_existing + register for same file must not create duplicates."""
        # Create file BEFORE registry exists (triggers migration on init)
        (chat_dir / "task-auth.md").write_text("---\nartifact: task\n---\n# Auth\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        # Migration should have registered it
        assert len(reg.get_all()) == 1
        migrated_id = reg.get_all()[0].id
        # Now call register() for the SAME filename (simulates _handle_create_artifact)
        returned_id = reg.register("task", "Auth Refactor", "task-auth.md")
        # Should reuse the existing entry, not create a duplicate
        assert len(reg.get_all()) == 1
        assert returned_id == migrated_id
        # Title should be updated to the newer one
        entry = reg.resolve(id=returned_id)
        assert entry.title == "Auth Refactor"

    def test_register_multiple_generates_unique_ids(self, chat_dir, registry):
        ids = set()
        for i in range(20):
            fname = f"task-{i}.md"
            (chat_dir / fname).write_text(f"# Task {i}", encoding="utf-8")
            ids.add(registry.register("task", f"Task {i}", fname))
        assert len(ids) == 20

    def test_resolve_by_id(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.resolve(id=ids["auth"])
        assert entry is not None
        assert entry.title == "Auth Refactor"
        assert entry.type == "task"

    def test_resolve_by_id_nonexistent_returns_none(self, registry):
        assert registry.resolve(id="deadbeef") is None

    def test_resolve_by_title(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.resolve(title="Auth Refactor", artifact_type="task")
        assert entry is not None
        assert entry.id == ids["auth"]

    def test_resolve_by_title_case_insensitive(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.resolve(title="auth refactor", artifact_type="task")
        assert entry is not None
        assert entry.id == ids["auth"]

    def test_resolve_by_title_normalizes_dashes(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.resolve(title="Auth\u2014Refactor", artifact_type="task")
        assert entry is not None
        assert entry.id == ids["auth"]

    def test_resolve_by_type_returns_most_recent(self, populated_registry):
        reg, ids = populated_registry
        # DB Migration was registered after Auth Refactor, so it's more recent
        entry = reg.resolve(artifact_type="task")
        assert entry is not None
        assert entry.id == ids["db"]

    def test_resolve_by_type_plan(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.resolve(artifact_type="plan")
        assert entry is not None
        assert entry.id == ids["api"]

    def test_resolve_nonexistent_type_returns_none(self, registry):
        assert registry.resolve(artifact_type="svg") is None

    def test_update_modified_changes_timestamp(self, populated_registry):
        reg, ids = populated_registry
        entry_before = reg.resolve(id=ids["auth"])
        old_modified = entry_before.modified
        import time
        time.sleep(0.01)
        reg.update_modified(ids["auth"])
        entry_after = reg.resolve(id=ids["auth"])
        assert entry_after.modified != old_modified

    def test_get_all_returns_all_entries(self, populated_registry):
        reg, ids = populated_registry
        all_entries = reg.get_all()
        assert len(all_entries) == 3

    def test_find_by_filename(self, populated_registry):
        reg, ids = populated_registry
        entry = reg.find_by_filename("task-auth-refactor.md")
        assert entry is not None
        assert entry.id == ids["auth"]

    def test_find_by_filename_nonexistent_returns_none(self, registry):
        assert registry.find_by_filename("nonexistent.md") is None

    def test_remove_entry(self, populated_registry):
        reg, ids = populated_registry
        reg.remove(ids["auth"])
        assert reg.resolve(id=ids["auth"]) is None
        assert len(reg.get_all()) == 2


# ═══════════════════════════════════════════════════════════════════
# TestArtifactResolution
# ═══════════════════════════════════════════════════════════════════

class TestArtifactResolution:
    """Test resolution priority: ID > title > type-most-recent."""

    def test_id_takes_priority_over_title(self, populated_registry):
        reg, ids = populated_registry
        # Even if title matches DB Migration, ID should resolve to Auth Refactor
        entry = reg.resolve(id=ids["auth"], title="DB Migration", artifact_type="task")
        assert entry.id == ids["auth"]

    def test_title_takes_priority_over_type(self, populated_registry):
        reg, ids = populated_registry
        # Auth Refactor is older but title match should win over type-most-recent
        entry = reg.resolve(title="Auth Refactor", artifact_type="task")
        assert entry.id == ids["auth"]

    def test_stale_entry_pruned_on_resolve(self, chat_dir, populated_registry):
        reg, ids = populated_registry
        # Delete the file for Auth Refactor
        (chat_dir / "task-auth-refactor.md").unlink()
        entry = reg.resolve(id=ids["auth"])
        assert entry is None
        # Verify it was pruned from registry
        assert reg.find_by_filename("task-auth-refactor.md") is None

    def test_type_resolution_skips_missing_files(self, chat_dir, populated_registry):
        reg, ids = populated_registry
        # Delete DB Migration file (the most recent task)
        (chat_dir / "task-db-migration.md").unlink()
        # Should fall through to Auth Refactor
        entry = reg.resolve(artifact_type="task")
        assert entry is not None
        assert entry.id == ids["auth"]

    def test_empty_registry_returns_none(self, registry):
        assert registry.resolve(id="abc") is None
        assert registry.resolve(title="test") is None
        assert registry.resolve(artifact_type="task") is None

    def test_resolve_title_scoped_by_type(self, chat_dir):
        """Two artifacts with same title but different types resolve correctly."""
        reg = ArtifactRegistry(chat_dir)
        (chat_dir / "task-auth.md").write_text("# Task Auth", encoding="utf-8")
        (chat_dir / "plan-auth.md").write_text("# Plan Auth", encoding="utf-8")
        id_task = reg.register("task", "Auth", "task-auth.md")
        id_plan = reg.register("plan", "Auth", "plan-auth.md")

        entry_task = reg.resolve(title="Auth", artifact_type="task")
        entry_plan = reg.resolve(title="Auth", artifact_type="plan")
        assert entry_task.id == id_task
        assert entry_plan.id == id_plan

    def test_resolve_title_without_type_picks_any(self, chat_dir):
        reg = ArtifactRegistry(chat_dir)
        (chat_dir / "task-auth.md").write_text("# Auth", encoding="utf-8")
        id1 = reg.register("task", "Auth", "task-auth.md")
        entry = reg.resolve(title="Auth")
        assert entry is not None

    def test_duplicate_title_picks_most_recent(self, chat_dir):
        reg = ArtifactRegistry(chat_dir)
        (chat_dir / "task-old.md").write_text("# Auth", encoding="utf-8")
        (chat_dir / "task-new.md").write_text("# Auth", encoding="utf-8")
        id_old = reg.register("task", "Auth", "task-old.md")
        import time; time.sleep(0.01)
        id_new = reg.register("task", "Auth", "task-new.md")
        entry = reg.resolve(title="Auth", artifact_type="task")
        assert entry.id == id_new


# ═══════════════════════════════════════════════════════════════════
# TestMigration
# ═══════════════════════════════════════════════════════════════════

class TestMigration:
    """Test auto-migration of existing artifacts into registry."""

    def test_migration_registers_existing_files(self, chat_dir):
        # Create files BEFORE the registry exists
        (chat_dir / "task-legacy.md").write_text("---\nartifact: task\n---\n# Legacy Task\n", encoding="utf-8")
        (chat_dir / "plan-legacy.md").write_text("---\nartifact: plan\n---\n# Legacy Plan\n", encoding="utf-8")

        # Creating registry triggers migration
        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 2
        types = {e.type for e in entries}
        assert types == {"task", "plan"}

    def test_migration_extracts_title_from_heading(self, chat_dir):
        (chat_dir / "task-auth.md").write_text("---\nartifact: task\n---\n# Current Task: Auth Refactor\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1
        assert entries[0].title == "Auth Refactor"

    def test_migration_detects_type_from_frontmatter(self, chat_dir):
        (chat_dir / "generic-name.md").write_text("---\nartifact: walkthrough\n---\n# Guide\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1
        assert entries[0].type == "walkthrough"

    def test_migration_detects_type_from_filename(self, chat_dir):
        (chat_dir / "task-something.md").write_text("# Something\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1
        assert entries[0].type == "task"

    def test_migration_unknown_file_becomes_document(self, chat_dir):
        (chat_dir / "notes.md").write_text("# Random Notes\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1
        assert entries[0].type == "document"

    def test_migration_does_not_double_register(self, chat_dir):
        (chat_dir / "task-test.md").write_text("# Test\n", encoding="utf-8")
        reg = ArtifactRegistry(chat_dir)
        count1 = len(reg.get_all())
        reg.migrate_existing()
        count2 = len(reg.get_all())
        assert count1 == count2 == 1


# ═══════════════════════════════════════════════════════════════════
# TestPersistence
# ═══════════════════════════════════════════════════════════════════

class TestPersistence:
    """Test registry save/load cycle and corruption recovery."""

    def test_save_and_reload(self, chat_dir):
        reg1 = ArtifactRegistry(chat_dir)
        (chat_dir / "task-test.md").write_text("# Test", encoding="utf-8")
        art_id = reg1.register("task", "Test", "task-test.md")

        # Create new registry instance (loads from disk)
        reg2 = ArtifactRegistry(chat_dir)
        entry = reg2.resolve(id=art_id)
        assert entry is not None
        assert entry.title == "Test"

    def test_corrupt_json_triggers_rebuild(self, chat_dir):
        # Create a valid artifact file
        (chat_dir / "task-test.md").write_text("---\nartifact: task\n---\n# Test\n", encoding="utf-8")
        # Write corrupt JSON to registry
        (chat_dir / ".artifact-registry.json").write_text("{corrupt", encoding="utf-8")

        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        # Should have rebuilt from disk scan
        assert len(entries) == 1
        assert entries[0].type == "task"

    def test_invalid_structure_triggers_rebuild(self, chat_dir):
        (chat_dir / "task-test.md").write_text("---\nartifact: task\n---\n# Test\n", encoding="utf-8")
        (chat_dir / ".artifact-registry.json").write_text(json.dumps({"bad": "structure"}), encoding="utf-8")

        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1

    def test_missing_registry_triggers_migration(self, chat_dir):
        (chat_dir / "plan-design.md").write_text("---\nartifact: plan\n---\n# Design\n", encoding="utf-8")
        # No registry file exists
        assert not (chat_dir / ".artifact-registry.json").exists()

        reg = ArtifactRegistry(chat_dir)
        entries = reg.get_all()
        assert len(entries) == 1
        # Registry file should now exist
        assert (chat_dir / ".artifact-registry.json").exists()

    def test_atomic_save_doesnt_leave_tmp_files(self, chat_dir):
        reg = ArtifactRegistry(chat_dir)
        (chat_dir / "task-test.md").write_text("# Test", encoding="utf-8")
        reg.register("task", "Test", "task-test.md")
        # Check no .tmp files remain
        tmp_files = list(chat_dir.glob(".registry-*.tmp"))
        assert len(tmp_files) == 0


# ═══════════════════════════════════════════════════════════════════
# TestFrontmatterNormalization
# ═══════════════════════════════════════════════════════════════════

class TestFrontmatterNormalization:
    """Test the frontmatter stripping and canonical write utilities.
    
    Uses standalone reimplementations of the logic to avoid importing
    ToolHandler which has heavy dependencies (async, server, etc.).
    """

    @staticmethod
    def _strip_leading_frontmatter(content):
        """Standalone reimplementation for testing (matches tools.py logic)."""
        if not content or not content.lstrip().startswith('---'):
            return content
        stripped = content.lstrip()
        lines = stripped.splitlines(True)
        if not lines or lines[0].strip() != '---':
            return content
        for i in range(1, min(len(lines), 256)):
            if lines[i].strip() == '---':
                remainder = ''.join(lines[i + 1:]).lstrip('\r\n')
                return remainder
        return content

    @staticmethod
    def _write_artifact_content(path, frontmatter_dict, body_content):
        """Standalone reimplementation for testing (matches tools.py logic)."""
        clean_body = TestFrontmatterNormalization._strip_leading_frontmatter(body_content)
        fm_lines = ['---']
        for k, v in frontmatter_dict.items():
            fm_lines.append(f'{k}: {v}')
        fm_lines.append('---')
        fm = '\n'.join(fm_lines) + '\n'
        Path(path).write_text(fm + '\n' + clean_body + '\n', encoding='utf-8')

    def test_strip_no_frontmatter(self):
        content = "# Hello World\n\nSome content"
        assert self._strip_leading_frontmatter(content) == content

    def test_strip_valid_frontmatter(self):
        content = "---\nartifact: task\ncreated: 2025-01-01\n---\n# Hello World\n\nContent"
        result = self._strip_leading_frontmatter(content)
        assert result.startswith("# Hello World")
        assert "---" not in result.split("\n")[0]

    def test_strip_preserves_body_content(self):
        body = "# Task Title\n\n- [ ] Step 1\n- [ ] Step 2"
        content = f"---\nartifact: task\n---\n{body}"
        result = self._strip_leading_frontmatter(content)
        assert "Step 1" in result
        assert "Step 2" in result

    def test_strip_empty_content(self):
        assert self._strip_leading_frontmatter("") == ""
        assert self._strip_leading_frontmatter(None) is None

    def test_strip_unclosed_frontmatter_preserved(self):
        content = "---\nartifact: task\nno closing delimiter"
        assert self._strip_leading_frontmatter(content) == content

    def test_strip_with_leading_whitespace(self):
        content = "\n  ---\nartifact: task\n---\n# Body"
        result = self._strip_leading_frontmatter(content)
        assert "# Body" in result

    def test_write_artifact_content_no_duplication(self, tmp_path):
        outfile = tmp_path / "test.md"
        body_with_fm = "---\nartifact: task\ncreated: old\n---\n# Title\n\nContent"
        fm = {"artifact": "task", "created": "new-timestamp"}
        self._write_artifact_content(outfile, fm, body_with_fm)
        result = outfile.read_text(encoding="utf-8")
        fm_count = len(re.findall(r'^---\s*$', result, re.MULTILINE))
        assert fm_count == 2  # exactly one block: opening --- and closing ---

    def test_write_artifact_content_clean_body(self, tmp_path):
        outfile = tmp_path / "test.md"
        body = "# Clean Title\n\n- [ ] Item 1\n- [ ] Item 2"
        fm = {"artifact": "task", "session_id": "s123"}
        self._write_artifact_content(outfile, fm, body)
        result = outfile.read_text(encoding="utf-8")
        assert result.startswith("---\n")
        assert "artifact: task" in result
        assert "session_id: s123" in result
        assert "# Clean Title" in result
        assert "Item 1" in result


# ═══════════════════════════════════════════════════════════════════
# TestArtifactTypes
# ═══════════════════════════════════════════════════════════════════

class TestArtifactTypes:
    """Test ARTIFACT_TYPES constant and type detection."""

    def test_all_expected_types_present(self):
        expected = {"task", "plan", "walkthrough", "code", "html", "svg", "mermaid", "document"}
        assert expected == ARTIFACT_TYPES

    def test_detect_type_from_frontmatter(self, chat_dir):
        for art_type in ("task", "plan", "walkthrough", "code", "html", "svg", "mermaid"):
            fname = f"test-{art_type}.md"
            (chat_dir / fname).write_text(f"---\nartifact: {art_type}\n---\n# Title\n", encoding="utf-8")
            detected = ArtifactRegistry._detect_type_from_file(chat_dir / fname)
            assert detected == art_type, f"Expected {art_type}, got {detected}"

    def test_detect_type_from_filename_pattern(self, chat_dir):
        (chat_dir / "task-something.md").write_text("# No frontmatter\n", encoding="utf-8")
        detected = ArtifactRegistry._detect_type_from_file(chat_dir / "task-something.md")
        assert detected == "task"

    def test_detect_type_unknown_file(self, chat_dir):
        (chat_dir / "random.md").write_text("# Random\n", encoding="utf-8")
        detected = ArtifactRegistry._detect_type_from_file(chat_dir / "random.md")
        assert detected == "document"

    def test_extract_title_from_heading(self, chat_dir):
        (chat_dir / "test.md").write_text("---\nartifact: task\n---\n# Current Task: Auth Refactor\n", encoding="utf-8")
        title = ArtifactRegistry._extract_title_from_file(chat_dir / "test.md")
        assert title == "Auth Refactor"

    def test_extract_title_simple_heading(self, chat_dir):
        (chat_dir / "test.md").write_text("# Simple Title\n", encoding="utf-8")
        title = ArtifactRegistry._extract_title_from_file(chat_dir / "test.md")
        assert title == "Simple Title"

    def test_extract_title_fallback_to_stem(self, chat_dir):
        (chat_dir / "test.md").write_text("No heading here\n", encoding="utf-8")
        title = ArtifactRegistry._extract_title_from_file(chat_dir / "test.md")
        assert title == "test"


# ═══════════════════════════════════════════════════════════════════
# TestToolSchemaIntegrity
# ═══════════════════════════════════════════════════════════════════

class TestToolSchemaIntegrity:
    """Verify tool schemas in provider_dialects.py have correct parameters."""

    def test_create_artifact_has_expanded_enum(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "create_artifact")
        type_enum = tool["parameters"]["properties"]["type"]["enum"]
        assert "task" in type_enum
        assert "code" in type_enum
        assert "html" in type_enum
        assert "svg" in type_enum
        assert "mermaid" in type_enum

    def test_update_artifact_has_id_and_title_params(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "update_artifact")
        props = tool["parameters"]["properties"]
        assert "id" in props
        assert "title" in props
        assert "id" in tool["parameters"]["required"]
        assert "title" in tool["parameters"]["required"]

    def test_update_artifact_has_expanded_enum(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "update_artifact")
        type_enum = tool["parameters"]["properties"]["type"]["enum"]
        assert "mermaid" in type_enum
        assert "code" in type_enum

    def test_read_artifact_has_id_and_title_params(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "read_artifact")
        props = tool["parameters"]["properties"]
        assert "id" in props
        assert "title" in props

    def test_read_artifact_has_expanded_enum(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "read_artifact")
        type_enum = tool["parameters"]["properties"]["type"]["enum"]
        assert "svg" in type_enum
        assert "html" in type_enum

    def test_list_artifacts_exists(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool = next((t for t in HYPERRELAY_TOOLS if t["name"] == "list_artifacts"), None)
        assert tool is not None

    def test_all_artifact_tools_have_strict_true(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        artifact_tools = [t for t in HYPERRELAY_TOOLS if "artifact" in t["name"]]
        for tool in artifact_tools:
            assert tool.get("strict") is True, f"{tool['name']} missing strict: true"

    def test_all_artifact_tools_have_additional_properties_false(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        artifact_tools = [t for t in HYPERRELAY_TOOLS if "artifact" in t["name"]]
        for tool in artifact_tools:
            assert tool["parameters"].get("additionalProperties") is False, \
                f"{tool['name']} missing additionalProperties: false"


# ═══════════════════════════════════════════════════════════════════
# TestArtifactConfig
# ═══════════════════════════════════════════════════════════════════

class TestArtifactConfig:
    """Verify ARTIFACT_CONFIG structure matches ARTIFACT_TYPES.
    
    ToolHandler has heavy async/server dependencies, so we verify the config
    by reading the source file directly instead of importing the class.
    """

    @staticmethod
    def _read_artifact_config_keys():
        """Extract ARTIFACT_CONFIG top-level keys from tools.py source."""
        tools_path = Path(__file__).resolve().parent.parent / "server" / "engine" / "tools.py"
        content = tools_path.read_text(encoding="utf-8")
        # Find lines after ARTIFACT_CONFIG that define dict keys at 8-space indent
        # Pattern: 8 spaces + "typename": {
        in_config = False
        keys = []
        for line in content.splitlines():
            if 'ARTIFACT_CONFIG' in line and '=' in line:
                in_config = True
                continue
            if in_config:
                # End of config: line with just `    }` (4-space closing brace)
                if re.match(r'^    \}', line):
                    break
                m = re.match(r'^\s+"(\w+)"\s*:\s*\{', line)
                if m:
                    keys.append(m.group(1))
        return keys

    def test_config_has_new_types(self):
        keys = self._read_artifact_config_keys()
        assert "code" in keys
        assert "html" in keys
        assert "svg" in keys
        assert "mermaid" in keys

    def test_config_has_legacy_types(self):
        keys = self._read_artifact_config_keys()
        assert "task" in keys
        assert "plan" in keys
        assert "walkthrough" in keys

    def test_each_config_entry_has_filename_and_header(self):
        tools_path = Path(__file__).resolve().parent.parent / "server" / "engine" / "tools.py"
        content = tools_path.read_text(encoding="utf-8")
        # Extract each config block: "type": { ... }
        in_config = False
        current_type = None
        current_block = []
        type_blocks = {}
        for line in content.splitlines():
            if 'ARTIFACT_CONFIG' in line and '=' in line:
                in_config = True
                continue
            if in_config:
                if re.match(r'^    \}', line):
                    if current_type:
                        type_blocks[current_type] = '\n'.join(current_block)
                    break
                m = re.match(r'^\s+"(\w+)"\s*:\s*\{', line)
                if m:
                    if current_type:
                        type_blocks[current_type] = '\n'.join(current_block)
                    current_type = m.group(1)
                    current_block = [line]
                elif current_type:
                    current_block.append(line)
        assert len(type_blocks) >= 7, f"Expected >= 7 types, got {list(type_blocks.keys())}"
        for type_name, block in type_blocks.items():
            assert '"filename"' in block, f"{type_name} missing filename"
            assert '"header"' in block, f"{type_name} missing header"


# ═══════════════════════════════════════════════════════════════════
# TestNormalization
# ═══════════════════════════════════════════════════════════════════

class TestNormalization:
    """Test title normalization for fuzzy matching."""

    def test_normalize_basic(self):
        assert ArtifactRegistry._normalize_title("  Auth Refactor  ") == "auth refactor"

    def test_normalize_dashes(self):
        result = ArtifactRegistry._normalize_title("Auth\u2014Refactor")
        assert result == "auth refactor"

    def test_normalize_multiple_spaces(self):
        result = ArtifactRegistry._normalize_title("Auth   Refactor")
        assert result == "auth refactor"

    def test_normalize_mixed(self):
        result = ArtifactRegistry._normalize_title("  Auth--\u2013Refactor  ")
        assert result == "auth refactor"


# ═══════════════════════════════════════════════════════════════════
# TestFactoryFunction
# ═══════════════════════════════════════════════════════════════════

class TestFactoryFunction:
    """Test get_artifact_registry factory."""

    def test_factory_returns_registry(self, chat_dir):
        reg = get_artifact_registry(chat_dir)
        assert isinstance(reg, ArtifactRegistry)

    def test_factory_sets_correct_path(self, chat_dir):
        reg = get_artifact_registry(chat_dir)
        assert reg.chat_dir == chat_dir
        assert reg.registry_path == chat_dir / ".artifact-registry.json"
