"""
Feature I: Slash Commands — Tests

Tests for:
- I-T01: sanitize_skill_command_name() normalizes correctly
- I-T02: Name collision resolved with _2 suffix
- I-T03: Reserved names excluded
- I-T04: Description truncated to 100 chars with …
- I-T05: user_invocable: false → excluded
- I-T06: Tool dispatch mode parsed from frontmatter
- I-T07: Slash command triggers correct skill (via spec lookup)
- I-T08: Autocomplete fuzzy match works
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_commands import (
    SkillCommandSpec,
    sanitize_skill_command_name,
    resolve_unique_command_name,
    truncate_description,
    parse_dispatch_mode,
    build_skill_command_specs,
    autocomplete_commands,
    SKILL_COMMAND_MAX_LENGTH,
    SKILL_COMMAND_DESCRIPTION_MAX_LENGTH,
    SKILL_COMMAND_FALLBACK,
    DEFAULT_RESERVED_NAMES,
    DISPATCH_DEFAULT,
    DISPATCH_TOOL,
    ARG_MODE_RAW,
    ARG_MODE_PARSED,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _make_skill(skill_id="test", name="Test", description="A test skill",
                user_invocable=True, enabled=True, emoji="", metadata=None):
    s = MagicMock()
    s.id = skill_id
    s.name = name
    s.description = description
    s.enabled = enabled
    s._user_invocable = user_invocable
    s._emoji = emoji
    s._metadata = metadata
    return s


# ════════════════════════════════════════════════════════════════
# I-T01: SANITIZE NORMALIZES CORRECTLY
# ════════════════════════════════════════════════════════════════

class TestSanitizeCommandName(unittest.TestCase):
    """I-T01: sanitize_skill_command_name() normalizes correctly."""

    def test_basic_lowercase(self):
        self.assertEqual(sanitize_skill_command_name("GitHub"), "github")

    def test_special_chars_replaced(self):
        self.assertEqual(sanitize_skill_command_name("my-skill!v2"), "my_skill_v2")

    def test_consecutive_underscores_collapsed(self):
        self.assertEqual(sanitize_skill_command_name("a---b___c"), "a_b_c")

    def test_leading_trailing_underscores_stripped(self):
        self.assertEqual(sanitize_skill_command_name("__test__"), "test")

    def test_max_length_enforced(self):
        long_name = "a" * 50
        result = sanitize_skill_command_name(long_name)
        self.assertLessEqual(len(result), SKILL_COMMAND_MAX_LENGTH)

    def test_empty_returns_fallback(self):
        self.assertEqual(sanitize_skill_command_name(""), SKILL_COMMAND_FALLBACK)
        self.assertEqual(sanitize_skill_command_name("!!!"), SKILL_COMMAND_FALLBACK)

    def test_spaces_and_mixed(self):
        self.assertEqual(sanitize_skill_command_name("My Cool Skill"), "my_cool_skill")

    def test_unicode_replaced(self):
        result = sanitize_skill_command_name("café")
        self.assertEqual(result, "caf")


# ════════════════════════════════════════════════════════════════
# I-T02: NAME COLLISION RESOLVED WITH _2 SUFFIX
# ════════════════════════════════════════════════════════════════

class TestNameCollisionResolution(unittest.TestCase):
    """I-T02: Name collision resolved with _2, _3 suffix."""

    def test_no_collision(self):
        self.assertEqual(resolve_unique_command_name("github", set()), "github")

    def test_collision_adds_suffix(self):
        used = {"github"}
        result = resolve_unique_command_name("github", used)
        self.assertEqual(result, "github_2")

    def test_multiple_collisions(self):
        used = {"github", "github_2", "github_3"}
        result = resolve_unique_command_name("github", used)
        self.assertEqual(result, "github_4")

    def test_suffix_respects_max_length(self):
        long_base = "a" * 32
        used = {long_base}
        result = resolve_unique_command_name(long_base, used)
        self.assertLessEqual(len(result), SKILL_COMMAND_MAX_LENGTH)
        self.assertNotEqual(result, long_base)


# ════════════════════════════════════════════════════════════════
# I-T03: RESERVED NAMES EXCLUDED
# ════════════════════════════════════════════════════════════════

class TestReservedNames(unittest.TestCase):
    """I-T03: Reserved names excluded from command generation."""

    def test_reserved_name_skipped(self):
        """Skill named 'help' → tries skill_id, if also reserved → excluded."""
        skill = _make_skill(skill_id="help", name="Help")
        specs = build_skill_command_specs([skill])
        # "help" is reserved, so the skill should be excluded
        names = [s.name for s in specs]
        self.assertNotIn("help", names)

    def test_non_reserved_passes(self):
        skill = _make_skill(skill_id="github", name="GitHub")
        specs = build_skill_command_specs([skill])
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].name, "github")

    def test_default_reserved_set(self):
        self.assertIn("help", DEFAULT_RESERVED_NAMES)
        self.assertIn("stop", DEFAULT_RESERVED_NAMES)
        self.assertIn("undo", DEFAULT_RESERVED_NAMES)


# ════════════════════════════════════════════════════════════════
# I-T04: DESCRIPTION TRUNCATED TO 100 CHARS WITH …
# ════════════════════════════════════════════════════════════════

class TestDescriptionTruncation(unittest.TestCase):
    """I-T04: Description truncated to 100 chars with …."""

    def test_short_description_unchanged(self):
        self.assertEqual(truncate_description("Short desc"), "Short desc")

    def test_long_description_truncated(self):
        long_desc = "a" * 200
        result = truncate_description(long_desc)
        self.assertEqual(len(result), SKILL_COMMAND_DESCRIPTION_MAX_LENGTH)
        self.assertTrue(result.endswith("\u2026"))

    def test_exactly_at_limit(self):
        exact = "a" * SKILL_COMMAND_DESCRIPTION_MAX_LENGTH
        self.assertEqual(truncate_description(exact), exact)

    def test_empty_description(self):
        self.assertEqual(truncate_description(""), "")
        self.assertEqual(truncate_description(None), "")

    def test_description_in_spec(self):
        skill = _make_skill(description="x" * 200)
        specs = build_skill_command_specs([skill])
        self.assertLessEqual(len(specs[0].description), SKILL_COMMAND_DESCRIPTION_MAX_LENGTH)


# ════════════════════════════════════════════════════════════════
# I-T05: user_invocable: false → EXCLUDED
# ════════════════════════════════════════════════════════════════

class TestUserInvocableExcluded(unittest.TestCase):
    """I-T05: user_invocable: false → excluded from commands."""

    def test_user_invocable_false_excluded(self):
        skill = _make_skill(skill_id="internal", name="Internal", user_invocable=False)
        specs = build_skill_command_specs([skill])
        self.assertEqual(len(specs), 0)

    def test_user_invocable_true_included(self):
        skill = _make_skill(skill_id="github", name="GitHub", user_invocable=True)
        specs = build_skill_command_specs([skill])
        self.assertEqual(len(specs), 1)

    def test_disabled_skill_excluded(self):
        skill = _make_skill(skill_id="disabled", name="Disabled", enabled=False)
        specs = build_skill_command_specs([skill])
        self.assertEqual(len(specs), 0)


# ════════════════════════════════════════════════════════════════
# I-T06: TOOL DISPATCH MODE PARSED FROM FRONTMATTER
# ════════════════════════════════════════════════════════════════

class TestDispatchModeParsing(unittest.TestCase):
    """I-T06: Tool dispatch mode parsed from frontmatter."""

    def test_default_dispatch(self):
        kind, tool, mode = parse_dispatch_mode({})
        self.assertEqual(kind, DISPATCH_DEFAULT)
        self.assertEqual(tool, "")
        self.assertEqual(mode, ARG_MODE_PARSED)

    def test_tool_dispatch(self):
        fm = {
            "command-dispatch": "tool",
            "command-tool": "exec",
            "command-arg-mode": "raw",
        }
        kind, tool, mode = parse_dispatch_mode(fm)
        self.assertEqual(kind, DISPATCH_TOOL)
        self.assertEqual(tool, "exec")
        self.assertEqual(mode, ARG_MODE_RAW)

    def test_invalid_dispatch_kind_falls_to_default(self):
        kind, _, _ = parse_dispatch_mode({"command-dispatch": "invalid"})
        self.assertEqual(kind, DISPATCH_DEFAULT)

    def test_dispatch_in_spec(self):
        metadata = {
            "command-dispatch": "tool",
            "command-tool": "terminal",
            "command-arg-mode": "raw",
        }
        skill = _make_skill(skill_id="runner", name="Runner", metadata=metadata)
        # Attach raw_frontmatter to metadata mock
        skill._metadata = MagicMock()
        skill._metadata.raw_frontmatter = metadata
        specs = build_skill_command_specs([skill])
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].dispatch_kind, DISPATCH_TOOL)
        self.assertEqual(specs[0].dispatch_tool, "terminal")
        self.assertEqual(specs[0].arg_mode, ARG_MODE_RAW)


# ════════════════════════════════════════════════════════════════
# I-T07: SLASH COMMAND TRIGGERS CORRECT SKILL
# ════════════════════════════════════════════════════════════════

class TestCommandSkillMapping(unittest.TestCase):
    """I-T07: Slash command maps to correct skill."""

    def test_spec_maps_to_skill(self):
        skills = [
            _make_skill(skill_id="github", name="GitHub", description="GitHub CLI"),
            _make_skill(skill_id="docker", name="Docker", description="Docker mgmt"),
        ]
        specs = build_skill_command_specs(skills)
        spec_map = {s.name: s for s in specs}

        self.assertIn("github", spec_map)
        self.assertEqual(spec_map["github"].skill_id, "github")
        self.assertIn("docker", spec_map)
        self.assertEqual(spec_map["docker"].skill_id, "docker")

    def test_emoji_preserved(self):
        skill = _make_skill(skill_id="fire", name="Fire", emoji="🔥")
        specs = build_skill_command_specs([skill])
        self.assertEqual(specs[0].emoji, "🔥")


# ════════════════════════════════════════════════════════════════
# I-T08: AUTOCOMPLETE FUZZY MATCH WORKS
# ════════════════════════════════════════════════════════════════

class TestAutocompleteFuzzyMatch(unittest.TestCase):
    """I-T08: Autocomplete fuzzy match works."""

    def test_prefix_match(self):
        specs = [
            SkillCommandSpec(name="github", skill_id="github", skill_name="GitHub", description="GitHub CLI"),
            SkillCommandSpec(name="docker", skill_id="docker", skill_name="Docker", description="Docker mgmt"),
            SkillCommandSpec(name="git_flow", skill_id="git-flow", skill_name="Git Flow", description="Git workflow"),
        ]
        results = autocomplete_commands("git", specs)
        # github and git_flow should match, docker should not
        names = [r.name for r in results]
        self.assertIn("github", names)
        self.assertIn("git_flow", names)

    def test_empty_query_returns_all(self):
        specs = [
            SkillCommandSpec(name="a", skill_id="a", skill_name="A", description=""),
            SkillCommandSpec(name="b", skill_id="b", skill_name="B", description=""),
        ]
        results = autocomplete_commands("", specs)
        self.assertEqual(len(results), 2)

    def test_description_match(self):
        specs = [
            SkillCommandSpec(name="weather", skill_id="weather", skill_name="Weather", description="Get weather forecasts"),
        ]
        results = autocomplete_commands("forecast", specs)
        self.assertEqual(len(results), 1)

    def test_max_results_limit(self):
        specs = [
            SkillCommandSpec(name=f"s{i}", skill_id=f"s{i}", skill_name=f"S{i}", description="match")
            for i in range(20)
        ]
        results = autocomplete_commands("match", specs, max_results=5)
        self.assertLessEqual(len(results), 5)

    def test_no_match_returns_empty(self):
        specs = [
            SkillCommandSpec(name="github", skill_id="github", skill_name="GitHub", description="GitHub CLI"),
        ]
        results = autocomplete_commands("zzzznotfound", specs)
        self.assertEqual(len(results), 0)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: to_dict serialization
# ════════════════════════════════════════════════════════════════

class TestSpecSerialization(unittest.TestCase):
    """SkillCommandSpec.to_dict() returns correct structure."""

    def test_to_dict(self):
        spec = SkillCommandSpec(
            name="github", skill_id="github", skill_name="GitHub",
            description="GitHub CLI", emoji="🐙",
            dispatch_kind=DISPATCH_TOOL, dispatch_tool="exec", arg_mode=ARG_MODE_RAW,
        )
        d = spec.to_dict()
        self.assertEqual(d["name"], "github")
        self.assertEqual(d["skill_id"], "github")
        self.assertEqual(d["emoji"], "🐙")
        self.assertEqual(d["dispatch_kind"], "tool")
        self.assertEqual(d["dispatch_tool"], "exec")
        self.assertEqual(d["arg_mode"], "raw")


if __name__ == '__main__':
    unittest.main()
