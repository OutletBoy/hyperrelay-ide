from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from server.engine.context_engine.index_store import fetch_entries
from server.engine.context_engine.mission_tracker import (
    MISSION_ENTRY_KIND,
    MissionRecord,
    MissionSnapshot,
    mission_record_from_entry,
    semantic_mission_terms,
)
from server.engine.context_engine.retrieval_models import RecallQuery
from server.engine.context_engine.retrieval_support import blocked_by_tombstones, load_truth_state

_MISSION_QUERY_TERMS = (
    "continue",
    "resume",
    "next",
    "what now",
    "what should we do next",
    "back to",
    "return to",
    "priority",
    "mission",
)


def select_active_mission_snapshot(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    query: RecallQuery,
    project_id: Optional[str] = None,
) -> Optional[MissionSnapshot]:
    truth_state = load_truth_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        project_id=project_id,
    )
    entries = fetch_entries(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        kind=MISSION_ENTRY_KIND,
        project_id=project_id,
        include_blocked=True,
    )
    records: List[MissionRecord] = []
    for entry in entries:
        if blocked_by_tombstones(entry, truth_state):
            continue
        record = mission_record_from_entry(entry)
        if record is None or not record.title:
            continue
        records.append(record)
    snapshot = _build_snapshot(records)
    if snapshot is None or not _should_include_snapshot(snapshot, query):
        return None
    return snapshot


def mission_snapshot_to_dict(snapshot: Optional[MissionSnapshot]) -> Optional[dict]:
    if snapshot is None:
        return None
    return {
        "primary_mission_id": snapshot.primary_mission_id,
        "primary_title": snapshot.primary_title,
        "active_detour_id": snapshot.active_detour_id,
        "active_detour_title": snapshot.active_detour_title,
        "blocker_ids": list(snapshot.blocker_ids),
        "blocker_titles": list(snapshot.blocker_titles),
        "recent_completed_ids": list(snapshot.recent_completed_ids),
        "recent_completed_titles": list(snapshot.recent_completed_titles),
        "should_prompt_return": snapshot.should_prompt_return,
        "guidance": snapshot.guidance,
    }


def _build_snapshot(records: Sequence[MissionRecord]) -> Optional[MissionSnapshot]:
    if not records:
        return None
    ordered = sorted(records, key=lambda item: (_sort_turn(item), item.timestamp, item.mission_id))
    active_primary: Optional[MissionRecord] = None
    active_detour: Optional[MissionRecord] = None
    active_blockers: Dict[str, MissionRecord] = {}
    recent_completed: List[MissionRecord] = []
    latest_event_kind = ""

    for record in ordered:
        latest_event_kind = record.event_kind or latest_event_kind
        if record.goal_type == "primary":
            active_primary, active_detour, active_blockers, recent_completed = _apply_primary_record(
                record,
                active_primary=active_primary,
                active_detour=active_detour,
                active_blockers=active_blockers,
                recent_completed=recent_completed,
            )
            continue
        if record.goal_type == "detour":
            active_detour, recent_completed = _apply_detour_record(record, active_detour, recent_completed)
            continue
        if record.goal_type == "blocker":
            active_blockers, recent_completed = _apply_blocker_record(record, active_blockers, recent_completed)
            continue

    if active_primary is None:
        return None

    blockers = tuple(active_blockers.values())
    should_prompt_return = bool(active_primary and not active_detour and not blockers and recent_completed and latest_event_kind == "goal_completed")
    guidance = ""
    if should_prompt_return:
        guidance = "The recent detour or blocker is resolved; consider returning to the primary mission."
    elif active_detour or blockers:
        guidance = "Keep the current detour focused on unblocking the primary mission."

    return MissionSnapshot(
        primary_mission_id=active_primary.mission_id,
        primary_title=active_primary.title,
        active_detour_id=active_detour.mission_id if active_detour else "",
        active_detour_title=active_detour.title if active_detour else "",
        blocker_ids=tuple(item.mission_id for item in blockers),
        blocker_titles=tuple(item.title for item in blockers),
        recent_completed_ids=tuple(item.mission_id for item in recent_completed),
        recent_completed_titles=tuple(item.title for item in recent_completed),
        should_prompt_return=should_prompt_return,
        guidance=guidance,
    )


def _apply_primary_record(
    record: MissionRecord,
    *,
    active_primary: Optional[MissionRecord],
    active_detour: Optional[MissionRecord],
    active_blockers: Dict[str, MissionRecord],
    recent_completed: List[MissionRecord],
) -> Tuple[Optional[MissionRecord], Optional[MissionRecord], Dict[str, MissionRecord], List[MissionRecord]]:
    if record.event_kind == "mission_shift":
        return record, None, {}, []
    if record.event_kind == "primary_resume":
        if active_primary and _records_match(record, active_primary):
            return _merge_record(active_primary, record), active_detour, active_blockers, recent_completed
        return record, active_detour, active_blockers, recent_completed
    if record.status == "active":
        if active_primary and _records_match(record, active_primary):
            return _merge_record(active_primary, record), active_detour, active_blockers, recent_completed
        return record, active_detour, active_blockers, recent_completed
    if record.status in {"completed", "superseded", "abandoned"} and active_primary and _records_match(record, active_primary):
        return None, None, {}, []
    return active_primary, active_detour, active_blockers, recent_completed


def _apply_detour_record(
    record: MissionRecord,
    active_detour: Optional[MissionRecord],
    recent_completed: List[MissionRecord],
) -> Tuple[Optional[MissionRecord], List[MissionRecord]]:
    if record.status == "completed":
        if active_detour and _records_match(record, active_detour):
            active_detour = None
        return active_detour, _push_recent(recent_completed, record)
    if active_detour and _records_match(record, active_detour):
        return _merge_record(active_detour, record), recent_completed
    return record, recent_completed


def _apply_blocker_record(
    record: MissionRecord,
    active_blockers: Dict[str, MissionRecord],
    recent_completed: List[MissionRecord],
) -> Tuple[Dict[str, MissionRecord], List[MissionRecord]]:
    updated = dict(active_blockers)
    matched_id = _find_matching_record_id(record, tuple(updated.values()))
    if record.status == "completed":
        if matched_id:
            updated.pop(matched_id, None)
        return updated, _push_recent(recent_completed, record)
    if matched_id:
        updated[matched_id] = _merge_record(updated[matched_id], record)
    else:
        updated[record.mission_id] = record
    return updated, recent_completed


def _should_include_snapshot(snapshot: MissionSnapshot, query: RecallQuery) -> bool:
    if not snapshot.primary_mission_id:
        return False
    if snapshot.active_detour_id or snapshot.blocker_ids or snapshot.should_prompt_return:
        return True
    normalized = str(query.normalized_text or "")
    return any(term in normalized for term in _MISSION_QUERY_TERMS)


def _merge_record(base: MissionRecord, update: MissionRecord) -> MissionRecord:
    return MissionRecord(
        mission_id=base.mission_id,
        parent_mission_id=update.parent_mission_id or base.parent_mission_id,
        title=update.title or base.title,
        goal_type=update.goal_type or base.goal_type,
        status=update.status or base.status,
        source_turn_id=base.source_turn_id if base.source_turn_id is not None else update.source_turn_id,
        last_progress_turn_id=update.last_progress_turn_id if update.last_progress_turn_id is not None else base.last_progress_turn_id,
        related_paths=update.related_paths or base.related_paths,
        related_symbols=update.related_symbols or base.related_symbols,
        summary=update.summary or base.summary,
        superseded_by=update.superseded_by or base.superseded_by,
        timestamp=update.timestamp or base.timestamp,
        event_kind=update.event_kind or base.event_kind,
        explicit_supersession=update.explicit_supersession or base.explicit_supersession,
    )


def _push_recent(recent_completed: List[MissionRecord], record: MissionRecord) -> List[MissionRecord]:
    updated = [item for item in recent_completed if not _records_match(item, record)]
    updated.append(record)
    return updated[-3:]


def _find_matching_record_id(record: MissionRecord, candidates: Sequence[MissionRecord]) -> str:
    for candidate in candidates:
        if _records_match(record, candidate):
            return candidate.mission_id
    return ""


def _records_match(left: MissionRecord, right: MissionRecord) -> bool:
    if left.mission_id == right.mission_id:
        return True
    if left.title and right.title:
        left_title = left.title.lower().strip()
        right_title = right.title.lower().strip()
        if left_title == right_title or left_title in right_title or right_title in left_title:
            return True
    left_terms = set(semantic_mission_terms(left.title))
    right_terms = set(semantic_mission_terms(right.title))
    if not left_terms or not right_terms:
        return False
    overlap = left_terms.intersection(right_terms)
    return bool(overlap and (overlap == left_terms or overlap == right_terms or len(overlap) >= 2))


def _sort_turn(record: MissionRecord) -> int:
    return int(record.source_turn_id or 0)


__all__ = [
    "mission_snapshot_to_dict",
    "select_active_mission_snapshot",
]
