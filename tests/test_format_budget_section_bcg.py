"""
SB-3.18 -- BCG Stage 2 verify-post-hoc regression canary for
``format_budget_section`` in ``server/engine_rebuild/token_budget.py``.

Audit-trail provenance
----------------------
The instructional string returned by ``format_budget_section`` is Tier-1 BCG
material per CLAUDE.md s4.5.10 because it is injected into the assembled
system prompt and shapes the model's pacing behavior. SB-3.18 (C6 V2
sibling-of-omicron) audited the existing string under s4.5.7 Stage 2
5-criteria and reached 5/5 PASS by construction:

  - The output-volume budget is a HyperRelay-original feature with no
    Claude Code analogue, so no reference text covers this topic.
  - Three independent Stage 2 audits (orchestrator, implementer, spec
    reviewer) concur on the verdict.
  - Verify-post-hoc PASS: the existing string remains intact; no recompose
    is performed.

Audit anchors:
  - Clean-Room Gates row in
    ``docs/superpowers/plans/2026-04-16-sprint3l-dispatcher.md``
  - Intent record at
    ``docs/superpowers/working-context/sb-3-18-format-budget-section-intent.scratch.md``
  - Design Decisions bullet in
    ``docs/Master-Project-Guide/rebuild/backend/prompt/token-budget.md``

Test purpose
------------
This file pins the structural shape of the existing string. Any future
replacement that drops one of the four required components (target
announcement, progress fraction, remaining count, continuation directive)
or breaks the empty-string contract for inactive/exceeded budgets will fail
these assertions. Conceptual coverage only -- not phrase pinning.

All tests are offline (no network, no API keys, no fixtures beyond
in-process construction of frozen dataclasses).
"""

import unittest

from server.engine_rebuild.token_budget import (
    TokenBudget,
    format_budget_section,
)


class FormatBudgetSectionStructuralCanary(unittest.TestCase):
    """Pin the four-component structural contract of the active-budget string."""

    def test_active_budget_announces_target_with_locale_formatting(self):
        # Sample target chosen large enough to exercise comma-grouped formatting.
        budget = TokenBudget(target_tokens=1_500_000, current_output=300_000)

        rendered = format_budget_section(budget)

        # Component 1: target announcement -- locale-formatted target value.
        self.assertIn("1,500,000", rendered)

    def test_active_budget_reports_progress_fraction(self):
        # current_output of 300,000 against target of 1,500,000.
        budget = TokenBudget(target_tokens=1_500_000, current_output=300_000)

        rendered = format_budget_section(budget)

        # Component 2: progress fraction -- current_output value present, paired
        # with the target value (the "X of N" report). Both numerics must
        # appear in the rendered text.
        self.assertIn("300,000", rendered)
        self.assertIn("1,500,000", rendered)

    def test_active_budget_reports_remaining_count(self):
        budget = TokenBudget(target_tokens=1_500_000, current_output=300_000)

        rendered = format_budget_section(budget)

        # Component 3: remaining count -- target minus current_output, locale
        # formatted. 1,500,000 - 300,000 = 1,200,000.
        self.assertIn("1,200,000", rendered)

    def test_active_budget_carries_continuation_directive(self):
        budget = TokenBudget(target_tokens=1_500_000, current_output=300_000)

        rendered = format_budget_section(budget)

        # Component 4: continuation directive -- the model must be instructed
        # to keep producing output toward the target. Conceptual coverage:
        # any imperative-mood phrasing satisfies, so we assert presence of
        # one of the cluster of vocabulary tokens that signal continuation.
        # The current implementation uses "Continue" + "substantive" +
        # "target" -- three independent signals that together pin the
        # directive's intent without phrase-locking exact wording.
        lowered = rendered.lower()
        self.assertIn("continue", lowered)
        self.assertIn("substantive", lowered)
        self.assertIn("target", lowered)

    def test_active_budget_returns_nonempty_string(self):
        # Defensive sanity check: an active, unspent budget MUST render text.
        budget = TokenBudget(target_tokens=500_000, current_output=0)

        rendered = format_budget_section(budget)

        self.assertIsInstance(rendered, str)
        self.assertGreater(len(rendered), 0)

    def test_inactive_budget_returns_empty_string(self):
        # An inactive budget must skip injection so the assembler omits the
        # block entirely. Empty string (not None, not a placeholder).
        budget = TokenBudget(
            target_tokens=500_000,
            current_output=0,
            active=False,
        )

        rendered = format_budget_section(budget)

        self.assertEqual(rendered, "")

    def test_exceeded_budget_returns_empty_string(self):
        # When current_output >= target_tokens the budget is EXCEEDED and the
        # function must return an empty string -- the assembler should not
        # inject a budget block for an already-spent session.
        budget = TokenBudget(
            target_tokens=100_000,
            current_output=100_000,
            active=True,
        )

        rendered = format_budget_section(budget)

        self.assertEqual(rendered, "")

    def test_exceeded_budget_returns_empty_string_when_overshot(self):
        # Defensive: even when current_output exceeds target (overshoot during
        # a turn), the EXCEEDED gate must still produce an empty string.
        budget = TokenBudget(
            target_tokens=100_000,
            current_output=125_000,
            active=True,
        )

        rendered = format_budget_section(budget)

        self.assertEqual(rendered, "")


if __name__ == "__main__":
    unittest.main()
