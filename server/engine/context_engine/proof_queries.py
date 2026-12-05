from __future__ import annotations

from typing import Optional

from server.engine.context_engine.impact_graph import ImpactReport
from server.engine.context_engine.index_store import fetch_entries
from server.engine.context_engine.proof_ledger import VerificationState, should_analyze_verification
from server.engine.context_engine.proof_query_scope import (
    collect_claims,
    group_entries_by_message,
    scope_turn,
    select_anchor_paths,
    select_anchor_symbols,
    select_verification_targets,
    sort_entries,
)
from server.engine.context_engine.proof_query_validation import (
    build_gaps,
    collect_candidate_records,
    latest_records,
    partition_records,
)
from server.engine.context_engine.retrieval_models import RecallQuery
from server.engine.context_engine.storage_paths import normalize_chat_file


def build_verification_state(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    query: RecallQuery,
    impact_report: Optional[ImpactReport] = None,
    project_id: Optional[str] = None,
) -> Optional[VerificationState]:
    if not should_analyze_verification(query=query, impact_report=impact_report):
        return None
    entries = fetch_entries(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=normalize_chat_file(chat_file),
        project_id=project_id,
        include_blocked=True,
    )
    if not entries:
        return None
    ordered_entries = sort_entries(entries)
    grouped_entries = group_entries_by_message(ordered_entries)
    anchor_paths = select_anchor_paths(query=query, impact_report=impact_report)
    anchor_symbols = select_anchor_symbols(query=query, impact_report=impact_report)
    verification_targets = select_verification_targets(query=query, impact_report=impact_report)
    claims = collect_claims(
        entries=ordered_entries,
        grouped_entries=grouped_entries,
        anchor_paths=anchor_paths,
        anchor_symbols=anchor_symbols,
    )
    verification_floor_turn = scope_turn(entries=ordered_entries, anchor_paths=anchor_paths, claims=claims)
    records = collect_candidate_records(
        entries=ordered_entries,
        anchor_paths=anchor_paths,
        anchor_symbols=anchor_symbols,
        verification_targets=verification_targets,
        claims=claims,
        scope_turn=verification_floor_turn,
    )
    records = latest_records(records)
    valid_records, invalidated_records = partition_records(
        records=records,
        entries=ordered_entries,
        project_root=project_root,
    )
    gaps = build_gaps(
        claims=claims,
        valid_records=valid_records,
        invalidated_records=invalidated_records,
        verification_targets=verification_targets,
    )
    if not claims and not valid_records and not invalidated_records and not gaps:
        return None
    return VerificationState(
        anchor_paths=anchor_paths,
        claims=tuple(claims),
        verified_records=tuple(valid_records),
        invalidated_records=tuple(invalidated_records),
        gaps=tuple(gaps),
    )


__all__ = ["build_verification_state"]
