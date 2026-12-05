"""Sprint 12.7 C6 -- Action Cards aesthetic restyle tripwires.

Locks the contract from docs/superpowers/specs/2026-05-23-c6-action-cards-design.md
(commit 7ecc636 = initial 44b83ad + amendment 7ecc636 closing F2):

- Test 1: Diff line grid template matches DESIGN-SPEC §12 exact geometry
          (var(--fdc-gutter-width) var(--fdc-gutter-width) 18px 1fr;
          replaces pre-C6 1.25rem third column)
- Test 2: data-fdc-state="reverted" rules INTACT (regression guard for
          Option A boundary; KEEP existing rules UNCHANGED per spec §4)
- Test 3: .file-diff-card class name UNCHANGED (Option A literal compliance
          regression guard; prevents accidental .action-card rename per
          DESIGN-SPEC §12 literal misreading)

All Tier B (static-text only); no DOM execution.  Live behavioral
verification is the LA-fired smoke recipe in spec §9.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FDC_CSS = REPO_ROOT / "js" / "components" / "file-diff-card.css"


def test_diff_line_grid_template_matches_design_spec_12():
    """Test 1: .fdc-line grid-template-columns MUST be 4-column 36px/36px/18px/1fr per DESIGN-SPEC §12.

    Mutant Proof: a future 'polish' pass might restore the pre-C6 1.25rem (~20px
    at default root) third column or substitute a different value.  The DESIGN-SPEC
    §12 4-column geometry is the visual contract.  C6 ratifies this via
    --fdc-gutter-width: 2.25rem (36px) + literal 18px third column.

    Note: --fdc-gutter-width edited from 2.5rem (40px) to 2.25rem (36px) per
    plan-time discovery F1.  Diff line grid third column edited from 1.25rem
    (~20px) to literal 18px per DESIGN-SPEC §12.  Visible 4px gutter reduction
    + 2px third-column reduction across every existing FDC diff line.
    """
    css = FDC_CSS.read_text(encoding="utf-8")
    assert re.search(
        r"grid-template-columns:\s*var\(--fdc-gutter-width\)\s+var\(--fdc-gutter-width\)\s+18px\s+1fr",
        css,
    ), (
        "file-diff-card.css MUST contain 4-column diff line grid template "
        "'var(--fdc-gutter-width) var(--fdc-gutter-width) 18px 1fr' per "
        "DESIGN-SPEC §12.  See spec §6.2 + §7 Test 1 Mutant Proof."
    )


def test_reverted_state_rules_intact_regression_guard():
    """Test 2: .file-diff-card[data-fdc-state="reverted"] rules MUST survive C6 unchanged.

    Mutant Proof: a future C6-related refactor might accidentally rewrite or
    delete the existing data-fdc-state="reverted" rules thinking they're part
    of the C6 visual contract update.  Per Option A boundary + state-mapping
    table §4, these rules MUST survive C6 unchanged (KEEP existing rules
    UNCHANGED).

    Production count is 4+ occurrences per spec-time grep at lines 1363, 1368,
    1373, 1470.  Assertion threshold is 2 for safety margin.
    """
    css = FDC_CSS.read_text(encoding="utf-8")
    occurrences = css.count('.file-diff-card[data-fdc-state="reverted"]')
    assert occurrences >= 2, (
        f"file-diff-card.css MUST contain '.file-diff-card[data-fdc-state="
        f'"reverted"]\' at least 2 times (regression guard for Option A '
        f"boundary; production has 4+ occurrences pre-C6).  Found: {occurrences}.  "
        f"See spec §4 + §7 Test 2 Mutant Proof."
    )


def test_card_root_class_name_unchanged_option_a_regression_guard():
    """Test 3: .file-diff-card class name MUST survive C6 unchanged (Option A literal compliance).

    Mutant Proof: a future implementer reading the DESIGN-SPEC §12 literally
    might rename .file-diff-card (or .fdc-root) to .action-card thinking the
    design vocabulary is authoritative.  Per Option A literal compliance
    (spec §1 boundary), production HTML continues to use .fdc-* naming.
    The wrapper class is the structural anchor that must survive.

    Production count is much higher per the file's 1501-LOC scale.  Assertion
    threshold is 10 for safety margin against accidental class-rename refactors.
    """
    css = FDC_CSS.read_text(encoding="utf-8")
    occurrences = css.count(".file-diff-card")
    assert occurrences >= 10, (
        f"file-diff-card.css MUST contain '.file-diff-card' at least 10 times "
        f"(regression guard for Option A literal compliance; the wrapper class "
        f"is the structural anchor that must survive any C6 refactor).  "
        f"Found: {occurrences}.  See spec §1 + §7 Test 3 Mutant Proof."
    )
