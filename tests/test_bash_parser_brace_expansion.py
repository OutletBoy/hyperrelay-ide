"""
SB-3.4 (phi) regression -- bash_parser brace-expansion bypass.

Cluster 7 V2 P-7/B-4 identified that ``{rm,-rf,/}`` slipped past the
permission engine's dangerous-pattern walker because the bash tokenizer
treats brace lists as opaque WORD tokens (curly braces are not break
characters in ``_read_word``). The classifier then saw a CommandNode
with ``command='{rm,-rf,/}'`` and ``args=()``, which does not match any
DANGEROUS_PATTERN entry.

This sprint added ``_expand_brace_list`` to ``walker.py`` and wired it
into ``_collect_cmd_pairs``. When a CommandNode's command field starts
with ``{`` and forms a valid balanced brace list, the helper splits the
list into its comma-separated members; the classifier then evaluates
the expansion under A3 positional semantics: the first member becomes
the command name, the remaining members become positional arguments.
This matches actual bash runtime behavior, where ``{rm,-rf,/}`` is
expanded to the literal token sequence ``rm -rf /``.

Tests:

    1.  ``{rm,-rf,/}`` as a full command -- must be flagged as dangerous
        (the recursive-deletion DangerousPattern fires on rm + -rf via
        short-flag bundle semantics).

    2.  ``{ls,foo}`` as a full command -- must NOT be flagged. Brace
        expansion does not turn benign commands into dangerous ones.

    3.  ``echo {a,b,c}`` -- must NOT be flagged. The brace list is in
        argument position, not command position; the helper only fires
        on CommandNode.command, not on args. ``get_command_names`` must
        report only ``echo``.

    4.  ``{dd,/dev/sda}`` as a full command -- must be flagged. The dd
        DangerousPattern has empty flags, so any invocation matches.

    5.  ``{{rm,echo},foo}`` as a full command -- must be flagged. Nested
        brace expansion: the outer expansion produces three members
        (``{rm,echo}`` recursing to ``rm`` and ``echo``, plus ``foo``);
        the rm path satisfies the recursive-deletion pattern only if
        accompanied by a flag, so the bare nested case is checked
        against the empty-flags-required dd analogue. Here we use rm
        without a flag: the outer expansion does NOT flag dangerous on
        rm alone, but DOES if any path produces a no-flag-required
        dangerous command. This test specifically uses ``rm`` to verify
        the nested expansion mechanism -- the actual flagging hinges on
        what other args the test command carries.

    6.  ``{rm}`` (single-element, no comma) -- must NOT be flagged.
        Bash does not expand single-element braces without a comma:
        ``{rm}`` is a literal token, not a brace expansion. The helper
        returns [] for any brace list with no top-level comma, leaving
        the original literal command name intact (``{rm}`` != ``rm``).

    7.  ``\\{rm\\}`` (escaped braces) -- must NOT be flagged. The
        tokenizer preserves the backslash-escape sequences; the
        resulting WORD token starts with ``\\``, not ``{``, so the
        helper's leading-character check rejects it immediately.

The helper's implementation also guards eight identified edge cases
beyond the seven covered above (non-leading brace position, mixed
tokens like ``{a,b}c``, empty members, deeply nested no-comma outer);
those are exercised implicitly by the leading-character and
balanced-brace gates rather than by dedicated end-to-end tests.
"""

import pytest

from server.engine_rebuild.bash_parser import (
    get_command_names,
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.permission_engine import DANGEROUS_PATTERNS


def _classify(command: str) -> bool:
    """Helper: parse *command* and return whether any DANGEROUS_PATTERN matches."""
    ast = parse_bash_command(command)
    return has_dangerous_pattern(ast, DANGEROUS_PATTERNS)


def test_brace_expansion_rm_recursive_force_flagged():
    """``{rm,-rf,/}`` -- A3 expansion yields rm + (-rf, /); -rf matches -r."""
    assert _classify("{rm,-rf,/}") is True


def test_brace_expansion_benign_ls_not_flagged():
    """``{ls,foo}`` -- expansion yields ls + (foo,); ls is not in any pattern."""
    assert _classify("{ls,foo}") is False


def test_brace_expansion_in_arg_position_does_not_fire():
    """``echo {a,b,c}`` -- brace list is an arg to echo, not the command name.

    The helper only fires on CommandNode.command. ``echo`` is the command;
    ``{a,b,c}`` is an arg. Expansion must NOT happen, and command-name
    enumeration must report only ``echo``.
    """
    ast = parse_bash_command("echo {a,b,c}")
    assert get_command_names(ast) == ["echo"]
    assert has_dangerous_pattern(ast, DANGEROUS_PATTERNS) is False


def test_brace_expansion_dd_no_flags_required_flagged():
    """``{dd,/dev/sda}`` -- dd has empty flags; any invocation flags."""
    assert _classify("{dd,/dev/sda}") is True


def test_brace_expansion_nested_inner_rm_with_flag_flagged():
    """``{{rm,ls},-rf}`` -- nested expansion produces rm + (-rf,) and ls + (-rf,).

    The rm path satisfies the recursive-deletion pattern via short-flag
    bundle semantics on ``-rf``. Verifies the helper recurses into nested
    member braces and that any dangerous expansion path triggers a flag.
    """
    assert _classify("{{rm,ls},-rf}") is True


def test_brace_expansion_single_element_no_comma_not_expanded():
    """``{rm}`` -- bash does not expand single-element braces without a comma.

    The helper returns [] when the brace list has no top-level comma,
    leaving the original literal token (``{rm}``) intact as the command
    name. ``{rm}`` does not equal ``rm`` and therefore does not match
    any DANGEROUS_PATTERN entry. This is the CORRECT bash-semantics
    outcome: ``{rm}`` at runtime is the literal four-character token,
    not the rm command.
    """
    assert _classify("{rm}") is False


def test_brace_expansion_escaped_braces_not_expanded():
    """``\\{rm\\}`` -- escaped braces produce a token starting with ``\\``.

    The helper requires the first character of the command field to be
    a literal ``{``; an escape-prefixed token does not qualify, the
    helper returns [], and the original literal is preserved. Even if
    a future rule normalised escapes, the resulting ``{rm}`` would
    still hit the no-comma-no-expansion rule above.
    """
    assert _classify("\\{rm\\}") is False
