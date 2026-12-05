"""
Feature E: Extended Metadata Support — Tests

Tests for:
- E-T01: Flat format parses correctly
- E-T02: Extended format parses correctly
- E-T03: Auto-detection chooses correct parser
- E-T04: requires.bins → EligibilityRequirements.bins
- E-T05: requires.anyBins → EligibilityRequirements.any_bins
- E-T06: install specs parsed into InstallOption list
- E-T07: always: true propagated
- E-T08: emoji and homepage extracted
- E-T09: Missing metadata key → defaults
- E-T10: Existing skills unaffected (regression)
- E-T11: {baseDir} in body expanded to actual skill directory path
- E-T12: user_invocable: false → excluded from slash commands but in catalog
- E-T13: model_invocable: false → excluded from catalog but in slash commands

All tests use in-memory data or temp directories — no network calls.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_metadata import (
    SkillMetadata,
    parse_skill_metadata,
    expand_skill_templates,
)


# ════════════════════════════════════════════════════════════════
# E-T01: FLAT FORMAT PARSES CORRECTLY
# ════════════════════════════════════════════════════════════════

class TestFlatFormatParsing(unittest.TestCase):
    """Flat HyperRelay native format parses to correct SkillMetadata."""

    def test_basic_flat_format(self):
        """E-T01: Standard flat YAML frontmatter parses all fields."""
        fm = {
            "name": "Weather",
            "description": "Get weather forecasts",
            "version": "2.0",
            "author": "alice",
            "source": "community",
            "enabled": True,
            "required_tools": ["read_file", "fetch_url"],
            "permissions": {"network": "read", "filesystem": "none"},
            "tags": ["weather", "utility"],
        }
        meta = parse_skill_metadata(fm)

        self.assertEqual(meta.name, "Weather")
        self.assertEqual(meta.description, "Get weather forecasts")
        self.assertEqual(meta.version, "2.0")
        self.assertEqual(meta.author, "alice")
        self.assertEqual(meta.source, "community")
        self.assertTrue(meta.enabled)
        self.assertEqual(meta.required_tools, ["read_file", "fetch_url"])
        self.assertEqual(meta.permissions, {"network": "read", "filesystem": "none"})
        self.assertEqual(meta.tags, ["weather", "utility"])

    def test_flat_format_with_requirements(self):
        """Flat format with requires block parses eligibility."""
        fm = {
            "name": "GitHub CLI",
            "requires": {
                "bins": ["gh", "git"],
                "env": ["GITHUB_TOKEN"],
                "os": ["darwin", "linux"],
            },
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.requirements.bins, ["gh", "git"])
        self.assertEqual(meta.requirements.env, ["GITHUB_TOKEN"])
        self.assertEqual(meta.requirements.os, ["darwin", "linux"])


# ════════════════════════════════════════════════════════════════
# E-T02: EXTENDED FORMAT PARSES CORRECTLY
# ════════════════════════════════════════════════════════════════

class TestExtendedFormatParsing(unittest.TestCase):
    """Community-compatible nested metadata.pinpals format parses correctly."""

    def test_nested_pinpals_format(self):
        """E-T02: Nested metadata.pinpals structure parses all fields."""
        fm = {
            "name": "GitHub",
            "description": "GitHub integration",
            "version": "3.0",
            "author": "bob",
            "metadata": {
                "pinpals": {
                    "emoji": "🐙",
                    "always": False,
                    "requires": {
                        "bins": ["gh"],
                        "env": ["GITHUB_TOKEN"],
                    },
                    "install": [
                        {"kind": "brew", "package": "gh", "platforms": ["darwin"]},
                    ],
                    "user_invocable": True,
                    "model_invocable": False,
                }
            },
        }
        meta = parse_skill_metadata(fm)

        self.assertEqual(meta.name, "GitHub")
        self.assertEqual(meta.emoji, "🐙")
        self.assertFalse(meta.always_active)
        self.assertEqual(meta.requirements.bins, ["gh"])
        self.assertEqual(meta.requirements.env, ["GITHUB_TOKEN"])
        self.assertEqual(len(meta.install_specs), 1)
        self.assertEqual(meta.install_specs[0].kind, "brew")
        self.assertEqual(meta.install_specs[0].package, "gh")
        self.assertTrue(meta.user_invocable)
        self.assertFalse(meta.model_invocable)


# ════════════════════════════════════════════════════════════════
# E-T03: AUTO-DETECTION CHOOSES CORRECT PARSER
# ════════════════════════════════════════════════════════════════

class TestAutoDetection(unittest.TestCase):
    """Auto-detection correctly chooses flat vs extended parser."""

    def test_detects_flat_when_no_metadata_block(self):
        """E-T03: No metadata.pinpals → flat parser."""
        fm = {"name": "Simple", "description": "A simple skill"}
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.name, "Simple")
        # Should use flat parser defaults
        self.assertTrue(meta.user_invocable)
        self.assertTrue(meta.model_invocable)

    def test_detects_extended_when_metadata_pinpals_present(self):
        """metadata.pinpals present → extended parser."""
        fm = {
            "name": "Extended",
            "metadata": {"pinpals": {"emoji": "🔥"}},
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.name, "Extended")
        self.assertEqual(meta.emoji, "🔥")

    def test_empty_frontmatter_returns_defaults(self):
        """Empty dict → SkillMetadata with all defaults."""
        meta = parse_skill_metadata({})
        self.assertEqual(meta.name, "")
        self.assertTrue(meta.enabled)
        self.assertTrue(meta.user_invocable)
        self.assertTrue(meta.model_invocable)

    def test_none_frontmatter_returns_defaults(self):
        """None → SkillMetadata with all defaults."""
        meta = parse_skill_metadata(None)
        self.assertEqual(meta.name, "")
        self.assertTrue(meta.enabled)


# ════════════════════════════════════════════════════════════════
# E-T04: requires.bins → EligibilityRequirements.bins
# ════════════════════════════════════════════════════════════════

class TestRequirementsBins(unittest.TestCase):
    """Bins requirements parsed from both formats."""

    def test_bins_from_nested_format(self):
        """E-T04: requires.bins in nested format → EligibilityRequirements.bins."""
        fm = {
            "name": "Docker",
            "metadata": {
                "pinpals": {
                    "requires": {"bins": ["docker", "docker-compose"]},
                }
            },
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.requirements.bins, ["docker", "docker-compose"])

    def test_bins_from_flat_format(self):
        """requires.bins in flat format."""
        fm = {"name": "Git", "requires": {"bins": ["git"]}}
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.requirements.bins, ["git"])


# ════════════════════════════════════════════════════════════════
# E-T05: requires.anyBins → EligibilityRequirements.any_bins
# ════════════════════════════════════════════════════════════════

class TestRequirementsAnyBins(unittest.TestCase):
    """anyBins requirements parsed from both formats."""

    def test_any_bins_from_nested_format(self):
        """E-T05: requires.anyBins in nested format → any_bins."""
        fm = {
            "name": "Python Runner",
            "metadata": {
                "pinpals": {
                    "requires": {"anyBins": ["python3", "python", "py"]},
                }
            },
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.requirements.any_bins, ["python3", "python", "py"])


# ════════════════════════════════════════════════════════════════
# E-T06: install specs parsed into InstallOption list
# ════════════════════════════════════════════════════════════════

class TestInstallSpecs(unittest.TestCase):
    """Install specs parsed from metadata into InstallOption list."""

    def test_install_specs_from_nested(self):
        """E-T06: install array in pinpals block → InstallOption list."""
        fm = {
            "name": "GH",
            "metadata": {
                "pinpals": {
                    "install": [
                        {"kind": "brew", "package": "gh", "platforms": ["darwin"]},
                        {"kind": "winget", "package": "GitHub.cli", "platforms": ["win32"]},
                        {"kind": "apt", "package": "gh"},
                    ],
                }
            },
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(len(meta.install_specs), 3)
        self.assertEqual(meta.install_specs[0].kind, "brew")
        self.assertEqual(meta.install_specs[0].package, "gh")
        self.assertEqual(meta.install_specs[0].platforms, ["darwin"])
        self.assertEqual(meta.install_specs[1].kind, "winget")
        self.assertEqual(meta.install_specs[2].kind, "apt")

    def test_install_specs_from_flat(self):
        """install array in flat format."""
        fm = {
            "name": "Tool",
            "install": [{"kind": "pip", "package": "tool-x"}],
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(len(meta.install_specs), 1)
        self.assertEqual(meta.install_specs[0].kind, "pip")


# ════════════════════════════════════════════════════════════════
# E-T07: always: true propagated
# ════════════════════════════════════════════════════════════════

class TestAlwaysActive(unittest.TestCase):
    """always: true field propagated to SkillMetadata."""

    def test_always_true_from_nested(self):
        """E-T07: always: true in pinpals block → always_active=True."""
        fm = {
            "name": "Safety",
            "metadata": {"pinpals": {"always": True}},
        }
        meta = parse_skill_metadata(fm)
        self.assertTrue(meta.always_active)

    def test_always_true_from_flat(self):
        """always: true in flat format."""
        fm = {"name": "Safety", "always": True}
        meta = parse_skill_metadata(fm)
        self.assertTrue(meta.always_active)

    def test_always_defaults_to_false(self):
        """Missing always → False."""
        fm = {"name": "Regular"}
        meta = parse_skill_metadata(fm)
        self.assertFalse(meta.always_active)


# ════════════════════════════════════════════════════════════════
# E-T08: emoji and homepage extracted
# ════════════════════════════════════════════════════════════════

class TestEmojiAndHomepage(unittest.TestCase):
    """Emoji and homepage fields extracted from metadata."""

    def test_emoji_from_nested(self):
        """E-T08: emoji in pinpals block → SkillMetadata.emoji."""
        fm = {
            "name": "Fire",
            "metadata": {"pinpals": {"emoji": "🔥", "homepage": "https://fire.dev"}},
        }
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.emoji, "🔥")
        self.assertEqual(meta.homepage, "https://fire.dev")

    def test_emoji_from_flat(self):
        """emoji in flat format."""
        fm = {"name": "Star", "emoji": "⭐", "homepage": "https://star.io"}
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.emoji, "⭐")
        self.assertEqual(meta.homepage, "https://star.io")

    def test_url_fallback_for_homepage(self):
        """'url' field used as fallback for homepage."""
        fm = {"name": "Link", "url": "https://link.dev"}
        meta = parse_skill_metadata(fm)
        self.assertEqual(meta.homepage, "https://link.dev")


# ════════════════════════════════════════════════════════════════
# E-T09: Missing metadata key → defaults
# ════════════════════════════════════════════════════════════════

class TestMissingKeysDefaults(unittest.TestCase):
    """Missing metadata keys produce sensible defaults."""

    def test_minimal_frontmatter(self):
        """E-T09: Only name provided → all other fields use defaults."""
        fm = {"name": "Minimal"}
        meta = parse_skill_metadata(fm)

        self.assertEqual(meta.name, "Minimal")
        self.assertEqual(meta.description, "")
        self.assertEqual(meta.version, "1.0")
        self.assertEqual(meta.author, "")
        self.assertEqual(meta.source, "user")
        self.assertTrue(meta.enabled)
        self.assertEqual(meta.emoji, "")
        self.assertEqual(meta.homepage, "")
        self.assertEqual(meta.tags, [])
        self.assertEqual(meta.required_tools, [])
        self.assertEqual(meta.permissions, {})
        self.assertFalse(meta.always_active)
        self.assertTrue(meta.user_invocable)
        self.assertTrue(meta.model_invocable)
        self.assertFalse(meta.has_scripts)
        self.assertEqual(meta.script_files, [])
        self.assertEqual(meta.skill_key, "")
        self.assertEqual(meta.install_specs, [])


# ════════════════════════════════════════════════════════════════
# E-T10: Existing skills unaffected (regression)
# ════════════════════════════════════════════════════════════════

class TestExistingSkillsRegression(unittest.TestCase):
    """Existing flat-format skills parse identically (E-INV-3)."""

    def test_real_world_flat_skill(self):
        """E-T10: A real-world flat skill frontmatter parses correctly."""
        fm = {
            "name": "explain-code",
            "description": "Explains code with diagrams",
            "version": "1.0",
            "author": "user",
            "source": "user",
            "required_tools": ["read_file", "search"],
            "permissions": {"filesystem": "read"},
            "tags": ["code", "explanation"],
            "enabled": True,
        }
        meta = parse_skill_metadata(fm)

        self.assertEqual(meta.name, "explain-code")
        self.assertEqual(meta.description, "Explains code with diagrams")
        self.assertEqual(meta.version, "1.0")
        self.assertEqual(meta.author, "user")
        self.assertEqual(meta.required_tools, ["read_file", "search"])
        self.assertEqual(meta.permissions, {"filesystem": "read"})
        self.assertEqual(meta.tags, ["code", "explanation"])
        self.assertTrue(meta.enabled)
        # Defaults for fields not in flat format
        self.assertTrue(meta.user_invocable)
        self.assertTrue(meta.model_invocable)
        self.assertFalse(meta.always_active)

    def test_disabled_skill_stays_disabled(self):
        """enabled: false in flat format → enabled=False."""
        fm = {"name": "Disabled", "enabled": False}
        meta = parse_skill_metadata(fm)
        self.assertFalse(meta.enabled)


# ════════════════════════════════════════════════════════════════
# E-T11: {baseDir} in body expanded to actual skill directory path
# ════════════════════════════════════════════════════════════════

class TestBaseDirectoryExpansion(unittest.TestCase):
    """{baseDir} template variable expanded in instruction body."""

    def test_basedir_expansion(self):
        """E-T11: {baseDir} replaced with actual resolved path."""
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir) / "my-skill"
            skill_dir.mkdir()

            body = "Read the file at {baseDir}/data.json and process it."
            expanded = expand_skill_templates(body, skill_dir)

            resolved_path = str(skill_dir.resolve())
            self.assertIn(resolved_path, expanded)
            self.assertNotIn("{baseDir}", expanded)

    def test_multiple_basedir_occurrences(self):
        """Multiple {baseDir} occurrences all expanded."""
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir) / "multi"
            skill_dir.mkdir()

            body = "Script at {baseDir}/run.py, config at {baseDir}/config.yaml"
            expanded = expand_skill_templates(body, skill_dir)

            resolved_path = str(skill_dir.resolve())
            self.assertEqual(expanded.count(resolved_path), 2)
            self.assertNotIn("{baseDir}", expanded)

    def test_no_basedir_leaves_body_unchanged(self):
        """Body without {baseDir} → unchanged."""
        body = "Just some instructions without template vars."
        expanded = expand_skill_templates(body, Path("/tmp/skill"))
        self.assertEqual(expanded, body)

    def test_none_skill_dir_leaves_basedir_literal(self):
        """E-INV-5: None skill_dir → {baseDir} left as literal."""
        body = "Use {baseDir}/file.txt"
        expanded = expand_skill_templates(body, None)
        self.assertIn("{baseDir}", expanded)

    def test_empty_body(self):
        """Empty body → empty string."""
        self.assertEqual(expand_skill_templates("", Path("/tmp")), "")

    def test_none_body(self):
        """None body → None (falsy passthrough)."""
        self.assertIsNone(expand_skill_templates(None, Path("/tmp")))


# ════════════════════════════════════════════════════════════════
# E-T12: user_invocable: false → excluded from slash commands
# ════════════════════════════════════════════════════════════════

class TestUserInvocableToggle(unittest.TestCase):
    """user_invocable flag controls slash command visibility."""

    def test_user_invocable_false(self):
        """E-T12: user_invocable: false → slash commands skip, catalog includes."""
        fm = {
            "name": "Internal Router",
            "user_invocable": False,
            "model_invocable": True,
        }
        meta = parse_skill_metadata(fm)
        self.assertFalse(meta.user_invocable)
        self.assertTrue(meta.model_invocable)

    def test_user_invocable_defaults_true(self):
        """Missing user_invocable → True (E-INV-6)."""
        meta = parse_skill_metadata({"name": "Default"})
        self.assertTrue(meta.user_invocable)


# ════════════════════════════════════════════════════════════════
# E-T13: model_invocable: false → excluded from catalog
# ════════════════════════════════════════════════════════════════

class TestModelInvocableToggle(unittest.TestCase):
    """model_invocable flag controls catalog prompt visibility."""

    def test_model_invocable_false(self):
        """E-T13: model_invocable: false → catalog skips, slash commands include."""
        fm = {
            "name": "Admin Tool",
            "user_invocable": True,
            "model_invocable": False,
        }
        meta = parse_skill_metadata(fm)
        self.assertTrue(meta.user_invocable)
        self.assertFalse(meta.model_invocable)

    def test_model_invocable_from_nested(self):
        """model_invocable from pinpals block."""
        fm = {
            "name": "Hidden",
            "metadata": {"pinpals": {"model_invocable": False}},
        }
        meta = parse_skill_metadata(fm)
        self.assertFalse(meta.model_invocable)

    def test_both_false(self):
        """Both false → dormant skill."""
        fm = {
            "name": "Dormant",
            "user_invocable": False,
            "model_invocable": False,
        }
        meta = parse_skill_metadata(fm)
        self.assertFalse(meta.user_invocable)
        self.assertFalse(meta.model_invocable)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: Scripts directory detection
# ════════════════════════════════════════════════════════════════

class TestScriptsDetection(unittest.TestCase):
    """scripts/ directory detection in skill packages."""

    def test_scripts_dir_detected(self):
        """Skill with scripts/ directory → has_scripts=True, script_files populated."""
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir)
            scripts_dir = skill_dir / "scripts"
            scripts_dir.mkdir()
            (scripts_dir / "init_skill.py").write_text("# init")
            (scripts_dir / "package_skill.py").write_text("# package")

            meta = parse_skill_metadata({"name": "Creator"}, skill_dir=skill_dir)
            self.assertTrue(meta.has_scripts)
            self.assertEqual(meta.script_files, ["init_skill.py", "package_skill.py"])

    def test_no_scripts_dir(self):
        """Skill without scripts/ → has_scripts=False."""
        with tempfile.TemporaryDirectory() as tmpdir:
            meta = parse_skill_metadata({"name": "Simple"}, skill_dir=Path(tmpdir))
            self.assertFalse(meta.has_scripts)
            self.assertEqual(meta.script_files, [])

    def test_hidden_files_excluded(self):
        """Hidden files in scripts/ excluded."""
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir)
            scripts_dir = skill_dir / "scripts"
            scripts_dir.mkdir()
            (scripts_dir / "visible.py").write_text("# ok")
            (scripts_dir / ".hidden").write_text("# hidden")

            meta = parse_skill_metadata({"name": "Test"}, skill_dir=skill_dir)
            self.assertTrue(meta.has_scripts)
            self.assertEqual(meta.script_files, ["visible.py"])


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: to_dict serialization
# ════════════════════════════════════════════════════════════════

class TestSerialization(unittest.TestCase):
    """SkillMetadata.to_dict() returns correct structure."""

    def test_to_dict_contains_all_fields(self):
        """to_dict has all expected keys."""
        meta = parse_skill_metadata({"name": "Test", "emoji": "🧪"})
        d = meta.to_dict()

        expected_keys = {
            "name", "description", "version", "author", "source",
            "enabled", "emoji", "homepage", "tags", "required_tools",
            "permissions", "always_active", "user_invocable",
            "model_invocable", "has_scripts", "script_files",
            "skill_key", "install_specs",
        }
        self.assertTrue(expected_keys.issubset(set(d.keys())), f"Missing keys: {expected_keys - set(d.keys())}")
        self.assertEqual(d["name"], "Test")
        self.assertEqual(d["emoji"], "🧪")


if __name__ == '__main__':
    unittest.main()
