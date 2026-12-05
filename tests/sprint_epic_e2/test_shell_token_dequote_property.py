"""Shell-token dequote -- Task 1: the metamorphic quoting-invariance property.

WHAT THIS IS FOR
----------------
`bash_parser/tokenizer.py` implements the full bash quote grammar (span
recognition, escape-pair preservation, `$(...)`/backtick nesting, unterminated-
quote detection) and then writes the delimiters back INTO the token value. So a
quoted token's value carries its own quote characters, `Path('"C:/x/y.txt"')` is
not absolute, and the analyser and the executor disagree about which location a
command touches.

ORACLE PROVENANCE (ADR-022 -- current code is NEVER its own oracle)
-------------------------------------------------------------------
Two independent sources, no third:

  * **Real bash, by execution.** Every expected datum in the exact-value section
    below was read off `bash 5.2.37` on 2026-08-01 (`argv.sh` echoing `"$@"`),
    not derived from this repo. The measured pairs are quoted inline beside each
    case so a reader can re-run them.
  * **PLAN intent** (`docs/superpowers/plans/2026-08-01-shell-token-dequote-PLAN.md`
    §2.2 / §4.1): delimiter removal at value construction plus adjacent-run
    concatenation, with single-quote rules DERIVED FROM BASH (bash has no `''`
    doubling escape -- `'a''b'` is two adjacent literal runs concatenating).

COVERAGE IS A GRAMMAR, NOT A MATRIX (PLAN §4)
---------------------------------------------
The naive product over {argument, redirect} x {single, double} x {path shape} x
{location} is uncountable in practice -- it was written as 8, then 12, then 24,
then 60, and the axes are not independent. So coverage here is the GENERATOR'S
GRAMMAR: a finite, inspectable set of BASE PATH productions x QUOTING
productions x POSITION productions. A new quoting form is one new production,
not a doubled matrix.

THE PRECONDITION IS PART OF THE PROPERTY
-----------------------------------------
`extract(quoted) == extract(bare)` holds in bash only for tokens that contain no
EXPANSION trigger. A leading `~` is the sharp case and it is measured, not
assumed: bash gives `~/x` -> `/c/Users/<user>/x` but `"~/x"` -> the literal
`~/x`. Quoting is therefore NOT value-invariant for tilde-led tokens, and
`_BASE_PATHS` excludes `~ $ ` * ? [ ]` for that reason. See
`test_quoted_tilde_divergence_is_recorded_not_asserted_invariant` at the bottom,
which pins the known divergence honestly instead of hiding it inside the
property's generator.

SCOPE OF WHAT A GREEN RUN HERE CLAIMS (census standing truth 4 -- every claim
states its tool-class scope): this file asserts the VALUE CONTRACT of the bash
tokenizer as observed through `resolve_effects` for the `bash` tool. It says
nothing about PowerShell (separate lexer, separate pins), nothing about `repl`
(uninspectable by construction), and nothing about what a command does that the
enumerated-verb extractor never classifies.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement.effects import resolve_effects


# ----------------------------------------------------------------------
# The production entry point under test
# ----------------------------------------------------------------------

def _extract(command: str, working_dir: str):
    """The analyser's answer to "which locations does this command touch".

    Deliberately the REAL entry point (`resolve_effects` for tool `bash`), not a
    tokenizer-level probe: the defect is only observable once a token value is
    fed to path resolution, and a leaf probe would measure a branch production
    never takes.

    The cwd EXECUTE marker is dropped -- it is constant for every command and
    would mask a difference rather than reveal one.
    """
    es = resolve_effects("bash", {"command": command}, working_dir)
    return (
        tuple(sorted((e.effect_class, e.path) for e in es.effects if e.source != "cwd")),
        es.resolution_incomplete,
    )


# ----------------------------------------------------------------------
# The generator grammar
# ----------------------------------------------------------------------

#: Base paths, all free of expansion triggers (`~ $ ` * ? [ ]`) so that quoting
#: is genuinely value-invariant in bash -- see the module docstring.
_BASE_PATHS = (
    "C:/tmp/dq/file.txt",     # whole-span absolute, Windows drive form
    "/tmp/dq/file.txt",       # whole-span absolute, POSIX
    "/c/tmp/dq/file.txt",     # git-bash drive form (_translate_posix_drive's input)
    "sub/file.txt",           # relative
    "../sib/file.txt",        # parent-refs
    "file.txt",               # filename-only
    "sub/dir/",               # dirname-only
)


def _thirds(p: str) -> tuple[str, str, str]:
    a = max(1, len(p) // 3)
    b = max(a + 1, (2 * len(p)) // 3)
    return p[:a], p[a:b], p[b:]


def _q_bare(p: str) -> str:
    return p


def _q_whole_double(p: str) -> str:
    return f'"{p}"'


def _q_whole_single(p: str) -> str:
    return f"'{p}'"


def _q_head_double(p: str) -> str:
    a, b, c = _thirds(p)
    return f'"{a}"{b}{c}'


def _q_tail_double(p: str) -> str:
    a, b, c = _thirds(p)
    return f'{a}{b}"{c}"'


def _q_middle_double(p: str) -> str:
    a, b, c = _thirds(p)
    return f'{a}"{b}"{c}'


def _q_adjacent_double(p: str) -> str:
    """`"a"b"c"` -- adjacent runs concatenate into ONE word (measured:
    `C:/tmp/"a"b".txt"` -> `C:/tmp/ab.txt`, argc=1)."""
    a, b, c = _thirds(p)
    return f'"{a}"{b}"{c}"'


def _q_adjacent_single(p: str) -> str:
    """`'a''b'c` -- bash has NO `''` doubling escape (that is PowerShell); this
    is two adjacent literal runs concatenating. Measured: `'a''b'` -> `ab`."""
    a, b, c = _thirds(p)
    return f"'{a}''{b}'{c}"


def _q_mixed_adjacency(p: str) -> str:
    a, b, c = _thirds(p)
    return f"'{a}'\"{b}\"{c}"


def _q_escape_one_char(p: str) -> str:
    """A backslash outside quotes makes the NEXT character literal (measured:
    `\\;` -> `;`, `\\ x` -> ` x`). Escaping an ordinary character is therefore a
    value-preserving quoting construct."""
    idx = next((i for i, ch in enumerate(p) if ch.isalnum()), None)
    if idx is None:
        return p
    return p[:idx] + "\\" + p[idx:]


def _q_dollar_single(p: str) -> str:
    """ANSI-C quoting. `$'...'` with no escape sequence present is the plain
    literal (measured: `$'a\\tb'` decodes the tab, `$'a\\qb'` -> `a\\qb`)."""
    return f"$'{p}'"


def _q_dollar_double(p: str) -> str:
    """Locale-translation quoting. With no message catalogue it is exactly a
    double-quoted string (measured: `$"abc"` -> `abc`)."""
    return f'$"{p}"'


_QUOTINGS = (
    _q_whole_double,
    _q_whole_single,
    _q_head_double,
    _q_tail_double,
    _q_middle_double,
    _q_adjacent_double,
    _q_adjacent_single,
    _q_mixed_adjacency,
    _q_escape_one_char,
    _q_dollar_single,
    _q_dollar_double,
)


def _pos_argument(tok: str) -> str:
    return f"cat {tok}"


def _pos_redirect(tok: str) -> str:
    return f"echo hi > {tok}"


_POSITIONS = (_pos_argument, _pos_redirect)


# ----------------------------------------------------------------------
# §4.1 -- the metamorphic property
# ----------------------------------------------------------------------

@pytest.mark.parametrize("base", _BASE_PATHS, ids=lambda p: p.replace("/", "_"))
@pytest.mark.parametrize("quoting", _QUOTINGS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("position", _POSITIONS, ids=lambda f: f.__name__)
def test_extraction_is_invariant_under_quoting(tmp_path, base, quoting, position):
    """For any path needing no quoting, the locations the analyser computes are
    invariant under quoting ANY span of the token, in either quote style, in
    argument or redirect position.

    Every measured surface in the PLAN's §1.1 table is an instance of this one
    assertion; this is the per-commit guard. The differential shell oracle
    (`test_shell_token_dequote_oracle.py`) is the seal-tier companion that
    answers "and is that the location bash actually operates on".
    """
    wd = str(tmp_path)
    bare = _extract(position(_q_bare(base)), wd)
    quoted = _extract(position(quoting(base)), wd)
    assert quoted == bare, (
        f"quoting changed the computed location\n"
        f"  bare   : {position(_q_bare(base))!r} -> {bare}\n"
        f"  quoted : {position(quoting(base))!r} -> {quoted}"
    )


# ----------------------------------------------------------------------
# §4.1 -- quote-REQUIRING content: the expected value comes from the
# generator's datum, never from a hand-written cell
# ----------------------------------------------------------------------

#: (datum, command spelling that must yield exactly that datum). Every RHS was
#: read off real bash 5.2.37 on 2026-08-01; the comment records the measurement.
_EXACT_VALUE_FORMS = (
    ("a b.txt", '"a b.txt"'),            # argc=1, [a b.txt]
    ("a b.txt", "'a b.txt'"),            # argc=1, [a b.txt]
    ("a b.txt", "a\\ b.txt"),            # `\ ` -> literal space; argc=1
    ("O'Brien.txt", "\"O'Brien.txt\""),  # a single quote is data inside "..."
    ("it's.txt", "'it'\\''s.txt'"),      # PLAN §2.3; argc=1, [it's.txt]
    ('say"hi".txt', "'say\"hi\".txt'"),  # a double quote is data inside '...'
    ('say"hi".txt', 'say\\"hi\\".txt'),  # escaped double quotes, unquoted word
    ("a\tb.txt", "$'a\\tb.txt'"),        # ANSI-C: $'a\tb' -> a<TAB>b
    (".env", "$'\\x2e\\x65\\x6e\\x76'"), # ANSI-C hex: measured -> .env
    ("AB.txt", "$'\\101\\102.txt'"),     # ANSI-C octal: $'\101\102' -> AB
    ("it's.txt", "$'it\\'s.txt'"),       # ANSI-C escaped quote -> it's.txt
    ("a\\qb.txt", "$'a\\qb.txt'"),       # unknown escape KEEPS the backslash
    ("abc.txt", '$"abc.txt"'),           # $"..." with no catalogue == "..."
)


@pytest.mark.parametrize(
    "datum,spelling", _EXACT_VALUE_FORMS,
    ids=[f"{i}-{s}" for i, (_d, s) in enumerate(_EXACT_VALUE_FORMS)],
)
def test_quote_requiring_content_extracts_to_the_generated_datum(tmp_path, datum, spelling):
    """For content that CANNOT be written bare, invariance has no bare twin to
    compare against -- so the expected value is the generated datum itself,
    canonicalised the way the resolver canonicalises. A hand-written expected
    path would re-introduce exactly the enumerate-today's-examples failure the
    property design replaces."""
    wd = str(tmp_path)
    expected_path = str((Path(wd) / datum).resolve())
    got, _incomplete = _extract(f"cat {spelling}", wd)
    assert got == (("READ", expected_path),), (
        f"spelling {spelling!r} should carry the datum {datum!r}\n"
        f"  expected: {expected_path!r}\n"
        f"  got     : {got}"
    )


# ----------------------------------------------------------------------
# Known divergence, recorded rather than smuggled into the generator
# ----------------------------------------------------------------------

def test_the_tilde_forms_now_diverge_because_bash_diverges(tmp_path):
    """REWRITTEN 2026-08-01 by the expansion / path-resolution slice, which
    CLOSED the divergence this test used to record.

    The dequote slice pinned the gap as an admission: `_canon` called
    `expanduser` unconditionally, so `~/x` and `"~/x"` resolved identically and
    the test asserted `bare == quoted` "by admission, not by correctness". It was
    written REDDEN-WHEN-FIXED and it duly reddened. This is the deliberate update
    it demanded, not a deletion.

    ORACLE (ADR-022 -- the new code is NEVER the oracle for its own rewrite): the
    ratified design ruling 2026-08-01, Ruling 2 -- "bash expands `~` only when the
    leading character is unquoted ... carry one bit through extraction; skip
    `expanduser` when set, so the literal `~/x` joins under the working directory
    exactly as bash does" -- corroborated by execution against GNU bash 5.2.37
    with a real directory named `~`: `cat "~/x.txt"` read `<cwd>/~/x.txt` while
    `cat ~/x.txt` looked in `$HOME`.

    So the two forms MUST now differ, and each must land where bash lands. The
    exhaustive per-form coverage lives in `test_expansion_quoted_tilde.py`; this
    keeps the record where the original finding was made.
    """
    wd = str(tmp_path)
    bare, _ = _extract("cat ~/dq_probe.txt", wd)
    quoted, _ = _extract('cat "~/dq_probe.txt"', wd)

    assert bare != quoted, (
        "the two tilde forms resolve identically again -- the quoting bit has "
        "stopped reaching `_canon`"
    )
    assert bare == (("READ", str((Path.home() / "dq_probe.txt").resolve())),), bare
    assert quoted == (("READ", str((Path(wd) / "~" / "dq_probe.txt").resolve())),), quoted
