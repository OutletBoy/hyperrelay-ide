from __future__ import annotations

from collections import defaultdict
from typing import DefaultDict, List, Optional, Sequence, Tuple

from server.engine.context_engine.impact_graph import ImpactReport
from server.engine.context_engine.index_models import ContextIndexEntry
from server.engine.context_engine.proof_ledger import ProofClaim, extract_proof_claims, is_successful_change_entry
from server.engine.context_engine.retrieval_models import RecallQuery
from server.engine.context_engine.retrieval_support import dedupe_strings, entry_paths, normalize_path, paths_overlap


def sort_entries(entries: Sequence[ContextIndexEntry]) -> Tuple[ContextIndexEntry, ...]:
    return tuple(
        sorted(
            entries,
            key=lambda entry: (
                int(entry.turn_id or 0),
                str(entry.source_timestamp or ""),
                str(entry.message_id or ""),
                int(entry.ordinal or 0),
                str(entry.entry_id or ""),
            ),
        )
    )



def group_entries_by_message(entries: Sequence[ContextIndexEntry]) -> DefaultDict[str, List[ContextIndexEntry]]:
    grouped: DefaultDict[str, List[ContextIndexEntry]] = defaultdict(list)
    for entry in entries:
        grouped[str(entry.message_id or "")].append(entry)
    return grouped



def select_anchor_paths(*, query: RecallQuery, impact_report: Optional[ImpactReport]) -> Tuple[str, ...]:
    values: List[str] = list(query.explicit_paths)
    if query.active_file:
        values.append(query.active_file)
    if impact_report is not None:
        values.append(impact_report.anchor_path)
        values.extend(impact_report.impacted_files)
    if not values:
        values.extend(path for path in query.working_set_paths if not is_test_path(path))
    return dedupe_strings(value for value in values if str(value or "").strip())



def select_anchor_symbols(*, query: RecallQuery, impact_report: Optional[ImpactReport]) -> Tuple[str, ...]:
    values: List[str] = list(query.symbol_terms)
    if impact_report is not None:
        if impact_report.anchor_symbol:
            values.append(impact_report.anchor_symbol)
        values.extend(impact_report.impacted_symbols)
    return dedupe_strings(values)



def select_verification_targets(*, query: RecallQuery, impact_report: Optional[ImpactReport]) -> Tuple[str, ...]:
    values: List[str] = []
    if impact_report is not None:
        values.extend(impact_report.impacted_tests)
    if not values:
        values.extend(path for path in query.working_set_paths if is_test_path(path))
    if not values:
        values.extend(path for path in query.explicit_paths if is_test_path(path))
    return dedupe_strings(values)



def collect_claims(
    *,
    entries: Sequence[ContextIndexEntry],
    grouped_entries: DefaultDict[str, List[ContextIndexEntry]],
    anchor_paths: Sequence[str],
    anchor_symbols: Sequence[str],
) -> List[ProofClaim]:
    claims: List[ProofClaim] = []
    for entry in entries:
        if entry.kind != "assistant_note":
            continue
        siblings = grouped_entries.get(str(entry.message_id or ""), [])
        fallback_paths = _claim_fallback_paths(entry=entry, siblings=siblings, anchor_paths=anchor_paths)
        fallback_symbols = _claim_fallback_symbols(siblings=siblings, anchor_symbols=anchor_symbols)
        extracted = extract_proof_claims(
            entry.text or entry.summary,
            primary_path=entry.primary_path,
            paths=fallback_paths,
            symbols=fallback_symbols,
            source_entry_id=entry.entry_id,
            source_turn_id=entry.turn_id,
            timestamp=entry.source_timestamp,
        )
        for claim in extracted:
            if _claim_relevant(claim=claim, anchor_paths=anchor_paths, anchor_symbols=anchor_symbols):
                claims.append(claim)
    return _dedupe_claims(claims)



def scope_turn(*, entries: Sequence[ContextIndexEntry], anchor_paths: Sequence[str], claims: Sequence[ProofClaim]) -> int:
    change_turns = [
        int(entry.turn_id or 0)
        for entry in entries
        if is_successful_change_entry(entry) and (not anchor_paths or paths_overlap(entry_paths(entry), anchor_paths))
    ]
    claim_turns = [int(claim.source_turn_id or 0) for claim in claims]
    return max(change_turns + claim_turns + [0])



def is_test_path(path: str) -> bool:
    normalized = normalize_path(path)
    return normalized.startswith("tests/") or "/tests/" in normalized or normalized.startswith("test_")



def _claim_fallback_paths(
    *,
    entry: ContextIndexEntry,
    siblings: Sequence[ContextIndexEntry],
    anchor_paths: Sequence[str],
) -> Tuple[str, ...]:
    values: List[str] = []
    if entry.primary_path:
        values.append(entry.primary_path)
    values.extend(entry.paths)
    for sibling in siblings:
        if not is_successful_change_entry(sibling):
            continue
        values.extend(entry_paths(sibling))
    if not values:
        values.extend(anchor_paths)
    return dedupe_strings(values)



def _claim_fallback_symbols(*, siblings: Sequence[ContextIndexEntry], anchor_symbols: Sequence[str]) -> Tuple[str, ...]:
    values: List[str] = list(anchor_symbols)
    for sibling in siblings:
        values.extend(sibling.symbol_hints)
    return dedupe_strings(values)



def _claim_relevant(*, claim: ProofClaim, anchor_paths: Sequence[str], anchor_symbols: Sequence[str]) -> bool:
    if claim.paths and anchor_paths and paths_overlap(claim.paths, anchor_paths):
        return True
    if claim.symbols and set(normalize_path(value) for value in claim.symbols).intersection(normalize_path(value) for value in anchor_symbols):
        return True
    if not claim.paths and not claim.symbols:
        return True
    return False



def _dedupe_claims(claims: Sequence[ProofClaim]) -> List[ProofClaim]:
    seen = set()
    ordered: List[ProofClaim] = []
    for claim in claims:
        if claim.claim_id in seen:
            continue
        seen.add(claim.claim_id)
        ordered.append(claim)
    return ordered


__all__ = [
    "collect_claims",
    "group_entries_by_message",
    "is_test_path",
    "scope_turn",
    "select_anchor_paths",
    "select_anchor_symbols",
    "select_verification_targets",
    "sort_entries",
]
