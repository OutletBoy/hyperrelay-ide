"""An @-mention reaches the model as its file.

Plan: docs/PLANS/rebuild-engine/2026-09-23-mentionexpand-an-at-mention-reaches-the-model-as-its-file.md

When a person writes ``@README.md`` (or picks it from the @ list, drops a file,
or pastes a full path) the model gets the file, the way Claude Code does it
(https://code.claude.com/docs/en/common-workflows, "Reference files and
directories", read 2026-09-26): a file's full contents, a folder as a listing
and never its files' contents, relative or full paths, several in one message.

ONE PLACE, EVERY PROVIDER. ``server/routes/stream_request_parser.py`` calls
``expand_mentions`` on the person's own words and ``attach_mention_parts`` puts
the result on the turn being sent, before any provider bridge runs. Each file is
its OWN typed part -- a ``text`` part, the one part type every Rebuild bridge
already renders in its own shape and the token meter already counts -- never
glued into the person's words. The parts go before the words: long material
first, the question after it (Anthropic's long-context prompting guidance).

WHAT IS NOT SENT, AND THE PERSON IS TOLD. A secret (``mention_guard``), a file
the person listed in ``.hyperrelayignore``, a binary or non-UTF-8 file, a
relative path that climbs out of the project, and a file past the turn's size
budget are not sent; each becomes one plain sentence in ``notes``. The model
gets the same sentences as one more part, and the stream shows them to the
person (``mention_notes``), so a refusal is never silence and never content.

SIZE. The caps are a share of the model's context window from the capability
manifest (``caps_for``); a file past its cap is sent up to the cap with a marker
that names the path, so the model can open the rest with its file tools. 50000
characters is used only when the window is unknown.

HISTORY. Only the turn being sent is expanded; the chat file keeps the person's
words with the chip, so earlier turns never re-inline a file (D4).
"""
from __future__ import annotations

import ntpath
import os
import re
from dataclasses import dataclass

from server.droppath import is_full_path
from server.engine_rebuild.mention_guard import (
    IGNORE_FILE, load_ignore_rules, may_hold_secrets,
)
from server.pathguard import is_within

#: Share of the model's context window one file may fill, and all of a turn's.
FILE_SHARE = 0.10
TURN_SHARE = 0.25
#: Characters per token used to turn a token window into a character cap.
CHARS_PER_TOKEN = 4
#: The per-file cap when the model's window is unknown (the floor's fallback).
FLOOR_FILE_CHARS = 50_000
#: Below this many characters of turn budget left, a further file is not sent.
MIN_SLICE_CHARS = 1_000
#: A folder listing shows at most this many entries, two levels deep.
MAX_LIST_ENTRIES = 200
_LIST_SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    ".pytest_cache", ".mypy_cache",
})
#: Picture types the image path (``_resolve_at_image_refs``) sends as pictures.
_PICTURE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})

# An @ at the start of a line or after a space or opening bracket; then a quoted
# path (spaces allowed) or a run of characters a path can hold.
_MENTION = re.compile(
    r"""(?:^|(?<=[\s(\[{<]))@(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s"'<>|]+))""",
    re.MULTILINE,
)
_TRAILING = ".,;:!?)]}>'\""
_HAS_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,10}$")


@dataclass(frozen=True)
class MentionExpansion:
    parts: tuple = ()   # typed parts for the model: files, folders, then the notes
    notes: tuple = ()   # the same sentences, for the person


def caps_for(context_window) -> tuple:
    """(per-file, per-turn) caps in characters for a model with this window."""
    try:
        window = int(context_window or 0)
    except (TypeError, ValueError):
        window = 0
    if window <= 0:
        return FLOOR_FILE_CHARS, int(FLOOR_FILE_CHARS * TURN_SHARE / FILE_SHARE)
    return (int(window * FILE_SHARE * CHARS_PER_TOKEN),
            int(window * TURN_SHARE * CHARS_PER_TOKEN))


# ---------------------------------------------------------------------------
# Finding the mentions
# ---------------------------------------------------------------------------

def _mentions(text):
    """Each mention as ``(candidates, quoted)``: names to try, most literal first."""
    for match in _MENTION.finditer(text or ""):
        quoted = match.group(1) or match.group(2)
        if quoted is not None:
            yield (quoted.strip(),), True
            continue
        raw = match.group(3)
        stripped = raw.rstrip(_TRAILING)
        yield tuple(dict.fromkeys(c for c in (raw, stripped) if c)), False


def _locate(name, project_root):
    """``(path, relative)`` for one written name; ``path`` is None when unplaceable."""
    if is_full_path(name):
        if re.match(r"^[A-Za-z]:[\\/]", name) or name.startswith("\\\\"):
            return ntpath.normpath(name), False
        return os.path.normpath(name), False
    if not project_root:
        return None, True
    return os.path.normpath(os.path.join(project_root, name.replace("/", os.sep))), True


def _path_shaped(name, quoted):
    return quoted or is_full_path(name) or "/" in name or "\\" in name or bool(
        _HAS_EXTENSION.search(name))


def _project_path(path, project_root):
    try:
        return os.path.relpath(path, project_root).replace(os.sep, "/")
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _size_words(size):
    if size < 1024:
        return "%d B" % size
    if size < 1024 * 1024:
        return "%.1f KB" % (size / 1024)
    return "%.1f MB" % (size / (1024 * 1024))


def _read_text(path, limit):
    """``(text, cut, None)`` or ``(None, False, reason)`` for up to ``limit`` characters."""
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        head = handle.read(limit * CHARS_PER_TOKEN + 8)
    partial = len(head) < size
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = head[: len(head) - (len(head) % 2)].decode("utf-16")
        except UnicodeDecodeError:
            return None, False, "it is not a text file"
    elif b"\x00" in head[:8192]:
        return None, False, "it is not a text file"
    else:
        if head.startswith(b"\xef\xbb\xbf"):
            head = head[3:]
        text = None
        for trim in (0, 1, 2, 3) if partial else (0,):
            try:
                text = head[: len(head) - trim].decode("utf-8")
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            return None, False, "it is not UTF-8 text"
    cut = partial or len(text) > limit
    return text[:limit], cut, None


def _listing(folder, project_root, ignore):
    lines, shown = [], 0

    def visible(full, is_dir):
        if may_hold_secrets(full):
            return False
        rel = _project_path(full, project_root) if project_root else None
        return not (ignore and rel and not rel.startswith("..") and ignore.matches(rel, is_dir))

    def walk(where, depth):
        nonlocal shown
        try:
            entries = sorted(os.scandir(where), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return
        for entry in entries:
            if shown >= MAX_LIST_ENTRIES:
                return
            is_dir = entry.is_dir()
            if (is_dir and entry.name in _LIST_SKIP_DIRS) or not visible(entry.path, is_dir):
                continue
            shown += 1
            indent = "  " * depth
            if is_dir:
                lines.append("%s%s/" % (indent, entry.name))
                if depth == 0:
                    walk(entry.path, 1)
            else:
                try:
                    size = _size_words(entry.stat().st_size)
                except OSError:
                    size = "?"
                lines.append("%s%s  (%s)" % (indent, entry.name, size))

    walk(folder, 0)
    if shown >= MAX_LIST_ENTRIES:
        lines.append("... more entries not shown")
    return "\n".join(lines) if lines else "(the folder is empty)"


# ---------------------------------------------------------------------------
# The expansion
# ---------------------------------------------------------------------------

def _file_part(label, body, cut, size):
    lines = ["[File attached with @: %s]" % label, body if body else "(the file is empty)"]
    if cut:
        lines.append(
            "[HyperRelay cut this file here to fit the model's context: this is the "
            "first %s characters of a %s file. Open %s with your file tools to read "
            "the rest.]" % (format(len(body), ","), _size_words(size), label))
    lines.append("[End of %s]" % label)
    return {"type": "text", "text": "\n".join(lines)}


def _folder_part(label, listing):
    return {"type": "text", "text": (
        "[Folder attached with @: %s -- a listing of what is in it, not the files' "
        "contents]\n%s\n[End of %s]" % (label, listing, label))}


def _notes_part(notes):
    return {"type": "text", "text": (
        "[HyperRelay, about the files mentioned in this message]\n" + "\n".join(notes))}


def expand_mentions(text, project_root, context_window) -> MentionExpansion:
    """The parts and notes for every @-mention in ``text`` (the person's words)."""
    file_cap, turn_cap = caps_for(context_window)
    ignore = load_ignore_rules(project_root)
    parts, notes, seen = [], [], set()
    budget = turn_cap

    def refuse(label, why):
        notes.append("HyperRelay did not send %s: %s." % (label, why))

    for candidates, quoted in _mentions(text):
        chosen = None
        for name in candidates:
            path, relative = _locate(name, project_root)
            if path is not None and os.path.exists(path):
                chosen = (name, path, relative)
                break
        if chosen is None:
            name = candidates[-1]
            path, relative = _locate(name, project_root)
            if relative and path is not None and not is_within(project_root, path):
                refuse(name, "it is outside the open project. Paste its full path to link it")
            elif path is not None and may_hold_secrets(path):
                refuse(name, "it may hold secrets")
            elif _path_shaped(name, quoted):
                notes.append("HyperRelay could not find %s, so nothing was sent for it." % name)
            continue
        label, path, relative = chosen
        key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            continue
        seen.add(key)
        if relative and not is_within(project_root, path):
            refuse(label, "it is outside the open project. Paste its full path to link it")
            continue
        if may_hold_secrets(path):
            refuse(label, "it may hold secrets")
            continue
        is_dir = os.path.isdir(path)
        if project_root and is_within(project_root, path) and ignore:
            rels = {_project_path(path, project_root),
                    _project_path(os.path.realpath(path), os.path.realpath(project_root))}
            if any(r and r != "." and ignore.matches(r, is_dir) for r in rels):
                refuse(label, "it is listed in %s" % IGNORE_FILE)
                continue
        if is_dir:
            listing = _listing(path, project_root, ignore)
            if len(listing) > budget:
                refuse(label, "this message already carries as much file text as the "
                              "model can take. Ask the model to open it with its file tools")
                continue
            budget -= len(listing)
            parts.append(_folder_part(label, listing))
            continue
        if os.path.splitext(path)[1].lower() in _PICTURE_EXTS:
            simple = relative and "/" not in label and "\\" not in label
            if not simple:  # the image path sends only a bare name in the project root
                refuse(label, "it is a picture. Drop or paste the picture into the chat "
                              "box to show it")
            continue
        try:
            size = os.path.getsize(path)
            allowed = min(file_cap, budget)
            if allowed < min(MIN_SLICE_CHARS, size) or allowed <= 0:
                refuse(label, "this message already carries as much file text as the "
                              "model can take. Ask the model to open it with its file tools")
                continue
            body, cut, reason = _read_text(path, allowed)
        except OSError:
            notes.append("HyperRelay could not read %s, so nothing was sent for it." % label)
            continue
        if reason:
            refuse(label, reason)
            continue
        budget -= len(body)
        parts.append(_file_part(label, body, cut, size))
        if cut:
            notes.append(
                "HyperRelay sent only the start of %s: it is too long for the model's "
                "context. The model can open the rest with its file tools." % label)
    if notes:
        parts.append(_notes_part(notes))
    return MentionExpansion(parts=tuple(parts), notes=tuple(notes))


def attach_mention_parts(messages, expansion):
    """``messages`` with the expansion's parts at the front of the last user turn."""
    if not expansion.parts:
        return messages
    msgs = list(messages)
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("role") != "user":
            continue
        content = msgs[i].get("content")
        if isinstance(content, str):
            existing = [{"type": "text", "text": content}] if content else []
        elif isinstance(content, list):
            existing = list(content)
        else:
            existing = []
        msg = dict(msgs[i])
        msg["content"] = list(expansion.parts) + existing
        msgs[i] = msg
        break
    return tuple(msgs)
