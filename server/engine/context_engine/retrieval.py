from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from server.engine.context_engine.freshness import (
    FILE_OBSERVATION_KIND,
    FreshnessState,
    evaluate_freshness_for_paths,
    load_freshness_feature_flags,
)
from server.engine.context_engine.impact_graph import build_impact_report
from server.engine.context_engine.index_models import ContextIndexSearchHit, importance_rank
from server.engine.context_engine.mission_queries import select_active_mission_snapshot
from server.engine.context_engine.outcome_memory import is_outcome_entry, should_suppress_positive_failure_recall
from server.engine.context_engine.proof_queries import build_verification_state
from server.engine.context_engine.retrieval_models import (
    RecallQuery,
    RecallRejectedHit,
    RecallSelection,
    RecallSelectionHit,
    TruthState,
)
from server.engine.context_engine.retrieval_query import (
    build_recall_query,
    build_search_text,
    extract_visible_turn_ids,
    should_query_cross_session,
)
from server.engine.context_engine.retrieval_support import (
    TOMBSTONE_KINDS,
    apply_diversity_caps,
    blocked_by_tombstones,
    confidence_floor,
    confidence_label,
    entry_paths,
    load_truth_state,
    match_signals,
    normalize_path,
    path_matches,
    score_outcome_hit,
    score_positive_hit,
)
from server.engine.context_engine.search_runtime import get_search_runtime
from server.engine.context_engine.storage_paths import normalize_chat_file
from server.engine.token_counter import get_token_limit


def retrieve_relevant_context(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    model_name: str,
    query: RecallQuery,
    visible_turn_ids: Sequence[int] = (),
    history_tokens: int = 0,
    chats_dir: Optional[str] = None,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    last_system_prompt_tokens: int = 0,
) -> RecallSelection:
    normalized_chat = normalize_chat_file(chat_file)
    visible_turn_ids = tuple(sorted({int(value) for value in visible_turn_ids if isinstance(value, int)}))
    token_budget = choose_retrieval_budget(
        model_limit=get_token_limit(model_name),
        history_tokens=history_tokens,
        system_prompt_tokens=last_system_prompt_tokens,
    )
    runtime = get_search_runtime(project_root=project_root, relay_dir=relay_dir, project_id=project_id)
    freshness_flags = load_freshness_feature_flags(relay_dir)
    truth_cache: Dict[str, TruthState] = {}
    rejected: List[RecallRejectedHit] = []
    positive_candidates: List[RecallSelectionHit] = []
    outcome_candidates: Dict[str, RecallSelectionHit] = {}
    search_text = build_search_text(query)
    if search_text:
        current_hits = runtime.search(
            query=search_text,
            chat_file=normalized_chat,
            limit=24,
            include_blocked=True,
            chats_dir=chats_dir,
        )
    else:
        current_hits = ()
    _consume_hits(
        hits=current_hits,
        query=query,
        normalized_chat=normalized_chat,
        visible_turn_ids=visible_turn_ids,
        source="current_chat",
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
        truth_cache=truth_cache,
        positive_out=positive_candidates,
        outcome_out=outcome_candidates,
        rejected_out=rejected,
    )
    if search_text and should_query_cross_session(query, positive_candidates):
        workspace_hits = runtime.search(
            query=search_text,
            limit=40,
            include_blocked=True,
            chats_dir=chats_dir,
        )
        workspace_hits = tuple(hit for hit in workspace_hits if hit.entry.chat_file != normalized_chat)
        _consume_hits(
            hits=workspace_hits,
            query=query,
            normalized_chat=normalized_chat,
            visible_turn_ids=visible_turn_ids,
            source="cross_session",
            project_root=project_root,
            relay_dir=relay_dir,
            project_id=project_id,
            truth_cache=truth_cache,
            positive_out=positive_candidates,
            outcome_out=outcome_candidates,
            rejected_out=rejected,
        )
    freshness_states = _load_relevant_freshness_states(
        query=query,
        positive_hits=tuple(positive_candidates),
        outcome_hits=tuple(outcome_candidates.values()),
        project_root=project_root,
        relay_dir=relay_dir,
        normalized_chat=normalized_chat,
        project_id=project_id,
        session_id=session_id,
        staged_divergence_enabled=freshness_flags.staged_divergence_enabled,
    )
    positive_candidates, rejected = _apply_freshness_adjustments(
        hits=tuple(positive_candidates),
        query=query,
        freshness_states=freshness_states,
        rejected_hits=rejected,
    )
    positive_hits, rejected = apply_diversity_caps(positive_candidates, rejected)
    outcome_hits, rejected = apply_diversity_caps(tuple(outcome_candidates.values()), rejected, outcomes=True)
    freshness_warnings = _select_freshness_warnings(
        query=query,
        freshness_states=freshness_states,
        positive_hits=positive_hits,
        outcome_hits=outcome_hits,
    ) if freshness_flags.warnings_enabled else ()
    mission_snapshot = select_active_mission_snapshot(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        query=query,
        project_id=project_id,
    )
    impact_report = build_impact_report(project_root=project_root, query=query)
    verification_state = build_verification_state(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalized_chat,
        query=query,
        impact_report=impact_report,
        project_id=project_id,
    )
    return RecallSelection(
        query=query,
        positive_hits=positive_hits,
        outcome_hits=outcome_hits,
        freshness_warnings=freshness_warnings,
        rejected_hits=tuple(rejected),
        token_budget=token_budget,
        visible_turn_ids=visible_turn_ids,
        current_chat_hit_count=sum(1 for hit in positive_hits if hit.source == "current_chat"),
        cross_session_hit_count=sum(1 for hit in positive_hits if hit.source == "cross_session"),
        mission_snapshot=mission_snapshot,
        impact_report=impact_report,
        verification_state=verification_state,
    )


def choose_retrieval_budget(*, model_limit: int, history_tokens: int, system_prompt_tokens: int = 0) -> int:
    limit = max(0, int(model_limit or 0))
    history = max(0, int(history_tokens or 0))
    system_prompt = max(0, int(system_prompt_tokens or 0))
    if limit >= 200000:
        budget = 1200
    elif limit >= 128000:
        budget = 900
    elif limit >= 32000:
        budget = 500
    else:
        budget = 250
    if history > 0:
        budget = min(budget, max(120, int(history * 0.2)))
    if system_prompt > 6000:
        budget = max(120, budget // 2)
    return budget


def _consume_hits(
    *,
    hits: Sequence[ContextIndexSearchHit],
    query: RecallQuery,
    normalized_chat: str,
    visible_turn_ids: Sequence[int],
    source: str,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str],
    truth_cache: Dict[str, TruthState],
    positive_out: List[RecallSelectionHit],
    outcome_out: Dict[str, RecallSelectionHit],
    rejected_out: List[RecallRejectedHit],
) -> None:
    for hit in hits:
        entry = hit.entry
        if source == "current_chat" and entry.chat_file == normalized_chat and entry.turn_id in visible_turn_ids:
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "visible_turn", source, hit.score))
            continue
        if entry.kind == FILE_OBSERVATION_KIND:
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "observation_row", source, hit.score))
            continue
        if entry.kind in TOMBSTONE_KINDS or is_outcome_entry(entry):
            outcome_hit = score_outcome_hit(entry=entry, raw_score=hit.score, query=query, source=source, boost=0.0)
            if outcome_hit is not None:
                outcome_out[outcome_hit.entry_id] = outcome_hit
            else:
                rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "low_confidence_outcome", source, hit.score))
            continue
        truth_state = truth_cache.get(entry.chat_file)
        if truth_state is None:
            truth_state = load_truth_state(
                project_root=project_root,
                relay_dir=relay_dir,
                chat_file=entry.chat_file,
                project_id=project_id,
            )
            truth_cache[entry.chat_file] = truth_state
        if should_suppress_positive_failure_recall(entry):
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "failure_promoted_to_outcome", source, hit.score))
            continue
        match = match_signals(entry, query)
        if importance_rank(entry.importance) <= 0 and not (match.direct_path_match or match.active_file_match or match.bug_match or match.intent_match):
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "low_importance", source, hit.score))
            continue
        blocked_entries = blocked_by_tombstones(entry, truth_state)
        if blocked_entries:
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "blocked_by_tombstone", source, hit.score))
            for tombstone_entry in blocked_entries:
                outcome_hit = score_outcome_hit(entry=tombstone_entry, raw_score=hit.score, query=query, source=source, boost=90.0)
                if outcome_hit is not None:
                    outcome_out[outcome_hit.entry_id] = outcome_hit
            continue
        scored = score_positive_hit(entry=entry, raw_score=hit.score, query=query, truth_state=truth_state, source=source)
        if scored is None:
            rejected_out.append(RecallRejectedHit(entry.entry_id, entry.message_id, entry.chat_file, "low_confidence", source, hit.score))
            continue
        positive_out.append(scored)


def _load_relevant_freshness_states(
    *,
    query: RecallQuery,
    positive_hits: Sequence[RecallSelectionHit],
    outcome_hits: Sequence[RecallSelectionHit],
    project_root: str,
    relay_dir: str,
    normalized_chat: str,
    project_id: Optional[str],
    session_id: Optional[str],
    staged_divergence_enabled: bool,
) -> Dict[str, FreshnessState]:
    candidate_paths = _candidate_paths(query=query, positive_hits=positive_hits, outcome_hits=outcome_hits)
    if not candidate_paths:
        return {}
    states = evaluate_freshness_for_paths(
        project_root=project_root,
        relay_dir=relay_dir,
        paths=candidate_paths,
        session_id=session_id,
        project_id=project_id,
        chat_file=normalized_chat,
        staged_divergence_enabled=staged_divergence_enabled,
    )
    return {normalize_path(path): state for path, state in states.items()}


def _apply_freshness_adjustments(
    *,
    hits: Sequence[RecallSelectionHit],
    query: RecallQuery,
    freshness_states: Dict[str, FreshnessState],
    rejected_hits: Sequence[RecallRejectedHit],
) -> Tuple[Tuple[RecallSelectionHit, ...], List[RecallRejectedHit]]:
    adjusted: List[RecallSelectionHit] = []
    rejected = list(rejected_hits)
    floor = confidence_floor(query)
    for hit in hits:
        state, penalty = _strongest_freshness_state(hit=hit, query=query, freshness_states=freshness_states)
        if state is None or state.status == "fresh":
            adjusted.append(hit)
            continue
        if state.status == "missing":
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, "freshness_missing", hit.source, hit.score))
            continue
        score = float(hit.score) - penalty
        if score < floor:
            rejected.append(RecallRejectedHit(hit.entry_id, hit.message_id, hit.chat_file, f"freshness_{state.status}", hit.source, score))
            continue
        adjusted.append(
            RecallSelectionHit(
                entry=hit.entry,
                score=score,
                confidence=confidence_label(score),
                source=hit.source,
                provenance_label=hit.provenance_label,
                why=_augment_why(hit.why, state),
            )
        )
    return tuple(adjusted), rejected


def _select_freshness_warnings(
    *,
    query: RecallQuery,
    freshness_states: Dict[str, FreshnessState],
    positive_hits: Sequence[RecallSelectionHit],
    outcome_hits: Sequence[RecallSelectionHit],
) -> Tuple[FreshnessState, ...]:
    relevant = {
        normalize_path(path)
        for path in _candidate_paths(query=query, positive_hits=positive_hits, outcome_hits=outcome_hits)
        if path
    }
    warnings = [
        state
        for key, state in freshness_states.items()
        if key in relevant and state.status != "fresh"
    ]
    warnings.sort(key=lambda item: (_warning_priority(query, item.path, item.status), item.path))
    return tuple(warnings)


def _candidate_paths(
    *,
    query: RecallQuery,
    positive_hits: Sequence[RecallSelectionHit],
    outcome_hits: Sequence[RecallSelectionHit],
) -> Tuple[str, ...]:
    ordered: List[str] = []
    seen = set()
    for candidate in list(query.explicit_paths) + [query.active_file] + list(query.working_set_paths):
        key = normalize_path(candidate)
        if key and key not in seen:
            seen.add(key)
            ordered.append(candidate)
    for hit in list(positive_hits) + list(outcome_hits):
        for path in entry_paths(hit.entry):
            key = normalize_path(path)
            if key and key not in seen:
                seen.add(key)
                ordered.append(path)
    return tuple(ordered)


def _strongest_freshness_state(
    *,
    hit: RecallSelectionHit,
    query: RecallQuery,
    freshness_states: Dict[str, FreshnessState],
) -> Tuple[Optional[FreshnessState], float]:
    best_state: Optional[FreshnessState] = None
    best_penalty = 0.0
    for path in entry_paths(hit.entry):
        state = freshness_states.get(normalize_path(path))
        if state is None or state.status == "fresh":
            continue
        penalty = _freshness_penalty(query=query, state=state)
        if best_state is None or penalty > best_penalty:
            best_state = state
            best_penalty = penalty
    return best_state, best_penalty


def _freshness_penalty(*, query: RecallQuery, state: FreshnessState) -> float:
    active_or_explicit = _path_is_active_or_explicit(query, state.path)
    working_set = any(path_matches(state.path, candidate) for candidate in query.working_set_paths)
    if state.status == "stale":
        if active_or_explicit:
            return 240.0
        if working_set:
            return 170.0
        return 120.0
    if state.status == "staged_divergent":
        if active_or_explicit:
            return 210.0
        if working_set:
            return 150.0
        return 100.0
    if state.status == "missing":
        return 999.0
    return 0.0


def _warning_priority(query: RecallQuery, path: str, status: str) -> Tuple[int, int, str]:
    severity = {"missing": 0, "staged_divergent": 1, "stale": 2}.get(status, 3)
    if _path_is_active_or_explicit(query, path):
        scope = 0
    elif any(path_matches(path, candidate) for candidate in query.working_set_paths):
        scope = 1
    else:
        scope = 2
    return severity, scope, normalize_path(path)


def _path_is_active_or_explicit(query: RecallQuery, path: str) -> bool:
    if query.active_file and path_matches(path, query.active_file):
        return True
    return any(path_matches(path, candidate) for candidate in query.explicit_paths)


def _augment_why(why: str, state: FreshnessState) -> str:
    if not why:
        return f"freshness={state.status}; {state.reason}"
    return f"{why}; freshness={state.status}; {state.reason}"


__all__ = [
    "RecallQuery",
    "RecallRejectedHit",
    "RecallSelection",
    "RecallSelectionHit",
    "build_recall_query",
    "choose_retrieval_budget",
    "extract_visible_turn_ids",
    "retrieve_relevant_context",
]
