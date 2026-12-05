"""
Feature G: Always-Active Skills — Tests

Tests for:
- G-T01: always: true + short instructions → full body injected
- G-T02: always: true + long instructions → catalog entry only
- G-T03: Always-active total capped at 1000 tokens
- G-T04: always: true bypasses missing binary check
- G-T05: Multiple always-active skills coexist
- G-T06: Always-active + catalog skills in same prompt
"""

import os
import sys
import unittest

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine_rebuild.skill_loader import (
    LoadedSkill,
    get_skill_catalog_for_injection,
    ACTIVATION_FULL,
    ACTIVATION_BLOCKED,
)
from server.engine.skill_always_active import (
    classify_always_active,
    cap_always_active_injection,
    should_bypass_eligibility,
    ALWAYS_ACTIVE_BODY_LIMIT,
    ALWAYS_ACTIVE_CHAR_CAP,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _make_skill(
    skill_id: str = "test",
    name: str = "Test",
    instructions: str = "Do the thing.",
    enabled: bool = True,
    activation: str = ACTIVATION_FULL,
    origin: str = "file",
    always_active: bool = False,
    model_invocable: bool = True,
    description: str = "A test skill",
) -> LoadedSkill:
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
    skill._always_active = always_active
    skill._model_invocable = model_invocable
    return skill


# ════════════════════════════════════════════════════════════════
# G-T01: ALWAYS TRUE + SHORT INSTRUCTIONS → FULL BODY INJECTED
# ════════════════════════════════════════════════════════════════

class TestAlwaysActiveFullBody(unittest.TestCase):
    """G-T01: always: true + short instructions → full body injected."""

    def test_short_always_active_gets_full_body(self):
        skill = _make_skill(
            skill_id="commit-style",
            name="Commit Style",
            instructions="Always use conventional commits format.",
            always_active=True,
        )
        result = get_skill_catalog_for_injection([skill])

        self.assertIn('<always_active_skills>', result)
        self.assertIn('Always use conventional commits format.', result)
        # No catalog section (closing tag indicates actual section, not directive prose)
        self.assertNotIn('</available_skills>', result)

    def test_classify_short_always_active(self):
        skill = _make_skill(instructions="Short.", always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 1)
        self.assertEqual(len(catalog), 0)


# ════════════════════════════════════════════════════════════════
# G-T02: ALWAYS TRUE + LONG INSTRUCTIONS → CATALOG ENTRY ONLY
# ════════════════════════════════════════════════════════════════

class TestAlwaysActiveLongFallback(unittest.TestCase):
    """G-T02: always: true + long instructions → catalog entry only (G-INV-1)."""

    def test_long_always_active_falls_to_catalog(self):
        skill = _make_skill(
            skill_id="verbose",
            name="Verbose Always",
            instructions="x" * 1000,  # Over 800 char limit
            always_active=True,
        )
        result = get_skill_catalog_for_injection([skill])

        self.assertNotIn('<always_active_skills>', result)
        self.assertIn('<available_skills>', result)
        self.assertIn('name="Verbose Always"', result)

    def test_classify_long_always_active(self):
        skill = _make_skill(instructions="x" * 1000, always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 0)
        self.assertEqual(len(catalog), 1)


# ════════════════════════════════════════════════════════════════
# G-T03: ALWAYS-ACTIVE TOTAL CAPPED AT 1000 TOKENS
# ════════════════════════════════════════════════════════════════

class TestAlwaysActiveCap(unittest.TestCase):
    """G-T03: Total always-active injection capped at 1000 tokens (G-INV-2)."""

    def test_cap_overflow_moves_to_catalog(self):
        """When total chars exceed cap, excess skills overflow."""
        skills = [
            _make_skill(skill_id=f"s{i}", instructions="a" * 500, always_active=True)
            for i in range(20)
        ]
        accepted, overflow = cap_always_active_injection(skills, char_cap=ALWAYS_ACTIVE_CHAR_CAP)

        # 4000 char cap / 500 chars each = 8 fit
        self.assertEqual(len(accepted), 8)
        self.assertEqual(len(overflow), 12)

    def test_all_fit_when_under_cap(self):
        skills = [
            _make_skill(skill_id=f"s{i}", instructions="Short.", always_active=True)
            for i in range(5)
        ]
        accepted, overflow = cap_always_active_injection(skills)
        self.assertEqual(len(accepted), 5)
        self.assertEqual(len(overflow), 0)


# ════════════════════════════════════════════════════════════════
# G-T04: ALWAYS TRUE BYPASSES MISSING BINARY CHECK
# ════════════════════════════════════════════════════════════════

class TestAlwaysActiveBypassesEligibility(unittest.TestCase):
    """G-T04: always: true bypasses missing binary check (G-INV-3)."""

    def test_should_bypass_eligibility_true(self):
        skill = _make_skill(always_active=True)
        self.assertTrue(should_bypass_eligibility(skill))

    def test_should_bypass_eligibility_false(self):
        skill = _make_skill(always_active=False)
        self.assertFalse(should_bypass_eligibility(skill))

    def test_always_active_not_blocked_by_activation(self):
        """Always-active skills with ACTIVATION_FULL still get full body."""
        skill = _make_skill(
            skill_id="safety",
            name="Safety",
            instructions="Check for dangerous ops.",
            always_active=True,
            activation=ACTIVATION_FULL,
        )
        result = get_skill_catalog_for_injection([skill])
        self.assertIn('<always_active_skills>', result)
        self.assertIn('Check for dangerous ops.', result)


# ════════════════════════════════════════════════════════════════
# G-T05: MULTIPLE ALWAYS-ACTIVE SKILLS COEXIST
# ════════════════════════════════════════════════════════════════

class TestMultipleAlwaysActive(unittest.TestCase):
    """G-T05: Multiple always-active skills coexist."""

    def test_multiple_always_active_in_prompt(self):
        skills = [
            _make_skill(skill_id="lint", name="Lint", instructions="Always lint.", always_active=True),
            _make_skill(skill_id="commit", name="Commit", instructions="Use conventional commits.", always_active=True),
            _make_skill(skill_id="test", name="Test", instructions="Run tests first.", always_active=True),
        ]
        result = get_skill_catalog_for_injection(skills)

        self.assertIn('<always_active_skills>', result)
        self.assertIn('Always lint.', result)
        self.assertIn('Use conventional commits.', result)
        self.assertIn('Run tests first.', result)

    def test_classify_multiple(self):
        skills = [
            _make_skill(skill_id="a", instructions="Short A", always_active=True),
            _make_skill(skill_id="b", instructions="Short B", always_active=True),
            _make_skill(skill_id="c", instructions="Not always", always_active=False),
        ]
        always, catalog = classify_always_active(skills)
        self.assertEqual(len(always), 2)
        self.assertEqual(len(catalog), 1)


# ════════════════════════════════════════════════════════════════
# G-T06: ALWAYS-ACTIVE + CATALOG SKILLS IN SAME PROMPT
# ════════════════════════════════════════════════════════════════

class TestMixedInjection(unittest.TestCase):
    """G-T06: Always-active + catalog skills in same prompt."""

    def test_mixed_always_active_and_catalog(self):
        always_skill = _make_skill(
            skill_id="safety",
            name="Safety",
            instructions="Always check for dangerous operations.",
            always_active=True,
        )
        catalog_skill = _make_skill(
            skill_id="github",
            name="GitHub",
            description="GitHub CLI integration",
            always_active=False,
        )
        result = get_skill_catalog_for_injection([always_skill, catalog_skill])

        # Always-active section
        self.assertIn('<always_active_skills>', result)
        self.assertIn('Always check for dangerous operations.', result)
        # Catalog section
        self.assertIn('<available_skills>', result)
        self.assertIn('name="GitHub"', result)
        # Directive always present
        self.assertIn('<skills_directive>', result)

    def test_only_catalog_when_no_always_active(self):
        skills = [
            _make_skill(skill_id="a", name="A", always_active=False),
            _make_skill(skill_id="b", name="B", always_active=False),
        ]
        result = get_skill_catalog_for_injection(skills)

        self.assertNotIn('<always_active_skills>', result)
        self.assertIn('<available_skills>', result)
        self.assertIn('<skills_directive>', result)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: Edge cases
# ════════════════════════════════════════════════════════════════

class TestAlwaysActiveEdgeCases(unittest.TestCase):
    """Edge cases for always-active classification."""

    def test_empty_instructions_not_always_active(self):
        """Always-active with empty instructions → catalog."""
        skill = _make_skill(instructions="", always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 0)
        self.assertEqual(len(catalog), 1)

    def test_whitespace_only_instructions_not_always_active(self):
        """Always-active with whitespace-only instructions → catalog."""
        skill = _make_skill(instructions="   \n\t  ", always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 0)
        self.assertEqual(len(catalog), 1)

    def test_exactly_at_limit(self):
        """Instructions exactly at 800 chars → qualifies."""
        skill = _make_skill(instructions="x" * 800, always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 1)

    def test_one_over_limit(self):
        """Instructions at 801 chars → falls to catalog."""
        skill = _make_skill(instructions="x" * 801, always_active=True)
        always, catalog = classify_always_active([skill])
        self.assertEqual(len(always), 0)
        self.assertEqual(len(catalog), 1)


if __name__ == '__main__':
    unittest.main()
