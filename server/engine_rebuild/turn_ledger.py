# Moved intact from server/engine/context_engine/turn_ledger.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
# Import change: server.engine.context_engine.history_models -> server.engine_rebuild.history_models.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from server.engine_rebuild.history_models import HistoryTurnImportance, TurnRecord

_IMPORTANCE_ORDER: Dict[str, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "critical": 3,
}


@dataclass
class _MutableTurn:
    turn_id: int
    synthetic_turn_id: bool = False
    user_message: Optional[Dict[str, Any]] = None
    assistant_messages: List[Dict[str, Any]] = field(default_factory=list)
    system_events: List[Dict[str, Any]] = field(default_factory=list)
    timestamp_first: Optional[str] = None
    timestamp_last: Optional[str] = None
    message_indexes: List[int] = field(default_factory=list)


def normalize_turn_id(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            numeric = int(text)
            return numeric if numeric > 0 else None
    return None


def _message_sender(msg: Dict[str, Any]) -> str:
    return str(msg.get("sender") or msg.get("author") or "").strip().lower()


def _message_role(msg: Dict[str, Any]) -> str:
    return str(msg.get("role") or "").strip().lower()


def _is_user_message(msg: Dict[str, Any]) -> bool:
    role = _message_role(msg)
    sender = _message_sender(msg)
    return role == "user" or sender == "user"


def _is_system_event(msg: Dict[str, Any]) -> bool:
    return _message_role(msg) == "system"


def _candidate_timestamp(msg: Dict[str, Any]) -> Optional[str]:
    value = msg.get("timestamp")
    if isinstance(value, str) and value.strip():
        return value
    return None


def _merge_timestamp(turn: _MutableTurn, timestamp: Optional[str]) -> None:
    if not timestamp:
        return
    if turn.timestamp_first is None:
        turn.timestamp_first = timestamp
    turn.timestamp_last = timestamp


def _append_unique_path(paths: List[str], value: Any) -> None:
    if isinstance(value, str):
        text = value.strip()
        if text and text not in paths:
            paths.append(text)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            _append_unique_path(paths, item)


def _extract_turn_metadata(
    assistant_messages: Sequence[Dict[str, Any]],
) -> Tuple[Tuple[str, ...], HistoryTurnImportance, bool, bool]:
    touched_paths: List[str] = []
    importance: HistoryTurnImportance = "low"
    has_failure = False
    has_staged_changes = False

    for msg in assistant_messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "tool_result":
                continue
            summary_struct = part.get("summary_struct") if isinstance(part.get("summary_struct"), dict) else {}
            _append_unique_path(touched_paths, summary_struct.get("primary_path"))
            _append_unique_path(touched_paths, summary_struct.get("paths"))
            _append_unique_path(touched_paths, part.get("staged_filepath"))
            _append_unique_path(touched_paths, part.get("accepted_resolved_path"))
            _append_unique_path(touched_paths, part.get("artifacts"))
            diff_data = part.get("diff_data") if isinstance(part.get("diff_data"), dict) else {}
            _append_unique_path(touched_paths, diff_data.get("filepath"))

            part_importance = str(part.get("importance") or summary_struct.get("importance") or "low")
            if _IMPORTANCE_ORDER.get(part_importance, 0) > _IMPORTANCE_ORDER.get(importance, 0):
                importance = part_importance  # type: ignore[assignment]

            status = str(summary_struct.get("status") or "").strip().lower()
            has_failure = has_failure or bool(part.get("is_error")) or part_importance == "critical" or status in {"error", "failed"}
            has_staged_changes = has_staged_changes or bool(part.get("staged")) or status == "pending"

    return tuple(touched_paths), importance, has_failure, has_staged_changes


def build_turn_ledger(raw_messages: Sequence[Dict[str, Any]]) -> List[TurnRecord]:
    turns: Dict[int, _MutableTurn] = {}
    turn_order: List[int] = []
    current_turn_id = 0
    next_synthetic_turn_id = 0

    for existing in raw_messages:
        explicit_turn_id = normalize_turn_id(existing.get("turn_id") if isinstance(existing, dict) else None)
        if explicit_turn_id and explicit_turn_id > next_synthetic_turn_id:
            next_synthetic_turn_id = explicit_turn_id

    def get_turn(turn_id: int, synthetic: bool) -> _MutableTurn:
        turn = turns.get(turn_id)
        if turn is None:
            turn = _MutableTurn(turn_id=turn_id, synthetic_turn_id=synthetic)
            turns[turn_id] = turn
            turn_order.append(turn_id)
        elif synthetic:
            turn.synthetic_turn_id = True
        return turn

    for index, msg in enumerate(raw_messages):
        if not isinstance(msg, dict):
            continue

        explicit_turn_id = normalize_turn_id(msg.get("turn_id"))
        synthetic = False
        if _is_user_message(msg):
            if explicit_turn_id is not None:
                turn_id = explicit_turn_id
            else:
                next_synthetic_turn_id += 1
                turn_id = next_synthetic_turn_id
                synthetic = True
            current_turn_id = turn_id
        else:
            if explicit_turn_id is not None:
                turn_id = explicit_turn_id
                current_turn_id = turn_id
            else:
                if current_turn_id <= 0:
                    next_synthetic_turn_id += 1
                    current_turn_id = next_synthetic_turn_id
                    synthetic = True
                turn_id = current_turn_id

        turn = get_turn(turn_id, synthetic)
        turn.message_indexes.append(index)
        _merge_timestamp(turn, _candidate_timestamp(msg))

        if _is_user_message(msg):
            turn.user_message = msg
        elif _is_system_event(msg):
            turn.system_events.append(msg)
        else:
            turn.assistant_messages.append(msg)

    ledger: List[TurnRecord] = []
    for turn_id in turn_order:
        mutable = turns[turn_id]
        touched_paths, importance, has_failure, has_staged_changes = _extract_turn_metadata(mutable.assistant_messages)
        ledger.append(
            TurnRecord(
                turn_id=mutable.turn_id,
                user_message=mutable.user_message,
                assistant_messages=tuple(mutable.assistant_messages),
                system_events=tuple(mutable.system_events),
                timestamp_first=mutable.timestamp_first,
                timestamp_last=mutable.timestamp_last,
                touched_paths=touched_paths,
                importance=importance,
                has_failure=has_failure,
                has_staged_changes=has_staged_changes,
                synthetic_turn_id=mutable.synthetic_turn_id,
                message_indexes=tuple(mutable.message_indexes),
            )
        )
    return ledger


def compute_next_turn_id(raw_messages: Sequence[Dict[str, Any]]) -> int:
    ledger = build_turn_ledger(raw_messages)
    if not ledger:
        return 1
    return max(turn.turn_id for turn in ledger) + 1


def get_latest_user_turn_id(raw_messages: Sequence[Dict[str, Any]]) -> int:
    ledger = build_turn_ledger(raw_messages)
    for turn in reversed(ledger):
        if turn.user_message is not None:
            return turn.turn_id
    if ledger:
        return ledger[-1].turn_id
    return 1
