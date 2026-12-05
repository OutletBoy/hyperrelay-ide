"""staging_text.py -- Pure text, line-ending, UTF-8 BOM, and diff-view helpers.

Extracted from ``staging.py`` (editchain-a fix round 1) so the two-phase
transactional ``StagingArea`` stays comfortably under the 700-line shipping
ceiling while keeping one shared matcher and format-preservation policy across
``stage_edit``, ``stage_write``, ``FileEditTool``, and ``FileWriteTool``.
"""

from __future__ import annotations

import re
from pathlib import Path

from server.engine_rebuild.edit_log import newline_view

__all__ = [
    "keep_text_format",
    "match_and_replace",
    "view_text",
]

_NO_VIEW = object()
_LF_ALONE = re.compile(r"(?<!\r)\n")


def _line_endings(text: str) -> str:
    """'crlf' when every line break is CR LF; 'mixed' when CR LF and LF mix or
    a lone CR appears; else 'lf' (a text with no line break included)."""
    crlf = text.count("\r\n")
    lf, cr = text.count("\n") - crlf, text.count("\r") - crlf
    if crlf and not lf and not cr:
        return "crlf"
    return "mixed" if cr or (crlf and lf) else "lf"


def match_and_replace(
    text: str, old: str, new: str, replace_all: bool = False
) -> tuple[str, int]:
    """Replace *old* with *new* in *text*, matching through the file's line endings.

    On an all-CRLF text, each LF in *old* and *new* becomes CR LF (a
    multi-line edit matches and leaves no mixed endings); any other text
    matches raw. Exactly one match unless *replace_all*; zero is an error.
    A leading UTF-8 byte-order mark (``U+FEFF``) in *text* is kept even when
    *old* spans line 1 from ``file_read`` and *new* omits ``U+FEFF``.
    Returns (new_text, count); raises ValueError in words the model can act on.
    """
    endings = _line_endings(text)
    if endings == "crlf":
        old, new = _LF_ALONE.sub("\r\n", old), _LF_ALONE.sub("\r\n", new)
    count = text.count(old)
    if count == 0 and endings == "mixed" and ("\n" in old or "\r" in old):
        raise ValueError(
            "old_str not found: this file mixes line endings, so a multi-line "
            "old_str must use the file's exact line endings"
        )
    if count == 0:
        raise ValueError("old_str not found")
    if count > 1 and not replace_all:
        starts, at = [], text.find(old)
        while at != -1 and len(starts) < 5:
            starts.append(str(newline_view(text[:at]).count("\n") + 1))
            at = text.find(old, at + len(old))
        raise ValueError(
            f"old_str is ambiguous: found {count} matches, at lines "
            f"{', '.join(starts)}{' and more' if count > 5 else ''}: "
            "add more context to old_str or set replace_all to true"
        )
    out = text.replace(old, new, -1 if replace_all else 1)
    if text.startswith("\ufeff") and not out.startswith("\ufeff"):
        out = "\ufeff" + out
    return out, count


def view_text(area: object, path: str | Path, disk_target: Path) -> str | None:
    """The staged view of *path* as text (exact line endings), for a diff card.

    ``None`` = the file will not exist. A staging stand-in without a real
    ``view`` (test doubles) falls back to *disk_target*. Non-UTF-8 bytes
    raise UnicodeDecodeError (the caller's diff degrades).
    """
    view = getattr(area, "view", None)
    data = view(path) if callable(view) else _NO_VIEW
    if not (data is None or isinstance(data, bytes)):
        data = disk_target.read_bytes() if disk_target.exists() else None
    return None if data is None else data.decode("utf-8")


def keep_text_format(old_text: str, content: str) -> str:
    """Give *content* *old_text*'s all-CRLF endings and UTF-8 byte-order mark."""
    if _line_endings(old_text) == "crlf" and "\r" not in content:
        content = _LF_ALONE.sub("\r\n", content)
    if old_text.startswith("\ufeff") and not content.startswith("\ufeff"):
        content = "\ufeff" + content
    return content


def _keep_format(backup: bytes, content: str) -> str:
    """Give *content* the existing file's CRLF endings and byte-order mark."""
    try:
        old_text = backup.decode("utf-8")
    except UnicodeDecodeError:
        return content
    return keep_text_format(old_text, content)
