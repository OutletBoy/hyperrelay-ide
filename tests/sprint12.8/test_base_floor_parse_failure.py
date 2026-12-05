r"""sec.3.4 BASE bash floor -- PARSE-FAILURE FAIL-SAFE mutant suite.

A LIVE bypass of the SEALED base bash floor, independent of the C2 nested layer
(Slice-G / ADR-056 case A). ROOT CAUSE: parse_bash_command (bash_parser/walker.py)
CATCHES a tokenizer/parser failure and returns a FALLBACK BashAST holding the raw
input as one opaque CommandNode. Its docstring is explicit -- "the caller SHOULD
TREAT SUCH A FALLBACK AS OPAQUE AND REFUSE AUTO-APPROVAL" -- but the fallback was
UNDETECTABLE, so _classify_bash proceeded as if the AST were a normal parse. The
raw string normalizes to the path basename (e.g. "Bob's Files"), the verb `rm` is
never seen, no danger matches, and the command falls through to a PLAIN
(auto-promotable) ASK_USER -> apply_yolo promotes to SAFE_AUTO under AUTO/BYPASS.

Live-reproduced (Planner + probe_parsefail_v1.py):
    bash: rm -rf /home/Bob's Files -> ASK_USER never_auto=False -> SAFE_AUTO. [BUG]

ORACLE (ADR-022 -- expected-correct derives from INTENT, never current code):
  * The walker docstring's DOCUMENTED CONTRACT: a parse-failure fallback is opaque
    and MUST NOT auto-approve. The current code violates it; the contract is the
    oracle, the code is the bug.
  * The sec.3.4 load-bearing floor invariant: a catastrophic/unanalyzable command
    NEVER silently auto-runs under any mode (apply_yolo, incl. bypass).
  * ADR-056 fail-safe-default posture: a parse/extraction ANOMALY cards never_auto
    (un-promotable), it does NOT ride a plain auto-promotable ASK_USER.

THE FIX makes parse failure DETECTABLE (BashAST.parse_failed) and has every
floor-relevant consumer map it to a FAIL-SAFE verdict:
  * _classify_bash: parse_failed -> ASK_USER + never_auto=True (cardable by a
    human, promoted by NO mode). Load-bearing property: "never silently auto-run."
  * _check_plan_mode_block bash branch: parse_failed -> BLOCK (plan mode refuses
    bash mutations; an unparseable command is refused, not trusted as non-mutating).

MUTANT PROOF (the broken variants this suite kills):
  - MUTANT A "trust the opaque fallback" (the pre-fix state): parse failure is
    invisible, so the fallback rides plain ASK_USER -> SAFE_AUTO in auto/bypass.
    DISTINGUISHING ASSERTION: P-1..P-3 assert never_auto=True + NOT SAFE_AUTO in
    every mode -> FAIL against MUTANT A.
  - MUTANT B "over-trigger on every apostrophe/quote": a fix that cards ANY command
    containing a quote char (not only a genuine PARSE failure) would break benign
    balanced-quote commands. DISTINGUISHING ASSERTION: P-6 (echo "it's fine",
    balanced) asserts SAFE_AUTO unchanged -> FAIL against MUTANT B.
  - MUTANT C "weaken the danger floor on clean parses": a fix that reroutes the
    danger path would let a cleanly-parsed dangerous command escape. DISTINGUISHING
    ASSERTION: P-5 (rm -rf /home/x, clean parse) asserts BLOCK -> FAIL against C.

Every fail-safe assertion checks survival through apply_yolo under code, auto, AND
bypass (the yolo-proof property is part of the mutant kill).
"""
from __future__ import annotations

import tempfile

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.bash_parser import parse_bash_command
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


class _Tool:
    """A bash tool stand-in -- EXECUTE-tier, cards by default, never read-only."""

    def __init__(self, name: str = "bash"):
        self.name = name
        self.requires_approval = False

    def is_read_only(self, params):
        return False


def _engine() -> PermissionEngine:
    # yolo_mode=False -> the mode-aware apply_yolo path is live (production config).
    return PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))


def _assert_never_auto_card(command: str, label: str):
    """A parse-failed command: cards ASK_USER with never_auto=True so a human can
    review, but NO mode -- code/auto/bypass -- ever promotes it to SAFE_AUTO. The
    load-bearing property of ADR-056's fail-safe default for the base bash floor."""
    eng = _engine()
    tool = _Tool()
    for mode in ("code", "auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission("bash", {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: expected ASK_USER, got {d.tier} -- {d.reason!r}"
        )
        assert d.never_auto is True, (
            f"{label} [{mode}]: parse-failed card must be never_auto -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.ASK_USER, (
            f"{label} [{mode}]: never_auto card must stay ASK_USER through apply_yolo "
            f"(got {out.tier}) -- the SAFE_AUTO promotion is the bug"
        )
        assert out.never_auto is True, (
            f"{label} [{mode}]: never_auto must survive apply_yolo"
        )


def _assert_safe_auto_unchanged(command: str, label: str):
    """A cleanly-parsed benign read-only command: SAFE_AUTO in auto/bypass,
    UNCHANGED by the parse-failure fix (proves parse_failed does NOT over-trigger)."""
    eng = _engine()
    tool = _Tool()
    for mode in ("auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission("bash", {"command": command}, session_id="s", tool=tool)
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.SAFE_AUTO, (
            f"{label} [{mode}]: clean benign parse must stay SAFE_AUTO, got {out.tier} -- {d.reason!r}"
        )


def _assert_block(command: str, label: str):
    """A cleanly-parsed dangerous command: BLOCK, and BLOCK survives apply_yolo in
    every mode (proves the danger floor is untouched on a SUCCESSFUL parse)."""
    eng = _engine()
    tool = _Tool()
    for mode in ("code", "auto", "bypass"):
        mode_state.set_mode("s", mode)
        d = eng.check_permission("bash", {"command": command}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.BLOCK, (
            f"{label} [{mode}]: expected BLOCK, got {d.tier} -- {d.reason!r}"
        )
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.BLOCK, (
            f"{label} [{mode}]: BLOCK must survive apply_yolo"
        )


# ---------------------------------------------------------------------------
# P-1..P-3 -- parse failures that MUST fail-safe (was SAFE_AUTO -> the bug)
# ---------------------------------------------------------------------------


def test_p1_apostrophe_path_is_never_auto_card():
    # The live-reproduced case: an apostrophe opens a single quote the tokenizer
    # never sees closed -> _ParseError("unterminated single quote") -> fallback.
    _assert_never_auto_card(r"rm -rf /home/Bob's Files", "P-1: rm -rf /home/Bob's Files")


def test_p2_unterminated_double_quote_is_never_auto_card():
    # An unbalanced double quote -> _ParseError("unterminated double quote").
    _assert_never_auto_card(r'rm -rf "/home/Bob Files', "P-2: unterminated double quote")


def test_p3_unterminated_subshell_is_never_auto_card():
    # An unterminated $( ... subshell -> _ParseError("unbalanced parenthesis").
    _assert_never_auto_card(r"echo $(rm -rf /home", "P-3: unterminated $( subshell")


def test_p3b_embedded_apostrophe_subshell_is_never_auto_card():
    # The apostrophe inside an embedded subshell breaks the outer balanced-paren
    # reader too, so it surfaces as a TOP-LEVEL parse failure -- the scoped fix
    # covers it. (Was SAFE_AUTO: outer `echo` looked read-only, inner rm hidden.)
    _assert_never_auto_card(
        r'''echo "$(rm -rf /home/Bob's Files)"''',
        "P-3b: embedded apostrophe subshell",
    )


# ---------------------------------------------------------------------------
# P-4..P-6 -- CONTROLS (must be UNCHANGED by the fix)
# ---------------------------------------------------------------------------


def test_p4_benign_clean_parse_still_safe_auto():
    # Scope-boundary: a clean parse of a read-only command must NOT trip
    # parse_failed -- it still auto-runs in auto/bypass exactly as before.
    _assert_safe_auto_unchanged(r"ls -la /home/x", "P-4: ls -la (clean benign)")


def test_p5_dangerous_clean_parse_still_blocks():
    # The danger floor still fires when the parse SUCCEEDS -- the fix only changes
    # the PARSE-FAILURE path, never the clean-parse danger path.
    _assert_block(r"rm -rf /home/x", "P-5: rm -rf /home/x (clean dangerous)")


def test_p6_balanced_apostrophe_still_safe_auto():
    # A legit apostrophe INSIDE balanced double quotes parses cleanly -> the fix
    # must NOT over-trigger on every apostrophe, only on the actual PARSE FAILURE.
    _assert_safe_auto_unchanged(r'''echo "it's fine"''', "P-6: echo \"it's fine\" (balanced)")


# ---------------------------------------------------------------------------
# Signal-level unit tests: parse_failed is set on failure, clear on success
# ---------------------------------------------------------------------------


def test_parse_failed_signal_set_on_failure():
    assert parse_bash_command(r"rm -rf /home/Bob's Files").parse_failed is True
    assert parse_bash_command(r'rm -rf "/home/Bob Files').parse_failed is True
    assert parse_bash_command(r"echo $(rm -rf /home").parse_failed is True


def test_parse_failed_signal_clear_on_success():
    assert parse_bash_command(r"ls -la /home/x").parse_failed is False
    assert parse_bash_command(r"rm -rf /home/x").parse_failed is False
    assert parse_bash_command(r'''echo "it's fine"''').parse_failed is False
    assert parse_bash_command("").parse_failed is False  # EmptyNode, not a failure
