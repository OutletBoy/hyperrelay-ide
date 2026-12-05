"""Shell-token dequote -- Task 5: PowerShell regression pin + fail-honest pin.

NOTHING HERE IS NEW BEHAVIOUR. The PowerShell lexer already strips its quote
delimiters and already resolves quoted paths correctly, and the bash parser
already fails honestly on an unterminated quote. This slice fixes the BASH
tokenizer only, so these files pin the half that was already right -- so the
slice can be shown not to have disturbed it, rather than merely asserted not to
have.

ORACLE PROVENANCE (ADR-022): real GNU bash 5.2.37 and real Windows PowerShell
5.1, both executed on 2026-08-01, plus the stated contract in
`powershell_danger.py`'s tokenizer comment. Never the code under test.

ONE HONEST CORRECTION IS RECORDED HERE RATHER THAN SILENTLY PINNED. The lexer
comment says delimiters are stripped "and adjacent quoted/unquoted runs
concatenate, matching PowerShell". The stripping is right and the concatenation
is right FOR A DANGER FLOOR, but "matching PowerShell" is not what PowerShell
does in argument mode -- measured, `Show-Argv "-Rec"urse` returns argc=2
(`-Rec`, `urse`), not one concatenated token. See
`test_ps_adjacent_run_concatenation_is_ours_not_powershells` for why the
behaviour is still the correct one to keep, and the handback for the
recommendation. The comment is inside this slice's do-not-change territory, so
it is reported, not edited.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.bash_parser.walker import (
    collect_cmd_pairs,
    parse_bash_command,
)
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.powershell_danger import ps_command_pairs


# ----------------------------------------------------------------------
# PowerShell lexer -- pinned, and NOT changed by this slice
# ----------------------------------------------------------------------

def test_ps_strips_quote_delimiters_from_values():
    """`powershell_danger.py`'s stated contract: "Quote delimiters are STRIPPED
    from the value". Real PowerShell agrees (`Show-Argv "a`"b"` -> `a"b`)."""
    assert ps_command_pairs('Remove-Item "-Recurse" C:/x') == [
        ("Remove-Item", ("-Recurse", "C:/x"))
    ]
    assert ps_command_pairs("Remove-Item '-Recurse' C:/x") == [
        ("Remove-Item", ("-Recurse", "C:/x"))
    ]


def test_ps_single_quote_doubling_is_an_ESCAPE_and_bash_disagrees():
    """THE §2.2 RULING, made measurable.

    PowerShell's `''` inside a literal string is an ESCAPED single quote; bash
    has no such escape, so the same spelling is two adjacent literal runs that
    CONCATENATE. Both measured on 2026-08-01:

        PowerShell:  Show-Argv 'a''b'   -> argc=1, [a'b]
        bash:        argv.sh   'a''b'   -> argc=1, [ab]

    This is precisely why the bash rules were DERIVED FROM BASH rather than
    copied from the PowerShell lexer: copying would have manufactured a new
    wrong-value class in the shell that had none.
    """
    assert ps_command_pairs("Get-Content 'a''b'") == [("Get-Content", ("a'b",))]

    ast = parse_bash_command("cat 'a''b'")
    assert not ast.parse_failed
    assert collect_cmd_pairs(ast.root) == [("cat", ("ab",))]


def test_ps_adjacent_run_concatenation_is_ours_not_powershells():
    """Our lexer concatenates `"-Rec"urse` into `-Recurse`. Real PowerShell does
    NOT: measured, it passes TWO arguments (`-Rec`, `urse`).

    The behaviour is kept anyway and this pin records why rather than papering
    over it: `-Rec` is a valid prefix abbreviation of `-Recurse` in PowerShell,
    so the payload really does recurse, and `ps_flag_matcher`'s prefix rule
    would match either spelling. Concatenating is therefore the over-BLOCK
    direction on a danger floor -- the direction this floor chooses on purpose.
    What is inaccurate is only the comment's claim of PARITY with PowerShell.
    """
    assert ps_command_pairs('Remove-Item "-Rec"urse C:/x') == [
        ("Remove-Item", ("-Recurse", "C:/x"))
    ]


def test_ps_backtick_semantics_are_untouched():
    """Backtick is PowerShell's ESCAPE character, not command substitution --
    which is exactly why the bash substitution-honesty scan is scoped to the
    bash branch and does not read PS tokens with bash's grammar."""
    assert ps_command_pairs('Get-Content "a`"b"') == [("Get-Content", ('a"b',))]
    # Outside quotes the backtick escapes too (permsafe-B round 1, spec F4:
    # `I`EX` is `IEX`); it was kept literally before, a documented residual.
    assert ps_command_pairs("Get-Content a`b") == [("Get-Content", ("ab",))]


@pytest.mark.parametrize("spelling", ['"{p}"', "'{p}'", "{p}"])
def test_ps_effect_resolution_of_a_quoted_path_is_unchanged(tmp_path, spelling):
    """The PowerShell half of `resolve_effects` was correct before this slice and
    must be correct after it. All three spellings name the same file."""
    target = str(tmp_path / ".env").replace("\\", "/")
    es = resolve_effects("powershell", {"command": f"Get-Content {spelling.format(p=target)}"},
                         str(tmp_path))
    paths = [e.path for e in es.effects if e.source != "cwd"]
    assert paths == [str((tmp_path / ".env").resolve())]
    assert es.resolution_incomplete is False


# ----------------------------------------------------------------------
# Fail-honest on unparseable input -- existing behaviour, pinned
# ----------------------------------------------------------------------

_UNPARSEABLE = [
    ("unterminated single quote", "rm -rf '/home/Bob Files"),
    ("unterminated double quote", 'rm -rf "/home/Bob Files'),
    ("unbalanced backtick", "cat `unterminated"),
    ("unterminated $( subshell", "echo $(rm -rf /home"),
    # NEW CONSTRUCT introduced by this slice -- it must fail the same honest way
    # as every quoting construct that preceded it, not silently swallow input.
    ("unterminated ANSI-C quote", "cat $'unterminated"),
]


@pytest.mark.parametrize("label,command", _UNPARSEABLE, ids=[l for l, _c in _UNPARSEABLE])
def test_unparseable_input_fails_honest_not_silent(tmp_path, label, command):
    """ADR-056: the parser could not reason about this command, so it must card
    and must NOT be auto-promotable in any mode -- never a confident answer.

    Asserted at BOTH layers, because either alone can pass while the other is
    broken: the AST is flagged `parse_failed`, AND the classifier turns that into
    a never_auto card.
    """
    ast = parse_bash_command(command)
    assert ast.parse_failed is True, label

    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))
    decision = eng.check_permission("bash", {"command": command})
    assert decision.tier is PermissionTier.ASK_USER, (label, decision.reason)
    assert decision.never_auto is True, (label, decision.reason)


@pytest.mark.parametrize("label,command", _UNPARSEABLE, ids=[l for l, _c in _UNPARSEABLE])
def test_unparseable_input_emits_no_confident_effects(tmp_path, label, command):
    """The effect set for an unparseable command carries the honest note and the
    incomplete flag -- it never claims to know which files are touched."""
    es = resolve_effects("bash", {"command": command}, str(tmp_path))
    assert es.resolution_incomplete is True, label
    assert any("could not safely read this command" in n for n in es.notes), es.notes
    assert [e for e in es.effects if e.source != "cwd"] == [], label


def test_ps_unterminated_quotes_still_never_raise():
    """`ps_command_pairs` is documented never-raise; garbage in must not become
    an exception that the caller's except-branch turns into a different story."""
    for garbage in ("'unterminated", '"also unterminated', "", "   "):
        ps_command_pairs(garbage)   # must not raise
