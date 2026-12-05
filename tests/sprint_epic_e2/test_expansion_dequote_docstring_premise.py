"""Expansion slice Task 7 -- `nested_interpreter._dequote`'s premise, corrected.

Routed here per Spec S3 from the dequote slice's review round: that slice found
`_dequote`'s docstring premise falsified by its own change but did not own the
file, so the correction was deferred to whichever slice next touched it.

THE PREMISE THAT WAS FALSE -- AND THE OVERCORRECTION THAT WAS ALSO FALSE
--------------------------------------------------------------------------
The docstring asserted, as its reason for existing, that "the bash parser RETAINS
quote characters in arg tokens". That general claim stopped being true at commit
`99e9bd74`: the tokenizer emits a token's literal VALUE with quote DELIMITERS
removed, and any quote character left in a value is DATA.

The first attempt at correcting it went too far in the other direction -- it
claimed the arg "now arrives already clean" and that `_dequote` is "a no-op on
it". MEASURED, that is wrong: `bash -c '"rm -rf /"'` yields the arg
`"rm -rf /"`. The outer SINGLE quotes were the delimiters and are gone; the inner
double quotes were always data and survive. `_dequote` still strips them, and
that is what hands the classifier a payload it can match.

Both errors are the same §11 failure in opposite directions -- a claim about what
the system does that was never checked against what it does. This file exists so
the third version cannot drift either way without a test going red.

WHAT THIS FILE PINS, AND WHY BOTH HALVES ARE NEEDED
----------------------------------------------------
Only the docstring changed; the function is untouched. A docstring correction is
exactly the kind of edit that drifts into a behaviour change unnoticed, so:

  * the FIRST half pins what the bash path ACTUALLY delivers -- delimiters gone,
    a nested layer surviving as data -- so the corrected reason cannot go stale;
  * the SECOND half pins that `_dequote` STILL STRIPS, so nobody reads the
    correction as "it is dead" and deletes it. Deleting it would be a floor
    change dressed up as a comment fix.

ORACLE (ADR-022): the tokenizer's stated value contract ("a token value is the
word's LITERAL VALUE -- what bash itself would hand the command as one element of
argv -- with quote DELIMITERS removed"), plus the dequote slice's own measured
finding that `bash -c '"rm -rf /"'` moved from an auto-promotable ASK_USER to a
BLOCK once the delimiters stopped being emitted.

TOOL-CLASS SCOPE: this file makes no claim about what any gate DOES with the
payload; it pins one helper's contract and the tokenizer fact its docstring now
rests on.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.bash_parser.walker import collect_cmd_pairs, parse_bash_command
from server.engine_rebuild.nested_interpreter import _dequote


def test_the_bash_path_strips_delimiters_but_a_nested_layer_survives_as_data():
    """The corrected premise, asserted at the source it is a claim about.

    The OUTER single quotes were this token's delimiters and are gone. The inner
    double quotes were inside them, so they were data all along and remain --
    which is the tokenizer's value contract, not a bug, and is exactly why
    `_dequote` is still needed here.
    """
    ast = parse_bash_command("""bash -c '"rm -rf /"'""")
    pairs = collect_cmd_pairs(ast.root)
    name, args = pairs[0]
    assert name == "bash", pairs
    assert args == ("-c", '"rm -rf /"'), args


def test_dequote_is_what_makes_that_payload_classifiable():
    """The load-bearing half of the correction: on the surviving data layer
    `_dequote` is NOT a no-op, and stripping it is what yields a payload the
    target classifier can match."""
    ast = parse_bash_command("""bash -c '"rm -rf /"'""")
    payload = collect_cmd_pairs(ast.root)[0][1][1]
    assert payload == '"rm -rf /"'
    assert _dequote(payload) == "rm -rf /"


def test_dequote_is_a_no_op_on_an_unquoted_payload():
    assert _dequote("rm -rf /") == "rm -rf /"


@pytest.mark.parametrize("raw,expected", [
    ('"rm -rf /"', "rm -rf /"),
    ("'rm -rf /'", "rm -rf /"),
    ('"unbalanced', '"unbalanced'),
    ("'", "'"),
    ("", ""),
    ('"a" and "b"', 'a" and "b'),   # ONE layer only, by design
])
def test_dequote_still_strips_one_matched_layer(raw, expected):
    """The behaviour half. `_dequote` remains live for callers that DO hand it
    quoted text; this pins that the docstring correction changed nothing."""
    assert _dequote(raw) == expected


def test_the_docstring_records_that_the_premise_changed():
    """A deliberately WEAK static tripwire, and the weakness is the point.

    The first version of this test asserted the false sentence was ABSENT from
    the docstring -- and it fired on the corrected docstring, which QUOTES the
    sentence in order to refute it. A substring check cannot tell an assertion
    from a quotation, so it is the wrong instrument for that job and is not
    reinstated. The behavioural tests above are the real guard; this one only
    checks the correction is still narrated rather than silently reverted to a
    bare claim.
    """
    doc = _dequote.__doc__ or ""
    assert "99e9bd74" in doc, (
        "the docstring no longer cites the commit that changed the premise -- "
        "a future reader gets a claim with no way to date or check it"
    )
    assert "DATA" in doc, (
        "the docstring should state the actual rule (leftover quotes are data), "
        "not merely that something changed"
    )
