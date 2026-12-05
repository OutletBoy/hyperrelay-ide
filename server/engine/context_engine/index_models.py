from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple

INDEX_SCHEMA_VERSION = 1

_INDEX_IMPORTANCE_ORDER = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "critical": 3,
}


@dataclass(frozen=True)
class ContextIndexEntry:
    entry_id: str
    workspace_id: str
    chat_runtime_id: str
    chat_file: str
    message_id: str
    turn_id: Optional[int]
    kind: str
    ordinal: int
    text: str
    summary: str
    importance: str = "low"
    freshness: str = ""
    primary_path: str = ""
    paths: Tuple[str, ...] = ()
    signal_tags: Tuple[str, ...] = ()
    symbol_hints: Tuple[str, ...] = ()
    tool_call_id: str = ""
    is_error: bool = False
    blocks_positive_recall: bool = False
    negative_prior: bool = False
    source_timestamp: str = ""
    message_revision_hash: str = ""
    state: Dict[str, Any] = field(default_factory=dict)

    def to_db_row(self) -> Dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "workspace_id": self.workspace_id,
            "chat_runtime_id": self.chat_runtime_id,
            "chat_file": self.chat_file,
            "message_id": self.message_id,
            "turn_id": self.turn_id,
            "kind": self.kind,
            "ordinal": self.ordinal,
            "text": self.text,
            "summary": self.summary,
            "importance": self.importance,
            "freshness": self.freshness,
            "primary_path": self.primary_path,
            "paths_json": json.dumps(list(self.paths), ensure_ascii=False, sort_keys=True),
            "signal_tags_json": json.dumps(list(self.signal_tags), ensure_ascii=False, sort_keys=True),
            "symbol_hints_json": json.dumps(list(self.symbol_hints), ensure_ascii=False, sort_keys=True),
            "tool_call_id": self.tool_call_id,
            "is_error": 1 if self.is_error else 0,
            "blocks_positive_recall": 1 if self.blocks_positive_recall else 0,
            "negative_prior": 1 if self.negative_prior else 0,
            "source_timestamp": self.source_timestamp,
            "message_revision_hash": self.message_revision_hash,
            "state_json": json.dumps(self.state or {}, ensure_ascii=False, sort_keys=True),
        }

    @classmethod
    def from_db_row(cls, row: Dict[str, Any]) -> "ContextIndexEntry":
        return cls(
            entry_id=str(row.get("entry_id") or ""),
            workspace_id=str(row.get("workspace_id") or ""),
            chat_runtime_id=str(row.get("chat_runtime_id") or ""),
            chat_file=str(row.get("chat_file") or ""),
            message_id=str(row.get("message_id") or ""),
            turn_id=_coerce_int(row.get("turn_id")),
            kind=str(row.get("kind") or ""),
            ordinal=int(row.get("ordinal") or 0),
            text=str(row.get("text") or ""),
            summary=str(row.get("summary") or ""),
            importance=str(row.get("importance") or "low"),
            freshness=str(row.get("freshness") or ""),
            primary_path=str(row.get("primary_path") or ""),
            paths=_load_tuple_json(row.get("paths_json")),
            signal_tags=_load_tuple_json(row.get("signal_tags_json")),
            symbol_hints=_load_tuple_json(row.get("symbol_hints_json")),
            tool_call_id=str(row.get("tool_call_id") or ""),
            is_error=bool(row.get("is_error")),
            blocks_positive_recall=bool(row.get("blocks_positive_recall")),
            negative_prior=bool(row.get("negative_prior")),
            source_timestamp=str(row.get("source_timestamp") or ""),
            message_revision_hash=str(row.get("message_revision_hash") or ""),
            state=_load_dict_json(row.get("state_json")),
        )


@dataclass(frozen=True)
class ContextIndexSearchHit:
    entry: ContextIndexEntry
    score: float

    @property
    def entry_id(self) -> str:
        return self.entry.entry_id

    @property
    def kind(self) -> str:
        return self.entry.kind

    @property
    def summary(self) -> str:
        return self.entry.summary


@dataclass(frozen=True)
class RebuildResult:
    workspace_id: str
    chat_runtime_id: str
    chat_file: str
    sqlite_path: str
    message_count: int
    message_entry_count: int
    tombstone_entry_count: int
    history_hash: str


def clamp_importance(value: str) -> str:
    candidate = str(value or "low").strip().lower()
    return candidate if candidate in _INDEX_IMPORTANCE_ORDER else "low"


def importance_rank(value: str) -> int:
    return _INDEX_IMPORTANCE_ORDER.get(clamp_importance(value), 0)


def _coerce_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _load_tuple_json(value: Any) -> Tuple[str, ...]:
    try:
        raw = json.loads(value or "[]")
    except Exception:
        return ()
    if not isinstance(raw, list):
        return ()
    return tuple(str(item).strip() for item in raw if str(item).strip())


def _load_dict_json(value: Any) -> Dict[str, Any]:
    try:
        raw = json.loads(value or "{}")
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def dedupe_strings(values: Iterable[Any]) -> Tuple[str, ...]:
    seen = set()
    result = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return tuple(result)
