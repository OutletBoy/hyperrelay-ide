from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry, importance_rank
from server.engine.context_engine.index_store import fetch_entries
from server.engine.context_engine.mutation_store import load_chat_context_state
from server.engine.context_engine.retrieval_models import MatchSignals, RecallQuery, RecallRejectedHit, RecallSelectionHit, TruthState

TOMBSTONE_KINDS = {
    "revert_tombstone",
    "supersession_tombstone",
    "rejected_staged_tombstone",
    "checkpoint_undo_tombstone",
}
_DIRECT_SIGNAL_TAGS = {
    "patch", "write", "edit", "fix", "pytest", "failure", "error", "revert", "superseded", "checkpoint", "architecture",
}
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "earlier", "for", "from",
    "how", "i", "in", "is", "it", "of", "on", "or", "still", "that", "the", "this", "to", "was", "we",
    "what", "when", "where", "why", "with",
}


def load_truth_state(*, project_root: str, relay_dir: str, chat_file: str, project_id: Optional[str]) -> TruthState:
    chat_state = load_chat_context_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        project_id=project_id,
    )
    tombstones = tuple(chat_state.get("mutation_tombstones") or ())
    chat_entries = fetch_entries(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        include_blocked=True,
        project_id=project_id,
    )
    tombstone_entries: Dict[str, ContextIndexEntry] = {}
    latest_entries_by_path: Dict[str, ContextIndexEntry] = {}
    for entry in chat_entries:
        state = entry.state if isinstance(entry.state, dict) else {}
        tombstone_id = str(state.get("tombstone_id") or "").strip()
        if entry.kind in TOMBSTONE_KINDS and tombstone_id:
            tombstone_entries[tombstone_id] = entry
        if entry.kind in TOMBSTONE_KINDS:
            continue
        for path in entry_paths(entry):
            key = normalize_path(path)
            if not key:
                continue
            existing = latest_entries_by_path.get(key)
            if existing is None or is_newer(entry, existing):
                latest_entries_by_path[key] = entry
    return TruthState(
        tombstones=tombstones,
        tombstone_entries=tombstone_entries,
        latest_entries_by_path=latest_entries_by_path,
    )


def match_signals(entry: ContextIndexEntry, query: RecallQuery) -> MatchSignals:
    direct_path_match = paths_overlap(entry_paths(entry), query.explicit_paths)
    active_file_match = bool(query.active_file) and paths_overlap(entry_paths(entry), (query.active_file,))
    working_set_match = paths_overlap(entry_paths(entry), query.working_set_paths)
    symbol_match = text_contains_any(entry, query.symbol_terms)
    bug_match = text_contains_any(entry, query.bug_terms) or (entry.is_error and query.intent == "debugging")
    intent_match = intent_matches_entry(entry, query)
    return MatchSignals(direct_path_match, active_file_match, working_set_match, symbol_match, bug_match, intent_match)


def score_positive_hit(
    *,
    entry: ContextIndexEntry,
    raw_score: float,
    query: RecallQuery,
    truth_state: TruthState,
    source: str,
) -> Optional[RecallSelectionHit]:
    match = match_signals(entry, query)
    lexical = min(180.0, max(0.0, float(raw_score) * 18.0))
    importance = importance_rank(entry.importance) * 24.0
    path_overlap = 85.0 if match.direct_path_match else 0.0
    active_file = 70.0 if match.active_file_match else 0.0
    working_set = 45.0 if match.working_set_match else 0.0
    failure_match = 70.0 if match.bug_match or (entry.is_error and query.intent == "debugging") else 0.0
    symbol_match_score = 55.0 if match.symbol_match else 0.0
    intent_match_score = 35.0 if match.intent_match else 0.0
    recency = 30.0 if source == "current_chat" else 10.0
    staleness_penalty = stale_penalty(entry, truth_state)
    if source == "cross_session":
        staleness_penalty += 15.0
    if low_signal(entry, match):
        staleness_penalty += 35.0
    final_score = lexical + importance + path_overlap + active_file + working_set + failure_match + symbol_match_score + intent_match_score + recency - staleness_penalty
    if final_score < confidence_floor(query):
        return None
    return RecallSelectionHit(
        entry=entry,
        score=final_score,
        confidence=confidence_label(final_score),
        source=source,
        provenance_label=provenance_label(entry.chat_file, source),
        why=why_this_hit(query, match),
    )


def score_outcome_hit(
    *,
    entry: ContextIndexEntry,
    raw_score: float,
    query: RecallQuery,
    source: str,
    boost: float,
) -> Optional[RecallSelectionHit]:
    match = match_signals(entry, query)
    lexical = min(140.0, max(0.0, float(raw_score) * 16.0))
    path_overlap = 75.0 if match.direct_path_match or match.active_file_match else 0.0
    bug_match = 55.0 if match.bug_match else 0.0
    intent_match_score = 40.0 if query.intent in {"debugging", "history_lookup", "architecture"} else 0.0
    final_score = lexical + path_overlap + bug_match + intent_match_score + boost + importance_rank(entry.importance) * 18.0
    if final_score < max(70.0, confidence_floor(query) - 35.0):
        return None
    return RecallSelectionHit(
        entry=entry,
        score=final_score,
        confidence=confidence_label(final_score),
        source=source,
        provenance_label=provenance_label(entry.chat_file, source),
        why=why_outcome_hit(entry, query),
    )


def apply_diversity_caps(
    hits: Sequence[RecallSelectionHit],
    rejected_hits: Sequence[RecallRejectedHit],
    outcomes: bool = False,
) -> Tuple[Tuple[RecallSelectionHit, ...], List[RecallRejectedHit]]:
    ordered = sorted(
        hits,
        key=lambda hit: (hit.score, 1 if hit.source == "current_chat" else 0, hit.entry.source_timestamp, importance_rank(hit.entry.importance)),
        reverse=True,
    )
    turn_counts: Dict[Tuple[str, Optional[int]], int] = {}
    file_counts: Dict[Tuple[str, str], int] = {}
    cross_count = 0
    selected: List[RecallSelectionHit] = []
    rejected = list(rejected_hits)
    max_items = 4 if outcomes else 6
    for hit in ordered:
        if len(selected) >= max_items:
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, "selection_cap", hit.source, hit.score))
            continue
        turn_key = (hit.chat_file, hit.turn_id)
        file_key = (hit.chat_file, normalize_path(hit.entry.primary_path or ""))
        if hit.turn_id is not None and turn_counts.get(turn_key, 0) >= 2:
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, "same_turn_cap", hit.source, hit.score))
            continue
        if file_key[1] and file_counts.get(file_key, 0) >= 2:
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, "same_file_cap", hit.source, hit.score))
            continue
        if hit.source == "cross_session" and cross_count >= 2:
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, "cross_session_cap", hit.source, hit.score))
            continue
        selected.append(hit)
        if hit.turn_id is not None:
            turn_counts[turn_key] = turn_counts.get(turn_key, 0) + 1
        if file_key[1]:
            file_counts[file_key] = file_counts.get(file_key, 0) + 1
        if hit.source == "cross_session":
            cross_count += 1
    return tuple(selected), rejected


def blocked_by_tombstones(entry: ContextIndexEntry, truth_state: TruthState) -> Tuple[ContextIndexEntry, ...]:
    blocked: List[ContextIndexEntry] = []
    for tombstone in truth_state.tombstones:
        if not tombstone.should_block_positive_recall:
            continue
        if tombstone.replacement_message_id and entry.message_id == tombstone.replacement_message_id:
            continue
        strong_match = (
            (entry.message_id and entry.message_id in tombstone.affected_message_ids)
            or (entry.turn_id is not None and entry.turn_id in tombstone.affected_turn_ids)
            or (entry.tool_call_id and entry.tool_call_id in tombstone.affected_tool_ids)
        )
        path_match = paths_overlap(entry_paths(entry), tombstone.affected_paths)
        if not strong_match and not path_match:
            continue
        if path_match and not strong_match:
            if tombstone.timestamp and entry.source_timestamp and parse_timestamp(entry.source_timestamp) > parse_timestamp(tombstone.timestamp):
                continue
            if entry.kind == "user_request":
                continue
        tombstone_entry = truth_state.tombstone_entries.get(tombstone.tombstone_id)
        if tombstone_entry is not None:
            blocked.append(tombstone_entry)
    return tuple(blocked)


def confidence_floor(query: RecallQuery) -> float:
    if query.intent == "debugging":
        return 100.0
    if query.intent == "history_lookup":
        return 95.0
    if query.intent == "architecture":
        return 105.0
    if query.intent == "code_change":
        return 115.0
    return 120.0


def confidence_label(score: float) -> str:
    if score >= 260.0:
        return "high"
    if score >= 160.0:
        return "medium"
    return "low"


def why_this_hit(query: RecallQuery, match: MatchSignals) -> str:
    reasons: List[str] = []
    if match.active_file_match:
        reasons.append("matches the active file")
    elif match.direct_path_match:
        reasons.append("matches an explicit file target")
    elif match.working_set_match:
        reasons.append("matches the recent working set")
    if match.bug_match:
        reasons.append("matches the current failure/debug query")
    elif match.symbol_match:
        reasons.append("matches the referenced symbol")
    elif match.intent_match:
        reasons.append(f"supports the {query.intent.replace('_', ' ')} intent")
    return "; ".join(reasons) if reasons else "relevant to the current turn"


def why_outcome_hit(entry: ContextIndexEntry, query: RecallQuery) -> str:
    path = entry.primary_path or "this path"
    if query.intent == "debugging":
        return f"describes a prior outcome touching {path}; do not assume the reverted branch is still live"
    return f"describes prior historical state for {path}; treat it as provenance, not current truth"


def provenance_label(chat_file: str, source: str) -> str:
    return "current chat" if source == "current_chat" else f"prior chat: {chat_file}"


def intent_matches_entry(entry: ContextIndexEntry, query: RecallQuery) -> bool:
    tags = {tag.lower() for tag in entry.signal_tags}
    if query.intent == "debugging":
        return entry.is_error or bool(tags.intersection({"pytest", "failure", "error", "bug"}))
    if query.intent == "architecture":
        return bool(tags.intersection({"architecture", "plan", "decision"})) or entry.freshness == "stable_session_fact"
    if query.intent == "code_change":
        return bool(tags.intersection({"patch", "write", "edit", "fix"})) or bool(entry.primary_path)
    if query.intent == "history_lookup":
        return source_text(entry).startswith("checkpoint") or entry.freshness in {"stable_session_fact", "stable_until_file_changes"}
    return bool(entry.primary_path) or importance_rank(entry.importance) > 0


def stale_penalty(entry: ContextIndexEntry, truth_state: TruthState) -> float:
    penalty = 45.0 if entry.freshness == "revalidate_before_acting" else 0.0
    for path in entry_paths(entry):
        latest = truth_state.latest_entries_by_path.get(normalize_path(path))
        if latest is None or latest.entry_id == entry.entry_id or latest.message_id == entry.message_id:
            continue
        if is_newer(latest, entry):
            penalty += 55.0
            break
    return penalty


def low_signal(entry: ContextIndexEntry, match: MatchSignals) -> bool:
    if match.direct_path_match or match.active_file_match or match.working_set_match or match.symbol_match or match.bug_match:
        return False
    if entry.signal_tags and set(tag.lower() for tag in entry.signal_tags).intersection(_DIRECT_SIGNAL_TAGS):
        return False
    return len((entry.summary or entry.text or "").strip()) < 48


def content_terms(text: str) -> Tuple[str, ...]:
    parts = re.findall(r"[A-Za-z0-9_./:-]+", str(text or "").lower())
    return dedupe_strings(part for part in parts if len(part) >= 3 and part not in _STOPWORDS)


def text_contains_any(entry: ContextIndexEntry, terms: Sequence[str]) -> bool:
    if not terms:
        return False
    blob = " ".join([
        entry.summary.lower(),
        entry.text.lower(),
        entry.primary_path.lower(),
        " ".join(item.lower() for item in entry.signal_tags),
        " ".join(item.lower() for item in entry.symbol_hints),
    ])
    return any(str(term or "").lower() in blob for term in terms)


def entry_paths(entry: ContextIndexEntry) -> Tuple[str, ...]:
    values = list(entry.paths or ())
    if entry.primary_path:
        values.append(entry.primary_path)
    return dedupe_strings(values)


def paths_overlap(left: Sequence[str], right: Sequence[str]) -> bool:
    for candidate in left or ():
        for target in right or ():
            if path_matches(candidate, target):
                return True
    return False


def path_matches(candidate: str, target: str) -> bool:
    left = normalize_path(candidate)
    right = normalize_path(target)
    if not left or not right:
        return False
    return left == right or left.endswith("/" + right) or right.endswith("/" + left)


def normalize_path(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.lower()


def dedupe_strings(values: Iterable[Any]) -> Tuple[str, ...]:
    seen = set()
    ordered: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        normalized = text.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(text)
    return tuple(ordered)


def parse_timestamp(value: str) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def is_newer(left: ContextIndexEntry, right: ContextIndexEntry) -> bool:
    left_ts = parse_timestamp(left.source_timestamp)
    right_ts = parse_timestamp(right.source_timestamp)
    if left_ts != right_ts:
        return left_ts > right_ts
    return left.message_id > right.message_id


def source_text(entry: ContextIndexEntry) -> str:
    return (entry.summary or entry.text or "").strip().lower()
