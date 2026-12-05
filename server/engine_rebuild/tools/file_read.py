"""FileReadTool -- numbered-line text reader for the Rebuild engine tool pipeline.

readfresh (2026-11-19): a read shows a window of numbered lines under a
"lines X-Y of Z" header naming the encoding; ``offset`` is 1-based and the
default window is 2,000 lines. The file is streamed, never loaded whole: the
window is kept, every other line only counted, and every byte hashed, so the
fingerprint the read records covers the whole file (session_read_tracker).
A window too big for one result is NOT shown and does NOT count as read.
UTF-8 (with or without a byte-order mark), UTF-16 / UTF-32 with a byte-order
mark and Windows-1252 are read; file_write and file_edit keep that encoding
through ``decode_text`` / ``encode_text`` here.
"""
from __future__ import annotations

import codecs
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from server.engine_rebuild.session_read_tracker import Fingerprint, note_missing, note_read
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = [
    "DEFAULT_LIMIT",
    "FileReadTool",
    "TextEncoding",
    "decode_text",
    "encode_text",
    "staged_bytes",
    "staged_view",
]

DEFAULT_LIMIT = 2000
_CHUNK = 1 << 20
_HEADER_ROOM = 600  # characters kept for the header and a cut-line note


# ---------------------------------------------------------------------------
# Text encodings (shared with file_write and file_edit)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TextEncoding:
    name: str   # the words the header shows
    codec: str
    bom: bytes = b""


UTF8 = TextEncoding("UTF-8", "utf-8")
CP1252 = TextEncoding("Windows-1252", "cp1252")
_BOMS = (  # longest first: a UTF-32 LE mark starts with the UTF-16 LE one
    TextEncoding("UTF-32 LE", "utf-32-le", b"\xff\xfe\x00\x00"),
    TextEncoding("UTF-32 BE", "utf-32-be", b"\x00\x00\xfe\xff"),
    TextEncoding("UTF-8 with BOM", "utf-8", b"\xef\xbb\xbf"),
    TextEncoding("UTF-16 LE", "utf-16-le", b"\xff\xfe"),
    TextEncoding("UTF-16 BE", "utf-16-be", b"\xfe\xff"),
)
_KNOWN = "UTF-8, UTF-16 with a byte-order mark, or Windows-1252"


class NotTextError(ValueError):
    """The bytes are text in none of the known encodings."""


def _bom_encoding(head: bytes) -> Optional[TextEncoding]:
    for enc in _BOMS:
        if head.startswith(enc.bom):
            return enc
    return None


def decode_text(data: bytes) -> tuple[str, TextEncoding]:
    """Decode *data* in the encoding it is stored in; raise NotTextError when none fits."""
    enc = _bom_encoding(data)
    if enc is not None:
        try:
            return data[len(enc.bom):].decode(enc.codec), enc
        except UnicodeDecodeError as exc:
            raise NotTextError(f"it starts with a {enc.name} byte-order mark but is not valid {enc.name}") from exc
    try:
        return data.decode("utf-8"), UTF8
    except UnicodeDecodeError:
        pass
    if b"\x00" not in data:
        try:
            return data.decode("cp1252"), CP1252
        except UnicodeDecodeError:
            pass
    raise NotTextError(f"it is not text in {_KNOWN}")


def encode_text(text: str, enc: TextEncoding) -> bytes:
    """*text* stored as *enc* (its byte-order mark first); raises ValueError in plain words."""
    try:
        return enc.bom + text.encode(enc.codec)
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"the file is stored as {enc.name}, which cannot hold "
            f"{exc.object[exc.start:exc.end]!r} -- use other characters"
        ) from exc


def staged_bytes(area: object, path: str, disk_target: Path) -> Optional[bytes]:
    """What *path* will hold after this reply (staged view, else disk); None = no file."""
    view = getattr(area, "view", None)
    data = view(path) if callable(view) else False
    if data is None or isinstance(data, bytes):
        return data
    return disk_target.read_bytes() if disk_target.exists() else None


def staged_view(area: object, path: str) -> object:
    """The staging area's own view of *path* (bytes, or None = no file); False when it has none.

    No disk fallback: the AI's own change is recorded only from a real
    staged view (session_read_tracker.note_change ignores anything else).
    """
    view = getattr(area, "view", None)
    try:
        return view(path) if callable(view) else False
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The streamed window
# ---------------------------------------------------------------------------

class _Window:
    """Collects the numbered rows of lines start..end inside a character budget."""

    def __init__(self, start: int, limit: int, explicit: bool, budget: int) -> None:
        self.start, self.end = start, start + limit - 1
        self.explicit, self.budget = explicit, budget
        self.rows: list[str] = []
        self.used = 0
        self.last = 0          # last line number shown
        self.closed = False    # no more rows wanted
        self.overflow = False  # an explicit window did not fit: show nothing
        self.note = ""

    def wants(self, n: int) -> bool:
        return not self.closed and self.start <= n <= self.end

    def line(self, n: int, text: str, length: int) -> None:
        """Offer line *n*: *text* is its kept start, *length* its full size in characters."""
        if not self.wants(n):
            return
        if text.endswith("\n"):
            text = text[:-1]
        if text.endswith("\r"):
            text = text[:-1]
        prefix = f"{n:>6}\t"
        row = prefix + text
        if self.used + len(row) + 1 > self.budget:
            self.closed = True
            if self.rows:  # the window ends at the last line that fits
                self.overflow = self.explicit
                return
            # One line bigger than a whole read (minified code): cut it.
            room = max(0, self.budget - len(prefix) - 1)
            row = prefix + text[:room]
            self.note = (f"[line {n} has {length:,} characters; only the first "
                         f"{room:,} are shown]")
        self.rows.append(row)
        self.used += len(row) + 1
        self.last = n
        if n >= self.end:
            self.closed = True


def _scan(fh, enc: TextEncoding, window: _Window, hasher) -> int:
    """Stream *fh* as *enc* into *window*, hashing every byte; return the line count.

    Raises UnicodeDecodeError on bytes *enc* cannot decode, NotTextError on a
    NUL byte in a Windows-1252 file.
    """
    decoder = codecs.getincrementaldecoder(enc.codec)("strict")
    keep_cap = window.budget + 1
    n, keep, kept, length = 1, [], 0, 0
    first, final = True, False
    while not final:
        block = fh.read(_CHUNK)
        hasher.update(block)
        final = not block
        if enc is CP1252 and b"\x00" in block:
            raise NotTextError(f"it is not text in {_KNOWN}")
        text = decoder.decode(block[len(enc.bom):] if first else block, final=final)
        first, pos = False, 0
        while True:
            at = text.find("\n", pos)
            stop = len(text) if at < 0 else at + 1
            if window.wants(n) and kept < keep_cap:
                piece = text[pos:min(stop, pos + keep_cap - kept)]
                keep.append(piece)
                kept += len(piece)
            length += stop - pos
            if at < 0:
                break
            window.line(n, "".join(keep), length - 1)
            n, keep, kept, length, pos = n + 1, [], 0, 0, stop
    if length:
        window.line(n, "".join(keep), length)
        return n
    return n - 1


class _ReadFailed(Exception):
    """A read that cannot be shown; the message is the words the model sees."""


def _stream(target: Path, window_args: tuple) -> tuple[_Window, int, TextEncoding, Fingerprint]:
    """Read *target* once per candidate encoding; return (window, total, encoding, fingerprint)."""
    with open(target, "rb") as fh:
        before = os.fstat(fh.fileno())
        enc = _bom_encoding(fh.read(4))
        candidates = [enc] if enc is not None else [UTF8, CP1252]
        reason = f"it is not text in {_KNOWN}"
        for cand in candidates:
            fh.seek(0)
            window, hasher = _Window(*window_args), hashlib.sha256()
            try:
                total = _scan(fh, cand, window, hasher)
            except UnicodeDecodeError as exc:
                if enc is not None:
                    reason = (f"it starts with a {enc.name} byte-order mark but its text is "
                              f"cut off or damaged ({exc.reason})")
                continue
            except NotTextError as exc:
                reason = str(exc)
                continue
            after = os.fstat(fh.fileno())
            if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
                raise _ReadFailed(f"{target} changed while it was being read -- read it again")
            fp = Fingerprint(True, before.st_size, hasher.hexdigest(), before.st_mtime_ns)
            return window, total, cand, fp
    raise _ReadFailed(f"cannot show {target}: {reason}.")


def _render(raw: str, window: _Window, total: int, enc: TextEncoding) -> str:
    if total == 0:
        return f"{raw}: empty file (0 lines, {enc.name})."
    if not window.rows:
        return f"{raw}: no lines from offset {window.start} -- the file has {total:,} lines ({enc.name})."
    header = f"{raw}: lines {window.start}-{window.last} of {total:,} ({enc.name})."
    if window.last < total:
        header += f" More remain: read on with offset={window.last + 1}."
    body = "\n".join(window.rows)
    return f"{header}\n{body}" + (f"\n{window.note}" if window.note else "")


class FileReadTool(BaseTool):
    """Return a window of a text file's lines, numbered, under a header."""

    # The read counts as "seen" only when its result reaches the model whole,
    # so the dispatcher must never swap it for an offload placeholder: the
    # tool keeps itself under max_result_chars instead (A-7).
    allow_offload = False

    @property
    def name(self) -> str:
        return "file_read"

    def description(self) -> str:
        return (
            "Read a text file. Returns a header 'lines X-Y of Z (encoding)' and "
            "then numbered lines: each line is its number, a tab, then the line "
            "itself. The numbers are not part of the file -- leave them out when "
            "you quote the file to change it. offset is the 1-based line to start at; limit "
            f"is how many lines to show (default {DEFAULT_LIMIT:,}). Read a long "
            "file in windows; the header says when more remain. Relative paths "
            "resolve against the session working directory. When the person says a "
            "file has changed, read it again: an earlier read may be out of date."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative or absolute path to the target file.",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "1-based line number to start at (0 is read as 1).",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": f"How many lines to show (default {DEFAULT_LIMIT:,}).",
                },
            },
            "required": ["path"],
        }

    def path_params(self) -> tuple[str, ...]:
        return ("path",)

    def non_path_class(self) -> str:
        return "offset and limit are line-window integers, not filesystem paths"

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            return ValidationResult.fail("parameter 'path' must be a non-empty string")
        for key, low in (("offset", 0), ("limit", 1)):
            if key not in params or params[key] is None:
                continue
            value = params[key]
            if isinstance(value, bool) or not isinstance(value, int):
                return ValidationResult.fail(f"parameter '{key}' must be an integer")
            if value < low:
                return ValidationResult.fail(f"parameter '{key}' must be {low} or more")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        raw_path = params["path"]
        target = Path(raw_path)
        if not target.is_absolute():
            target = Path(ctx.working_dir) / target
        key = str(target.absolute())
        offset, limit = params.get("offset"), params.get("limit")
        start = offset if isinstance(offset, int) and offset > 0 else 1
        explicit = isinstance(limit, int) and limit > 0
        budget = self.max_result_chars - _HEADER_ROOM
        try:
            window, total, enc, fingerprint = _stream(
                target, (start, limit if explicit else DEFAULT_LIMIT, explicit, budget)
            )
        except FileNotFoundError:
            # Not there: forget any earlier read, so writing it is a plain
            # create (a read of a file deleted since it was read clears "gone").
            note_missing(ctx.recently_read_paths, key)
            return ToolResult(content=f"file not found: {target}", is_error=True)
        except _ReadFailed as exc:
            return ToolResult(content=str(exc), is_error=True)
        except OSError as exc:
            return ToolResult(content=f"read failed: {exc}", is_error=True)

        if window.overflow:
            # A-7: the window is too big for one result -- nothing is shown,
            # so nothing counts as read; say how to read a smaller window.
            fit = max(1, len(window.rows))
            return ToolResult(
                content=(
                    f"{raw_path}: lines {start}-{window.end} come to more than "
                    f"{budget:,} characters, too many for one read, so nothing is shown "
                    f"and the file does not count as read. Read a smaller window, for "
                    f"example offset={start} limit={fit}."
                ),
                is_error=True,
            )

        # Concurrency (spec 2026-07-04 INV-6): under parallel batches this
        # records from worker threads; SessionReadTracker is Lock-guarded.
        note_read(ctx.recently_read_paths, key, fingerprint)
        return self._enforce_result_limit(
            ToolResult(content=_render(raw_path, window, total, enc))
        )
