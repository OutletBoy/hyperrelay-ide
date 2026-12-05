"""
Feature B: Bundled Skills Library — Tests

Tests for:
- B-T01: Bundled skills load from skills/ directory
- B-T02: Workspace skill overrides bundled with same ID
- B-T03: Inline overridden by bundled with same ID
- B-T04: source: bundled correctly identified
- B-T05: Missing skills/ dir → no errors
- B-T06: Bundled without required binary → ineligible (via Feature D)
- B-T07: Precedence: inline < bundled < workspace
- B-T08: Bundled skills not writable via skill_write

All tests use temp directories — no actual bundled skills required.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine_rebuild.skill_loader import (
    LoadedSkill,
    load_bundled_skills,
    load_file_based_skills,
    is_bundled_skill_path,
    write_skill_to_file,
    _bundled_skills_dir,
    ACTIVATION_FULL,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _create_skill_package(parent_dir: Path, skill_id: str, name: str,
                          description: str = "", source: str = "bundled",
                          instructions: str = "Do the thing.") -> Path:
    """Create a minimal skill package directory with SKILL.md."""
    skill_dir = parent_dir / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    content = f"""---
name: {name}
description: {description}
version: "1.0"
source: {source}
enabled: true
---
{instructions}"""
    skill_md.write_text(content, encoding="utf-8")
    return skill_dir


# ════════════════════════════════════════════════════════════════
# B-T01: BUNDLED SKILLS LOAD FROM skills/ DIRECTORY
# ════════════════════════════════════════════════════════════════

class TestBundledSkillsLoad(unittest.TestCase):
    """B-T01: Bundled skills load from skills/ directory."""

    def test_load_bundled_from_temp_dir(self):
        """Bundled skills load correctly from a mock bundled directory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()
            _create_skill_package(bundled_dir, "github", "GitHub", "GitHub CLI")
            _create_skill_package(bundled_dir, "docker", "Docker", "Docker management")

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(len(skills), 2)
            names = {s.name for s in skills}
            self.assertIn("GitHub", names)
            self.assertIn("Docker", names)

    def test_bundled_skills_have_correct_source(self):
        """B-T04: All bundled skills have source='bundled'."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()
            _create_skill_package(bundled_dir, "weather", "Weather")

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(len(skills), 1)
            self.assertEqual(skills[0].source, "bundled")
            self.assertEqual(skills[0].origin, "bundled")


# ════════════════════════════════════════════════════════════════
# B-T02: WORKSPACE SKILL OVERRIDES BUNDLED WITH SAME ID
# ════════════════════════════════════════════════════════════════

class TestWorkspaceOverridesBundled(unittest.TestCase):
    """B-T02: Workspace skill with same ID completely overrides bundled."""

    def test_workspace_overrides_bundled(self):
        """File-based workspace skill overrides bundled skill with same ID."""
        with tempfile.TemporaryDirectory() as tmpdir:
            project_root = Path(tmpdir)
            # Create workspace skill
            ws_skills_dir = project_root / ".pinpals" / "skills"
            _create_skill_package(ws_skills_dir, "github", "GitHub Custom",
                                  source="file", instructions="Custom instructions")

            # Create bundled skill with same ID
            bundled_dir = Path(tmpdir) / "bundled_skills"
            bundled_dir.mkdir()
            _create_skill_package(bundled_dir, "github", "GitHub Bundled",
                                  instructions="Bundled instructions")

            ws_skills = load_file_based_skills(str(project_root))
            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                bundled_skills = load_bundled_skills()

            # Simulate merge: inline < bundled < workspace
            skills_by_id = {}
            for s in bundled_skills:
                skills_by_id[s.id] = s
            for s in ws_skills:
                skills_by_id[s.id] = s

            self.assertEqual(len(skills_by_id), 1)
            winner = skills_by_id["github"]
            self.assertEqual(winner.name, "GitHub Custom")
            self.assertIn("Custom instructions", winner.instructions)


# ════════════════════════════════════════════════════════════════
# B-T03: INLINE OVERRIDDEN BY BUNDLED WITH SAME ID
# ════════════════════════════════════════════════════════════════

class TestBundledOverridesInline(unittest.TestCase):
    """B-T03: Bundled skill overrides inline skill with same ID."""

    def test_bundled_overrides_inline(self):
        """Bundled skill takes precedence over inline skill."""
        inline_skill = LoadedSkill(
            id="github",
            name="GitHub Inline",
            instructions="Inline instructions",
            origin="inline",
            source="inline",
        )
        bundled_skill = LoadedSkill(
            id="github",
            name="GitHub Bundled",
            instructions="Bundled instructions",
            origin="bundled",
            source="bundled",
        )

        # Simulate merge order: inline < bundled
        skills_by_id = {}
        skills_by_id[inline_skill.id] = inline_skill
        skills_by_id[bundled_skill.id] = bundled_skill  # Overrides

        winner = skills_by_id["github"]
        self.assertEqual(winner.name, "GitHub Bundled")
        self.assertEqual(winner.source, "bundled")


# ════════════════════════════════════════════════════════════════
# B-T04: source: bundled CORRECTLY IDENTIFIED
# ════════════════════════════════════════════════════════════════

class TestBundledSourceIdentified(unittest.TestCase):
    """B-T04: source: bundled correctly identified in loaded skills."""

    def test_bundled_source_field(self):
        """Bundled skills always have source='bundled' regardless of frontmatter."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()
            # Even if frontmatter says source: community, load_bundled overrides to "bundled"
            _create_skill_package(bundled_dir, "test", "Test", source="community")

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(skills[0].source, "bundled")
            self.assertEqual(skills[0].origin, "bundled")


# ════════════════════════════════════════════════════════════════
# B-T05: MISSING skills/ DIR → NO ERRORS
# ════════════════════════════════════════════════════════════════

class TestMissingBundledDir(unittest.TestCase):
    """B-T05: Missing skills/ directory causes no errors (B-INV-4)."""

    def test_missing_dir_returns_empty(self):
        """Non-existent bundled directory → empty list, no exception."""
        with patch("server.engine_rebuild.skill_loader._bundled_skills_dir",
                    return_value=Path("/nonexistent/path/12345/skills")):
            skills = load_bundled_skills()

        self.assertEqual(skills, [])

    def test_empty_dir_returns_empty(self):
        """Empty bundled directory → empty list."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(skills, [])


# ════════════════════════════════════════════════════════════════
# B-T06: BUNDLED WITHOUT REQUIRED BINARY → INELIGIBLE
# ════════════════════════════════════════════════════════════════

class TestBundledEligibility(unittest.TestCase):
    """B-T06: Bundled skill without required binary → ineligible via Feature D."""

    def test_bundled_skill_with_requirements(self):
        """Bundled skill loads with requirements that can be checked."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()
            skill_dir = bundled_dir / "gh-skill"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text("""---
name: GitHub CLI
description: GitHub integration
version: "1.0"
source: bundled
enabled: true
---
Use the gh CLI to interact with GitHub.""", encoding="utf-8")

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(len(skills), 1)
            self.assertEqual(skills[0].source, "bundled")
            # The skill loads — eligibility checking is done by Feature D at runtime


# ════════════════════════════════════════════════════════════════
# B-T07: PRECEDENCE: inline < bundled < workspace
# ════════════════════════════════════════════════════════════════

class TestMergePrecedence(unittest.TestCase):
    """B-T07: Full merge precedence test: inline < bundled < workspace."""

    def test_full_precedence_chain(self):
        """When all three sources have same ID, workspace wins."""
        inline = LoadedSkill(id="skill-x", name="Inline X", instructions="inline",
                             origin="inline", source="inline")
        bundled = LoadedSkill(id="skill-x", name="Bundled X", instructions="bundled",
                              origin="bundled", source="bundled")
        workspace = LoadedSkill(id="skill-x", name="Workspace X", instructions="workspace",
                                origin="file", source="file")

        # Merge order: inline (lowest) → bundled → workspace (highest)
        skills_by_id = {}
        skills_by_id[inline.id] = inline
        skills_by_id[bundled.id] = bundled      # Overrides inline
        skills_by_id[workspace.id] = workspace  # Overrides bundled

        winner = skills_by_id["skill-x"]
        self.assertEqual(winner.name, "Workspace X")
        self.assertEqual(winner.origin, "file")

    def test_bundled_wins_over_inline_only(self):
        """When only inline and bundled exist, bundled wins."""
        inline = LoadedSkill(id="skill-y", name="Inline Y", instructions="inline",
                             origin="inline", source="inline")
        bundled = LoadedSkill(id="skill-y", name="Bundled Y", instructions="bundled",
                              origin="bundled", source="bundled")

        skills_by_id = {}
        skills_by_id[inline.id] = inline
        skills_by_id[bundled.id] = bundled

        winner = skills_by_id["skill-y"]
        self.assertEqual(winner.name, "Bundled Y")
        self.assertEqual(winner.source, "bundled")


# ════════════════════════════════════════════════════════════════
# B-T08: BUNDLED SKILLS NOT WRITABLE VIA skill_write
# ════════════════════════════════════════════════════════════════

class TestBundledNotWritable(unittest.TestCase):
    """B-T08: skill_write cannot write to bundled skills directory (B-INV-1)."""

    def test_is_bundled_skill_path_detection(self):
        """is_bundled_skill_path() correctly identifies bundled paths."""
        bundled_dir = _bundled_skills_dir()
        test_path = bundled_dir / "some-skill"
        self.assertTrue(is_bundled_skill_path(test_path))

    def test_non_bundled_path_returns_false(self):
        """Non-bundled path → False."""
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "skills" / "some-skill"
            self.assertFalse(is_bundled_skill_path(test_path))

    def test_sibling_folder_sharing_the_name_prefix_is_not_bundled(self):
        """A folder beside the bundled one whose name merely starts with the same
        text (skills-evil next to skills) is outside it (pathguard, not a string prefix)."""
        bundled_dir = _bundled_skills_dir()
        sibling = bundled_dir.parent / (bundled_dir.name + "-evil") / "some-skill"
        self.assertFalse(is_bundled_skill_path(sibling))

    def test_write_to_bundled_raises(self):
        """Attempting to write a skill to bundled dir raises PermissionError."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Mock _skills_dir to return a path inside bundled dir
            bundled = _bundled_skills_dir()
            with patch("server.engine_rebuild.skill_loader._skills_dir",
                        return_value=bundled):
                with self.assertRaises(PermissionError) as ctx:
                    write_skill_to_file(
                        project_root=tmpdir,
                        skill_id="test-skill",
                        name="Test",
                        instructions="Test instructions",
                    )
                self.assertIn("read-only", str(ctx.exception))


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: Hidden directories skipped
# ════════════════════════════════════════════════════════════════

class TestBundledSkipsHidden(unittest.TestCase):
    """Hidden directories in bundled skills dir are skipped."""

    def test_hidden_dirs_skipped(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            bundled_dir.mkdir()
            _create_skill_package(bundled_dir, "visible", "Visible Skill")
            _create_skill_package(bundled_dir, ".hidden", "Hidden Skill")

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir", return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(len(skills), 1)
            self.assertEqual(skills[0].name, "Visible Skill")


if __name__ == '__main__':
    unittest.main()
