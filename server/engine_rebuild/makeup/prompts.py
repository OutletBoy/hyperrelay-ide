"""
The person's own system prompts -- the prompts library (aimakeup part b1, need 3)
==================================================================================
``<relay_dir>/prompts.json``: ``{"version": 1, "prompts": [entry, ...]}``, each entry
``{id, name, text, source_name, saved_at}``. A make-up picks one by id
(``PromptLayer.prompt_id``) and runs it under ours (``add``) or alone (``replace``);
the engine reads the text from here at request time (resolve.py), so an edit or a
re-import reaches the next message.

* The text: 1 to 50,000 characters (model.MAX_PROMPT_CHARS, the make-up's own limit).
  Empty or over the limit is refused naming the limit, and nothing is stored.
* An import is a save of the file's text plus its name: only the name is kept
  (``source_name``, the part after the last slash, cut at 255), never a path, and
  ``saved_at`` says when, for "Saved in HyperRelay" and Re-import.
* Reads and writes go through store.py's one atomic writer, its per-file lock and its
  corrupt-file rule (``store.mutate_library``): a damaged file is never wiped -- it reads
  as the damaged sentence, and the next save moves it aside whole.

Refusals are ``MakeupRefused`` carrying one plain sentence the routes hand on as is.
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _store
from server.engine_rebuild.makeup.model import MAX_PROMPT_CHARS, MAX_SOURCE_NAME_CHARS
from server.engine_rebuild.makeup.store import MakeupRefused, valid_id

_log = logging.getLogger(__name__)

__all__ = [
    "PROMPTS_FILE", "MAX_PROMPTS", "PromptStore", "prompt_too_long", "no_such_prompt",
]

PROMPTS_FILE = "prompts.json"
MAX_PROMPTS: int = 200
MAX_PROMPT_NAME_CHARS: int = 120
DEFAULT_PROMPT_NAME = "My prompt"

# The sentences, one place. The routes hand each on as is.
PROMPTS_UNREADABLE = "Your prompts could not be read just now. Nothing was changed; try again."
PROMPTS_DAMAGED = ("Your saved prompts could not be read because their file is damaged. "
                   "Nothing was changed; the next prompt you save starts a new list and "
                   "keeps the damaged file beside it.")
PROMPTS_STUCK = ("Your saved prompts file is damaged and could not be moved aside. "
                 "Nothing was changed.")
PROMPT_EMPTY = "The prompt is empty; write or import some text to save it."
PROMPT_NOT_TEXT = "The prompt must be text."
PROMPT_FIELD_NOT_TEXT = "The prompt's name and file name must be text."
PROMPT_NOT_OBJECT = "Send the prompt as an object with its text and, optionally, a name."
PROMPT_SAVE_FAILED = ("The prompt could not be saved because the disk refused the write. "
                      "Nothing was changed.")
PROMPT_GONE = ("The prompt this make-up picked has been removed, so none of yours is used. "
               "Pick another or add one.")
PROMPTS_FULL = (f"You have {MAX_PROMPTS} prompts, the most HyperRelay keeps; remove one to "
                "add another.")
BAD_PROMPT_ID = f"That prompt id is not valid: use {_store.PERSONALITY_ID_RULE}."


def prompt_too_long(size: int) -> str:
    return (f"The prompt is {size:,} characters; the limit is {MAX_PROMPT_CHARS:,}. "
            "Shorten it and save again.")


def name_too_long(size: int) -> str:
    return (f"The prompt's name is {size:,} characters; the limit is "
            f"{MAX_PROMPT_NAME_CHARS:,}. Shorten it and save again.")


def no_such_prompt(pid: Any) -> str:
    return f"There is no saved prompt with the id '{pid}'; it may have been removed."


def _now() -> str:
    """The save time as the panel shows it (UTC); the tests stand a clock in here."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_name(value: str) -> str:
    """Only the file's own name: the part after the last slash, cut at the limit."""
    return value.replace("\\", "/").rsplit("/", 1)[-1][:MAX_SOURCE_NAME_CHARS]


def _clean_entry(raw: Any) -> dict | None:
    """One stored entry as read; a bad field reads as its default, an entry with no
    valid id or no text is skipped (it could never be picked)."""
    if not isinstance(raw, dict) or not valid_id(raw.get("id")):
        return None
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        return None

    def _str(key: str, limit: int) -> str:
        value = raw.get(key)
        return value[:limit] if isinstance(value, str) else ""

    return {
        "id": raw["id"],
        "name": _str("name", MAX_PROMPT_NAME_CHARS).strip() or raw["id"],
        "text": text[:MAX_PROMPT_CHARS],
        "source_name": _str("source_name", MAX_SOURCE_NAME_CHARS),
        "saved_at": _str("saved_at", 40),
    }


def _checked(fields: dict, base: dict) -> dict:
    """Apply the person's *fields* over *base*, refusing what does not fit."""
    out = dict(base)
    if "text" in fields:
        text = fields["text"]
        if not isinstance(text, str):
            raise MakeupRefused(PROMPT_NOT_TEXT if text is not None else PROMPT_EMPTY)
        if not text.strip():
            raise MakeupRefused(PROMPT_EMPTY)
        if len(text) > MAX_PROMPT_CHARS:
            raise MakeupRefused(prompt_too_long(len(text)))
        out["text"] = text
    for key in ("name", "source_name"):
        if key in fields and fields[key] is not None and not isinstance(fields[key], str):
            raise MakeupRefused(PROMPT_FIELD_NOT_TEXT)
    if isinstance(fields.get("source_name"), str):
        out["source_name"] = _file_name(fields["source_name"])
    if isinstance(fields.get("name"), str) and fields["name"].strip():
        name = fields["name"].strip()
        if len(name) > MAX_PROMPT_NAME_CHARS:
            raise MakeupRefused(name_too_long(len(name)))
        out["name"] = name
    if not out.get("name"):
        stem = Path(out.get("source_name") or "").stem.strip()
        out["name"] = stem[:MAX_PROMPT_NAME_CHARS] or DEFAULT_PROMPT_NAME
    if not out.get("text", "").strip():
        raise MakeupRefused(PROMPT_EMPTY)
    out["saved_at"] = _now()
    return out


class PromptStore:
    """The prompts library over ``<relay_dir>/prompts.json``. Nothing is cached: every
    call reads the file, so a second device's save is always the one worked on."""

    def __init__(self, relay_dir: Any):
        folder = relay_dir if isinstance(relay_dir, str) and relay_dir else None
        self._path = Path(folder) / PROMPTS_FILE if folder else None
        self.corrupt = False
        self.unreadable = False

    # -- reads -------------------------------------------------------------

    def _parse(self, raw: bytes | None) -> tuple[list[dict], str]:
        if raw is None:
            return [], "missing"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("prompts"), list):
            _log.warning("make-up: %s is not a prompts library; read as damaged", self._path)
            return [], "corrupt"
        entries: list[dict] = []
        seen: set[str] = set()
        for item in data["prompts"]:
            entry = _clean_entry(item)
            if entry is None or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            entries.append(entry)
        return entries, "ok"

    def list(self) -> list[dict]:
        """The entries; [] while the file is missing, damaged (``corrupt``) or cannot
        be read just now (``unreadable``) -- the routes say which, never "no prompts"."""
        self.corrupt = self.unreadable = False
        if self._path is None:
            return []
        try:
            raw: bytes | None = self._path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError:
            _log.warning("make-up: could not read %s just now", self._path, exc_info=True)
            self.unreadable = True
            return []
        entries, state = self._parse(raw)
        self.corrupt = state == "corrupt"
        return entries

    def get(self, pid: Any) -> dict | None:
        """The entry, or None (also while the library cannot be read)."""
        if not valid_id(pid):
            return None
        for entry in self.list():
            if entry["id"] == pid:
                return entry
        return None

    # -- writes ------------------------------------------------------------

    def _save(self, change) -> Any:
        if self._path is None:
            raise MakeupRefused(_store.NO_RELAY_REFUSAL)
        result, _replaced, _written = _store.mutate_library(
            self._path, self._parse, change,
            lambda entries: json.dumps({"version": 1, "prompts": entries}, indent=2,
                                       ensure_ascii=False),
            unreadable=PROMPTS_UNREADABLE, stuck=PROMPTS_STUCK, failed=PROMPT_SAVE_FAILED)
        self.corrupt = False
        return result

    def add(self, fields: Any) -> dict:
        """Add a prompt (an import is ``text`` plus ``source_name``). ``id`` is optional:
        one is made when it is not given."""
        if not isinstance(fields, dict):
            raise MakeupRefused(PROMPT_NOT_OBJECT)
        given = fields.get("id")
        if given is not None and not valid_id(given):
            raise MakeupRefused(BAD_PROMPT_ID)
        if "text" not in fields:
            raise MakeupRefused(PROMPT_EMPTY)
        entry = _checked(fields, {"id": given or "", "name": "", "text": "",
                                  "source_name": "", "saved_at": ""})

        def change(entries: list[dict]) -> dict:
            if len(entries) >= MAX_PROMPTS:
                raise MakeupRefused(PROMPTS_FULL)
            taken = {e["id"] for e in entries}
            if given and given in taken:
                raise MakeupRefused(f"A prompt with the id '{given}' already exists.")
            pid = given
            while not pid or pid in taken:
                pid = f"p-{secrets.token_hex(4)}"
            entries.append(dict(entry, id=pid))
            return dict(entries[-1])

        return self._save(change)

    def update(self, pid: Any, fields: Any) -> dict:
        """Change a prompt's name or text; a Re-import sends ``text`` and ``source_name``."""
        if not isinstance(fields, dict):
            raise MakeupRefused(PROMPT_NOT_OBJECT)
        fields = {k: v for k, v in fields.items() if k != "id"}  # an id never changes

        def change(entries: list[dict]) -> dict:
            for i, entry in enumerate(entries):
                if entry["id"] == pid:
                    entries[i] = _checked(fields, entry)
                    return dict(entries[i])
            raise MakeupRefused(no_such_prompt(pid))

        return self._save(change)

    def delete(self, pid: Any) -> None:
        def change(entries: list[dict]) -> None:
            for i, entry in enumerate(entries):
                if entry["id"] == pid:
                    del entries[i]
                    return None
            raise MakeupRefused(no_such_prompt(pid))

        self._save(change)
