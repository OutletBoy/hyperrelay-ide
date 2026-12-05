"""Slice 0d T0 -- SHORT-OPTION DECOMPOSITION, the single matcher every flag rule
in this slice consumes.

WHY THIS EXISTS (the defect it closes, stated as a fact rather than a worry)
---------------------------------------------------------------------------
No flag rule may match a WHOLE TOKEN. Matching whole tokens misses bundling, and
bundling is the everyday idiom rather than an exotic form. Measured on this box
2026-08-01 with real files on disk -- each row performed a REAL write, and none
of the tokens equals or even starts with the flag letter's `-x` spelling:

    sed -ni 's/aaa/BUNDLED/p' f1.txt    -> f1.txt rewritten in place
    sed -ni.bak 's/aaa/X/p'  f2.txt     -> f2.txt rewritten AND f2.txt.bak created
    sed -in 's/aaa/Q/'       q.txt      -> q.txt rewritten AND q.txtn created
    cp  -rt dest1 src                   -> dest1/src/a.txt created
    cp  -vt dest2 src/a.txt             -> 'src/a.txt' -> 'dest2/a.txt'

ORACLE PROVENANCE (ADR-022 -- current code is never its own oracle)
-------------------------------------------------------------------
  * every expectation below is either (a) the observed behaviour of the real
    GNU tool executed against real files, or (b) the tool's own `--help` text.
    Nothing here is derived from `shell_verb_effects.py`.
  * option arity: `sed --help` reads `-i[SUFFIX], --in-place[=SUFFIX]` (OPTIONAL,
    attached-only) and `-e script` / `-f script-file` (MANDATORY);
    `cp/mv/ln/install --help` all read `-t, --target-directory=DIRECTORY`
    (MANDATORY); `tar --help` reads `-f, --file=ARCHIVE` and
    `-C, --directory=DIR` (both MANDATORY).
  * the OPTIONAL-vs-MANDATORY distinction is not a nicety, and it was measured
    both ways: `sed -i .bak 's/aaa/DETACH/' f3.txt` FAILS
    (``sed: -e expression #1, char 1: unknown command: `.'``) and leaves the file
    unchanged, because an optional argument is taken ONLY from the attached
    remainder, never from the next argv element. `cp -t dest src` succeeds,
    because a mandatory one is taken from the next element when unattached.
  * the walk-stops rule, confirmed from a THIRD tool so it is not a coreutils
    quirk: `tar -xfC ar.tar tdest` fails with
    ``tar: C: Cannot open: No such file or directory`` -- `f` ate the token
    remainder "C" as the archive name. `-xfC` does NOT mean
    "extract, archive, change-dir".

Versions: GNU bash 5.2.37, GNU sed 4.9, GNU tar 1.35, GNU coreutils 8.32.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement.shell_verb_effects import _scan_options

# The arities the real tools document, restated here as TEST INPUT (the oracle),
# not read back out of the module under test.
_SED = dict(takes_arg=frozenset("efl"), optional_arg=frozenset("i"))
_CP = dict(takes_arg=frozenset("tS"))
_TAR = dict(takes_arg=frozenset("fCTXb"))


# ----------------------------------------------------------------------
# The bundling axis -- the one both earlier must-fixes left open
# ----------------------------------------------------------------------

def test_a_bundled_letter_is_found_even_though_the_token_is_not_the_flag():
    """`-ni` is not `-i` and does not start with `-i`, yet it writes in place."""
    flags, operands = _scan_options(["-ni", "s/aaa/BUNDLED/p", "f1.txt"], **_SED)
    assert "i" in flags, flags
    assert "n" in flags, flags
    assert flags["i"] is None, flags
    assert operands == ["s/aaa/BUNDLED/p", "f1.txt"], operands


def test_a_bundled_letter_still_takes_the_token_remainder_as_its_suffix():
    """`-ni.bak` rewrote f2.txt AND created f2.txt.bak -- so `i` is present and
    its optional argument is the remainder `.bak`, not the next token."""
    flags, operands = _scan_options(["-ni.bak", "s/aaa/X/p", "f2.txt"], **_SED)
    assert flags["i"] == ".bak", flags
    assert "n" in flags, flags
    assert operands == ["s/aaa/X/p", "f2.txt"], operands


def test_the_remainder_after_an_optional_arg_letter_is_the_suffix_not_more_letters():
    """`sed -in` created `q.txtn`, so `n` was consumed as `i`'s SUFFIX -- the
    walk stops at the first argument-taking letter. A decomposer that kept
    walking would report a `-n` that the real tool never saw."""
    flags, _ = _scan_options(["-in", "s/aaa/Q/", "q.txt"], **_SED)
    assert flags["i"] == "n", flags
    assert "n" not in flags, (
        "the walk continued past an argument-taking letter -- real sed treated "
        "the remainder as the suffix, not as another option"
    )


def test_the_t_letter_is_found_inside_a_bundle_and_takes_the_next_element():
    """`cp -rt dest1 src` really created dest1/src/a.txt."""
    flags, operands = _scan_options(["-rt", "dest1", "src"], **_CP)
    assert flags["t"] == "dest1", flags
    assert "r" in flags, flags
    assert operands == ["src"], operands


def test_the_t_letter_is_found_in_a_different_bundle_too():
    """`cp -vt dest2 src/a.txt` printed `'src/a.txt' -> 'dest2/a.txt'`."""
    flags, operands = _scan_options(["-vt", "dest2", "src/a.txt"], **_CP)
    assert flags["t"] == "dest2", flags
    assert operands == ["src/a.txt"], operands


# ----------------------------------------------------------------------
# OPTIONAL vs MANDATORY -- measured in both directions
# ----------------------------------------------------------------------

def test_an_optional_argument_is_never_taken_from_the_next_element():
    """MEASURED: `sed -i .bak 's/aaa/DETACH/' f3.txt` errors and changes nothing,
    because `.bak` was read as the SCRIPT. So the detached form is not an
    in-place suffix, and `.bak` stays an operand."""
    flags, operands = _scan_options(["-i", ".bak", "s/aaa/DETACH/", "f3.txt"], **_SED)
    assert flags["i"] is None, flags
    assert operands == [".bak", "s/aaa/DETACH/", "f3.txt"], operands


def test_a_mandatory_argument_is_taken_from_the_next_element_when_unattached():
    flags, operands = _scan_options(["-t", "dest", "a.txt", "b.txt"], **_CP)
    assert flags["t"] == "dest", flags
    assert operands == ["a.txt", "b.txt"], operands


def test_a_mandatory_argument_attached_to_its_letter_is_read_off_the_token():
    """`-tdest` is the attached spelling of `-t dest`."""
    flags, operands = _scan_options(["-tdest", "a.txt"], **_CP)
    assert flags["t"] == "dest", flags
    assert operands == ["a.txt"], operands


def test_a_mandatory_argument_at_the_end_of_argv_has_no_operand_and_does_not_crash():
    flags, operands = _scan_options(["-t"], **_CP)
    assert flags["t"] is None, flags
    assert operands == [], operands


# ----------------------------------------------------------------------
# The tar trap -- a THIRD tool, so the rule is getopt's and not coreutils'
# ----------------------------------------------------------------------

def test_the_tar_trap_is_reproduced_exactly():
    """`tar -xfC ar.tar tdest` fails with `tar: C: Cannot open`, because `f`
    took the remainder "C" as the archive name. Anything that reports a `-C`
    here has invented an option the real tool never parsed."""
    flags, operands = _scan_options(["-xfC", "ar.tar", "tdest"], **_TAR)
    assert flags["f"] == "C", flags
    assert "C" not in flags, (
        "reported a -C that real tar never saw -- this is the exact misread that "
        "makes `tar: C: Cannot open` the tool's actual output"
    )
    assert operands == ["ar.tar", "tdest"], operands


def test_the_working_tar_form_resolves_both_operands_to_the_right_letters():
    """`tar -xf ar.tar -C tdest` is the form that really extracted into tdest."""
    flags, operands = _scan_options(["-xf", "ar.tar", "-C", "tdest"], **_TAR)
    assert flags["f"] == "ar.tar", flags
    assert flags["C"] == "tdest", flags
    assert "x" in flags, flags
    assert operands == [], operands


def test_the_leading_directory_form_resolves_too():
    """`tar -C tdest2 -xf ar.tar` also really extracted into tdest2."""
    flags, _ = _scan_options(["-C", "tdest2", "-xf", "ar.tar"], **_TAR)
    assert flags["C"] == "tdest2", flags
    assert flags["f"] == "ar.tar", flags


# ----------------------------------------------------------------------
# Long options
# ----------------------------------------------------------------------

def test_a_long_option_with_an_attached_value_splits_on_the_first_equals():
    """`sed --in-place=.b2 's/aaa/LONG/' f4.txt` rewrote f4.txt and created
    f4.txt.b2."""
    flags, operands = _scan_options(["--in-place=.b2", "s/aaa/LONG/", "f4.txt"], **_SED)
    assert flags["--in-place"] == ".b2", flags
    assert operands == ["s/aaa/LONG/", "f4.txt"], operands


def test_a_long_option_value_containing_an_equals_keeps_the_tail_intact():
    flags, _ = _scan_options(["--target-directory=a=b"], **_CP)
    assert flags["--target-directory"] == "a=b", flags


def test_a_bare_long_option_carries_no_operand():
    flags, operands = _scan_options(["--in-place", "s/a/b/", "f.txt"], **_SED)
    assert flags["--in-place"] is None, flags
    assert operands == ["s/a/b/", "f.txt"], operands


# ----------------------------------------------------------------------
# The other direction -- what must NOT be swept up
# ----------------------------------------------------------------------

def test_a_letter_run_carrying_neither_letter_reports_neither():
    """The negative control. Without it every assertion above would pass on a
    decomposer that simply answered yes."""
    flags, operands = _scan_options(["-rv", "a.txt", "b.txt"], **_CP)
    assert "t" not in flags, flags
    assert set(flags) == {"r", "v"}, flags
    assert operands == ["a.txt", "b.txt"], operands


def test_a_double_dash_ends_option_parsing():
    """POSIX: everything after `--` is an operand, even if it looks like a flag."""
    flags, operands = _scan_options(["--", "-t", "weird.txt"], **_CP)
    assert flags == {}, flags
    assert operands == ["-t", "weird.txt"], operands


def test_a_bare_dash_is_an_operand_not_a_letter_run():
    """`cat -` reads stdin: a lone `-` is the conventional stdin operand, and
    decomposing it would produce an empty, meaningless letter run."""
    flags, operands = _scan_options(["-", "f.txt"], **_CP)
    assert flags == {}, flags
    assert operands == ["-", "f.txt"], operands


def test_an_option_consumed_as_an_operand_is_not_also_reported_as_an_operand():
    """`-t dest` must not leave `dest` in the operand list -- that is how a
    destination directory gets double-counted as a source."""
    _flags, operands = _scan_options(["-t", "dest", "src.txt"], **_CP)
    assert "dest" not in operands, operands


@pytest.mark.parametrize("junk", [None, 3, b"-t"])
def test_a_non_string_argument_is_skipped_rather_than_crashing(junk):
    """`_scan_options` sits on the permission path; a malformed arg list must
    degrade, never raise (the gate's own posture at `gate.py:129`)."""
    flags, operands = _scan_options(["-t", "dest", junk, "src.txt"], **_CP)
    assert flags["t"] == "dest", flags
    assert operands == ["src.txt"], operands
