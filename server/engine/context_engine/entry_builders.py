from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry, clamp_importance, dedupe_strings
from server.engine.context_engine.mutation_tombstones import MutationTombstone
from server.engine.context_engine.storage_paths import compute_chat_runtime_id, normalize_chat_file
from server.engine.context_engine.turn_ledger import normalize_turn_id

MAX_INDEX_TEXT_CHARS = 1200
MAX_INDEX_SUMMARY_CHARS = 220
MAX_ASSISTANT_NOTE_CHARS = 900

_TOMBSTONE_KIND_MAP = {
    "revert_branch": "revert_tombstone",
    "legacy_diff_revert": "revert_tombstone",
    "superseded_branch": "supersession_tombstone",
    "rejected_staged_change": "rejected_staged_tombstone",
    "checkpoint_undo": "checkpoint_undo_tombstone",
}


def compute_source_revision_hash(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:24]


def build_entries_for_message(
    *,
    workspace_id: str,
    chat_file: str,
    message: Dict[str, Any],
    effective_turn_id: Optional[int] = None,
) -> Tuple[ContextIndexEntry, ...]:
    normalized_chat = normalize_chat_file(chat_file)
    chat_runtime_id = compute_chat_runtime_id(workspace_id, normalized_chat)
    message_id = str(message.get("id") or "").strip()
    turn_id = normalize_turn_id(effective_turn_id if effective_turn_id is not None else message.get("turn_id"))
    revision_hash = compute_source_revision_hash(message)
    timestamp = str(message.get("timestamp") or "")

    if not message_id:
        return ()

    entries: List[ContextIndexEntry] = []
    if _is_user_message(message):
        user_text = _cap_text(_extract_user_text(message), MAX_INDEX_TEXT_CHARS)
        if user_text:
            entries.append(
                ContextIndexEntry(
                    entry_id=_entry_id(chat_runtime_id, message_id, "user_request", 0),
                    workspace_id=workspace_id,
                    chat_runtime_id=chat_runtime_id,
                    chat_file=normalized_chat,
                    message_id=message_id,
                    turn_id=turn_id,
                    kind="user_request",
                    ordinal=0,
                    text=user_text,
                    summary=_summarize(user_text),
                    importance="medium",
                    source_timestamp=timestamp,
                    message_revision_hash=revision_hash,
                    state={"target": str(message.get("target") or "")},
                )
            )
        return tuple(entries)

    if _is_system_event(message):
        system_text = _cap_text(_extract_system_event_text(message), MAX_INDEX_TEXT_CHARS)
        if system_text:
            entries.append(
                ContextIndexEntry(
                    entry_id=_entry_id(chat_runtime_id, message_id, "system_event", 0),
                    workspace_id=workspace_id,
                    chat_runtime_id=chat_runtime_id,
                    chat_file=normalized_chat,
                    message_id=message_id,
                    turn_id=turn_id,
                    kind="system_event",
                    ordinal=0,
                    text=system_text,
                    summary=_summarize(system_text),
                    importance="low",
                    source_timestamp=timestamp,
                    message_revision_hash=revision_hash,
                    state={"system_event": str(message.get("system_event") or "")},
                )
            )
        return tuple(entries)

    assistant_text = _cap_text(_extract_assistant_text(message), MAX_ASSISTANT_NOTE_CHARS)
    if assistant_text:
        entries.append(
            ContextIndexEntry(
                entry_id=_entry_id(chat_runtime_id, message_id, "assistant_note", 0),
                workspace_id=workspace_id,
                chat_runtime_id=chat_runtime_id,
                chat_file=normalized_chat,
                message_id=message_id,
                turn_id=turn_id,
                kind="assistant_note",
                ordinal=0,
                text=assistant_text,
                summary=_summarize(assistant_text),
                importance="low",
                source_timestamp=timestamp,
                message_revision_hash=revision_hash,
                state={
                    "author": str(message.get("author") or ""),
                    "agent_id": str(message.get("agent_id") or ""),
                },
            )
        )

    tool_result_parts = _iter_tool_result_parts(message)
    for ordinal, part in enumerate(tool_result_parts):
        recall_entry = _build_tool_recall_entry(
            workspace_id=workspace_id,
            chat_runtime_id=chat_runtime_id,
            chat_file=normalized_chat,
            message_id=message_id,
            turn_id=turn_id,
            ordinal=ordinal,
            part=part,
            timestamp=timestamp,
            message_revision_hash=revision_hash,
            author=str(message.get("author") or ""),
            agent_id=str(message.get("agent_id") or ""),
        )
        if recall_entry is not None:
            entries.append(recall_entry)

    return tuple(entries)


def build_tombstone_entry(
    *,
    workspace_id: str,
    chat_file: str,
    tombstone: MutationTombstone,
    message_revision_hash: str = "",
) -> ContextIndexEntry:
    normalized_chat = normalize_chat_file(chat_file)
    chat_runtime_id = compute_chat_runtime_id(workspace_id, normalized_chat)
    kind = _TOMBSTONE_KIND_MAP.get(tombstone.mutation_kind, "revert_tombstone")
    summary = _summarize_tombstone(tombstone)
    text = _cap_text(tombstone.prior_summary or summary, MAX_INDEX_TEXT_CHARS)
    paths = tuple(tombstone.affected_paths or ())
    signal_tags = tuple(
        item
        for item in [
            tombstone.mutation_kind,
            "tombstone",
            "negative-prior" if tombstone.should_surface_as_negative_prior else "historical",
        ]
        if item
    )
    return ContextIndexEntry(
        entry_id=f"{chat_runtime_id}:{kind}:{tombstone.tombstone_id}",
        workspace_id=workspace_id,
        chat_runtime_id=chat_runtime_id,
        chat_file=normalized_chat,
        message_id=str(tombstone.trigger_message_id or tombstone.tombstone_id),
        turn_id=tombstone.trigger_turn_id,
        kind=kind,
        ordinal=0,
        text=text,
        summary=summary,
        importance="high",
        freshness="stable_session_fact",
        primary_path=paths[0] if paths else "",
        paths=paths,
        signal_tags=signal_tags,
        symbol_hints=(),
        tool_call_id=tombstone.affected_tool_ids[0] if tombstone.affected_tool_ids else "",
        is_error=False,
        blocks_positive_recall=False,
        negative_prior=bool(tombstone.should_surface_as_negative_prior),
        source_timestamp=str(tombstone.timestamp or ""),
        message_revision_hash=message_revision_hash or compute_source_revision_hash(tombstone.to_dict()),
        state=tombstone.to_dict(),
    )


def _build_tool_recall_entry(
    *,
    workspace_id: str,
    chat_runtime_id: str,
    chat_file: str,
    message_id: str,
    turn_id: Optional[int],
    ordinal: int,
    part: Dict[str, Any],
    timestamp: str,
    message_revision_hash: str,
    author: str,
    agent_id: str,
) -> Optional[ContextIndexEntry]:
    summary_struct = part.get("summary_struct") if isinstance(part.get("summary_struct"), dict) else {}
    summary = str(part.get("summary") or "").strip()
    retrieval_text = str(part.get("retrieval_text") or "").strip()
    fallback_text = str(part.get("content") or "").strip()
    text = _cap_text(retrieval_text or summary or fallback_text, MAX_INDEX_TEXT_CHARS)
    if not text:
        return None

    paths = _collect_paths_from_tool_result(part, summary_struct)
    signal_tags = _coerce_string_list(summary_struct.get("signal_tags"))
    symbol_hints = _coerce_string_list(summary_struct.get("symbol_hints"))
    primary_path = str(summary_struct.get("primary_path") or (paths[0] if paths else "")).strip()
    importance = clamp_importance(str(part.get("importance") or summary_struct.get("importance") or "low"))
    freshness = str(summary_struct.get("freshness") or "").strip()
    tool_call_id = str(part.get("tool_use_id") or "").strip()

    return ContextIndexEntry(
        entry_id=_entry_id(chat_runtime_id, message_id, "tool_recall", ordinal),
        workspace_id=workspace_id,
        chat_runtime_id=chat_runtime_id,
        chat_file=chat_file,
        message_id=message_id,
        turn_id=turn_id,
        kind="tool_recall",
        ordinal=ordinal,
        text=text,
        summary=_summarize(summary or text),
        importance=importance,
        freshness=freshness,
        primary_path=primary_path,
        paths=paths,
        signal_tags=signal_tags,
        symbol_hints=symbol_hints,
        tool_call_id=tool_call_id,
        is_error=bool(part.get("is_error")),
        blocks_positive_recall=False,
        negative_prior=False,
        source_timestamp=timestamp,
        message_revision_hash=message_revision_hash,
        state={
            "summary_struct": summary_struct,
            "content": fallback_text,
            "author": author,
            "agent_id": agent_id,
        },
    )


def _entry_id(chat_runtime_id: str, message_id: str, kind: str, ordinal: int) -> str:
    return f"{chat_runtime_id}:{message_id}:{kind}:{ordinal}"


def _is_user_message(message: Dict[str, Any]) -> bool:
    sender = str(message.get("sender") or "").strip().lower()
    role = str(message.get("role") or "").strip().lower()
    return sender == "user" or role == "user"


def _is_system_event(message: Dict[str, Any]) -> bool:
    return str(message.get("role") or "").strip().lower() == "system"


def _extract_user_text(message: Dict[str, Any]) -> str:
    if isinstance(message.get("message"), str):
        return message.get("message", "").strip()
    if isinstance(message.get("content"), str):
        return message.get("content", "").strip()
    if isinstance(message.get("content"), list):
        return _join_text_parts(message.get("content") or ())
    return ""


def _extract_assistant_text(message: Dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return _join_text_parts(content)
    return ""


def _extract_system_event_text(message: Dict[str, Any]) -> str:
    event_type = str(message.get("system_event") or "system_event").strip()
    fragments = [event_type]
    for key, value in sorted(message.items()):
        if key in {"id", "role", "system_event", "timestamp"}:
            continue
        if isinstance(value, (str, int, float)) and str(value).strip():
            fragments.append(f"{key}={value}")
    return " | ".join(fragments)


def _join_text_parts(parts: Iterable[Any]) -> str:
    texts: List[str] = []
    for part in parts:
        if isinstance(part, dict) and part.get("type") == "text":
            text = str(part.get("text") or "").strip()
            if text:
                texts.append(text)
        elif isinstance(part, str):
            text = part.strip()
            if text:
                texts.append(text)
    return "\n".join(texts).strip()


def _iter_tool_result_parts(message: Dict[str, Any]) -> Tuple[Dict[str, Any], ...]:
    content = message.get("content")
    if not isinstance(content, list):
        return ()
    parts = []
    for part in content:
        if isinstance(part, dict) and part.get("type") == "tool_result":
            parts.append(part)
    return tuple(parts)


def _collect_paths_from_tool_result(part: Dict[str, Any], summary_struct: Dict[str, Any]) -> Tuple[str, ...]:
    values: List[Any] = []
    values.append(summary_struct.get("primary_path"))
    values.extend(summary_struct.get("paths") if isinstance(summary_struct.get("paths"), list) else [])
    values.append(part.get("staged_filepath"))
    values.append(part.get("accepted_resolved_path"))
    values.append(part.get("filepath"))
    diff_data = part.get("diff_data") if isinstance(part.get("diff_data"), dict) else {}
    values.append(diff_data.get("filepath"))
    artifacts = part.get("artifacts") if isinstance(part.get("artifacts"), list) else []
    values.extend(artifacts)
    normalized = []
    for item in values:
        if isinstance(item, str):
            text = item.strip().replace("\\", "/")
            if text:
                normalized.append(text)
    return dedupe_strings(normalized)


def _coerce_string_list(value: Any) -> Tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return dedupe_strings(value)


def _summarize(text: str) -> str:
    return _cap_text(text.replace("\n", " ").strip(), MAX_INDEX_SUMMARY_CHARS)


def _summarize_tombstone(tombstone: MutationTombstone) -> str:
    label = tombstone.mutation_kind.replace("_", " ")
    target = tombstone.affected_paths[0] if tombstone.affected_paths else tombstone.trigger_message_id or tombstone.chat_file
    return _summarize(f"{label}: {target}")


def _cap_text(text: str, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"
