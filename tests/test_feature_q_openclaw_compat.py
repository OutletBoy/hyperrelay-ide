"""
Feature Q: Community Skill Format Compatibility — Tests

Tests for:
- Q-T01: PyYAML parses community JSON-in-YAML metadata correctly
- Q-T02: _apply_openclaw_compat auto-maps bins → run_terminal + shell:execute
- Q-T03: _apply_openclaw_compat is no-op for non-community-format skills
- Q-T04: EligibilityRequirements.from_metadata handles metadata.openclaw.requires
- Q-T05: EligibilityRequirements.from_metadata handles community primaryEnv
- Q-T06: InstallOption.from_dict handles 'formula' field (community compat)
- Q-T07: Flat format skills still parse identically (zero regression)
- Q-T08: parse_skill_md falls back to lightweight parser gracefully
- Q-T09: Community skill loads via load_file_based_skills with correct fields
- Q-T10: parse_skill_metadata detects and routes metadata.openclaw
- Q-T11: _parse_openclaw_format extracts all fields correctly
- Q-T12: Bundled skills still load with source='bundled' (zero regression)
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine_rebuild.skill_loader import (
    LoadedSkill,
    SkillPermissions,
    parse_skill_md,
    _apply_openclaw_compat,
    _parse_frontmatter_lightweight,
    load_file_based_skills,
    load_bundled_skills,
    _HAS_PYYAML,
)
from server.engine.skill_eligibility import (
    EligibilityRequirements,
    InstallOption,
)
from server.engine.skill_metadata import (
    parse_skill_metadata,
    SkillMetadata,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

OPENCLAW_SKILL_MD = """---
name: obsidian
description: Work with Obsidian vaults (plain Markdown notes).
homepage: https://help.obsidian.md
metadata:
  {
    "openclaw":
      {
        "emoji": "💎",
        "requires": { "bins": ["obsidian-cli"] },
        "install":
          [
            {
              "id": "brew",
              "kind": "brew",
              "formula": "yakitrak/yakitrak/obsidian-cli",
              "bins": ["obsidian-cli"],
              "label": "Install obsidian-cli (brew)",
            },
          ],
      },
  }
---

# Obsidian

Obsidian vault = a normal folder on disk.
"""

OPENCLAW_SKILL_WITH_ENV = """---
name: openai-image-gen
description: Batch-generate images via OpenAI Images API.
homepage: https://platform.openai.com/docs/api-reference/images
metadata:
  {
    "openclaw":
      {
        "emoji": "🖼️",
        "requires": { "bins": ["python3"], "env": ["OPENAI_API_KEY"] },
        "primaryEnv": "OPENAI_API_KEY",
        "install":
          [
            {
              "id": "python-brew",
              "kind": "brew",
              "formula": "python",
              "bins": ["python3"],
              "label": "Install Python (brew)",
            },
          ],
      },
  }
---

# OpenAI Image Gen

Generate images via the OpenAI Images API.
"""

FLAT_SKILL_MD = """---
name: GitHub
description: GitHub CLI integration
emoji: 🐙
version: "1.0"
source: ported/openclaw
requires:
  bins:
    - gh
install:
  - kind: brew
    package: gh
  - kind: winget
    package: GitHub.cli
---

# GitHub CLI Skill

Use the `gh` CLI to interact with GitHub.
"""

SIMPLE_FLAT_SKILL = """---
name: Test Skill
description: A simple test skill
version: "1.0"
source: user
enabled: true
---
Do the thing.
"""


def _create_skill_dir(parent: Path, skill_id: str, content: str) -> Path:
    skill_dir = parent / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    return skill_dir


# ════════════════════════════════════════════════════════════════
# Q-T01: PyYAML PARSES COMMUNITY JSON-IN-YAML
# ════════════════════════════════════════════════════════════════

class TestPyYAMLParsesOpenClaw(unittest.TestCase):
    """Q-T01: PyYAML correctly parses community JSON-in-YAML metadata."""

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_openclaw_metadata_parsed(self):
        meta, body = parse_skill_md(OPENCLAW_SKILL_MD)
        self.assertEqual(meta["name"], "obsidian")
        self.assertEqual(meta["homepage"], "https://help.obsidian.md")
        self.assertIn("metadata", meta)
        self.assertIn("openclaw", meta["metadata"])
        oc = meta["metadata"]["openclaw"]
        self.assertEqual(oc["requires"]["bins"], ["obsidian-cli"])
        self.assertIsInstance(oc["install"], list)
        self.assertEqual(len(oc["install"]), 1)
        self.assertEqual(oc["install"][0]["kind"], "brew")
        self.assertEqual(oc["install"][0]["formula"], "yakitrak/yakitrak/obsidian-cli")
        self.assertIn("Obsidian", body)

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_openclaw_with_env_parsed(self):
        meta, body = parse_skill_md(OPENCLAW_SKILL_WITH_ENV)
        oc = meta["metadata"]["openclaw"]
        self.assertEqual(oc["requires"]["bins"], ["python3"])
        self.assertEqual(oc["requires"]["env"], ["OPENAI_API_KEY"])
        self.assertEqual(oc["primaryEnv"], "OPENAI_API_KEY")


# ════════════════════════════════════════════════════════════════
# Q-T02: AUTO-MAPPING BINS → RUN_TERMINAL + SHELL:EXECUTE
# ════════════════════════════════════════════════════════════════

class TestApplyOpenClawCompat(unittest.TestCase):
    """Q-T02: _apply_openclaw_compat auto-maps bins correctly (community format)."""

    def test_bins_auto_maps_run_terminal(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_MD)
        rt, perms, tags = _apply_openclaw_compat(
            meta, [], SkillPermissions(), []
        )
        self.assertIn("run_terminal", rt)
        self.assertEqual(perms.shell, "execute")
        self.assertIn("openclaw", tags)

    def test_no_duplicate_run_terminal(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_MD)
        rt, _, _ = _apply_openclaw_compat(
            meta, ["run_terminal"], SkillPermissions(), []
        )
        self.assertEqual(rt.count("run_terminal"), 1)


# ════════════════════════════════════════════════════════════════
# Q-T03: NO-OP FOR NON-COMMUNITY-FORMAT SKILLS
# ════════════════════════════════════════════════════════════════

class TestCompatNoOpForFlat(unittest.TestCase):
    """Q-T03: _apply_openclaw_compat is no-op for flat-format (non-community) skills."""

    def test_flat_skill_unchanged(self):
        meta, _ = parse_skill_md(SIMPLE_FLAT_SKILL)
        original_tools = ["read_file"]
        original_perms = SkillPermissions(filesystem="read")
        original_tags = ["test"]
        rt, perms, tags = _apply_openclaw_compat(
            meta, original_tools, original_perms, original_tags
        )
        self.assertEqual(rt, original_tools)
        self.assertEqual(perms.filesystem, "read")
        self.assertEqual(perms.shell, "none")
        self.assertEqual(tags, original_tags)


# ════════════════════════════════════════════════════════════════
# Q-T04: ELIGIBILITY FROM COMMUNITY FORMAT METADATA
# ════════════════════════════════════════════════════════════════

class TestEligibilityOpenClaw(unittest.TestCase):
    """Q-T04: EligibilityRequirements.from_metadata handles community format."""

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_bins_extracted(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_MD)
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.bins, ["obsidian-cli"])

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_env_extracted(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_WITH_ENV)
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.bins, ["python3"])
        self.assertEqual(reqs.env, ["OPENAI_API_KEY"])

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_install_specs_with_formula(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_MD)
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(len(reqs.install_specs), 1)
        self.assertEqual(reqs.install_specs[0].kind, "brew")
        self.assertEqual(reqs.install_specs[0].package, "yakitrak/yakitrak/obsidian-cli")


# ════════════════════════════════════════════════════════════════
# Q-T05: COMMUNITY FORMAT primaryEnv AT TOP LEVEL
# ════════════════════════════════════════════════════════════════

class TestOpenClawPrimaryEnv(unittest.TestCase):
    """Q-T05: primaryEnv at community format top level is extracted."""

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_primary_env_from_openclaw_level(self):
        meta, _ = parse_skill_md(OPENCLAW_SKILL_WITH_ENV)
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.primary_env, "OPENAI_API_KEY")


# ════════════════════════════════════════════════════════════════
# Q-T06: INSTALLOPTION HANDLES FORMULA FIELD
# ════════════════════════════════════════════════════════════════

class TestInstallOptionFormula(unittest.TestCase):
    """Q-T06: InstallOption.from_dict handles 'formula' as fallback."""

    def test_formula_maps_to_package(self):
        spec = InstallOption.from_dict({
            "kind": "brew",
            "formula": "yakitrak/yakitrak/obsidian-cli",
        })
        self.assertEqual(spec.kind, "brew")
        self.assertEqual(spec.package, "yakitrak/yakitrak/obsidian-cli")

    def test_package_takes_precedence(self):
        spec = InstallOption.from_dict({
            "kind": "brew",
            "package": "real-package",
            "formula": "formula-ignored",
        })
        self.assertEqual(spec.package, "real-package")


# ════════════════════════════════════════════════════════════════
# Q-T07: FLAT FORMAT ZERO REGRESSION
# ════════════════════════════════════════════════════════════════

class TestFlatFormatRegression(unittest.TestCase):
    """Q-T07: Flat-format skills parse identically after PyYAML upgrade."""

    def test_simple_flat_skill(self):
        meta, body = parse_skill_md(SIMPLE_FLAT_SKILL)
        self.assertEqual(meta["name"], "Test Skill")
        self.assertEqual(meta["description"], "A simple test skill")
        self.assertEqual(meta["version"], "1.0")
        self.assertEqual(meta["source"], "user")
        self.assertTrue(meta["enabled"])
        self.assertIn("Do the thing", body)

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_flat_with_nested_requires(self):
        """PyYAML correctly parses flat YAML with nested lists."""
        meta, body = parse_skill_md(FLAT_SKILL_MD)
        self.assertEqual(meta["name"], "GitHub")
        self.assertEqual(meta["source"], "ported/openclaw")
        # PyYAML handles nested lists properly
        self.assertIn("requires", meta)
        self.assertEqual(meta["requires"]["bins"], ["gh"])
        # Install specs also parsed
        self.assertIsInstance(meta.get("install"), list)
        self.assertEqual(len(meta["install"]), 2)
        self.assertIn("GitHub CLI Skill", body)


# ════════════════════════════════════════════════════════════════
# Q-T08: LIGHTWEIGHT FALLBACK
# ════════════════════════════════════════════════════════════════

class TestLightweightFallback(unittest.TestCase):
    """Q-T08: Lightweight parser still works as fallback."""

    def test_lightweight_parses_flat(self):
        frontmatter = 'name: Test\ndescription: A test\nversion: "1.0"'
        meta = _parse_frontmatter_lightweight(frontmatter)
        self.assertEqual(meta["name"], "Test")
        self.assertEqual(meta["description"], "A test")
        self.assertEqual(meta["version"], "1.0")


# ════════════════════════════════════════════════════════════════
# Q-T09: FULL LOAD COMMUNITY FORMAT SKILL
# ════════════════════════════════════════════════════════════════

class TestFullLoadOpenClaw(unittest.TestCase):
    """Q-T09: Community format skill loads via load_file_based_skills."""

    def test_openclaw_skill_loads_with_automap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            project_root = Path(tmpdir)
            skills_dir = project_root / ".pinpals" / "skills"
            _create_skill_dir(skills_dir, "obsidian", OPENCLAW_SKILL_MD)

            skills = load_file_based_skills(str(project_root))
            self.assertEqual(len(skills), 1)
            s = skills[0]
            self.assertEqual(s.id, "obsidian")
            self.assertEqual(s.name, "obsidian")
            self.assertIn("run_terminal", s.required_tools)
            self.assertEqual(s.permissions.shell, "execute")
            self.assertIn("openclaw", s.tags)
            self.assertIn("Obsidian", s.instructions)


# ════════════════════════════════════════════════════════════════
# Q-T10: parse_skill_metadata DETECTS COMMUNITY FORMAT
# ════════════════════════════════════════════════════════════════

class TestParseSkillMetadataOpenClaw(unittest.TestCase):
    """Q-T10: parse_skill_metadata routes community format correctly."""

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_openclaw_detected(self):
        meta_dict, _ = parse_skill_md(OPENCLAW_SKILL_MD)
        sm = parse_skill_metadata(meta_dict)
        self.assertEqual(sm.name, "obsidian")
        self.assertIn("openclaw", sm.tags)
        self.assertIn("run_terminal", sm.required_tools)
        self.assertEqual(sm.permissions.get("shell"), "execute")
        self.assertEqual(sm.source, "community")  # community format default


# ════════════════════════════════════════════════════════════════
# Q-T11: COMMUNITY FORMAT PARSER FIELDS
# ════════════════════════════════════════════════════════════════

class TestParseOpenClawFormatFields(unittest.TestCase):
    """Q-T11: _parse_openclaw_format extracts all community format fields."""

    @unittest.skipUnless(_HAS_PYYAML, "PyYAML not installed")
    def test_all_fields_extracted(self):
        meta_dict, _ = parse_skill_md(OPENCLAW_SKILL_WITH_ENV)
        sm = parse_skill_metadata(meta_dict)
        self.assertEqual(sm.name, "openai-image-gen")
        self.assertEqual(sm.homepage, "https://platform.openai.com/docs/api-reference/images")
        self.assertIn("openclaw", sm.tags)
        self.assertEqual(sm.requirements.bins, ["python3"])
        self.assertEqual(sm.requirements.env, ["OPENAI_API_KEY"])
        self.assertEqual(sm.requirements.primary_env, "OPENAI_API_KEY")
        self.assertEqual(len(sm.install_specs), 1)
        self.assertEqual(sm.install_specs[0].package, "python")


# ════════════════════════════════════════════════════════════════
# Q-T12: BUNDLED SKILLS ZERO REGRESSION
# ════════════════════════════════════════════════════════════════

class TestBundledSkillsRegression(unittest.TestCase):
    """Q-T12: Bundled flat-format skills still load correctly."""

    def test_bundled_flat_skill_loads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bundled_dir = Path(tmpdir) / "skills"
            _create_skill_dir(bundled_dir, "test-skill", SIMPLE_FLAT_SKILL)

            with patch("server.engine_rebuild.skill_loader._bundled_skills_dir",
                        return_value=bundled_dir):
                skills = load_bundled_skills()

            self.assertEqual(len(skills), 1)
            s = skills[0]
            self.assertEqual(s.name, "Test Skill")
            self.assertEqual(s.source, "bundled")
            self.assertEqual(s.origin, "bundled")
            # No community format tag since it's a flat skill
            self.assertNotIn("openclaw", s.tags)


if __name__ == '__main__':
    unittest.main()
