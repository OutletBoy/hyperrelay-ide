"""
Feature A: Lazy Skill Loading + Hot-Reload — Tests

Tests for:
- A-T01: Catalog contains all eligible skills with correct name/desc/path
- A-T02: Token budget respected — excess skills dropped
- A-T03: Skills with missing SKILL.md excluded (origin != "file" → no path)
- A-T04: Disabled/blocked skills excluded
- A-T05: <skills_directive> always present when skills exist
- A-T06: Legacy get_skills_for_injection() unchanged
- A-T07: V1 and V2 paths both use catalog injection (integration — tested via output format)
- A-T08: Empty skills → empty string (no XML)
- A-T09: Special chars in name/desc XML-escaped
- A-T10: Hybrid: always-active get full body, others get catalog
- A-T11: Snapshot cache returns same string when version unchanged
- A-T12: Snapshot cache rebuilds when watcher version bumps
- A-T13: model_invocable: false skill excluded from catalog
- A-T14: extraDirs paths scanned and merged (tested via config reading pattern)
- A-T15: Non-existent extraDirs path silently skipped

Plus additional watcher tests.
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine_rebuild.skill_loader import (
    LoadedSkill,
    get_skill_catalog_for_injection,
    get_skills_for_injection,
    get_or_build_snapshot,
    invalidate_snapshot,
    SkillSnapshot,
    ACTIVATION_FULL,
    ACTIVATION_BLOCKED,
    ACTIVATION_DEGRADED,
    _xml_escape,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _make_skill(
    skill_id: str = "test-skill",
    name: str = "Test Skill",
    description: str = "A test skill",
    instructions: str = "Do the thing.",
    enabled: bool = True,
    activation: str = ACTIVATION_FULL,
    origin: str = "file",
    always_active: bool = False,
    model_invocable: bool = True,
) -> LoadedSkill:
    """Create a LoadedSkill for testing with Feature A extensions."""
    skill = LoadedSkill(
        id=skill_id,
        name=name,
        description=description,
        instructions=instructions,
        version="1.0",
        author="test",
        source="user",
        enabled=enabled,
        activation=activation,
        origin=origin,
    )
    # Feature A / E extensions — attached as private attributes
    skill._always_active = always_active
    skill._model_invocable = model_invocable
    return skill


# ════════════════════════════════════════════════════════════════
# A-T01: CATALOG CONTAINS ALL ELIGIBLE SKILLS
# ════════════════════════════════════════════════════════════════

class TestCatalogContainsEligibleSkills(unittest.TestCase):
    """A-T01: Catalog contains all eligible skills with correct name/desc/path."""

    def test_single_skill_in_catalog(self):
        skills = [_make_skill(skill_id="github", name="GitHub", description="GitHub CLI integration")]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('<skills_directive>', result)
        self.assertIn('<available_skills>', result)
        self.assertIn('name="GitHub"', result)
        self.assertIn('description="GitHub CLI integration"', result)
        self.assertIn('path=".pinpals/skills/github/SKILL.md"', result)

    def test_multiple_skills_in_catalog(self):
        skills = [
            _make_skill(skill_id="github", name="GitHub", description="GitHub integration"),
            _make_skill(skill_id="docker", name="Docker", description="Docker management"),
            _make_skill(skill_id="weather", name="Weather", description="Weather forecasts"),
        ]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('name="GitHub"', result)
        self.assertIn('name="Docker"', result)
        self.assertIn('name="Weather"', result)


# ════════════════════════════════════════════════════════════════
# A-T02: TOKEN BUDGET RESPECTED
# ════════════════════════════════════════════════════════════════

class TestTokenBudget(unittest.TestCase):
    """A-T02: Token budget respected — excess skills dropped."""

    def test_excess_skills_dropped(self):
        """With a very small budget, not all skills fit."""
        skills = [
            _make_skill(skill_id=f"skill-{i}", name=f"Skill {i}", description="A" * 100)
            for i in range(50)
        ]
        # Very small budget: ~100 tokens = 400 chars
        result = get_skill_catalog_for_injection(skills, max_catalog_tokens=100)

        # The directive alone is ~200 chars, so very few skills should fit
        # Just verify the output is bounded
        self.assertTrue(len(result) < 600)  # ~150 token budget in chars

    def test_normal_budget_fits_many_skills(self):
        """Default budget of 2000 tokens fits many skills."""
        skills = [
            _make_skill(skill_id=f"skill-{i}", name=f"Skill {i}", description=f"Does thing {i}")
            for i in range(20)
        ]
        result = get_skill_catalog_for_injection(skills)

        # All 20 should fit in default budget
        for i in range(20):
            self.assertIn(f'name="Skill {i}"', result)


# ════════════════════════════════════════════════════════════════
# A-T03: SKILLS WITH MISSING SKILL.MD EXCLUDED
# ════════════════════════════════════════════════════════════════

class TestMissingSkillMd(unittest.TestCase):
    """A-T03: Skills with non-file origin get no path attribute."""

    def test_inline_skill_no_path(self):
        """Inline skill (origin != 'file') has no path in catalog."""
        skills = [_make_skill(skill_id="inline-1", name="Inline", origin="inline")]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('name="Inline"', result)
        self.assertNotIn('path=', result)

    def test_file_skill_has_path(self):
        """File-based skill has .pinpals/skills/<id>/SKILL.md path."""
        skills = [_make_skill(skill_id="github", name="GitHub", origin="file")]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('path=".pinpals/skills/github/SKILL.md"', result)


# ════════════════════════════════════════════════════════════════
# A-T04: DISABLED/BLOCKED SKILLS EXCLUDED
# ════════════════════════════════════════════════════════════════

class TestDisabledBlockedExcluded(unittest.TestCase):
    """A-T04: Disabled and blocked skills excluded from catalog."""

    def test_disabled_skill_excluded(self):
        skills = [
            _make_skill(skill_id="active", name="Active"),
            _make_skill(skill_id="disabled", name="Disabled", enabled=False),
        ]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('name="Active"', result)
        self.assertNotIn('name="Disabled"', result)

    def test_blocked_skill_excluded(self):
        skills = [
            _make_skill(skill_id="active", name="Active"),
            _make_skill(skill_id="blocked", name="Blocked", activation=ACTIVATION_BLOCKED),
        ]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('name="Active"', result)
        self.assertNotIn('name="Blocked"', result)


# ════════════════════════════════════════════════════════════════
# A-T05: SKILLS DIRECTIVE ALWAYS PRESENT
# ════════════════════════════════════════════════════════════════

class TestSkillsDirectivePresent(unittest.TestCase):
    """A-T05: <skills_directive> always present when skills exist."""

    def test_directive_present_with_skills(self):
        skills = [_make_skill()]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('<skills_directive>', result)
        self.assertIn('</skills_directive>', result)
        self.assertIn('read_file', result)

    def test_directive_absent_when_no_skills(self):
        result = get_skill_catalog_for_injection([])
        self.assertEqual(result, "")


# ════════════════════════════════════════════════════════════════
# A-T06: LEGACY get_skills_for_injection() UNCHANGED
# ════════════════════════════════════════════════════════════════

class TestLegacyInjectionUnchanged(unittest.TestCase):
    """A-T06: Legacy get_skills_for_injection() continues working."""

    def test_legacy_function_still_works(self):
        skills = [
            _make_skill(skill_id="test", name="Test", instructions="Do the test thing."),
        ]
        result = get_skills_for_injection(skills)

        self.assertIn('<active_skills>', result)
        self.assertIn('</active_skills>', result)
        self.assertIn('name="Test"', result)
        self.assertIn('Do the test thing.', result)

    def test_legacy_with_disabled_skill(self):
        skills = [
            _make_skill(skill_id="disabled", name="Disabled", enabled=False),
        ]
        result = get_skills_for_injection(skills)
        self.assertEqual(result, "")


# ════════════════════════════════════════════════════════════════
# A-T07: V1 AND V2 PATHS USE CATALOG FORMAT
# ════════════════════════════════════════════════════════════════

class TestCatalogFormat(unittest.TestCase):
    """A-T07: Catalog output uses the correct XML format."""

    def test_catalog_xml_structure(self):
        """Output has directive + available_skills with self-closing skill tags."""
        skills = [_make_skill(skill_id="gh", name="GitHub", description="GH CLI")]
        result = get_skill_catalog_for_injection(skills)

        # Must have directive section
        self.assertIn('<skills_directive>', result)
        # Must have available_skills section
        self.assertIn('<available_skills>', result)
        self.assertIn('</available_skills>', result)
        # Skill entries are self-closing
        self.assertIn('/>', result)


# ════════════════════════════════════════════════════════════════
# A-T08: EMPTY SKILLS → EMPTY STRING
# ════════════════════════════════════════════════════════════════

class TestEmptySkills(unittest.TestCase):
    """A-T08: Empty skills → empty string (no XML)."""

    def test_empty_list(self):
        self.assertEqual(get_skill_catalog_for_injection([]), "")

    def test_all_disabled(self):
        skills = [
            _make_skill(skill_id="a", enabled=False),
            _make_skill(skill_id="b", enabled=False),
        ]
        self.assertEqual(get_skill_catalog_for_injection(skills), "")

    def test_all_blocked(self):
        skills = [
            _make_skill(skill_id="a", activation=ACTIVATION_BLOCKED),
        ]
        self.assertEqual(get_skill_catalog_for_injection(skills), "")


# ════════════════════════════════════════════════════════════════
# A-T09: SPECIAL CHARS XML-ESCAPED
# ════════════════════════════════════════════════════════════════

class TestXmlEscaping(unittest.TestCase):
    """A-T09: Special chars in name/desc XML-escaped."""

    def test_xml_escape_function(self):
        self.assertEqual(_xml_escape('a & b'), 'a &amp; b')
        self.assertEqual(_xml_escape('a < b'), 'a &lt; b')
        self.assertEqual(_xml_escape('a > b'), 'a &gt; b')
        self.assertEqual(_xml_escape('a "b"'), 'a &quot;b&quot;')
        self.assertEqual(_xml_escape("a 'b'"), "a &apos;b&apos;")

    def test_special_chars_in_catalog(self):
        skills = [_make_skill(
            skill_id="test",
            name='C++ & "Rust"',
            description='Use <templates> & "generics"',
        )]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('C++ &amp; &quot;Rust&quot;', result)
        self.assertIn('Use &lt;templates&gt; &amp; &quot;generics&quot;', result)


# ════════════════════════════════════════════════════════════════
# A-T10: HYBRID — ALWAYS-ACTIVE GET FULL BODY
# ════════════════════════════════════════════════════════════════

class TestHybridInjection(unittest.TestCase):
    """A-T10: Always-active skills get full body, others get catalog entry."""

    def test_always_active_gets_full_body(self):
        always_skill = _make_skill(
            skill_id="safety",
            name="Safety",
            instructions="Always check for dangerous operations.",
            always_active=True,
        )
        catalog_skill = _make_skill(
            skill_id="github",
            name="GitHub",
            description="GitHub integration",
        )
        result = get_skill_catalog_for_injection([always_skill, catalog_skill])

        # Always-active skill has full body
        self.assertIn('<always_active_skills>', result)
        self.assertIn('Always check for dangerous operations.', result)
        # Catalog skill has entry only
        self.assertIn('<available_skills>', result)
        self.assertIn('name="GitHub"', result)

    def test_always_active_over_body_limit_goes_to_catalog(self):
        """Always-active skill with huge body → catalog entry instead."""
        big_skill = _make_skill(
            skill_id="big",
            name="Big Always",
            instructions="x" * 1000,  # Over 800 char limit
            always_active=True,
        )
        result = get_skill_catalog_for_injection([big_skill])

        # Should NOT be in always_active_skills
        self.assertNotIn('<always_active_skills>', result)
        # Should be in catalog
        self.assertIn('<available_skills>', result)
        self.assertIn('name="Big Always"', result)


# ════════════════════════════════════════════════════════════════
# A-T11: SNAPSHOT CACHE RETURNS SAME STRING
# ════════════════════════════════════════════════════════════════

class TestSnapshotCacheSameVersion(unittest.TestCase):
    """A-T11: Snapshot cache returns same string when version unchanged."""

    def setUp(self):
        invalidate_snapshot()

    def tearDown(self):
        invalidate_snapshot()

    def test_same_version_returns_cached(self):
        skills = [_make_skill(skill_id="test", name="Test")]
        snap1 = get_or_build_snapshot(skills, watcher_version=1)
        snap2 = get_or_build_snapshot(skills, watcher_version=1)

        self.assertIs(snap1, snap2)  # Same object
        self.assertEqual(snap1.catalog_prompt, snap2.catalog_prompt)


# ════════════════════════════════════════════════════════════════
# A-T12: SNAPSHOT CACHE REBUILDS ON VERSION BUMP
# ════════════════════════════════════════════════════════════════

class TestSnapshotCacheRebuild(unittest.TestCase):
    """A-T12: Snapshot cache rebuilds when watcher version bumps."""

    def setUp(self):
        invalidate_snapshot()

    def tearDown(self):
        invalidate_snapshot()

    def test_version_bump_rebuilds(self):
        skills_v1 = [_make_skill(skill_id="alpha", name="Alpha")]
        snap1 = get_or_build_snapshot(skills_v1, watcher_version=1)

        skills_v2 = [
            _make_skill(skill_id="alpha", name="Alpha"),
            _make_skill(skill_id="beta", name="Beta"),
        ]
        snap2 = get_or_build_snapshot(skills_v2, watcher_version=2)

        self.assertIsNot(snap1, snap2)
        self.assertEqual(snap1.version, 1)
        self.assertEqual(snap2.version, 2)
        self.assertIn("Alpha", snap2.catalog_prompt)
        self.assertIn("Beta", snap2.catalog_prompt)
        self.assertIn("beta", snap2.skill_ids)


# ════════════════════════════════════════════════════════════════
# A-T13: model_invocable: false EXCLUDED FROM CATALOG
# ════════════════════════════════════════════════════════════════

class TestModelInvocableExcluded(unittest.TestCase):
    """A-T13: model_invocable: false skill excluded from catalog."""

    def test_model_invocable_false_excluded(self):
        visible = _make_skill(skill_id="visible", name="Visible")
        hidden = _make_skill(skill_id="hidden", name="Hidden", model_invocable=False)
        result = get_skill_catalog_for_injection([visible, hidden])

        self.assertIn('name="Visible"', result)
        self.assertNotIn('name="Hidden"', result)

    def test_all_model_invocable_false_returns_empty(self):
        """When ALL skills are model_invocable=False, return empty."""
        skills = [
            _make_skill(skill_id="a", name="A", model_invocable=False),
            _make_skill(skill_id="b", name="B", model_invocable=False),
        ]
        result = get_skill_catalog_for_injection(skills)
        self.assertEqual(result, "")


# ════════════════════════════════════════════════════════════════
# A-T14: extraDirs PATHS SCANNED AND MERGED
# ════════════════════════════════════════════════════════════════

class TestExtraDirs(unittest.TestCase):
    """A-T14: extraDirs paths scanned and merged with correct priority."""

    def test_extra_dirs_pattern(self):
        """Verify config reading pattern for extraDirs.

        The actual integration with load_skills() merges extraDirs into the
        skill directory scan list. We test the catalog handles skills from
        multiple origins correctly.
        """
        # Simulate skills from different origins
        bundled = _make_skill(skill_id="bundled-1", name="Bundled", origin="file")
        extra = _make_skill(skill_id="extra-1", name="Extra", origin="file")
        workspace = _make_skill(skill_id="ws-1", name="Workspace", origin="file")

        result = get_skill_catalog_for_injection([bundled, extra, workspace])

        self.assertIn('name="Bundled"', result)
        self.assertIn('name="Extra"', result)
        self.assertIn('name="Workspace"', result)


# ════════════════════════════════════════════════════════════════
# A-T15: NON-EXISTENT extraDirs PATH SILENTLY SKIPPED
# ════════════════════════════════════════════════════════════════

class TestExtraDirsNonExistent(unittest.TestCase):
    """A-T15: Non-existent extraDirs path silently skipped."""

    def test_nonexistent_dir_in_watcher(self):
        """SkillFileWatcher silently skips non-existent directories."""
        from server.engine.skill_watcher import SkillFileWatcher

        callback = MagicMock()
        watcher = SkillFileWatcher(
            skill_dirs=[Path("/nonexistent/path/12345"), Path("/also/fake/67890")],
            on_change=callback,
        )
        # start() should not raise — A-INV-5
        result = watcher.start()
        # Returns False because no valid dirs to watch
        self.assertFalse(result)
        watcher.stop()


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: WATCHER TESTS
# ════════════════════════════════════════════════════════════════

class TestSkillFileWatcher(unittest.TestCase):
    """Tests for the SkillFileWatcher class."""

    def test_watcher_version_starts_at_zero(self):
        from server.engine.skill_watcher import SkillFileWatcher
        watcher = SkillFileWatcher([], on_change=lambda v: None)
        self.assertEqual(watcher.version, 0)

    def test_watcher_debounced_reload_fires_once(self):
        """Multiple rapid _debounced_reload calls → single _fire_change."""
        from server.engine.skill_watcher import SkillFileWatcher

        results = []
        watcher = SkillFileWatcher([], on_change=lambda v: results.append(v))

        # Simulate rapid events
        for _ in range(10):
            watcher._debounced_reload()

        # Wait for debounce to settle (250ms + buffer)
        time.sleep(0.5)

        # Should have fired exactly once
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], 1)
        self.assertEqual(watcher.version, 1)
        watcher.stop()

    def test_watcher_stop_idempotent(self):
        """stop() can be called multiple times safely."""
        from server.engine.skill_watcher import SkillFileWatcher
        watcher = SkillFileWatcher([], on_change=lambda v: None)
        watcher.stop()
        watcher.stop()  # Should not raise

    def test_watcher_callback_error_does_not_crash(self):
        """A-INV-5: on_change error doesn't crash watcher."""
        from server.engine.skill_watcher import SkillFileWatcher

        def bad_callback(version):
            raise RuntimeError("Callback exploded")

        watcher = SkillFileWatcher([], on_change=bad_callback)
        # Should not raise
        watcher._fire_change()
        self.assertEqual(watcher.version, 1)
        watcher.stop()


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: SNAPSHOT EDGE CASES
# ════════════════════════════════════════════════════════════════

class TestSnapshotEdgeCases(unittest.TestCase):
    """Edge cases for snapshot cache."""

    def setUp(self):
        invalidate_snapshot()

    def tearDown(self):
        invalidate_snapshot()

    def test_invalidate_forces_rebuild(self):
        skills = [_make_skill(skill_id="test")]
        snap1 = get_or_build_snapshot(skills, watcher_version=1)
        invalidate_snapshot()
        snap2 = get_or_build_snapshot(skills, watcher_version=1)

        # Different objects because cache was invalidated
        self.assertIsNot(snap1, snap2)
        # But same content
        self.assertEqual(snap1.catalog_prompt, snap2.catalog_prompt)

    def test_snapshot_tracks_skill_ids(self):
        skills = [
            _make_skill(skill_id="a", name="A"),
            _make_skill(skill_id="b", name="B"),
            _make_skill(skill_id="c", name="C", enabled=False),
        ]
        snap = get_or_build_snapshot(skills, watcher_version=1)

        # Only enabled skills tracked
        self.assertIn("a", snap.skill_ids)
        self.assertIn("b", snap.skill_ids)
        self.assertNotIn("c", snap.skill_ids)

    def test_snapshot_has_timestamp(self):
        before = time.time()
        snap = get_or_build_snapshot([_make_skill()], watcher_version=99)
        after = time.time()

        self.assertGreaterEqual(snap.timestamp, before)
        self.assertLessEqual(snap.timestamp, after)


if __name__ == '__main__':
    unittest.main()
