from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry, clamp_importance, dedupe_strings

MISSION_ENTRY_KIND = "mission_record"
MISSION_ENTRY_KINDS = {MISSION_ENTRY_KIND}

_PATH_RE = re.compile(r"(?<![\w/\\])(?:@)?([A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+)")
_BACKTICK_SYMBOL_RE = re.compile(r"`([^`]+)`")
_SYMBOL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\b")

_SHIFT_PATTERNS = (
    re.compile(r"\bthe new priority is\s+(?P<title>.+)$", re.IGNORECASE),
    re.compile(r"\bnew priority[:\-]\s*(?P<title>.+)$", re.IGNORECASE),
    re.compile(
        r"\b(?:forget|drop|scrap)\b[^.?!;]*[.?!;\s]+(?:let'?s\s+|lets\s+|we should\s+|please\s+)?(?P<title>.+)$",
        re.IGNORECASE,
    ),
    re.compile(r"\binstead[,\s]+(?:let'?s\s+|lets\s+|we should\s+|please\s+)?(?P<title>.+)$", re.IGNORECASE),
)
_RESUME_PATTERNS = (re.compile(r"\b(?:go back to|back to|return to|resume|continue(?: working on)?)\s+(?P<title>.+)$", re.IGNORECASE),)
_COMPLETION_PATTERNS = (
    re.compile(
        r"^(?:that|this|the)?\s*(?P<title>.+?)\s+(?:is|was|looks|seems)(?:\s+now)?\s+(?:fixed|done|complete|completed|resolved)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:fixed|resolved|completed)\s+(?P<title>.+)$", re.IGNORECASE),
)
_DETOUR_PREFIX_RE = re.compile(
    r"^(?:before that|before we do that|before anything else|first|quick detour|as a detour|temporarily)[,\s:;-]+",
    re.IGNORECASE,
)
_LEADING_REQUEST_RE = re.compile(r"^(?:please|can you|could you|let'?s|lets)\s+", re.IGNORECASE)

_PRIMARY_KEYWORDS = (
    "add",
    "build",
    "create",
    "implement",
    "introduce",
    "migrate",
    "refactor",
    "replace",
    "rewrite",
    "ship",
)
_DETOUR_CUES = (
    "before that",
    "before we do that",
    "before anything else",
    "first fix",
    "first resolve",
    "first debug",
    "quick detour",
    "as a detour",
)
_BLOCKER_KEYWORDS = (
    "blocker",
    "blocking",
    "bug",
    "error",
    "failure",
    "failing",
    "issue",
    "regression",
    "test",
    "tests",
)
_SEMANTIC_STOPWORDS = {
    "a",
    "an",
    "and",
    "app",
    "auth",
    "before",
    "blocker",
    "blocking",
    "build",
    "bug",
    "can",
    "continue",
    "could",
    "create",
    "detour",
    "do",
    "done",
    "first",
    "fix",
    "fixed",
    "flow",
    "for",
    "implement",
    "issue",
    "lets",
    "let's",
    "new",
    "now",
    "on",
    "please",
    "priority",
    "regression",
    "resolve",
    "resolved",
    "return",
    "resume",
    "ship",
    "that",
    "the",
    "this",
    "to",
    "we",
    "working",
}


@dataclass(frozen=True)
class MissionRecord:
    mission_id: str
    parent_mission_id: str = ""
    title: str = ""
    goal_type: str = "primary"
    status: str = "active"
    source_turn_id: Optional[int] = None
    last_progress_turn_id: Optional[int] = None
    related_paths: Tuple[str, ...] = ()
    related_symbols: Tuple[str, ...] = ()
    summary: str = ""
    superseded_by: str = ""
    timestamp: str = ""
    event_kind: str = ""
    explicit_supersession: bool = False


@dataclass(frozen=True)
class MissionSnapshot:
    primary_mission_id: str
    primary_title: str = ""
    active_detour_id: str = ""
    active_detour_title: str = ""
    blocker_ids: Tuple[str, ...] = ()
    blocker_titles: Tuple[str, ...] = ()
    recent_completed_ids: Tuple[str, ...] = ()
    recent_completed_titles: Tuple[str, ...] = ()
    should_prompt_return: bool = False
    guidance: str = ""


def derive_mission_records_from_entry(entry: ContextIndexEntry) -> Tuple[MissionRecord, ...]:
    if entry.kind != "user_request":
        return ()
    text = str(entry.text or entry.summary or "").strip()
    if not text:
        return ()
    event = _classify_user_turn(text)
    if event is None:
        return ()
    title = _clip(event["title"], 220)
    related_paths = _extract_paths(text)
    related_symbols = _extract_symbols(text)
    record = MissionRecord(
        mission_id=f"{entry.entry_id}:mission:0",
        title=title,
        goal_type=event["goal_type"],
        status=event["status"],
        source_turn_id=entry.turn_id,
        last_progress_turn_id=entry.turn_id,
        related_paths=related_paths,
        related_symbols=related_symbols,
        summary=_clip(event.get("summary") or title or text, 220),
        superseded_by="",
        timestamp=str(entry.source_timestamp or ""),
        event_kind=event["event_kind"],
        explicit_supersession=bool(event.get("explicit_supersession")),
    )
    return (record,)


def synthesize_mission_entries(source_entry: ContextIndexEntry) -> Tuple[ContextIndexEntry, ...]:
    records = derive_mission_records_from_entry(source_entry)
    if not records:
        return ()
    return tuple(_build_mission_entry(source_entry=source_entry, record=record, ordinal=index) for index, record in enumerate(records))


def synthesize_mission_entries_for_entries(entries: Sequence[ContextIndexEntry]) -> Tuple[ContextIndexEntry, ...]:
    synthesized: List[ContextIndexEntry] = []
    seen = set()
    for entry in entries:
        for mission_entry in synthesize_mission_entries(entry):
            if mission_entry.entry_id in seen:
                continue
            seen.add(mission_entry.entry_id)
            synthesized.append(mission_entry)
    return tuple(synthesized)


def mission_record_from_entry(entry: ContextIndexEntry) -> Optional[MissionRecord]:
    if not is_mission_entry(entry):
        return None
    state = entry.state if isinstance(entry.state, dict) else {}
    mission_id = str(state.get("mission_id") or entry.entry_id)
    return MissionRecord(
        mission_id=mission_id,
        parent_mission_id=str(state.get("parent_mission_id") or ""),
        title=str(state.get("title") or entry.summary or entry.text or "").strip(),
        goal_type=str(state.get("goal_type") or "primary").strip() or "primary",
        status=str(state.get("status") or "active").strip() or "active",
        source_turn_id=_coerce_int(state.get("source_turn_id", entry.turn_id)),
        last_progress_turn_id=_coerce_int(state.get("last_progress_turn_id", entry.turn_id)),
        related_paths=_coerce_tuple(state.get("related_paths") or entry.paths),
        related_symbols=_coerce_tuple(state.get("related_symbols") or entry.symbol_hints),
        summary=str(state.get("summary") or entry.summary or "").strip(),
        superseded_by=str(state.get("superseded_by") or "").strip(),
        timestamp=str(state.get("timestamp") or entry.source_timestamp or "").strip(),
        event_kind=str(state.get("event_kind") or "").strip(),
        explicit_supersession=bool(state.get("explicit_supersession")),
    )


def is_mission_entry(entry: ContextIndexEntry) -> bool:
    return entry.kind in MISSION_ENTRY_KINDS


def semantic_mission_terms(text: str) -> Tuple[str, ...]:
    values = re.findall(r"[A-Za-z0-9_./:-]+", str(text or "").lower())
    filtered = []
    for value in values:
        candidate = str(value or "").strip(" .,:;!?-_")
        if len(candidate) < 3 or candidate in _SEMANTIC_STOPWORDS:
            continue
        filtered.append(candidate)
    return dedupe_strings(filtered)


def _build_mission_entry(*, source_entry: ContextIndexEntry, record: MissionRecord, ordinal: int) -> ContextIndexEntry:
    signal_tags = dedupe_strings(
        [
            "mission",
            f"goal_type:{record.goal_type}",
            f"status:{record.status}",
            f"event:{record.event_kind or 'mission'}",
            *[f"mission_term:{term}" for term in semantic_mission_terms(record.title)],
        ]
    )
    text = _clip(
        "\n".join(
            line
            for line in [
                f"Mission title: {record.title}",
                f"Goal type: {record.goal_type}",
                f"Status: {record.status}",
                f"Summary: {record.summary}",
                f"Related paths: {', '.join(record.related_paths)}" if record.related_paths else "",
                f"Related symbols: {', '.join(record.related_symbols)}" if record.related_symbols else "",
                f"Event kind: {record.event_kind}" if record.event_kind else "",
            ]
            if line
        ),
        1200,
    )
    return ContextIndexEntry(
        entry_id=f"{record.mission_id}:{MISSION_ENTRY_KIND}:{ordinal}",
        workspace_id=source_entry.workspace_id,
        chat_runtime_id=source_entry.chat_runtime_id,
        chat_file=source_entry.chat_file,
        message_id=source_entry.message_id,
        turn_id=record.source_turn_id if record.source_turn_id is not None else source_entry.turn_id,
        kind=MISSION_ENTRY_KIND,
        ordinal=1500 + ordinal,
        text=text,
        summary=_clip(record.title or record.summary or text, 220),
        importance=_importance_for_record(record),
        freshness="stable_session_fact",
        primary_path=record.related_paths[0] if record.related_paths else "",
        paths=record.related_paths,
        signal_tags=signal_tags,
        symbol_hints=record.related_symbols,
        tool_call_id=source_entry.tool_call_id,
        is_error=False,
        blocks_positive_recall=False,
        negative_prior=False,
        source_timestamp=record.timestamp or source_entry.source_timestamp,
        message_revision_hash=source_entry.message_revision_hash,
        state={
            "mission_id": record.mission_id,
            "parent_mission_id": record.parent_mission_id,
            "title": record.title,
            "goal_type": record.goal_type,
            "status": record.status,
            "source_turn_id": record.source_turn_id,
            "last_progress_turn_id": record.last_progress_turn_id,
            "related_paths": list(record.related_paths),
            "related_symbols": list(record.related_symbols),
            "summary": record.summary,
            "superseded_by": record.superseded_by,
            "timestamp": record.timestamp,
            "event_kind": record.event_kind,
            "explicit_supersession": record.explicit_supersession,
            "source_entry_id": source_entry.entry_id,
            "source_kind": source_entry.kind,
        },
    )


def _classify_user_turn(text: str) -> Optional[Dict[str, Any]]:
    shift_title = _extract_shift_title(text)
    if shift_title:
        return {
            "goal_type": "primary",
            "status": "active",
            "event_kind": "mission_shift",
            "title": shift_title,
            "summary": shift_title,
            "explicit_supersession": True,
        }
    resume_title = _extract_resume_title(text)
    if resume_title:
        return {
            "goal_type": "primary",
            "status": "active",
            "event_kind": "primary_resume",
            "title": resume_title,
            "summary": resume_title,
            "explicit_supersession": False,
        }
    completion_title = _extract_completion_title(text)
    if completion_title:
        goal_type = "blocker" if _looks_like_blocker(completion_title) else "detour"
        return {
            "goal_type": goal_type,
            "status": "completed",
            "event_kind": "goal_completed",
            "title": completion_title,
            "summary": completion_title,
            "explicit_supersession": False,
        }
    if _looks_like_detour(text):
        title = _extract_detour_title(text)
        goal_type = "blocker" if _looks_like_blocker(text) else "detour"
        return {
            "goal_type": goal_type,
            "status": "active",
            "event_kind": "blocker_start" if goal_type == "blocker" else "detour_start",
            "title": title,
            "summary": title,
            "explicit_supersession": False,
        }
    if _looks_like_primary(text):
        title = _extract_primary_title(text)
        return {
            "goal_type": "primary",
            "status": "active",
            "event_kind": "primary_start",
            "title": title,
            "summary": title,
            "explicit_supersession": False,
        }
    return None


def _extract_shift_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    for pattern in _SHIFT_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return _clean_title(match.group("title"))
    return ""


def _extract_resume_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    for pattern in _RESUME_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return _clean_title(match.group("title"))
    return ""


def _extract_completion_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    for pattern in _COMPLETION_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return _clean_title(match.group("title"))
    return ""


def _extract_detour_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    cleaned = _DETOUR_PREFIX_RE.sub("", cleaned)
    cleaned = _LEADING_REQUEST_RE.sub("", cleaned)
    return _clean_title(cleaned)


def _extract_primary_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    cleaned = _LEADING_REQUEST_RE.sub("", cleaned)
    return _clean_title(cleaned)


def _extract_paths(text: str) -> Tuple[str, ...]:
    return dedupe_strings(item.replace("\\", "/") for item in _PATH_RE.findall(str(text or "")))


def _extract_symbols(text: str) -> Tuple[str, ...]:
    values = list(_BACKTICK_SYMBOL_RE.findall(str(text or "")))
    for candidate in _SYMBOL_RE.findall(str(text or "")):
        if candidate.lower() in _SEMANTIC_STOPWORDS:
            continue
        if candidate.startswith("test_") or re.search(r"[A-Z_]", candidate):
            values.append(candidate)
    return dedupe_strings(values)


def _looks_like_primary(text: str) -> bool:
    normalized = _normalize_text(text)
    if not normalized or _looks_like_detour(text):
        return False
    if _extract_completion_title(text) or _extract_shift_title(text) or _extract_resume_title(text):
        return False
    return any(re.search(rf"\b{re.escape(keyword)}\b", normalized) for keyword in _PRIMARY_KEYWORDS)


def _looks_like_detour(text: str) -> bool:
    normalized = _normalize_text(text)
    if not normalized:
        return False
    if any(cue in normalized for cue in _DETOUR_CUES):
        return True
    return bool(_DETOUR_PREFIX_RE.match(_clean_sentence(text)))


def _looks_like_blocker(text: str) -> bool:
    normalized = _normalize_text(text)
    return any(keyword in normalized for keyword in _BLOCKER_KEYWORDS)


def _importance_for_record(record: MissionRecord) -> str:
    if record.goal_type == "primary":
        return "high"
    if record.goal_type == "blocker":
        return "high" if record.status != "completed" else "medium"
    if record.status == "completed":
        return "medium"
    return clamp_importance("medium")


def _clean_sentence(text: str) -> str:
    return " ".join(str(text or "").strip().split())


def _clean_title(text: str) -> str:
    cleaned = _clean_sentence(text)
    cleaned = _LEADING_REQUEST_RE.sub("", cleaned)
    cleaned = re.sub(r"^(?:the new priority is|new priority[:\-])\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:instead|first)\b[.!?]*$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned.rstrip(" .!?:;,")


def _normalize_text(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _coerce_tuple(values: Any) -> Tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    return dedupe_strings(values)


def _coerce_int(value: Any) -> Optional[int]:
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


def _clip(value: str, max_chars: int) -> str:
    text = str(value or "").strip()
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 1)].rstrip() + "…"


__all__ = ["MISSION_ENTRY_KIND", "MISSION_ENTRY_KINDS", "MissionRecord", "MissionSnapshot", "derive_mission_records_from_entry", "is_mission_entry", "mission_record_from_entry", "semantic_mission_terms", "synthesize_mission_entries", "synthesize_mission_entries_for_entries"]
