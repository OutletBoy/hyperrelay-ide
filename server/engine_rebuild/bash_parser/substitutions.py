"""
bash_parser.substitutions -- find the command substitutions inside RAW text.

A WORD's live substitution spans are NOT found here: the tokenizer records each
one where it reads it (slot 3 of a WORD / ASSIGN token), because only the
tokenizer still knows which ``$(`` or backtick is live syntax and which is
single-quoted text. Re-finding spans in a dequoted value let a literal opener
pair with, or wrap, a real substitution and hide it (permsafe-A addendum 2).

``find_substitutions`` serves the two places bash itself scans raw text, where
a quote character is DATA, not quoting:

* an UNQUOTED here-document body -- quotes do not quote there;
* the expression of a ``$(( ))`` arithmetic span -- measured, GNU bash 5.2.37
  (msys) 2026-09-27, echo probes: in ``$(( 1 + '$(' + $(echo 3) + ')' ))`` the
  single-quoted ``$(`` is LIVE (bash ran ``' + $(echo 3) + '`` as a command),
  and in ``$(( 1 + \\` + `echo 5` + 0 ))`` the escaped backtick is text and
  ``echo 5`` ran.

In both, a backslash escapes the next character, a backtick body is unescaped
as bash does it outside double quotes (``\\"`` stays; measured), and a span that
never closes is a parse error -- the command cards.

Arithmetic is told apart the way bash does it (measured, GNU bash 5.2.37,
2026-09-27): ``$((`` is arithmetic only when the inner ``(`` closes at the very
end -- ``$((echo hi))`` is an arithmetic syntax error and runs nothing, while
``$((echo x) )`` and ``$((echo x) ; (echo y))`` run commands. Inside arithmetic
only a nested substitution runs a program, so that is all an arithmetic span
yields.
"""

from __future__ import annotations

from typing import Optional

from .quoting import unescape_backtick
from .tokenizer import (
    KIND_BACKTICK,
    KIND_DOLLAR_PAREN,
    _ParseError,
    arith_end,
    match_paren,
    read_param,
)

__all__ = [
    "KIND_ARITHMETIC",
    "KIND_BACKTICK",
    "KIND_DOLLAR_PAREN",
    "find_substitutions",
    "is_arithmetic",
    "read_balanced",
]

KIND_ARITHMETIC = "arithmetic"


def read_balanced(text: str, open_idx: int, *, arith: bool = False) -> tuple[Optional[str], int]:
    """Given ``text[open_idx] == '('``, return ``(inner, index past the matching
    ')')``, or ``(None, len(text))`` when there is no match. The SAME matcher the
    tokenizer uses (``tokenizer.match_paren``: comments and here-documents read
    as bash reads them), so a span is closed where bash closes it."""
    try:
        end = match_paren(text, open_idx, arith=arith)
    except _ParseError:
        return None, len(text)
    return text[open_idx + 1:end - 1], end


def is_arithmetic(inner: str) -> bool:
    """True when ``$(`` + *inner* + ``)`` is bash arithmetic ``$((...))``."""
    if not inner.startswith("("):
        return False
    full = "$(" + inner + ")"
    return arith_end(full, 3, 0) == len(full)


def find_substitutions(text: str) -> list[tuple[str, str]]:
    """Return ``(kind, inner)`` for every top-level substitution span in the RAW
    *text* of an unquoted here-document body or an arithmetic expression (see
    the module docstring for why only those two)."""
    out: list[tuple[str, str]] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            i += 2
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            inner, end = read_balanced(text, i + 1, arith=True)
            if inner is None:
                raise _ParseError("unbalanced substitution")
            out.append((KIND_ARITHMETIC if is_arithmetic(inner) else KIND_DOLLAR_PAREN, inner))
            i = end
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "{":
            # One unit, as in a word (``tokenizer.read_param``): a `)` or quote
            # inside it is not ours; one it cannot read exactly raises.
            i, inner_spans = read_param(text, i)
            out.extend(inner_spans)
            continue
        if c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                if text[j] == "\\" and j + 1 < n:
                    j += 2          # an escaped backtick is not the closer
                    continue
                j += 1
            if j >= n:
                raise _ParseError("unbalanced backtick")
            out.append((KIND_BACKTICK, unescape_backtick(text[i + 1:j])))
            i = j + 1
            continue
        i += 1
    return out
