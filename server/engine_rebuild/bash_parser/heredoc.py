"""
bash_parser.heredoc -- where a here-document body ends, read as bash reads it.

A pure reader over the raw text, kept out of ``tokenizer.py`` so that file
stays under the sec-9 size limit (moved in permsafe-A addendum 3; behaviour
unchanged). Like ``quoting.decode_ansi_c`` it returns ``None`` where the
tokenizer must refuse, and the tokenizer raises its own ``_ParseError`` -- the
command then cards (never_auto).

Every rule was measured in GNU bash (see the function); our own code is never
the oracle (ADR-022).
"""

from __future__ import annotations

from typing import Optional


def read_heredoc_body(text: str, i: int, delim: str, *, strip_tabs: bool,
                      crlf: bool) -> tuple[Optional[str], int, str]:
    """Read body lines from ``text[i]`` through the delimiter line.

    Returns ``(body, index after the end line, "")``, or ``(None, index, why)``
    when the body cannot be read safely.

    EXACT MATCH, AS BASH. A body ends only at a line that is exactly the
    delimiter; ``<<-`` first strips leading TABS (never spaces). Measured,
    GNU bash 5.2.37: a line ` EOF`, `EOF ` or `EOF<NBSP>` does NOT end the
    body -- the lines after it are still body, not commands.

    THE CRLF DECISION. Two real bashes disagree on a carriage return: Linux
    bash keeps it (the delimiter read from a CRLF opening line is `EOF\\r`,
    and a line `EOF\\r` ends only such a body), while msys / Git Bash drops
    a `\\r` before every line end (measured: `EOF\\r` ends a body opened on
    an LF line). A line that ends the body under BOTH readings ends it here
    -- a CRLF script throughout, or LF throughout. A line that ends it under
    only one, or that equals the delimiter only once whitespace around it is
    stripped (space, tab, NBSP, `\\r`), is refused: the command cards
    (never_auto) rather than betting which shell will run it. The earlier
    `.strip()` match was NOT the safe direction: it ended a body bash keeps
    reading, so text bash runs as commands was hidden in a quoted string.

    A body that never reaches its delimiter is refused too."""
    n = len(text)
    linux_delim = delim + "\r" if crlf else delim
    body_start = i
    while i < n:
        line_start = i
        while i < n and text[i] != "\n":
            i += 1
        line = text[line_start:i]
        if i < n:
            i += 1
        if strip_tabs:
            line = line.lstrip("\t")
        ends_linux = line == linux_delim
        ends_msys = (line[:-1] if line.endswith("\r") else line) == delim
        if ends_linux and ends_msys:
            return text[body_start:line_start], i, ""
        if ends_linux or ends_msys or line.strip() == delim.strip():
            return None, i, "here-document end line is ambiguous"
    return None, i, "unterminated here-document"
