from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from server.engine.context_engine.freshness import FILE_OBSERVATION_KIND
from server.engine.context_engine.freshness_sources import read_disk_snapshot
from server.engine.context_engine.index_models import ContextIndexEntry
from server.engine.context_engine.proof_ledger import (
    ProofClaim,
    ProofGap,
    ProofRecord,
    extract_targeted_test_paths,
    is_successful_change_entry,
    is_successful_read_entry,
    is_successful_terminal_validation_entry,
    observed_hash_for_entry,
    terminal_validation_kind,
)
from server.engine.context_engine.retrieval_support import dedupe_strings, entry_paths, normalize_path, path_matches, paths_overlap, text_contains_any

_TOMBSTONE_SUFFIX = "_tombstone"


def collect_candidate_records(
    *,
    entries: Sequence[ContextIndexEntry],
    anchor_paths: Sequence[str],
    anchor_symbols: Sequence[str],
    verification_targets: Sequence[str],
    claims: Sequence[ProofClaim],
    scope_turn: int,
) -> List[ProofRecord]:
    records: List[ProofRecord] = []
    for entry in entries:
        if is_successful_terminal_validation_entry(entry):
            if _terminal_entry_relevant(
                entry=entry,
                anchor_paths=anchor_paths,
                anchor_symbols=anchor_symbols,
                verification_targets=verification_targets,
            ):
                records.append(
                    _build_terminal_record(
                        entry=entry,
                        entries=entries,
                        anchor_paths=anchor_paths,
                        anchor_symbols=anchor_symbols,
                        claims=claims,
                        scope_turn=scope_turn,
                    )
                )
            continue
        if is_successful_read_entry(entry):
            if _read_entry_relevant(entry=entry, anchor_paths=anchor_paths):
                record = _build_read_record(entry=entry, entries=entries, anchor_symbols=anchor_symbols)
                if record is not None:
                    records.append(record)
    return records



def latest_records(records: Sequence[ProofRecord]) -> List[ProofRecord]:
    by_key: Dict[Tuple[str, Tuple[str, ...], str], ProofRecord] = {}
    for record in records:
        key = (
            record.proof_kind,
            tuple(sorted(normalize_path(path) for path in record.paths)),
            str(record.scope_value or "").lower(),
        )
        existing = by_key.get(key)
        if existing is None or int(record.verified_turn_id or 0) >= int(existing.verified_turn_id or 0):
            by_key[key] = record
    return list(by_key.values())



def partition_records(
    *,
    records: Sequence[ProofRecord],
    entries: Sequence[ContextIndexEntry],
    project_root: str,
) -> Tuple[List[ProofRecord], List[ProofRecord]]:
    valid: List[ProofRecord] = []
    invalidated: List[ProofRecord] = []
    tombstones = [entry for entry in entries if entry.kind.endswith(_TOMBSTONE_SUFFIX)]
    for record in records:
        resolved = _apply_invalidation(record=record, tombstones=tombstones, project_root=project_root)
        if resolved.status == "invalidated":
            invalidated.append(resolved)
        else:
            valid.append(resolved)
    valid.sort(key=lambda item: (int(item.verified_turn_id or 0), item.scope_value), reverse=True)
    invalidated.sort(key=lambda item: (int(item.verified_turn_id or 0), item.scope_value), reverse=True)
    return valid, invalidated



def build_gaps(
    *,
    claims: Sequence[ProofClaim],
    valid_records: Sequence[ProofRecord],
    invalidated_records: Sequence[ProofRecord],
    verification_targets: Sequence[str],
) -> List[ProofGap]:
    gaps: List[ProofGap] = []
    for record in invalidated_records:
        scope_value = "; ".join(record.paths) or record.scope_value or "validated scope"
        gaps.append(
            ProofGap(
                gap_id=_stable_id("gap", "stale_proof", record.proof_id, scope_value, record.invalidated_by),
                gap_kind="stale_proof",
                scope_value=scope_value,
                reason=f"Earlier proof is no longer trustworthy ({record.invalidated_by}).",
                priority="high",
            )
        )
    for claim in claims:
        if _claim_has_valid_proof(claim=claim, valid_records=valid_records):
            continue
        scope_value = "; ".join(claim.paths) or claim.summary
        gaps.append(
            ProofGap(
                gap_id=_stable_id("gap", "assumed_unverified", claim.claim_id, scope_value),
                gap_kind="assumed_unverified",
                scope_value=scope_value,
                reason="Assistant claimed work here, but no matching terminal proof currently verifies it.",
                priority="high",
            )
        )
    for target in verification_targets:
        if _target_has_valid_test(target=target, valid_records=valid_records):
            continue
        gaps.append(
            ProofGap(
                gap_id=_stable_id("gap", "impacted_unverified", target),
                gap_kind="impacted_unverified",
                scope_value=target,
                reason="Impact analysis identified this test as likely relevant, but no passing proof covers it yet.",
                priority="medium",
            )
        )
    gaps.sort(key=lambda item: (_gap_priority(item.priority), item.scope_value))
    return _dedupe_gaps(gaps)



def _terminal_entry_relevant(
    *,
    entry: ContextIndexEntry,
    anchor_paths: Sequence[str],
    anchor_symbols: Sequence[str],
    verification_targets: Sequence[str],
) -> bool:
    targeted_tests = extract_targeted_test_paths(entry)
    if verification_targets and targeted_tests:
        return paths_overlap(targeted_tests, verification_targets)
    if verification_targets and _entry_mentions(entry, verification_targets):
        return True
    if anchor_paths and (_entry_mentions(entry, anchor_paths) or paths_overlap(entry_paths(entry), anchor_paths)):
        return True
    if anchor_symbols and _entry_mentions(entry, anchor_symbols):
        return True
    return bool(anchor_paths or anchor_symbols)



def _read_entry_relevant(*, entry: ContextIndexEntry, anchor_paths: Sequence[str]) -> bool:
    if not anchor_paths:
        return False
    return paths_overlap(entry_paths(entry), anchor_paths)



def _entry_mentions(entry: ContextIndexEntry, values: Sequence[str]) -> bool:
    if not values:
        return False
    if text_contains_any(entry, values):
        return True
    blob = " ".join(
        [
            str(entry.summary or ""),
            str(entry.text or ""),
            str(entry.state if isinstance(entry.state, dict) else ""),
        ]
    ).lower()
    return any(str(value or "").lower() in blob for value in values)



def _build_terminal_record(
    *,
    entry: ContextIndexEntry,
    entries: Sequence[ContextIndexEntry],
    anchor_paths: Sequence[str],
    anchor_symbols: Sequence[str],
    claims: Sequence[ProofClaim],
    scope_turn: int,
) -> ProofRecord:
    proof_paths = _proof_paths_for_validation(
        entries=entries,
        anchor_paths=anchor_paths,
        claims=claims,
        validation_turn=int(entry.turn_id or 0),
        scope_turn=scope_turn,
    )
    targeted_tests = extract_targeted_test_paths(entry)
    snapshot_hashes = tuple(
        f"{path}={snapshot_hash}"
        for path in proof_paths
        for snapshot_hash in [_snapshot_hash_for_path(entries=entries, path=path, max_turn=int(entry.turn_id or 0))]
        if snapshot_hash
    )
    proof_kind = terminal_validation_kind(entry)
    scope_kind = "test_suite" if proof_kind == "test_pass" else "working_set"
    scope_value = "; ".join(targeted_tests) or "; ".join(proof_paths) or "session validation"
    summary = _validation_summary(proof_kind=proof_kind, proof_paths=proof_paths, targeted_tests=targeted_tests)
    return ProofRecord(
        proof_id=_stable_id("proof", entry.entry_id, proof_kind, scope_value, *proof_paths),
        proof_kind=proof_kind,
        scope_kind=scope_kind,
        scope_value=scope_value,
        paths=proof_paths,
        symbols=_record_symbols(claims=claims, anchor_symbols=anchor_symbols, proof_paths=proof_paths, max_turn=int(entry.turn_id or 0)),
        evidence_entry_ids=(entry.entry_id,),
        snapshot_hashes=snapshot_hashes,
        verified_turn_id=entry.turn_id,
        status="valid",
        summary=summary,
        timestamp=entry.source_timestamp,
    )



def _build_read_record(
    *,
    entry: ContextIndexEntry,
    entries: Sequence[ContextIndexEntry],
    anchor_symbols: Sequence[str],
) -> Optional[ProofRecord]:
    proof_paths = entry_paths(entry)
    if not proof_paths:
        return None
    snapshot_hashes = tuple(
        f"{path}={snapshot_hash}"
        for path in proof_paths
        for snapshot_hash in [_snapshot_hash_for_path(entries=entries, path=path, max_turn=int(entry.turn_id or 0))]
        if snapshot_hash
    )
    return ProofRecord(
        proof_id=_stable_id("proof", entry.entry_id, "read_verified", *proof_paths),
        proof_kind="read_verified",
        scope_kind="file",
        scope_value=proof_paths[0],
        paths=proof_paths,
        symbols=dedupe_strings(list(anchor_symbols) + list(entry.symbol_hints)),
        evidence_entry_ids=(entry.entry_id,),
        snapshot_hashes=snapshot_hashes,
        verified_turn_id=entry.turn_id,
        status="valid",
        summary=f"Read-back verification covered {proof_paths[0]}",
        timestamp=entry.source_timestamp,
    )



def _proof_paths_for_validation(
    *,
    entries: Sequence[ContextIndexEntry],
    anchor_paths: Sequence[str],
    claims: Sequence[ProofClaim],
    validation_turn: int,
    scope_turn: int,
) -> Tuple[str, ...]:
    changed_paths: List[str] = []
    for path in anchor_paths:
        latest_change = _latest_change_for_path(entries=entries, path=path, max_turn=validation_turn)
        if latest_change is None:
            continue
        if int(latest_change.turn_id or 0) < scope_turn:
            continue
        changed_paths.append(path)
    if changed_paths:
        return dedupe_strings(changed_paths)
    claim_paths = [
        path
        for claim in claims
        if int(claim.source_turn_id or 0) <= validation_turn
        for path in claim.paths
        if not anchor_paths or any(path_matches(path, candidate) for candidate in anchor_paths)
    ]
    if claim_paths:
        return dedupe_strings(claim_paths)
    return dedupe_strings(anchor_paths[:1])



def _latest_change_for_path(
    *,
    entries: Sequence[ContextIndexEntry],
    path: str,
    max_turn: int,
) -> Optional[ContextIndexEntry]:
    for entry in reversed(entries):
        if int(entry.turn_id or 0) > max_turn:
            continue
        if not is_successful_change_entry(entry):
            continue
        if any(path_matches(path, candidate) for candidate in entry_paths(entry)):
            return entry
    return None



def _record_symbols(
    *,
    claims: Sequence[ProofClaim],
    anchor_symbols: Sequence[str],
    proof_paths: Sequence[str],
    max_turn: int,
) -> Tuple[str, ...]:
    values: List[str] = list(anchor_symbols)
    for claim in claims:
        if int(claim.source_turn_id or 0) > max_turn:
            continue
        if proof_paths and claim.paths and not paths_overlap(claim.paths, proof_paths):
            continue
        values.extend(claim.symbols)
    return dedupe_strings(values)



def _snapshot_hash_for_path(
    *,
    entries: Sequence[ContextIndexEntry],
    path: str,
    max_turn: int,
) -> str:
    for entry in reversed(entries):
        if int(entry.turn_id or 0) > max_turn:
            continue
        if not any(path_matches(path, candidate) for candidate in entry_paths(entry)):
            continue
        if entry.kind == FILE_OBSERVATION_KIND or is_successful_change_entry(entry) or is_successful_read_entry(entry):
            snapshot_hash = observed_hash_for_entry(entry)
            if snapshot_hash:
                return snapshot_hash
    return ""



def _validation_summary(*, proof_kind: str, proof_paths: Sequence[str], targeted_tests: Sequence[str]) -> str:
    if proof_kind == "test_pass":
        tests_label = "; ".join(targeted_tests) or "targeted tests"
        paths_label = "; ".join(proof_paths) or "changed scope"
        return f"Targeted tests passed for {paths_label}: {tests_label}"
    if proof_kind == "lint_pass":
        return f"Lint passed after changes to {'; '.join(proof_paths) or 'the active scope'}"
    if proof_kind == "build_pass":
        return f"Build passed after changes to {'; '.join(proof_paths) or 'the active scope'}"
    return f"Validation succeeded for {'; '.join(proof_paths) or 'the active scope'}"



def _apply_invalidation(
    *,
    record: ProofRecord,
    tombstones: Sequence[ContextIndexEntry],
    project_root: str,
) -> ProofRecord:
    verified_turn = int(record.verified_turn_id or 0)
    for tombstone in tombstones:
        if int(tombstone.turn_id or 0) <= verified_turn:
            continue
        if record.paths and paths_overlap(entry_paths(tombstone), record.paths):
            return replace(record, status="invalidated", invalidated_by=f"tombstone:{tombstone.entry_id}")
    snapshot_map = _snapshot_map(record.snapshot_hashes)
    for path, expected_hash in snapshot_map.items():
        current_hash = read_disk_snapshot(project_root=project_root, path=path).content_hash
        if current_hash != expected_hash:
            return replace(record, status="invalidated", invalidated_by=f"path_changed:{path}")
    return record



def _snapshot_map(snapshot_hashes: Sequence[str]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for item in snapshot_hashes:
        path, _, content_hash = str(item or "").partition("=")
        if path and content_hash:
            mapping[path] = content_hash
    return mapping



def _claim_has_valid_proof(*, claim: ProofClaim, valid_records: Sequence[ProofRecord]) -> bool:
    claim_turn = int(claim.source_turn_id or 0)
    for record in valid_records:
        if int(record.verified_turn_id or 0) < claim_turn:
            continue
        if claim.paths and record.paths and paths_overlap(claim.paths, record.paths):
            return True
        if claim.symbols and set(normalize_path(value) for value in claim.symbols).intersection(normalize_path(value) for value in record.symbols):
            return True
        if not claim.paths and not claim.symbols:
            return True
    return False



def _target_has_valid_test(*, target: str, valid_records: Sequence[ProofRecord]) -> bool:
    for record in valid_records:
        if record.proof_kind != "test_pass":
            continue
        for candidate in _scope_targets(record.scope_value):
            if path_matches(candidate, target):
                return True
    return False



def _scope_targets(scope_value: str) -> Tuple[str, ...]:
    return dedupe_strings(part.strip() for part in str(scope_value or "").split(";") if part.strip())



def _dedupe_gaps(gaps: Iterable[ProofGap]) -> List[ProofGap]:
    seen = set()
    ordered: List[ProofGap] = []
    for gap in gaps:
        if gap.gap_id in seen:
            continue
        seen.add(gap.gap_id)
        ordered.append(gap)
    return ordered



def _gap_priority(priority: str) -> int:
    return {"high": 0, "medium": 1, "low": 2}.get(str(priority or "").lower(), 3)



def _stable_id(prefix: str, *values: str) -> str:
    payload = "|".join(str(value or "").strip() for value in values if str(value or "").strip())
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


__all__ = [
    "build_gaps",
    "collect_candidate_records",
    "latest_records",
    "partition_records",
]
