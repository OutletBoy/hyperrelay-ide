"""
file_diff.py -- Provider-agnostic envelope for unified-diff payloads.

Backend file-mutation tools (FileEditTool, FileWriteTool) project the
before/after file content onto a stable diff schema before the result
crosses the agent-loop boundary. The frontend deserializes one stable
contract; tool-specific differences (edit vs. write, create vs.
overwrite) are absorbed by the `operation` and `is_create` fields.

Two concrete frozen dataclasses live here:

* `DiffLine` -- a single row of the unified diff (context, addition,
  deletion, or hunk header), with optional source/target line numbers.
* `FileDiff` -- the envelope wrapping the full diff body for one file
  mutation, including per-side line totals and a creation flag.

Both types are immutable. Round-trip serialization is delivered by
`to_json()` and the `from_json()` class method. Malformed input or
missing required keys raise `FileDiffParseError`, which carries the
offending payload truncated to <=200 chars to make incident triage
cheap without leaking unbounded content into log streams.

Computation entry point:

* `compute_unified_diff(old, new, path, operation)` -- runs the stdlib
  `difflib.unified_diff` over the two text bodies, parses the unified
  output into `DiffLine` instances, and assembles a `FileDiff`. Default
  context is 3 lines (matches `difflib.unified_diff` default).

Design rationale (CLAUDE.md Section 4.6.5; ADR-001 Semantic Quality
Mandate): stdlib `difflib` is the industry-standard line-diff path. A
hand-rolled heuristic line-diff would trade semantic correctness for
no measurable gain and is forbidden by ADR-001. The hunk-header text
retains its full literal `@@ -A,B +C,D @@` form because that header IS
the marker for that line type (unlike `+`/`-`/` ` which are stripped
since the kind field carries that semantic).

Pure stdlib. No third-party dependencies.
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import re
from typing import Any

__all__ = [
    "DiffLine",
    "FileDiff",
    "FileDiffParseError",
    "compute_unified_diff",
]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Cap on how much of an offending payload is reproduced inside a parse
# error message. Triage benefits from seeing the head of the input;
# embedding multi-kilobyte content blobs in exception text does not.
_ERROR_PAYLOAD_LIMIT = 200

_VALID_KINDS: frozenset[str] = frozenset(
    {"context", "addition", "deletion", "hunk_header"}
)

_REQUIRED_ENVELOPE_FIELDS: frozenset[str] = frozenset(
    {
        "path",
        "operation",
        "lines",
        "old_line_count",
        "new_line_count",
        "is_create",
    }
)

_REQUIRED_LINE_FIELDS: frozenset[str] = frozenset(
    {"kind", "old_lineno", "new_lineno", "text"}
)

# Matches a unified-diff hunk header of the form `@@ -A[,B] +C[,D] @@`.
# The length groups B and D are optional because difflib emits them only
# when length differs from 1; defensive parsing accepts both forms.
_HUNK_HEADER_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@"
)

# Default unified-diff context window. Matches difflib.unified_diff
# default; documented here for callers who later want a configurable
# rendering surface.
_DEFAULT_CONTEXT = 3


# ---------------------------------------------------------------------------
# Typed exception
# ---------------------------------------------------------------------------


class FileDiffParseError(ValueError):
    """Raised when `FileDiff.from_json` cannot reconstruct an envelope.

    Inherits from `ValueError` so callers that catch the broader
    category still see the failure, while code that explicitly cares
    about parse failures can narrow on this subclass.

    The string form embeds the offending payload truncated to
    `_ERROR_PAYLOAD_LIMIT` characters; the truncated suffix is replaced
    with an ellipsis marker so the truncation is visually obvious.
    """


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class DiffLine:
    """A single line in a unified diff.

    The `kind` field carries the row's role; the leading marker
    character ('+' / '-' / ' ') has already been stripped from `text`
    for body lines. Hunk-header rows retain the full literal `@@ ... @@`
    in `text` because the header itself IS that line's marker.

    `old_lineno` is set for context and deletion rows (they exist in
    the source side); `new_lineno` is set for context and addition
    rows (they exist in the target side). Hunk-header rows leave both
    None.
    """

    kind: str
    old_lineno: int | None
    new_lineno: int | None
    text: str


@dataclasses.dataclass(frozen=True)
class FileDiff:
    """Unified diff envelope for a single file mutation.

    `lines` preserves the ordered body of the diff (hunk headers
    interleaved with context, addition, and deletion rows). When
    `old == new` the body is empty; the envelope still reports the two
    line totals so callers can render an "(no changes)" empty state
    without re-reading the source.
    """

    path: str
    operation: str
    lines: list[DiffLine]
    old_line_count: int
    new_line_count: int
    is_create: bool

    # ----- Serialization --------------------------------------------------

    def to_json(self) -> str:
        """Return the envelope as a UTF-8 JSON string.

        Field ordering matches the declaration order documented in the
        module docstring. `ensure_ascii=False` is set so unicode glyphs
        survive as literal characters rather than `\\uXXXX` escapes.
        """
        envelope: dict[str, Any] = {
            "path": self.path,
            "operation": self.operation,
            "lines": [
                {
                    "kind": line.kind,
                    "old_lineno": line.old_lineno,
                    "new_lineno": line.new_lineno,
                    "text": line.text,
                }
                for line in self.lines
            ],
            "old_line_count": self.old_line_count,
            "new_line_count": self.new_line_count,
            "is_create": self.is_create,
        }
        return json.dumps(envelope, ensure_ascii=False)

    # ----- Deserialization ------------------------------------------------

    @classmethod
    def from_json(cls, raw: str) -> "FileDiff":
        """Reconstruct an envelope from its JSON serialization.

        Raises `FileDiffParseError` for any of:
          * malformed JSON,
          * a non-object root,
          * missing required envelope or per-line fields,
          * a `lines` value that is not a list,
          * a line entry whose `kind` is not one of the four valid
            categories,
          * a non-string `path`/`operation`/`text`,
          * a non-bool `is_create`,
          * a non-int line-count or a non-(int|None) line-number field.

        The error message embeds the offending payload truncated to
        `_ERROR_PAYLOAD_LIMIT` characters.
        """
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise FileDiffParseError(
                _format_error("malformed JSON", raw, detail=str(exc))
            ) from exc

        if not isinstance(decoded, dict):
            raise FileDiffParseError(
                _format_error("root JSON value must be an object", raw)
            )

        missing = _REQUIRED_ENVELOPE_FIELDS - set(decoded.keys())
        if missing:
            raise FileDiffParseError(
                _format_error(
                    f"missing required envelope field(s): {sorted(missing)}",
                    raw,
                )
            )

        path = decoded["path"]
        operation = decoded["operation"]
        old_line_count = decoded["old_line_count"]
        new_line_count = decoded["new_line_count"]
        is_create = decoded["is_create"]
        lines_raw = decoded["lines"]

        if not isinstance(path, str):
            raise FileDiffParseError(
                _format_error("envelope field 'path' must be a string", raw)
            )
        if not isinstance(operation, str):
            raise FileDiffParseError(
                _format_error(
                    "envelope field 'operation' must be a string", raw
                )
            )
        # bool is a subclass of int; reject bool explicitly for the counts.
        if not isinstance(old_line_count, int) or isinstance(old_line_count, bool):
            raise FileDiffParseError(
                _format_error(
                    "envelope field 'old_line_count' must be an integer", raw
                )
            )
        if not isinstance(new_line_count, int) or isinstance(new_line_count, bool):
            raise FileDiffParseError(
                _format_error(
                    "envelope field 'new_line_count' must be an integer", raw
                )
            )
        if not isinstance(is_create, bool):
            raise FileDiffParseError(
                _format_error(
                    "envelope field 'is_create' must be a boolean", raw
                )
            )
        if not isinstance(lines_raw, list):
            raise FileDiffParseError(
                _format_error("envelope field 'lines' must be a list", raw)
            )

        lines: list[DiffLine] = []
        for index, item in enumerate(lines_raw):
            if not isinstance(item, dict):
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} must be an object", raw
                    )
                )
            line_missing = _REQUIRED_LINE_FIELDS - set(item.keys())
            if line_missing:
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} missing required field(s): "
                        f"{sorted(line_missing)}",
                        raw,
                    )
                )
            kind = item["kind"]
            if kind not in _VALID_KINDS:
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} has invalid kind {kind!r}; "
                        f"expected one of {sorted(_VALID_KINDS)}",
                        raw,
                    )
                )
            text = item["text"]
            if not isinstance(text, str):
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} field 'text' must be a string",
                        raw,
                    )
                )
            old_lineno = item["old_lineno"]
            new_lineno = item["new_lineno"]
            if old_lineno is not None and (
                not isinstance(old_lineno, int) or isinstance(old_lineno, bool)
            ):
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} field 'old_lineno' must be "
                        "an integer or null",
                        raw,
                    )
                )
            if new_lineno is not None and (
                not isinstance(new_lineno, int) or isinstance(new_lineno, bool)
            ):
                raise FileDiffParseError(
                    _format_error(
                        f"line at index {index} field 'new_lineno' must be "
                        "an integer or null",
                        raw,
                    )
                )

            lines.append(
                DiffLine(
                    kind=kind,
                    old_lineno=old_lineno,
                    new_lineno=new_lineno,
                    text=text,
                )
            )

        return cls(
            path=path,
            operation=operation,
            lines=lines,
            old_line_count=old_line_count,
            new_line_count=new_line_count,
            is_create=is_create,
        )


# ---------------------------------------------------------------------------
# Public computation entry point
# ---------------------------------------------------------------------------


def compute_unified_diff(
    old: str,
    new: str,
    path: str,
    operation: str,
) -> FileDiff:
    """Compute a `FileDiff` via stdlib `difflib.unified_diff`.

    Args:
        old:        Pre-mutation file content. Empty string signifies
                    creation; the resulting `FileDiff` carries
                    `is_create=True` and `old_line_count=0`.
        new:        Post-mutation file content.
        path:       Logical path the diff applies to. Stored verbatim
                    on the envelope; relative or absolute is the
                    caller's choice.
        operation:  Tool-origin tag, currently `"edit"` or `"write"`.
                    Stored verbatim; the schema does not enforce a
                    closed enum so future tools can extend without
                    schema churn.

    Returns:
        A populated `FileDiff`. When `old == new` the `lines` list is
        empty (no hunks); when `old` is empty and `new` is non-empty,
        every body line is an addition.

    Implementation notes:
        * Uses default unified-diff context window of 3 lines.
        * Skips difflib's `--- a/path` / `+++ b/path` file-header
          rows (those are file-level metadata, not body content).
        * Hunk-header rows retain their literal `@@ -A,B +C,D @@`
          text; the kind field is set to `"hunk_header"`.
        * Body rows have their leading `+` / `-` / ` ` marker
          stripped from `text`; the marker is implied by `kind`.
        * Source/target line numbers are seeded from each hunk
          header and incremented per emitted body row. Additions
          do not increment the source counter; deletions do not
          increment the target counter.
    """
    old_lines = old.splitlines()
    new_lines = new.splitlines()
    is_create = old == ""

    raw_diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            n=_DEFAULT_CONTEXT,
            lineterm="",
        )
    )

    body: list[DiffLine] = []
    old_cursor = 0
    new_cursor = 0
    inside_hunk = False

    for entry in raw_diff:
        # Skip difflib's file-header lines. They carry the empty
        # path placeholders ("--- " / "+++ ") because we did not
        # supply fromfile/tofile arguments; either way they are
        # file-level metadata, not body content.
        if entry.startswith("--- ") or entry.startswith("+++ "):
            continue

        if entry.startswith("@@"):
            match = _HUNK_HEADER_RE.match(entry)
            if match is None:
                # Defensive: difflib should always emit a parseable
                # header, but if a future stdlib release widens the
                # format we degrade to leaving cursors as-is rather
                # than crashing. The header text still reaches the
                # consumer for inspection.
                inside_hunk = True
                body.append(
                    DiffLine(
                        kind="hunk_header",
                        old_lineno=None,
                        new_lineno=None,
                        text=entry,
                    )
                )
                continue
            old_start = int(match.group(1))
            new_start = int(match.group(3))
            # difflib uses old_start=0 to signal "no source content"
            # (creation case). Body cursors should start at 1 for
            # natural 1-indexed line numbering otherwise.
            old_cursor = old_start if old_start > 0 else 1
            new_cursor = new_start if new_start > 0 else 1
            inside_hunk = True
            body.append(
                DiffLine(
                    kind="hunk_header",
                    old_lineno=None,
                    new_lineno=None,
                    text=entry,
                )
            )
            continue

        if not inside_hunk:
            # Pre-hunk content from difflib should not occur once we
            # have already filtered the file-header lines, but skip
            # defensively rather than misclassifying it.
            continue

        # Body row classification by the leading marker character.
        # difflib guarantees a non-empty entry inside a hunk; the
        # one-char prefix is the row's role.
        marker = entry[:1]
        text = entry[1:]
        if marker == " ":
            body.append(
                DiffLine(
                    kind="context",
                    old_lineno=old_cursor,
                    new_lineno=new_cursor,
                    text=text,
                )
            )
            old_cursor += 1
            new_cursor += 1
        elif marker == "-":
            body.append(
                DiffLine(
                    kind="deletion",
                    old_lineno=old_cursor,
                    new_lineno=None,
                    text=text,
                )
            )
            old_cursor += 1
        elif marker == "+":
            body.append(
                DiffLine(
                    kind="addition",
                    old_lineno=None,
                    new_lineno=new_cursor,
                    text=text,
                )
            )
            new_cursor += 1
        else:
            # Unknown marker -- preserve as context-equivalent so the
            # consumer still sees the row. This guards against future
            # difflib emissions (e.g., the rarely seen `\ No newline
            # at end of file` continuation, which we do not currently
            # surface but should not be lost).
            body.append(
                DiffLine(
                    kind="context",
                    old_lineno=old_cursor,
                    new_lineno=new_cursor,
                    text=entry,
                )
            )

    return FileDiff(
        path=path,
        operation=operation,
        lines=body,
        old_line_count=len(old_lines),
        new_line_count=len(new_lines),
        is_create=is_create,
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _format_error(reason: str, raw: str, detail: str | None = None) -> str:
    """Compose a parse-error message that includes a truncated payload.

    The payload is sliced to `_ERROR_PAYLOAD_LIMIT` characters; an
    ellipsis marker indicates truncation occurred. `detail`, when
    given, is appended in parentheses so the underlying decoder
    message survives without escaping the truncation budget.
    """
    if len(raw) > _ERROR_PAYLOAD_LIMIT:
        snippet = raw[:_ERROR_PAYLOAD_LIMIT] + "...[truncated]"
    else:
        snippet = raw
    base = f"FileDiff parse failure: {reason}"
    if detail:
        base = f"{base} ({detail})"
    return f"{base}; payload={snippet!r}"
