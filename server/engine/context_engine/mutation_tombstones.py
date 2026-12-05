from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple


PATH_KEYS = {
    "accepted_resolved_path",
    "file",
    "file_path",
    "filepath",
    "path",
    "primary_path",
    "resolved_path",
}


@dataclass(frozen=True)
class MutationTombstone:
    tombstone_id: str
    mutation_kind: str
    workspace_id: str
    chat_file: str
    trigger_message_id: str
    trigger_turn_id: Optional[int]
    affected_turn_ids: Tuple[int, ...]
    affected_message_ids: Tuple[str, ...]
    affected_tool_ids: Tuple[str, ...]
    affected_paths: Tuple[str, ...]
    replacement_message_id: str = ""
    replacement_turn_id: Optional[int] = None
    prior_summary: str = ""
    should_block_positive_recall: bool = True
    should_surface_as_negative_prior: bool = True
    timestamp: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tombstone_id": self.tombstone_id,
            "mutation_kind": self.mutation_kind,
            "workspace_id": self.workspace_id,
            "chat_file": self.chat_file,
            "trigger_message_id": self.trigger_message_id,
            "trigger_turn_id": self.trigger_turn_id,
            "affected_turn_ids": list(self.affected_turn_ids),
            "affected_message_ids": list(self.affected_message_ids),
            "affected_tool_ids": list(self.affected_tool_ids),
            "affected_paths": list(self.affected_paths),
            "replacement_message_id": self.replacement_message_id,
            "replacement_turn_id": self.replacement_turn_id,
            "prior_summary": self.prior_summary,
            "should_block_positive_recall": self.should_block_positive_recall,
            "should_surface_as_negative_prior": self.should_surface_as_negative_prior,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MutationTombstone":
        return cls(
            tombstone_id=str(data.get("tombstone_id") or ""),
            mutation_kind=str(data.get("mutation_kind") or ""),
            workspace_id=str(data.get("workspace_id") or ""),
            chat_file=_normalize_chat_file(data.get("chat_file")),
            trigger_message_id=str(data.get("trigger_message_id") or ""),
            trigger_turn_id=_coerce_turn_id(data.get("trigger_turn_id")),
            affected_turn_ids=_unique_turn_ids(data.get("affected_turn_ids") or ()),
            affected_message_ids=_unique_strings(data.get("affected_message_ids") or ()),
            affected_tool_ids=_unique_strings(data.get("affected_tool_ids") or ()),
            affected_paths=_unique_paths(data.get("affected_paths") or ()),
            replacement_message_id=str(data.get("replacement_message_id") or ""),
            replacement_turn_id=_coerce_turn_id(data.get("replacement_turn_id")),
            prior_summary=str(data.get("prior_summary") or ""),
            should_block_positive_recall=bool(data.get("should_block_positive_recall", True)),
            should_surface_as_negative_prior=bool(data.get("should_surface_as_negative_prior", True)),
            timestamp=str(data.get("timestamp") or ""),
        )


@dataclass(frozen=True)
class MutationWriteResult:
    persisted_to_metadata: bool
    persisted_to_sqlite: bool
    metadata_path: str
    sqlite_entry_ids: Tuple[str, ...]


def _normalize_chat_file(chat_file: Any) -> str:
    value = os.path.basename(str(chat_file or "").strip())
    if value and not value.endswith(".json"):
        value += ".json"
    return value or "default.json"


def _normalize_path(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("\\", "/")


def _coerce_turn_id(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _unique_strings(values: Iterable[Any]) -> Tuple[str, ...]:
    seen = set()
    result = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return tuple(result)


def _unique_turn_ids(values: Iterable[Any]) -> Tuple[int, ...]:
    seen = set()
    result = []
    for value in values:
        turn_id = _coerce_turn_id(value)
        if turn_id is None or turn_id in seen:
            continue
        seen.add(turn_id)
        result.append(turn_id)
    return tuple(result)


def _unique_paths(values: Iterable[Any]) -> Tuple[str, ...]:
    seen = set()
    result = []
    for value in values:
        path = _normalize_path(value)
        if not path or path in seen:
            continue
        seen.add(path)
        result.append(path)
    return tuple(result)


def _collect_paths(value: Any, collector: list[str]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in PATH_KEYS:
                normalized = _normalize_path(nested)
                if normalized:
                    collector.append(normalized)
            if isinstance(nested, (dict, list, tuple)):
                _collect_paths(nested, collector)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_paths(item, collector)


def collect_mutation_targets(messages: Sequence[Dict[str, Any]]) -> Dict[str, Tuple[Any, ...]]:
    turn_ids = []
    message_ids = []
    tool_ids = []
    paths = []
    for message in messages or ():
        if not isinstance(message, dict):
            continue
        if message.get("id"):
            message_ids.append(message.get("id"))
        turn_ids.append(message.get("turn_id"))
        _collect_paths(message, paths)
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("id"):
                tool_ids.append(part.get("id"))
            if part.get("type") == "tool_result" and part.get("tool_use_id"):
                tool_ids.append(part.get("tool_use_id"))
    return {
        "affected_turn_ids": _unique_turn_ids(turn_ids),
        "affected_message_ids": _unique_strings(message_ids),
        "affected_tool_ids": _unique_strings(tool_ids),
        "affected_paths": _unique_paths(paths),
    }


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_tombstone_id(payload: Dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "ts_" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:24]


def _looks_like_tool_id(value: str) -> bool:
    text = str(value or "").strip()
    return text.startswith("call_") or text.startswith("toolu_")


def _build_tombstone(
    *,
    mutation_kind: str,
    workspace_id: str,
    chat_file: str,
    trigger_message_id: str,
    trigger_turn_id: Optional[int],
    affected_turn_ids: Iterable[Any] = (),
    affected_message_ids: Iterable[Any] = (),
    affected_tool_ids: Iterable[Any] = (),
    affected_paths: Iterable[Any] = (),
    replacement_message_id: str = "",
    replacement_turn_id: Optional[int] = None,
    prior_summary: str = "",
    should_block_positive_recall: bool = True,
    should_surface_as_negative_prior: bool = True,
) -> MutationTombstone:
    normalized_chat = _normalize_chat_file(chat_file)
    normalized_trigger = str(trigger_message_id or "").strip()
    normalized_payload = {
        "mutation_kind": mutation_kind,
        "workspace_id": str(workspace_id or "").strip(),
        "chat_file": normalized_chat,
        "trigger_message_id": normalized_trigger,
        "trigger_turn_id": _coerce_turn_id(trigger_turn_id),
        "affected_turn_ids": list(_unique_turn_ids(affected_turn_ids)),
        "affected_message_ids": list(_unique_strings(affected_message_ids)),
        "affected_tool_ids": list(_unique_strings(affected_tool_ids)),
        "affected_paths": list(_unique_paths(affected_paths)),
        "replacement_message_id": str(replacement_message_id or "").strip(),
        "replacement_turn_id": _coerce_turn_id(replacement_turn_id),
        "prior_summary": str(prior_summary or "").strip(),
        "should_block_positive_recall": bool(should_block_positive_recall),
        "should_surface_as_negative_prior": bool(should_surface_as_negative_prior),
    }
    return MutationTombstone(
        tombstone_id=_stable_tombstone_id(normalized_payload),
        mutation_kind=mutation_kind,
        workspace_id=normalized_payload["workspace_id"],
        chat_file=normalized_chat,
        trigger_message_id=normalized_trigger,
        trigger_turn_id=normalized_payload["trigger_turn_id"],
        affected_turn_ids=tuple(normalized_payload["affected_turn_ids"]),
        affected_message_ids=tuple(normalized_payload["affected_message_ids"]),
        affected_tool_ids=tuple(normalized_payload["affected_tool_ids"]),
        affected_paths=tuple(normalized_payload["affected_paths"]),
        replacement_message_id=normalized_payload["replacement_message_id"],
        replacement_turn_id=normalized_payload["replacement_turn_id"],
        prior_summary=normalized_payload["prior_summary"],
        should_block_positive_recall=normalized_payload["should_block_positive_recall"],
        should_surface_as_negative_prior=normalized_payload["should_surface_as_negative_prior"],
        timestamp=_timestamp(),
    )


def build_revert_branch_tombstone(
    *,
    workspace_id: str,
    chat_file: str,
    trigger_message_id: str,
    trigger_turn_id: Optional[int],
    dead_messages: Sequence[Dict[str, Any]],
    prior_summary: str = "",
) -> MutationTombstone:
    targets = collect_mutation_targets(dead_messages)
    return _build_tombstone(
        mutation_kind="revert_branch",
        workspace_id=workspace_id,
        chat_file=chat_file,
        trigger_message_id=trigger_message_id,
        trigger_turn_id=trigger_turn_id,
        affected_turn_ids=targets["affected_turn_ids"],
        affected_message_ids=targets["affected_message_ids"],
        affected_tool_ids=targets["affected_tool_ids"],
        affected_paths=targets["affected_paths"],
        prior_summary=prior_summary,
        should_block_positive_recall=True,
        should_surface_as_negative_prior=True,
    )


def build_superseded_branch_tombstone(
    *,
    workspace_id: str,
    chat_file: str,
    trigger_message_id: str,
    trigger_turn_id: Optional[int],
    dead_messages: Sequence[Dict[str, Any]],
    replacement_message_id: str = "",
    replacement_turn_id: Optional[int] = None,
    prior_summary: str = "",
) -> MutationTombstone:
    targets = collect_mutation_targets(dead_messages)
    return _build_tombstone(
        mutation_kind="superseded_branch",
        workspace_id=workspace_id,
        chat_file=chat_file,
        trigger_message_id=trigger_message_id,
        trigger_turn_id=trigger_turn_id,
        affected_turn_ids=targets["affected_turn_ids"],
        affected_message_ids=targets["affected_message_ids"],
        affected_tool_ids=targets["affected_tool_ids"],
        affected_paths=targets["affected_paths"],
        replacement_message_id=replacement_message_id,
        replacement_turn_id=replacement_turn_id,
        prior_summary=prior_summary,
        should_block_positive_recall=True,
        should_surface_as_negative_prior=False,
    )


def build_rejected_staged_change_tombstone(
    *,
    workspace_id: str,
    chat_file: str,
    filepath: str,
    call_id: str = "",
    trigger_message_id: str = "",
    trigger_turn_id: Optional[int] = None,
    prior_summary: str = "",
) -> MutationTombstone:
    effective_trigger = str(trigger_message_id or call_id or _normalize_path(filepath) or "rejected_staged_change").strip()
    affected_tool_ids = (call_id,) if str(call_id or "").strip() else ()
    affected_message_ids = (effective_trigger,) if effective_trigger else ()
    return _build_tombstone(
        mutation_kind="rejected_staged_change",
        workspace_id=workspace_id,
        chat_file=chat_file,
        trigger_message_id=effective_trigger,
        trigger_turn_id=trigger_turn_id,
        affected_message_ids=affected_message_ids,
        affected_tool_ids=affected_tool_ids,
        affected_paths=(filepath,),
        prior_summary=prior_summary,
        should_block_positive_recall=True,
        should_surface_as_negative_prior=True,
    )


def build_checkpoint_undo_tombstone(
    *,
    workspace_id: str,
    chat_file: str,
    message_id: str,
    file_path: str,
    trigger_turn_id: Optional[int] = None,
    prior_summary: str = "",
) -> MutationTombstone:
    affected_tool_ids = (message_id,) if _looks_like_tool_id(message_id) else ()
    return _build_tombstone(
        mutation_kind="checkpoint_undo",
        workspace_id=workspace_id,
        chat_file=chat_file,
        trigger_message_id=message_id,
        trigger_turn_id=trigger_turn_id,
        affected_message_ids=(message_id,),
        affected_tool_ids=affected_tool_ids,
        affected_paths=(file_path,),
        prior_summary=prior_summary,
        should_block_positive_recall=True,
        should_surface_as_negative_prior=True,
    )


def build_legacy_diff_revert_tombstone(
    *,
    workspace_id: str,
    chat_file: str,
    trigger_message_id: str,
    file_path: str,
    trigger_turn_id: Optional[int] = None,
    prior_summary: str = "",
) -> MutationTombstone:
    return _build_tombstone(
        mutation_kind="legacy_diff_revert",
        workspace_id=workspace_id,
        chat_file=chat_file,
        trigger_message_id=trigger_message_id,
        trigger_turn_id=trigger_turn_id,
        affected_message_ids=(trigger_message_id,) if str(trigger_message_id or "").strip() else (),
        affected_paths=(file_path,),
        prior_summary=prior_summary,
        should_block_positive_recall=True,
        should_surface_as_negative_prior=True,
    )
