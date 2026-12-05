"""
persona part c1 -- the parts of a soul or dreams document (pure functions)
==========================================================================
A soul or dreams file is Markdown. A SECTION is one ``## `` heading line and the lines
under it, up to the next ``## `` heading; the text before the first heading is the
section named "" (the preamble). ``makeup_write`` changes one section at a time with
these functions, so "delete that dream" removes one section and never the file.

Rules every function keeps:
* Byte for byte: the sections joined give back the text exactly (line ends, a BOM,
  trailing spaces), and a change touches only the section it names.
* A byte order mark at the very start (an editor on Windows may save one) belongs to
  the preamble: the line after it is read as it would be without it, so "﻿## A"
  is the section A, and no change ever drops the mark (persona c1 fix1, R2).
* A ``## `` line inside a fenced code block (``` or ~~~) is text, not a heading.
* A heading is named loosely -- leading ``#`` marks, spaces and case do not matter --
  and one name must match exactly one section: none or two is refused (``SectionRefused``
  carrying the reason and what is there), never a guess at the first.
* A new body can neither start a section of its own (a ``## `` line) nor leave a code
  fence open (that would swallow every section after it).

No I/O here: the tool reads and writes the file under its lock (tools/makeup_write_docs.py).
Guide: docs/Master-Project-Guide/rebuild/backend/prompt/makeup.md
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

__all__ = ["Section", "SectionRefused", "split", "headings", "find", "add", "edit",
           "delete", "check_heading", "read_hash", "MAX_HEADING_CHARS", "READ_HASH_CHARS"]

MAX_HEADING_CHARS = 200
BOM = "﻿"
READ_HASH_CHARS = 16


def read_hash(text: str) -> str:
    """The short hash of a whole document as read: given to the model with the soul or
    dreams (makeup/sections.py) and in the tool's answer, sent back as makeup_write's
    ``read_hash`` so a change made since the model read it is refused (fix1, R3)."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:READ_HASH_CHARS]
_HEADING = re.compile(r"^ {0,3}##(?:[ \t]+(.*?))?[ \t]*$")
_CLOSING_HASHES = re.compile(r"[ \t]+#+$|^#+$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class SectionRefused(ValueError):
    """A section change that cannot be made. ``reason`` is one of: missing, twice,
    exists, heading_bad, body_heading, open_fence, preamble_heading."""

    def __init__(self, reason: str, heading: str = "", found: list | None = None):
        super().__init__(reason)
        self.reason = reason
        self.heading = heading
        self.found = list(found or [])


@dataclass(frozen=True)
class Section:
    heading: str        # the title as written ("" for the preamble)
    start: int          # where its text starts in the document
    raw: str            # its text: the heading line and the lines under it

    @property
    def end(self) -> int:
        return self.start + len(self.raw)

    @property
    def is_preamble(self) -> bool:
        return self.start == 0 and not _is_heading_line(self.raw.split("\n", 1)[0])

    @property
    def bom(self) -> str:
        """The byte order mark this section starts with: only the preamble's can."""
        return BOM if self.start == 0 and self.raw.startswith(BOM) else ""


def _title(line: str) -> str | None:
    """The heading's title when *line* is a ``## `` heading, else None."""
    match = _HEADING.match(line.rstrip("\r\n"))
    if match is None:
        return None
    return _CLOSING_HASHES.sub("", (match.group(1) or "").strip()).strip()


def _is_heading_line(line: str) -> bool:
    return _title(line) is not None


def _lines(text: str):
    """(line, title or None) for each line, a fenced block's lines never headings. A BOM
    at the start is a line of its own (the preamble's), never part of the first line."""
    if text.startswith(BOM):
        yield BOM, None
        text = text[len(BOM):]
    fence = ""
    for line in text.splitlines(keepends=True):
        opened = _FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                fence = ""
            yield line, None
        elif opened:
            fence = opened.group(1)
            yield line, None
        else:
            yield line, _title(line)


def _fence_left_open(text: str) -> bool:
    fence = ""
    for line in text.splitlines():
        opened = _FENCE.match(line)
        if fence and opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
            fence = ""
        elif not fence and opened:
            fence = opened.group(1)
    return bool(fence)


def split(text: str) -> list[Section]:
    """The preamble (always first, maybe empty) and each ``## `` section, in order."""
    out: list[Section] = []
    heading, start, buf, pos = "", 0, [], 0
    for line, title in _lines(text):
        if title is not None:
            out.append(Section(heading, start, "".join(buf)))
            heading, start, buf = title, pos, []
        buf.append(line)
        pos += len(line)
    out.append(Section(heading, start, "".join(buf)))
    return out


def headings(text: str) -> list[str]:
    return [s.heading for s in split(text)[1:]]


def _key(name: str) -> str:
    name = re.sub(r"^\s*#+", "", name)
    return " ".join(_CLOSING_HASHES.sub("", name.strip()).split()).casefold()


def find(text: str, heading: str) -> Section:
    """The one section *heading* names; refuses none or two (with what is there)."""
    want = _key(heading if isinstance(heading, str) else "")
    secs = split(text)
    if want == "":
        matches = [secs[0]] + [s for s in secs[1:] if _key(s.heading) == ""]
    else:
        matches = [s for s in secs[1:] if _key(s.heading) == want]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SectionRefused("missing", heading, [s.heading for s in secs[1:]])
    raise SectionRefused("twice", heading, [s.raw for s in matches])


def check_heading(heading) -> str:
    """A new heading's title, trimmed; refuses an empty one, a line break or an overlong one."""
    if not isinstance(heading, str) or "\n" in heading or "\r" in heading:
        raise SectionRefused("heading_bad", str(heading or ""))
    title = " ".join(re.sub(r"^\s*#+", "", heading).split())
    title = _CLOSING_HASHES.sub("", title).strip()
    if not title or len(title) > MAX_HEADING_CHARS:
        raise SectionRefused("heading_bad", title)
    return title


def _check_body(body: str) -> None:
    if any(title is not None for _line, title in _lines(body)):
        raise SectionRefused("body_heading")
    if _fence_left_open(body):
        raise SectionRefused("open_fence")


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _body(body: str, nl: str) -> str:
    """The body's lines with the document's line end, no blank lines around them."""
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return body.replace("\n", nl)


def _taken(text: str, title: str, *, but: Section | None = None) -> None:
    for s in split(text)[1:]:
        if _key(s.heading) == _key(title) and (but is None or s.start != but.start):
            raise SectionRefused("exists", s.heading)


def add(text: str, heading: str, body: str, after: str | None = None) -> tuple[str, str]:
    """(the new text, the new section): at the end, or right after the section *after*
    names. The section before gains only the line end it needs to end its line."""
    title = check_heading(heading)
    _check_body(body if isinstance(body, str) else "")
    _taken(text, title)
    nl = _newline(text)
    where = len(text) if after is None else find(text, after).end
    head, tail = text[:where], text[where:]
    if head and head != BOM and not head.endswith(("\n", "\r")):
        head += nl
    lines = _body(body if isinstance(body, str) else "", nl)
    chunk = f"## {title}{nl}" + (lines + nl if lines else "")
    if tail:
        chunk += nl          # a blank line before the next heading
    return head + chunk + tail, chunk


def _ends(raw: str) -> tuple[str, str, str]:
    """(leading blank lines, the content, trailing line ends) of a section body."""
    content = raw.strip("\r\n")
    if not content:
        return "", "", raw
    lead = raw[:len(raw) - len(raw.lstrip("\r\n"))]
    tail = raw[len(raw.rstrip("\r\n")):]
    return lead, content, tail


def edit(text: str, heading: str, body: str | None = None,
         new_heading: str | None = None) -> tuple[str, str, str]:
    """(the new text, the section as it was, the section as it is now). *body* replaces
    the lines under the heading; *new_heading* renames it; the blank lines around keep."""
    sec = find(text, heading)
    nl = _newline(text)
    if sec.is_preamble:
        head_line, rest = sec.bom, sec.raw[len(sec.bom):]
        if new_heading is not None:
            raise SectionRefused("preamble_heading")
    else:
        first, sep, rest = sec.raw.partition("\n")
        head_line = first + sep
    if new_heading is not None:
        title = check_heading(new_heading)
        _taken(text, title, but=sec)
        ending = head_line[len(head_line.rstrip("\r\n")):]
        head_line = f"## {title}{ending}"
    if body is not None:
        _check_body(body)
        lead, content, tail = _ends(rest)
        lines = _body(body, nl)
        more = sec.end < len(text)
        if not lines:
            rest = tail                   # the body cleared; its blank lines stay
        elif not content:                 # a heading with nothing under it yet
            rest = lines + nl + (rest if rest else (nl if more else ""))
        else:
            rest = lead + lines + (tail if tail or not more else nl)
        if lines and head_line not in ("", BOM) and not head_line.endswith(("\n", "\r")):
            head_line += nl
    chunk = head_line + rest
    return text[:sec.start] + chunk + text[sec.end:], sec.raw, chunk


def delete(text: str, heading: str) -> tuple[str, str]:
    """(the new text, the section removed)."""
    sec = find(text, heading)
    keep = sec.bom                       # deleting the opening never drops the file's BOM
    return text[:sec.start] + keep + text[sec.end:], sec.raw[len(keep):]
