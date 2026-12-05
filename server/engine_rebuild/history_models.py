# Moved intact from server/engine/context_engine/history_models.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Tuple

HistoryTurnImportance = Literal["low", "medium", "high", "critical"]


@dataclass(frozen=True)
class TurnRecord:
    turn_id: int
    user_message: Optional[Dict[str, Any]]
    assistant_messages: Tuple[Dict[str, Any], ...]
    system_events: Tuple[Dict[str, Any], ...]
    timestamp_first: Optional[str]
    timestamp_last: Optional[str]
    touched_paths: Tuple[str, ...]
    importance: HistoryTurnImportance
    has_failure: bool = False
    has_staged_changes: bool = False
    synthetic_turn_id: bool = False
    message_indexes: Tuple[int, ...] = ()


@dataclass(frozen=True)
class HistoryBuildRequest:
    raw_messages: List[Dict[str, Any]]
    model_limit: int
    system_prompt_tokens: int
    output_reserve_tokens: int
    manifest_text: str = ""
    manifest_tokens: int = 0
    working_set_paths: Tuple[str, ...] = ()
    active_file: str = ""
    checkpoint_message_count: Optional[int] = None


@dataclass(frozen=True)
class HistoryBuildResult:
    messages: List[Dict[str, Any]]
    history_tokens: int
    visible_turn_ids: Tuple[int, ...]
    tier1_turn_ids: Tuple[int, ...]
    tier2_turn_ids: Tuple[int, ...]
    tier3_turn_ids: Tuple[int, ...]
    report: Dict[str, Any]
    raw_history_tokens: int = 0
