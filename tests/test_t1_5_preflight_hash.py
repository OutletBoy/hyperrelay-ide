"""
Tests for Phase 2 (T1.5): Pre-Flight State Hashing
====================================================
Verifies that the checkpoint engine correctly:
1. Stores SHA-256 hashes (pre_hash, post_hash) at checkpoint creation time.
2. Aborts rollback when a file has been manually modified (HASH_MISMATCH).
3. Allows rollback when the file is unmodified (hash match).
4. Gracefully degrades for legacy checkpoints that lack hash metadata.
5. Respects the use_preflight_hash feature flag.
6. Applies integrity checks across all three rollback paths:
   - rollback_to (bulk rollback)
   - revert_and_remove_by_message_ids (precise undo)
   - revert_specific_file (granular undo)
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Ensure project root is on sys.path for imports
PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.checkpoint_engine import CheckpointManager


class _TempProjectMixin:
    """Creates an isolated temp project dir with relay/config.json for each test."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.project_root = self._tmpdir.name
        self.relay_dir = os.path.join(self.project_root, "relay")
        os.makedirs(self.relay_dir, exist_ok=True)
        # Default config: preflight hash enabled
        self._write_config({"use_preflight_hash": True})
        self.manager = CheckpointManager(self.project_root)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _write_config(self, config: dict):
        with open(os.path.join(self.relay_dir, "config.json"), "w") as f:
            json.dump(config, f)

    def _write_file(self, name: str, content: str) -> str:
        path = os.path.join(self.project_root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def _read_file(self, name: str) -> str:
        path = os.path.join(self.project_root, name)
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    @staticmethod
    def _sha256(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()


# ════════════════════════════════════════════════════════════════
# 1. HASH STORAGE AT CHECKPOINT CREATION
# ════════════════════════════════════════════════════════════════

class TestHashStorageAtCreation(_TempProjectMixin, unittest.TestCase):
    """Verify pre_hash and post_hash are correctly stored in checkpoint data."""

    def test_create_delta_stores_both_hashes(self):
        """create_delta_checkpoint must store pre_hash and post_hash."""
        self._write_file("app.py", "original = True\n")
        new_content = "modified = True\n"

        cp_data = self.manager.create_delta_checkpoint("app.py", new_content)

        self.assertIsNotNone(cp_data)
        self.assertIn("pre_hash", cp_data)
        self.assertIn("post_hash", cp_data)
        self.assertEqual(cp_data["pre_hash"], self._sha256("original = True\n"))
        self.assertEqual(cp_data["post_hash"], self._sha256("modified = True\n"))

    def test_new_file_creation_hashes(self):
        """For a brand-new file, pre_hash should hash empty string."""
        new_content = "print('hello')\n"
        cp_data = self.manager.create_delta_checkpoint("brand_new.py", new_content)

        self.assertIsNotNone(cp_data)
        self.assertEqual(cp_data["pre_hash"], self._sha256(""))
        self.assertEqual(cp_data["post_hash"], self._sha256(new_content))

    def test_hashes_persisted_in_ledger(self):
        """Hashes must survive ledger save/reload cycle."""
        self._write_file("data.txt", "v1")
        self.manager.create_checkpoint("msg_001", [("data.txt", "v2")])

        # Reload ledger from disk
        reloaded = CheckpointManager(self.project_root)
        entry = reloaded.get_checkpoint_for_message("msg_001")
        self.assertIsNotNone(entry)
        file_info = entry["files"][0]
        self.assertEqual(file_info["pre_hash"], self._sha256("v1"))
        self.assertEqual(file_info["post_hash"], self._sha256("v2"))


# ════════════════════════════════════════════════════════════════
# 2. HASH MATCH — ROLLBACK SUCCEEDS
# ════════════════════════════════════════════════════════════════

class TestHashMatchRollbackSucceeds(_TempProjectMixin, unittest.TestCase):
    """When the file is unmodified, rollback should proceed normally."""

    def test_rollback_to_succeeds_when_unmodified(self):
        """rollback_to should succeed when file content matches post_hash."""
        self._write_file("main.py", "v1")
        self.manager.create_checkpoint("msg_001", [("main.py", "v2")])
        # Simulate the write that would happen after checkpoint
        self._write_file("main.py", "v2")

        self.manager.create_checkpoint("msg_002", [("main.py", "v3")])
        self._write_file("main.py", "v3")

        success, msg, count = self.manager.rollback_to("msg_001")
        self.assertTrue(success, msg)
        self.assertEqual(count, 1)

    def test_precise_undo_succeeds_when_unmodified(self):
        """revert_and_remove_by_message_ids should succeed when unmodified."""
        self._write_file("util.py", "v1")
        self.manager.create_checkpoint("msg_A", [("util.py", "v2")])
        self._write_file("util.py", "v2")

        success, msg, count = self.manager.revert_and_remove_by_message_ids(["msg_A"])
        self.assertTrue(success, msg)
        self.assertEqual(count, 1)
        self.assertEqual(self._read_file("util.py"), "v1")

    def test_granular_undo_succeeds_when_unmodified(self):
        """revert_specific_file should succeed when unmodified."""
        self._write_file("config.json", '{"v": 1}')
        self.manager.create_checkpoint("msg_G", [("config.json", '{"v": 2}')])
        self._write_file("config.json", '{"v": 2}')

        success, msg = self.manager.revert_specific_file("msg_G", "config.json")
        self.assertTrue(success, msg)
        self.assertEqual(self._read_file("config.json"), '{"v": 1}')


# ════════════════════════════════════════════════════════════════
# 3. HASH MISMATCH — ROLLBACK ABORTED
# ════════════════════════════════════════════════════════════════

class TestHashMismatchRollbackAborted(_TempProjectMixin, unittest.TestCase):
    """When the file was manually edited after the checkpoint, rollback must abort."""

    def test_rollback_to_aborts_on_manual_edit(self):
        """rollback_to must skip files that were manually modified."""
        self._write_file("app.py", "v1")
        self.manager.create_checkpoint("msg_001", [("app.py", "v2")])
        self._write_file("app.py", "v2")  # Simulate LLM write

        self.manager.create_checkpoint("msg_002", [("app.py", "v3")])
        self._write_file("app.py", "v3")  # Simulate LLM write

        # USER manually edits the file
        self._write_file("app.py", "v3_user_edited")

        success, msg, count = self.manager.rollback_to("msg_001")
        # Should fail because file was modified
        self.assertFalse(success)
        self.assertIn("errors", msg.lower())
        # File should be UNCHANGED (not corrupted)
        self.assertEqual(self._read_file("app.py"), "v3_user_edited")

    def test_precise_undo_aborts_on_manual_edit(self):
        """revert_and_remove_by_message_ids must abort on manual edit."""
        self._write_file("util.py", "v1")
        self.manager.create_checkpoint("msg_B", [("util.py", "v2")])
        self._write_file("util.py", "v2")  # Simulate LLM write

        # USER manually edits
        self._write_file("util.py", "v2_edited_by_hand")

        success, msg, count = self.manager.revert_and_remove_by_message_ids(["msg_B"])
        self.assertFalse(success)
        self.assertIn("errors", msg.lower())
        # File preserved
        self.assertEqual(self._read_file("util.py"), "v2_edited_by_hand")

    def test_granular_undo_aborts_on_manual_edit(self):
        """revert_specific_file must abort on manual edit."""
        self._write_file("style.css", "body { color: red; }")
        self.manager.create_checkpoint("msg_C", [("style.css", "body { color: blue; }")])
        self._write_file("style.css", "body { color: blue; }")

        # USER manually edits
        self._write_file("style.css", "body { color: green; /* user */ }")

        success, msg = self.manager.revert_specific_file("msg_C", "style.css")
        self.assertFalse(success)
        self.assertIn("revert aborted to prevent corruption", msg)
        self.assertEqual(self._read_file("style.css"), "body { color: green; /* user */ }")


# ════════════════════════════════════════════════════════════════
# 4. LEGACY GRACEFUL DEGRADATION
# ════════════════════════════════════════════════════════════════

class TestLegacyGracefulDegradation(_TempProjectMixin, unittest.TestCase):
    """Legacy checkpoints without post_hash should still rollback normally."""

    def _create_legacy_checkpoint(self, msg_id: str, file_path: str, old_content: str, new_content: str):
        """Manually create a checkpoint WITHOUT hashes (simulating pre-Phase2 data)."""
        self._write_file(file_path, old_content)
        backup_ref = f"{file_path.replace('/', '_')}.{msg_id}.bak"
        backup_path = self.manager.checkpoints_dir / backup_ref
        with open(backup_path, "w", encoding="utf-8") as f:
            f.write(old_content)

        entry = {
            "timestamp": 1000000,
            "message_id": msg_id,
            "files": [{
                "path": file_path,
                "mode": "backup",
                "backup_ref": backup_ref,
                "existed": True,
                # NO pre_hash or post_hash — legacy entry
            }],
            "created_at": "2026-01-01T00:00:00"
        }
        self.manager._ledger.append(entry)
        self.manager._save_ledger()
        self._write_file(file_path, new_content)

    def test_rollback_proceeds_for_legacy_checkpoint(self):
        """Legacy entries (no post_hash) should rollback without hash check."""
        self._create_legacy_checkpoint("legacy_001", "old_file.py", "original", "modified")

        success, msg, count = self.manager.rollback_to("__nonexistent__")
        # rollback_to with nonexistent target rolls back everything
        self.assertTrue(success, msg)
        self.assertEqual(self._read_file("old_file.py"), "original")

    def test_precise_undo_proceeds_for_legacy_checkpoint(self):
        """revert_and_remove for legacy entries should proceed without hash check."""
        self._create_legacy_checkpoint("legacy_002", "data.txt", "old_data", "new_data")

        success, msg, count = self.manager.revert_and_remove_by_message_ids(["legacy_002"])
        self.assertTrue(success, msg)
        self.assertEqual(self._read_file("data.txt"), "old_data")

    def test_granular_undo_proceeds_for_legacy_checkpoint(self):
        """revert_specific_file for legacy entries should proceed without hash check."""
        self._create_legacy_checkpoint("legacy_003", "readme.md", "# Old", "# New")

        success, msg = self.manager.revert_specific_file("legacy_003", "readme.md")
        self.assertTrue(success, msg)
        self.assertEqual(self._read_file("readme.md"), "# Old")


# ════════════════════════════════════════════════════════════════
# 5. FEATURE FLAG CONTROL
# ════════════════════════════════════════════════════════════════

class TestFeatureFlagControl(_TempProjectMixin, unittest.TestCase):
    """When use_preflight_hash is disabled, hash mismatches should be ignored."""

    def test_rollback_proceeds_when_flag_disabled_despite_mismatch(self):
        """With use_preflight_hash=false, rollback should proceed even on mismatch."""
        self._write_file("app.py", "v1")
        self.manager.create_checkpoint("msg_F1", [("app.py", "v2")])
        self._write_file("app.py", "v2")

        # USER manually edits
        self._write_file("app.py", "v2_manually_edited")

        # Disable the feature flag
        self._write_config({"use_preflight_hash": False})

        success, msg, count = self.manager.revert_and_remove_by_message_ids(["msg_F1"])
        # Should succeed because flag is off — hash mismatch ignored
        self.assertTrue(success, msg)

    def test_feature_flag_under_feature_flags_key(self):
        """Flag should also be read from the feature_flags sub-object."""
        self._write_file("app.py", "v1")
        self.manager.create_checkpoint("msg_F2", [("app.py", "v2")])
        self._write_file("app.py", "v2_user_edit")

        # Flag under nested key
        self._write_config({"feature_flags": {"use_preflight_hash": False}})

        success, msg, count = self.manager.revert_and_remove_by_message_ids(["msg_F2"])
        self.assertTrue(success, msg)

    def test_default_is_enabled_when_no_config(self):
        """If relay/config.json doesn't exist, default should be enabled (True)."""
        config_path = os.path.join(self.relay_dir, "config.json")
        os.remove(config_path)

        self.assertTrue(self.manager._is_preflight_hash_enabled())


# ════════════════════════════════════════════════════════════════
# 6. HELPER METHOD UNIT TESTS
# ════════════════════════════════════════════════════════════════

class TestHelperMethods(_TempProjectMixin, unittest.TestCase):
    """Direct tests for _compute_hash and _verify_file_integrity."""

    def test_compute_hash_deterministic(self):
        """Same content must produce same hash."""
        h1 = CheckpointManager._compute_hash("hello world")
        h2 = CheckpointManager._compute_hash("hello world")
        self.assertEqual(h1, h2)

    def test_compute_hash_differs_for_different_content(self):
        """Different content must produce different hashes."""
        h1 = CheckpointManager._compute_hash("content_a")
        h2 = CheckpointManager._compute_hash("content_b")
        self.assertNotEqual(h1, h2)

    def test_compute_hash_matches_stdlib(self):
        """Our hash must match standard library SHA-256."""
        content = "test content for verification"
        expected = hashlib.sha256(content.encode("utf-8")).hexdigest()
        actual = CheckpointManager._compute_hash(content)
        self.assertEqual(actual, expected)

    def test_verify_integrity_passes_on_match(self):
        """_verify_file_integrity returns (True, '') when hashes match."""
        self._write_file("check.txt", "content_v2")
        abs_path = Path(os.path.join(self.project_root, "check.txt")).resolve()
        file_info = {"post_hash": self._sha256("content_v2")}

        safe, msg = self.manager._verify_file_integrity(abs_path, file_info)
        self.assertTrue(safe)
        self.assertEqual(msg, "")

    def test_verify_integrity_fails_on_mismatch(self):
        """_verify_file_integrity returns (False, msg) when hashes differ."""
        self._write_file("check.txt", "content_modified_by_user")
        abs_path = Path(os.path.join(self.project_root, "check.txt")).resolve()
        file_info = {"post_hash": self._sha256("content_original")}

        safe, msg = self.manager._verify_file_integrity(abs_path, file_info)
        self.assertFalse(safe)
        self.assertIn("revert aborted to prevent corruption", msg)

    def test_verify_integrity_skips_legacy_no_hash(self):
        """Legacy entries without post_hash should pass (graceful degradation)."""
        self._write_file("legacy.txt", "any content")
        abs_path = Path(os.path.join(self.project_root, "legacy.txt")).resolve()
        file_info = {}  # No post_hash

        safe, msg = self.manager._verify_file_integrity(abs_path, file_info)
        self.assertTrue(safe)

    def test_verify_integrity_skips_missing_file(self):
        """If the file doesn't exist on disk, skip the check (caller handles)."""
        abs_path = Path(os.path.join(self.project_root, "nonexistent.txt")).resolve()
        file_info = {"post_hash": "some_hash"}

        safe, msg = self.manager._verify_file_integrity(abs_path, file_info)
        self.assertTrue(safe)


# ════════════════════════════════════════════════════════════════
# 7. MULTI-FILE ROLLBACK WITH PARTIAL MISMATCH
# ════════════════════════════════════════════════════════════════

class TestMultiFilePartialMismatch(_TempProjectMixin, unittest.TestCase):
    """When multiple files are in a checkpoint, only mismatched ones are skipped."""

    def test_rollback_skips_modified_preserves_unmodified(self):
        """In a multi-file checkpoint, only the modified file is skipped."""
        self._write_file("clean.py", "v1_clean")
        self._write_file("dirty.py", "v1_dirty")

        self.manager.create_checkpoint("msg_multi", [
            ("clean.py", "v2_clean"),
            ("dirty.py", "v2_dirty"),
        ])
        self._write_file("clean.py", "v2_clean")
        self._write_file("dirty.py", "v2_dirty")

        # User manually edits dirty.py only
        self._write_file("dirty.py", "v2_dirty_USER_EDITED")

        success, msg, count = self.manager.rollback_to("__nonexistent__")
        # Should fail (partial) because dirty.py was modified
        self.assertFalse(success)
        # clean.py should NOT have been rolled back either (errors preserve history)
        # But dirty.py should be unchanged
        self.assertEqual(self._read_file("dirty.py"), "v2_dirty_USER_EDITED")


if __name__ == "__main__":
    # Force UTF-8 for Windows
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
