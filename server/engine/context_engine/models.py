from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Literal

ToolRecallImportance = Literal["low", "medium", "high", "critical"]
ToolRecallFreshness = Literal[
    "revalidate_before_acting",
    "stable_until_file_changes",
    "stable_session_fact",
]

MAX_SUMMARY_CHARS = 180
MAX_RETRIEVAL_TEXT_CHARS = 480
MAX_SIGNAL_TAGS = 12
MAX_PATHS = 6
MAX_SYMBOL_HINTS = 8
MAX_TOTAL_RECALL_CHARS = 1100


@dataclass(frozen=True)
class ToolRecallPayload:
    summary: str
    retrieval_text: str
    importance: ToolRecallImportance
    summary_struct: Dict[str, Any]
