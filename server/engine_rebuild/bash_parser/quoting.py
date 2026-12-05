"""
bash_parser.quoting -- bash's quote-removal rules that need no tokenizer state.

Two pure decoders the tokenizer applies while it reads a word, kept here so
``tokenizer.py`` stays under the sec-9 size limit (moved out in permsafe-A
addendum 2; behaviour unchanged):

* ``decode_ansi_c`` -- the body of a ``$'...'`` span.
* ``unescape_backtick`` -- the script a backtick span runs.

Every rule was measured in GNU bash (see each function); our own code is never
the oracle (ADR-022).
"""

from __future__ import annotations

from typing import Optional

_HEX_DIGITS = "0123456789abcdefABCDEF"
_OCTAL_DIGITS = "01234567"

#: The single-character ANSI-C escapes. `\?` is included because bash accepts
#: it; unlisted escapes KEEP their backslash (measured: `$'a\qb'` -> `a\qb`).
_ANSI_C_SIMPLE = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
    "n": "\n", "r": "\r", "t": "\t", "v": "\v",
    "\\": "\\", "'": "'", '"': '"', "?": "?",
}

#: Inside backticks bash removes a backslash only before these characters, and
#: also before a double quote when the backticks sit in a double-quoted span.
#: Measured, GNU bash 5.2.37 (msys) 2026-09-27, echo probes:
#: x=`echo \`echo nested\`` -> nested; `echo \$(echo d)` -> d;
#: "`echo \"dq\"`" -> dq, while unquoted, in a here-document and in arithmetic
#: `\"` stays and the text between two of them runs as commands.
_BT_ESCAPABLE = "$`\\"


def decode_ansi_c(text: str, i: int) -> tuple[Optional[str], int]:
    """Decode the ``$'...'`` span whose body starts at ``text[i]`` (just past
    the opening quote). Return ``(decoded, index just past the closing quote)``,
    or ``(None, len(text))`` when the quote never closes -- the tokenizer then
    raises, so the command cards (the fail-honest path, as for ``'...'``)."""
    n = len(text)
    buf: list[str] = []
    while i < n:
        c = text[i]
        if c == "'":
            return "".join(buf), i + 1
        if c != "\\" or i + 1 >= n:
            buf.append(c)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt in _ANSI_C_SIMPLE:
            buf.append(_ANSI_C_SIMPLE[nxt])
            i += 2
            continue
        if nxt == "x":
            j = k = i + 2
            while k < n and k - j < 2 and text[k] in _HEX_DIGITS:
                k += 1
            if k > j:
                buf.append(chr(int(text[j:k], 16)))
                i = k
                continue
        elif nxt in ("u", "U"):
            width = 4 if nxt == "u" else 8
            j = k = i + 2
            while k < n and k - j < width and text[k] in _HEX_DIGITS:
                k += 1
            if k > j:
                buf.append(chr(int(text[j:k], 16)))
                i = k
                continue
        elif nxt in _OCTAL_DIGITS:
            j = k = i + 1
            while k < n and k - j < 3 and text[k] in _OCTAL_DIGITS:
                k += 1
            buf.append(chr(int(text[j:k], 8) & 0xFF))
            i = k
            continue
        elif nxt == "c" and i + 2 < n:
            buf.append(chr(ord(text[i + 2].upper()) ^ 0x40))
            i += 3
            continue
        # Unrecognised escape: bash keeps BOTH characters (measured).
        buf.append(c)
        buf.append(nxt)
        i += 2
    return None, n


def unescape_backtick(raw: str, *, in_double_quotes: bool = False) -> str:
    """The script a backtick span runs: its raw text with bash's backslash
    removal applied, so an escaped inner pair is the nested substitution bash
    runs, not text."""
    keep = _BT_ESCAPABLE + ('"' if in_double_quotes else "")
    out: list[str] = []
    i, n = 0, len(raw)
    while i < n:
        if raw[i] == "\\" and i + 1 < n and raw[i + 1] in keep:
            out.append(raw[i + 1])
            i += 2
            continue
        out.append(raw[i])
        i += 1
    return "".join(out)
