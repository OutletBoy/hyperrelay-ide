"""Per-chat compaction state, persisted beside the chat file.

One small JSON file per chat: ``.<chat-stem>.compaction.json`` in the chat's
own folder. It is a dotfile on purpose: the chat list shows every ``*.json``
in the chats folder that does not start with a dot (``server/routes/chat.py``,
``list_chats``), so a plain ``<chat>.compaction.json`` would appear there as a
chat.

What it holds (spec ## Architecture, state.py): the pause reason (E11, C19,
C21), consecutive automatic failures, turns since the last compaction, the
provider's last reported prompt size with its stale flag (C39, B9), the
native selector's latched value for the chat, the engine-added header
latches (C62), and the fingerprint of the last cache-change notice (C8).

Writes are one atomic bytes write (temp file + ``os.replace``, LF only);
``update_state`` serialises read-modify-write per chat inside this process.
Unknown keys (a newer build's fields) are kept across a save. The file is
deleted with its chat by ``delete_state``.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from server.engine_rebuild.compaction.budget import ProviderAnchor

_log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
STATE_SUFFIX = ".compaction.json"
NATIVE_SELECTOR_VALUES = ("own", "native")
_REPLACE_ATTEMPTS = 5
_REPLACE_BACKOFF_S = 0.02


@dataclass(frozen=True)
class CompactionState:
    pause_reason: str | None = None
    consecutive_auto_failures: int = 0
    turns_since_compaction: int = 0
    provider_prompt_tokens: int | None = None
    provider_message_count: int | None = None
    provider_fixed_tokens: int | None = None
    provider_model: str | None = None
    provider_stale: bool = False
    native_selector: str | None = None
    header_latches: dict[str, str] = field(default_factory=dict)
    cache_notice_fingerprint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        for name in ("consecutive_auto_failures", "turns_since_compaction"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise ValueError(f"{name} must be a non-negative int, got {v!r}")
        for name in ("provider_prompt_tokens", "provider_message_count", "provider_fixed_tokens"):
            v = getattr(self, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
                raise ValueError(f"{name} must be a non-negative int or None, got {v!r}")
        if self.native_selector is not None and self.native_selector not in NATIVE_SELECTOR_VALUES:
            raise ValueError(f"native_selector must be one of {NATIVE_SELECTOR_VALUES}, "
                             f"got {self.native_selector!r}")

    def replace(self, **changes: Any) -> "CompactionState":
        return dataclasses.replace(self, **changes)

    def with_provider_usage(self, prompt_tokens: int, message_count: int,
                            fixed_tokens: int | None, model_id: str) -> "CompactionState":
        """Record a real response's reported prompt size; clears the stale flag."""
        return self.replace(provider_prompt_tokens=int(prompt_tokens),
                            provider_message_count=int(message_count),
                            provider_fixed_tokens=None if fixed_tokens is None else int(fixed_tokens),
                            provider_model=str(model_id), provider_stale=False)

    def mark_compacted(self) -> "CompactionState":
        """After a compaction the provider's figure describes the OLD history (B9)."""
        return self.replace(provider_stale=True, turns_since_compaction=0)

    def anchor(self) -> ProviderAnchor | None:
        if self.provider_prompt_tokens is None or self.provider_message_count is None \
                or not self.provider_model:
            return None
        return ProviderAnchor(self.provider_prompt_tokens, self.provider_message_count,
                              self.provider_fixed_tokens, self.provider_model,
                              self.provider_stale)


_FIELDS = tuple(f.name for f in dataclasses.fields(CompactionState) if f.name != "extra")


def state_path(chat_file: str | os.PathLike[str]) -> Path:
    p = Path(chat_file)
    stem = p.stem if p.suffix.lower() == ".json" else p.name
    return p.with_name(f".{stem}{STATE_SUFFIX}")


def _field_value(name: str, raw: Any) -> Any:
    """One stored field, or the default when its type is wrong."""
    default = CompactionState.__dataclass_fields__[name]
    fallback = default.default_factory() if default.default_factory is not dataclasses.MISSING \
        else default.default
    if name in ("consecutive_auto_failures", "turns_since_compaction"):
        ok = isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0
    elif name.startswith("provider_") and name not in ("provider_model", "provider_stale"):
        ok = raw is None or (isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0)
    elif name == "provider_stale":
        ok = isinstance(raw, bool)
    elif name == "native_selector":
        ok = raw is None or raw in NATIVE_SELECTOR_VALUES
    elif name == "header_latches":
        if isinstance(raw, dict):
            return {str(k): v for k, v in raw.items() if isinstance(v, str)}
        ok = False
    else:                                   # pause_reason, provider_model, fingerprint
        ok = raw is None or isinstance(raw, str)
    return raw if ok else fallback


def _from_dict(data: dict[str, Any]) -> CompactionState:
    values = {name: _field_value(name, data[name]) for name in _FIELDS if name in data}
    extra = {k: v for k, v in data.items()
             if k not in _FIELDS and k not in ("schema", "updated_at")}
    return CompactionState(**values, extra=extra)


def load_state(chat_file: str | os.PathLike[str]) -> CompactionState:
    """The chat's state; defaults when absent or unreadable (logged, never raised)."""
    path = state_path(chat_file)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return CompactionState()
    except OSError as exc:
        _log.warning("compaction state %s unreadable (%s); using defaults", path, exc)
        return CompactionState()
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("top level is not an object")
    except (UnicodeDecodeError, ValueError) as exc:
        _log.warning("compaction state %s unreadable (%s); using defaults", path, exc)
        return CompactionState()
    return _from_dict(data)


def _to_bytes(state: CompactionState) -> bytes:
    data: dict[str, Any] = dict(state.extra)
    for name in _FIELDS:
        data[name] = getattr(state, name)
    data["schema"] = SCHEMA_VERSION
    data["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def save_state(chat_file: str | os.PathLike[str], state: CompactionState) -> Path:
    """One atomic bytes write beside the chat file; retries a briefly locked
    target (Windows), and never leaves its temp file behind."""
    path = state_path(chat_file)
    payload = _to_bytes(state)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(_REPLACE_BACKOFF_S * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return path


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.Lock()
        return lock


def update_state(chat_file: str | os.PathLike[str],
                 change: Callable[[CompactionState], CompactionState]) -> CompactionState:
    """Read, change and write the chat's state under the chat's lock."""
    with _lock_for(state_path(chat_file)):
        new = change(load_state(chat_file))
        save_state(chat_file, new)
        return new


def delete_state(chat_file: str | os.PathLike[str]) -> bool:
    """Remove the chat's state file (with the chat, C24). True if one existed."""
    path = state_path(chat_file)
    with _lock_for(path):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
