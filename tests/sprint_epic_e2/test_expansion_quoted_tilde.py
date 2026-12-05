"""Expansion / path-resolution -- the quoted tilde (Task 4).

THE DISTINCTION THAT DECIDES THIS FILE'S SHAPE
-----------------------------------------------
Grammar facts get implemented EXACTLY; environment facts get honesty. A mount
point is an environment fact, so the sibling file answers it with a note and a
treat-as-outside classification. A tilde is GRAMMAR -- bash expands it only when
the leading character is unquoted, and that is fully decidable from the token
alone -- so it gets an exact answer and never a card.

MEASURED BY EXECUTION, 2026-08-01, GNU bash 5.2.37 (msys). A directory literally
named `~` was created under a scratch cwd and a marker planted in it:

    cat "~/x.txt"    -> LITERAL-MARKER      (read <cwd>/~/x.txt)
    cat '~/x.txt'    -> LITERAL-MARKER
    cat "~"/x.txt    -> LITERAL-MARKER
    cat ~/x.txt      -> cat: /c/Users/user/x.txt: No such file or directory
    echo hi > "~/out.txt"   -> landed at <cwd>/~/out.txt
    echo ~/"x y"     -> /c/Users/user/x y   (the QUOTED span is the value; the
                                              tilde is still bare, so it expands)
    echo ~user/x    -> /c/Users/user/x

So a literal tilde is an ordinary relative path whose first component happens to
be `~`, and it joins under the working directory. Before this slice `_canon`
called `expanduser` unconditionally, so both spellings landed in the home
directory and the analyser inspected a file the shell never touched.

ORACLE PROVENANCE (ADR-022): every expectation below derives from the executed
measurements above and from the ratified design ruling ("carry one bit -- leading
character quoted? -- through extraction; skip `expanduser` when set"). None
derives from reading the implementation. The real-bash EQUALITY assertions live
in `test_shell_token_dequote_oracle.py`, which re-runs the shell at seal tier.

TOOL-CLASS SCOPE OF A GREEN RUN: the BASH tool only. Quoting provenance exists
only for shell command text -- a file-tool `path` parameter carries no quotes, so
there is nothing to carry and that branch keeps today's `expanduser`.

A RECORDED DIVERGENCE THIS SLICE DOES NOT CLOSE
------------------------------------------------
`~<unknown-user>` is an EXPANSION divergence, not a quoting one, and it is
pre-existing. Measured: bash leaves `~root/x` literal because no user `root`
exists on this host, while Python's `expanduser` invents `C:\\Users\\root\\x`.
Task 4 carries the quoting bit and deliberately changes nothing about which
unquoted tildes expand, so the gap is pinned below rather than silently claimed
fixed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.bash_parser.tokenizer import _ST_UNQUOTED, _Tokenizer
from server.engine_rebuild.bash_parser.walker import (
    collect_cmd_pairs,
    get_command_names,
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.confinement.effects import _canon, resolve_effects
from server.engine_rebuild.permission_engine import DANGEROUS_PATTERNS


@pytest.fixture
def wd(tmp_path):
    d = tmp_path / "wd"
    d.mkdir()
    return d


def _paths(wd: Path, command: str, cls: str) -> list[str]:
    es = resolve_effects("bash", {"command": command}, str(wd.resolve()))
    return [e.path for e in es.effects if e.effect_class == cls and e.source != "cwd"]


def _home_user() -> str:
    """The current account name, derived -- never the hardcoded `user` that the
    measurement above happened to run under."""
    return Path.home().name


# ======================================================================
# The five forms named in the acceptance contract
# ======================================================================

def test_a_quoted_leading_tilde_stays_literal(wd):
    """`cat "~/x.txt"` reads `<cwd>/~/x.txt` -- executed and confirmed above."""
    expected = str((wd.resolve() / "~" / "x.txt").resolve())
    assert _paths(wd, 'cat "~/x.txt"', "READ") == [expected]


def test_a_single_quoted_leading_tilde_stays_literal(wd):
    expected = str((wd.resolve() / "~" / "x.txt").resolve())
    assert _paths(wd, "cat '~/x.txt'", "READ") == [expected]


def test_a_bare_leading_tilde_still_expands(wd):
    """Unquoted tilde keeps today's expansion -- the ruling is explicit that this
    half does not change. Asserted so the fix cannot over-reach into a form bash
    genuinely expands."""
    expected = str((Path.home() / "x.txt").resolve())
    assert _paths(wd, "cat ~/x.txt", "READ") == [expected]


def test_only_the_tilde_quoted_is_still_literal(wd):
    """`"~"/x.txt` -- the states string answers PER CHARACTER, so a quoted tilde
    followed by an unquoted remainder is still literal. This is the form that
    separates a real per-character mask from a "does the raw token start with a
    quote character" shortcut, which a dequoted value could not answer at all."""
    expected = str((wd.resolve() / "~" / "x.txt").resolve())
    assert _paths(wd, 'cat "~"/x.txt', "READ") == [expected]


def test_a_bare_tilde_with_a_quoted_remainder_still_expands(wd):
    """`~/"x y.txt"` -- the tilde itself is bare, so bash expands it even though
    a later span is quoted. The mirror image of the test above, and the pair is
    what proves the bit is read from the LEADING character rather than from
    "was this token quoted anywhere"."""
    expected = str((Path.home() / "x y.txt").resolve())
    assert _paths(wd, 'cat ~/"x y.txt"', "READ") == [expected]


def test_tilde_user_follows_the_same_rule(wd):
    """`~<user>` per the same quoting rule: bare expands, quoted is literal.
    The account name is derived from the running environment."""
    user = _home_user()
    bare = _paths(wd, f"cat ~{user}/x.txt", "READ")
    assert bare == [str((Path.home() / "x.txt").resolve())], bare

    quoted = _paths(wd, f'cat "~{user}/x.txt"', "READ")
    assert quoted == [str((wd.resolve() / f"~{user}" / "x.txt").resolve())], quoted


def test_the_bit_reaches_a_redirect_destination_too(wd):
    """`echo hi > "~/out.txt"` landed at `<cwd>/~/out.txt` when executed. A
    redirect target reaches `_canon` through a different call site than an
    argument does, so argument-only plumbing would leave this half wrong."""
    expected = str((wd.resolve() / "~" / "out.txt").resolve())
    assert _paths(wd, 'echo hi > "~/out.txt"', "WRITE") == [expected]

    bare = _paths(wd, "echo hi > ~/out.txt", "WRITE")
    assert bare == [str((Path.home() / "out.txt").resolve())], bare


def test_an_escaped_tilde_is_literal_too(wd):
    """A backslash-escaped leading tilde emits with the LITERAL state, so it
    rides the same bit with no extra rule -- which is the point of carrying the
    tokenizer's own provenance rather than re-deriving quoting downstream."""
    expected = str((wd.resolve() / "~" / "x.txt").resolve())
    assert _paths(wd, "cat \\~/x.txt", "READ") == [expected]


def test_a_tilde_that_is_not_leading_is_untouched(wd):
    """`a~b` has no tilde expansion in bash regardless of quoting, and never had:
    the guard must not start mangling interior tildes."""
    expected = str((wd.resolve() / "a~b.txt").resolve())
    assert _paths(wd, "cat a~b.txt", "READ") == [expected]
    assert _paths(wd, 'cat "a~b.txt"', "READ") == [expected]


# ======================================================================
# `_canon`'s own contract for the bit
# ======================================================================

def test_canon_skips_expanduser_only_when_told_the_lead_was_quoted(wd):
    root = str(wd.resolve())
    assert _canon("~/x.txt", root)[0] == str((Path.home() / "x.txt").resolve())
    assert _canon("~/x.txt", root, lead_quoted=False)[0] == str((Path.home() / "x.txt").resolve())
    assert _canon("~/x.txt", root, lead_quoted=True)[0] == str((wd.resolve() / "~" / "x.txt").resolve())


def test_the_bit_defaults_off_so_every_untouched_caller_is_unchanged(wd):
    """`lead_quoted` is additive with a False default -- `pointed_paths`
    (`reach.py:189`) and the file-tool branch pass no such thing and must keep
    expanding, because a typed path or a tool parameter carries no quoting."""
    es = resolve_effects("file_read", {"path": "~/x.txt"}, str(wd.resolve()))
    assert [e.path for e in es.effects] == [str((Path.home() / "x.txt").resolve())]


# ======================================================================
# THE SHARED-CONTRACT PINS -- the TOK_WORD tuple shape and its consumers
# ======================================================================

def test_the_word_token_carries_the_bit_without_disturbing_its_first_two_slots():
    """The token tuple grew a third element. Every consumer indexes `tok[0]` and
    `tok[1]` positionally (`parser.py:118-124` and `:133-134`), so appending is
    safe -- this pins that the first two slots still mean what they meant."""
    toks = _Tokenizer('cat "~/x.txt" ~/y.txt').run()
    words = [t for t in toks if t[0] == "WORD"]
    assert [t[1] for t in words] == ["cat", "~/x.txt", "~/y.txt"]
    assert [t[2] for t in words] == [False, True, False]


def test_the_bit_is_read_from_the_states_string_not_from_the_raw_text():
    """The provenance must come from the tokenizer's per-character state string,
    which is the only thing that still knows about quoting after the value is
    dequoted. A value-based heuristic cannot answer `"~"/x` at all -- its value is
    `~/x`, character-identical to the bare form.
    """
    quoted = _Tokenizer('"~"/x').run()
    bare = _Tokenizer("~/x").run()
    assert quoted[0][1] == bare[0][1] == "~/x", "precondition: the VALUES are identical"
    assert quoted[0][2] is True and bare[0][2] is False, (
        "the two forms are distinguishable ONLY through the states string"
    )
    assert _ST_UNQUOTED == "U"


def test_collect_cmd_pairs_keeps_its_two_tuple_shape_by_default():
    """The pairs shape is consumed by `permission_engine.py:1077`, the
    PowerShell walk's shared funnel, and `test_shell_token_dequote_powershell_pin`
    (which asserts tuple EQUALITY). The bit is opt-in so none of them move."""
    ast = parse_bash_command('cat "~/x.txt"')
    assert collect_cmd_pairs(ast.root) == [("cat", ("~/x.txt",))]


def test_collect_cmd_pairs_yields_the_bit_only_on_request():
    ast = parse_bash_command('cat "~/x.txt" ~/y.txt')
    assert collect_cmd_pairs(ast.root, with_lead_quoted=True) == [
        ("cat", ("~/x.txt", "~/y.txt"), (True, False)),
    ]


@pytest.mark.parametrize("command,src_literal,dst_literal", [
    ('cp -r "~/src.txt" ~/dst.txt', True, False),
    ('cp -r ~/src.txt "~/dst.txt"', False, True),
    ('cp -r "~/src.txt" "~/dst.txt"', True, True),
    ("cp -r ~/src.txt ~/dst.txt", False, False),
])
def test_src_dest_verbs_keep_each_arg_with_its_own_provenance(
    wd, command, src_literal, dst_literal
):
    """ADDED AFTER A SURVIVING MUTATION -- this gap was real, not hypothetical.

    The src/dest branch (`cp`, `mv`, ...) FILTERS flags out of the argument list
    before splitting leading args from the final one. The provenance has to be
    filtered by the SAME selection; indexing it by position in the filtered list
    instead applies one argument's quoting to another. A mutation doing exactly
    that passed 789 tests -- every tilde case in this file uses a single-argument
    verb, so nothing exercised the split.

    The `-r` flag is load-bearing: without a flag present the filtered and
    unfiltered indices coincide and the mutation is invisible. All four quoting
    combinations are covered so neither side can be right by accident.
    """
    home = Path.home().resolve()
    root = wd.resolve()
    expect_src = str((root / "~" / "src.txt").resolve()) if src_literal \
        else str((home / "src.txt").resolve())
    expect_dst = str((root / "~" / "dst.txt").resolve()) if dst_literal \
        else str((home / "dst.txt").resolve())

    es = resolve_effects("bash", {"command": command}, str(root))
    by_class = {e.effect_class: e.path for e in es.effects if e.source != "cwd"}
    assert by_class.get("READ") == expect_src, (command, by_class)
    assert by_class.get("WRITE") == expect_dst, (command, by_class)


def test_the_bit_tuple_always_matches_the_arg_tuple_in_length():
    """An alignment invariant, asserted over shapes that synthesise args from
    somewhere other than a WORD token: a brace expansion (whose members come from
    splitting the COMMAND) and an assignment-as-arg. A drift here would silently
    apply one argument's provenance to another."""
    for command in ["{rm,-rf,/tmp/x}", "A=1 cat ~/x.txt", "cat $(echo ~/x.txt)"]:
        ast = parse_bash_command(command)
        for pair in collect_cmd_pairs(ast.root, with_lead_quoted=True):
            assert len(pair[2]) == len(pair[1]), f"{command}: {pair}"


def test_the_other_walker_entry_points_are_unchanged():
    """`get_command_names` and `has_dangerous_pattern` both route through
    `collect_cmd_pairs`; the default shape must keep them working, and the danger
    floor must be exactly as loud as before."""
    ast = parse_bash_command('cat "~/x.txt" && rm -rf /tmp/x')
    assert get_command_names(ast) == ["cat", "rm"]
    assert has_dangerous_pattern(ast, DANGEROUS_PATTERNS) is True


# ======================================================================
# The recorded, NOT-closed divergence
# ======================================================================

def test_an_unknown_user_tilde_still_diverges_from_bash(wd):
    """REDDEN-WHEN-FIXED. Measured: bash leaves `~root/x` literal because no user
    `root` exists on this host, while Python's `expanduser` invents
    `C:\\Users\\root\\x`. That is an EXPANSION divergence; Task 4 carries a
    QUOTING bit and deliberately does not touch which unquoted tildes expand.

    Recorded here so the gap cannot be mistaken for closed. If it ever is closed,
    this test reddens and forces a deliberate update rather than silent staleness.
    """
    root = str(wd.resolve())
    ours, _note = _canon("~nosuchuser_hr/x.txt", root)
    assert ours is not None
    assert "nosuchuser_hr" in ours
    assert not ours.startswith(str(wd.resolve())), (
        "we now treat an unknown-user tilde as literal, matching bash -- the "
        "divergence recorded here appears to be FIXED; update this test."
    )


# ----------------------------------------------------------------------
# The defensive padding must be LOUD (CQ SHOULD-FIX, closed 2026-08-01)
# ----------------------------------------------------------------------

def test_lead_quoted_padding_is_observable_not_silent(caplog):
    """`_lead_quoted_for` pads a short provenance tuple to `len(args)`, which is
    the fail-safe direction -- but a SILENT pad would let a future construction
    site that forgets `arg_lead_quoted` yield confidently wrong tilde decisions
    forever. The recovery stays (an exception on the danger floor's parse path is
    worse than an over-expansion); the silence does not.

    Asserted on a hand-built node BY DESIGN: no live path produces a mismatch --
    that is the point of the guard, and it is why this behaviour needs its own
    witness rather than riding on an end-to-end case that cannot reach it.
    """
    import logging
    from server.engine_rebuild.bash_parser.nodes import CommandNode
    from server.engine_rebuild.bash_parser.walker import _lead_quoted_for

    node = CommandNode(command="cat", args=("~/a", "~/b", "~/c"),
                       arg_lead_quoted=(True,))

    with caplog.at_level(logging.WARNING, logger="server.engine_rebuild.bash_parser.walker"):
        out = _lead_quoted_for(node)

    # Fail-safe VALUE preserved: known flag kept, the rest padded expand-as-before.
    assert out == (True, False, False), out
    # ...and the drift is VISIBLE.
    assert any(r.levelno >= logging.WARNING for r in caplog.records), (
        "the padding recovered silently -- a future construction site that drops "
        "arg_lead_quoted would never surface"
    )
    assert "arg_lead_quoted" in caplog.text


def test_lead_quoted_matching_lengths_stay_quiet(caplog):
    """The other direction: a well-formed node must NOT warn, or the signal is
    noise and gets tuned out."""
    import logging
    from server.engine_rebuild.bash_parser.nodes import CommandNode
    from server.engine_rebuild.bash_parser.walker import _lead_quoted_for

    node = CommandNode(command="cat", args=("~/a", "~/b"),
                       arg_lead_quoted=(True, False))
    with caplog.at_level(logging.WARNING, logger="server.engine_rebuild.bash_parser.walker"):
        assert _lead_quoted_for(node) == (True, False)
    assert not caplog.records, caplog.text
