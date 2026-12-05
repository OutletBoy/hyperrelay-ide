"""
Phase 16: Customizations Storage Engine — Unit Tests
=====================================================
Tests for server/engine/customizations.py

Covers:
- Default schema shape
- Path resolution (preferred vs fallback)
- Load/init lifecycle
- Atomic save
- Section validation
- Patch with optimistic concurrency
- Phase 4 migration
"""

import json
import os
import tempfile
import shutil
import pytest
from pathlib import Path

from server.engine.customizations import (
    CUSTOMIZATIONS_VERSION,
    VALID_SECTIONS,
    MAX_RULES_TEXT_LENGTH,
    MAX_ITEMS_PER_SECTION,
    MAX_SKILL_INSTRUCTIONS_LENGTH,
    VALID_SKILL_SOURCES,
    get_default_customizations,
    resolve_storage_path,
    load_or_init_customizations,
    save_customizations,
    validate_section,
    patch_customizations,
)


# ================================================================
# Fixtures
# ================================================================

@pytest.fixture
def tmp_workspace(tmp_path):
    """Create a temporary workspace with project root and relay dir."""
    project_root = tmp_path / "my_project"
    project_root.mkdir()
    relay_dir = tmp_path / "relay"
    relay_dir.mkdir()
    (relay_dir / "workspaces" / "abc123").mkdir(parents=True)
    return {
        "project_root": str(project_root),
        "relay_dir": str(relay_dir),
        "project_id": "abc123",
        "tmp_path": tmp_path,
    }


@pytest.fixture
def config_with_rules(tmp_path):
    """Create a relay/config.json with Phase 4 user_rules."""
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "user_rules": {
            "text": "Always use TypeScript. Never use var."
        }
    }), encoding="utf-8")
    return str(config_path)


# ================================================================
# 1. Default Schema Shape
# ================================================================

class TestDefaultSchema:
    def test_default_has_all_sections(self):
        """Default has all 7 sections + version + updated_at."""
        defaults = get_default_customizations()
        for section in VALID_SECTIONS:
            assert section in defaults, f"Missing section: {section}"
        assert "version" in defaults
        assert "updated_at" in defaults

    def test_default_version_is_current(self):
        defaults = get_default_customizations()
        assert defaults["version"] == CUSTOMIZATIONS_VERSION

    def test_default_rules_shape(self):
        defaults = get_default_customizations()
        assert defaults["rules"]["enabled"] is True
        assert defaults["rules"]["text"] == ""

    def test_default_workflows_shape(self):
        defaults = get_default_customizations()
        assert defaults["workflows"]["enabled"] is True
        assert defaults["workflows"]["items"] == []

    def test_default_memories_shape(self):
        defaults = get_default_customizations()
        assert defaults["memories"]["enabled"] is True
        assert defaults["memories"]["items"] == []

    def test_default_soul_shape(self):
        defaults = get_default_customizations()
        assert defaults["soul"]["enabled"] is True
        assert defaults["soul"]["data"] == {}

    def test_default_continuous_learning_shape(self):
        defaults = get_default_customizations()
        assert defaults["continuous_learning"]["enabled"] is True
        assert defaults["continuous_learning"]["items"] == []

    def test_default_roles_shape(self):
        defaults = get_default_customizations()
        assert defaults["roles"]["enabled"] is True
        assert defaults["roles"]["policy"]["mode"] == "static"
        assert defaults["roles"]["policy"]["static_role_id"] == "default"

    def test_default_skills_shape(self):
        defaults = get_default_customizations()
        assert defaults["skills"]["enabled"] is True
        assert defaults["skills"]["items"] == []


# ================================================================
# 2. Path Resolution
# ================================================================

class TestResolveStoragePath:
    def test_preferred_project_path(self, tmp_workspace):
        """Uses .pinpals/ when project root is writable."""
        path, loc_type = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        assert loc_type == "project"
        assert ".pinpals" in path
        assert path.endswith("customizations.json")

    def test_fallback_to_workspace(self, tmp_workspace):
        """Falls back to workspace when project root is None."""
        path, loc_type = resolve_storage_path(
            None,
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        assert loc_type == "workspace"
        assert "workspaces" in path
        assert tmp_workspace["project_id"] in path

    def test_fallback_to_relay(self, tmp_workspace):
        """Falls back to relay dir when both project_root and project_id are None."""
        path, loc_type = resolve_storage_path(
            None,
            tmp_workspace["relay_dir"],
            None,
        )
        assert loc_type == "relay"
        assert path.endswith("customizations.json")


# ================================================================
# 3. Load / Init Lifecycle
# ================================================================

class TestLoadOrInit:
    def test_creates_default_on_first_load(self, tmp_workspace):
        """First load creates file with defaults."""
        data, path, loc_type = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        assert os.path.isfile(path)
        assert data["version"] == CUSTOMIZATIONS_VERSION
        assert all(s in data for s in VALID_SECTIONS)

    def test_loads_existing_data(self, tmp_workspace):
        """Subsequent loads return persisted data."""
        # First load creates defaults
        data, path, loc_type = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )

        # Modify and save
        data["rules"]["text"] = "custom rule"
        save_customizations(data, path)

        # Second load should return modified data
        data2, path2, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        assert data2["rules"]["text"] == "custom rule"
        assert path2 == path

    def test_forward_compat_adds_missing_sections(self, tmp_workspace):
        """Loading a file missing new sections adds them from defaults."""
        path, _ = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        # Write a partial file (missing 'continuous_learning')
        partial = {
            "version": 1,
            "updated_at": "2026-01-01T00:00:00Z",
            "rules": {"enabled": True, "text": "keep me"},
            "workflows": {"enabled": True, "items": []},
            "memories": {"enabled": True, "items": []},
            "soul": {"enabled": True, "data": {}},
            "roles": {"enabled": True, "mode": "view_only"},
        }
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(partial, f)

        data, _, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        assert "continuous_learning" in data
        assert data["rules"]["text"] == "keep me"  # Existing data preserved

    def test_corrupt_file_triggers_backup_and_reinit(self, tmp_workspace):
        """Corrupt file is backed up and defaults are created."""
        path, _ = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{invalid json!!!")

        data, _, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        # Should have defaults
        assert data["version"] == CUSTOMIZATIONS_VERSION
        assert data["rules"]["text"] == ""
        # Corrupt backup should exist
        assert os.path.isfile(path + ".corrupt")


# ================================================================
# 4. Atomic Save
# ================================================================

class TestAtomicSave:
    def test_save_creates_file(self, tmp_workspace):
        """Save creates the file at the given path."""
        path, _ = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        data = get_default_customizations()
        save_customizations(data, path)
        assert os.path.isfile(path)

    def test_save_no_tmp_residue(self, tmp_workspace):
        """After save, no .tmp file remains."""
        path, _ = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        data = get_default_customizations()
        save_customizations(data, path)
        assert not os.path.exists(path + ".tmp")

    def test_save_content_roundtrip(self, tmp_workspace):
        """Saved data can be loaded back identically."""
        path, _ = resolve_storage_path(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        data = get_default_customizations()
        data["rules"]["text"] = "test roundtrip"
        save_customizations(data, path)

        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        assert loaded["rules"]["text"] == "test roundtrip"


# ================================================================
# 5. Validation
# ================================================================

class TestValidation:
    def test_invalid_section_name(self):
        """Rejects unknown section names."""
        ok, err = validate_section("nonexistent", {"enabled": True})
        assert not ok
        assert "Unknown section" in err

    def test_rules_text_must_be_string(self):
        """Rejects non-string rules.text."""
        ok, err = validate_section("rules", {"text": 12345})
        assert not ok
        assert "must be a string" in err

    def test_rules_text_max_length(self):
        """Rejects text exceeding max length."""
        ok, err = validate_section("rules", {"text": "x" * (MAX_RULES_TEXT_LENGTH + 1)})
        assert not ok
        assert "exceeds maximum" in err

    def test_rules_text_valid(self):
        """Accepts valid rules text."""
        ok, err = validate_section("rules", {"text": "valid rule", "enabled": True})
        assert ok
        assert err == ""

    def test_soul_data_must_be_dict(self):
        """Rejects non-dict soul.data."""
        ok, err = validate_section("soul", {"data": "not a dict"})
        assert not ok
        assert "must be a JSON object" in err

    def test_soul_data_valid(self):
        """Accepts valid soul data."""
        ok, err = validate_section("soul", {"data": {"project": "test"}, "enabled": True})
        assert ok

    def test_workflows_items_must_have_id(self):
        """Rejects workflow items without id."""
        ok, err = validate_section("workflows", {"items": [{"name": "no id"}]})
        assert not ok
        assert "id must be a non-empty string" in err

    def test_workflows_items_valid(self):
        """Accepts valid workflow items."""
        ok, err = validate_section("workflows", {
            "items": [{"id": "wf1", "name": "test"}]
        })
        assert ok

    def test_memories_items_max_count(self):
        """Rejects items exceeding max count."""
        items = [{"id": f"m{i}", "text": "hi"} for i in range(MAX_ITEMS_PER_SECTION + 1)]
        ok, err = validate_section("memories", {"items": items})
        assert not ok
        assert "exceeds maximum" in err

    def test_enabled_must_be_boolean(self):
        """Rejects non-boolean enabled flag."""
        ok, err = validate_section("rules", {"enabled": "yes"})
        assert not ok
        assert "must be a boolean" in err

    def test_roles_invalid_mode(self):
        """Rejects invalid roles mode."""
        ok, err = validate_section("roles", {"mode": "full_admin"})
        assert not ok
        assert "must be 'view_only' or 'editable'" in err

    def test_section_value_must_be_dict(self):
        """Rejects non-dict section value."""
        ok, err = validate_section("rules", "not a dict")
        assert not ok
        assert "must be a JSON object" in err

    # ---- Skills Validation ----

    def test_skills_valid_items(self):
        """Accepts valid skill items."""
        ok, err = validate_section("skills", {
            "enabled": True,
            "items": [{
                "id": "s1",
                "name": "explain-code",
                "description": "Explains code",
                "instructions": "When explaining code...",
                "source": "user",
            }]
        })
        assert ok
        assert err == ""

    def test_skills_items_must_be_array(self):
        """Rejects non-array skills.items."""
        ok, err = validate_section("skills", {"items": "not an array"})
        assert not ok
        assert "must be an array" in err

    def test_skills_item_must_have_id(self):
        """Rejects skill items without id."""
        ok, err = validate_section("skills", {"items": [{"name": "no-id"}]})
        assert not ok
        assert "id must be a non-empty string" in err

    def test_skills_item_must_have_name(self):
        """Rejects skill items without name."""
        ok, err = validate_section("skills", {"items": [{"id": "s1"}]})
        assert not ok
        assert "name must be a non-empty string" in err

    def test_skills_instructions_must_be_string(self):
        """Rejects non-string instructions."""
        ok, err = validate_section("skills", {
            "items": [{"id": "s1", "name": "test", "instructions": 123}]
        })
        assert not ok
        assert "instructions must be a string" in err

    def test_skills_instructions_max_length(self):
        """Rejects instructions exceeding max length."""
        ok, err = validate_section("skills", {
            "items": [{"id": "s1", "name": "test", "instructions": "x" * (MAX_SKILL_INSTRUCTIONS_LENGTH + 1)}]
        })
        assert not ok
        assert "exceeds maximum" in err

    def test_skills_invalid_source(self):
        """Rejects invalid source value."""
        ok, err = validate_section("skills", {
            "items": [{"id": "s1", "name": "test", "source": "hacked"}]
        })
        assert not ok
        assert "source must be one of" in err

    def test_skills_valid_sources(self):
        """Accepts all valid source values."""
        for source in VALID_SKILL_SOURCES:
            ok, err = validate_section("skills", {
                "items": [{"id": "s1", "name": "test", "source": source}]
            })
            assert ok, f"Source '{source}' should be valid but got: {err}"

    def test_skills_enabled_must_be_boolean(self):
        """Rejects non-boolean skills.enabled."""
        ok, err = validate_section("skills", {"enabled": "yes"})
        assert not ok
        assert "must be a boolean" in err

    def test_skills_max_items_count(self):
        """Rejects skills exceeding max count."""
        items = [{"id": f"s{i}", "name": f"skill-{i}"} for i in range(MAX_ITEMS_PER_SECTION + 1)]
        ok, err = validate_section("skills", {"items": items})
        assert not ok
        assert "exceeds maximum" in err


# ================================================================
# 6. Patch with Optimistic Concurrency
# ================================================================

class TestPatch:
    def test_patch_rules_updates_only_rules(self):
        """Patching rules updates only the rules section."""
        current = get_default_customizations()
        current["workflows"]["items"] = [{"id": "wf1", "name": "keep"}]

        updated, ok, err = patch_customizations(
            current, "rules", {"text": "new rule"}, expected_version=CUSTOMIZATIONS_VERSION
        )
        assert ok
        assert err == ""
        assert updated["rules"]["text"] == "new rule"
        assert updated["workflows"]["items"] == [{"id": "wf1", "name": "keep"}]

    def test_patch_workflows(self):
        """Patching workflows updates only workflows."""
        current = get_default_customizations()
        updated, ok, err = patch_customizations(
            current, "workflows", {"items": [{"id": "wf1"}]}
        )
        assert ok
        assert updated["workflows"]["items"] == [{"id": "wf1"}]

    def test_patch_increments_version(self):
        """Version increments on every successful patch."""
        current = get_default_customizations()
        original_version = current["version"]

        updated, ok, _ = patch_customizations(current, "rules", {"text": "v2"})
        assert ok
        assert updated["version"] == original_version + 1

    def test_patch_version_conflict(self):
        """Returns conflict when expected_version mismatches."""
        current = get_default_customizations()
        current["version"] = 5

        updated, ok, err = patch_customizations(
            current, "rules", {"text": "conflict"}, expected_version=3
        )
        assert not ok
        assert "version_conflict" in err
        assert "expected 3" in err
        assert "current is 5" in err

    def test_patch_no_version_check_when_none(self):
        """When expected_version is None, skip concurrency check."""
        current = get_default_customizations()
        current["version"] = 99

        updated, ok, _ = patch_customizations(
            current, "rules", {"text": "no check"}, expected_version=None
        )
        assert ok
        assert updated["version"] == 100

    def test_patch_does_not_mutate_input(self):
        """Patching returns a new dict; input is unchanged."""
        current = get_default_customizations()
        original_text = current["rules"]["text"]

        updated, ok, _ = patch_customizations(current, "rules", {"text": "mutated?"})
        assert ok
        assert current["rules"]["text"] == original_text  # Original unchanged
        assert updated["rules"]["text"] == "mutated?"

    def test_patch_validation_error(self):
        """Patch returns validation error for invalid values."""
        current = get_default_customizations()
        updated, ok, err = patch_customizations(
            current, "rules", {"text": 12345}
        )
        assert not ok
        assert "validation_error" in err

    def test_patch_updates_timestamp(self):
        """Patch updates the updated_at field."""
        current = get_default_customizations()
        old_ts = current["updated_at"]

        import time
        time.sleep(0.01)

        updated, ok, _ = patch_customizations(current, "rules", {"text": "ts test"})
        assert ok
        assert updated["updated_at"] != old_ts


# ================================================================
# 7. Phase 4 Migration
# ================================================================

class TestMigration:
    def test_migration_from_config(self, tmp_workspace, config_with_rules):
        """Auto-populates rules from Phase 4 config."""
        data, path, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
            config_path=config_with_rules,
        )
        assert data["rules"]["text"] == "Always use TypeScript. Never use var."

    def test_migration_no_overwrite(self, tmp_workspace, config_with_rules):
        """Migration doesn't overwrite existing rules."""
        # First, create customizations with existing rules
        data, path, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
        )
        data["rules"]["text"] = "existing rule"
        save_customizations(data, path)

        # Load again with config_path — should NOT overwrite
        data2, _, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
            config_path=config_with_rules,
        )
        assert data2["rules"]["text"] == "existing rule"

    def test_migration_skips_empty_config(self, tmp_workspace, tmp_path):
        """Migration skips when config has empty user_rules."""
        config_path = tmp_path / "empty_config.json"
        config_path.write_text(json.dumps({"user_rules": {"text": ""}}), encoding="utf-8")

        data, _, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
            config_path=str(config_path),
        )
        assert data["rules"]["text"] == ""

    def test_migration_skips_missing_config(self, tmp_workspace):
        """Migration skips when config file doesn't exist."""
        data, _, _ = load_or_init_customizations(
            tmp_workspace["project_root"],
            tmp_workspace["relay_dir"],
            tmp_workspace["project_id"],
            config_path="/nonexistent/config.json",
        )
        assert data["rules"]["text"] == ""
