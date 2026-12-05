from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, List, Mapping, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry
from server.engine.context_engine.retrieval_support import dedupe_strings

if TYPE_CHECKING:
    from server.engine.context_engine.impact_graph import ImpactReport
    from server.engine.context_engine.retrieval_models import RecallQuery

_FILE_RE = re.compile(r"(?<![\w/\\])(?:@)?([A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+)")
_SYMBOL_RE = re.compile(r"(?:`([^`]+)`|\b([A-Za-z_][A-Za-z0-9_]{2,})\b)")
_TEST_TARGET_RE = re.compile(r"((?:tests?|test)[/\\][A-Za-z0-9_./\\-]+\.py(?:[:]{2}test_[A-Za-z0-9_]+)?)", re.IGNORECASE)
_FIX_CLAIM_RE = re.compile(
    r"\b(?:i|we)\s+(?:fixed|updated|patched|implemented|added|wired|completed|refactored|changed|resolved)\b",
    re.IGNORECASE,
)
_ASSUMPTION_RE = re.compile(
    r"\b(?:this|it|that)\s+(?:should\s+(?:work|fix|resolve|be\s+(?:fixed|safe|done|working|good))|is\s+(?:fixed|safe|done|working))\b",
    re.IGNORECASE,
)
_VERIFICATION_CLAIM_RE = re.compile(
    r"\b(?:verified|tested|tests?\s+(?:passed|pass|succeeded)|lint\s+passed|build\s+passed|ready\s+to\s+ship)\b",
    re.IGNORECASE,
)
_VERIFICATION_KEYWORDS = (
    "fixed",
    "verify",
    "verified",
    "safe",
    "done",
    "complete",
    "tested",
    "pass",
    "passed",
    "regression",
    "unverified",
)
_CHANGE_OPS = {"write", "patch", "create", "append", "delete"}
_VALIDATION_COMMAND_TYPES = {"test", "lint", "build"}


@dataclass(frozen=True)
class ProofClaim:
    claim_id: str
    claim_kind: str
    summary: str
    paths: Tuple[str, ...]
    symbols: Tuple[str, ...]
    source_entry_id: str = ""
    source_turn_id: Optional[int] = None
    status: str = "assumed"
    timestamp: str = ""


@dataclass(frozen=True)
class ProofRecord:
    proof_id: str
    proof_kind: str
    scope_kind: str
    scope_value: str
    paths: Tuple[str, ...]
    symbols: Tuple[str, ...]
    evidence_entry_ids: Tuple[str, ...]
    snapshot_hashes: Tuple[str, ...]
    verified_turn_id: Optional[int]
    status: str
    invalidated_by: str = ""
    summary: str = ""
    timestamp: str = ""


@dataclass(frozen=True)
class ProofGap:
    gap_id: str
    gap_kind: str
    scope_value: str
    reason: str
    priority: str


@dataclass(frozen=True)
class VerificationState:
    anchor_paths: Tuple[str, ...]
    claims: Tuple[ProofClaim, ...]
    verified_records: Tuple[ProofRecord, ...]
    invalidated_records: Tuple[ProofRecord, ...]
    gaps: Tuple[ProofGap, ...]


def should_analyze_verification(*, query: "RecallQuery", impact_report: Optional["ImpactReport"] = None) -> bool:
    if impact_report is not None:
        return True
    if query.intent in {"code_change", "debugging"}:
        return True
    normalized = str(query.normalized_text or "")
    return any(term in normalized for term in _VERIFICATION_KEYWORDS)


def extract_proof_claims(
    text: str,
    *,
    primary_path: str = "",
    paths: Sequence[str] = (),
    symbols: Sequence[str] = (),
    source_entry_id: str = "",
    source_turn_id: Optional[int] = None,
    timestamp: str = "",
) -> Tuple[ProofClaim, ...]:
    clean_text = str(text or "").strip()
    if not clean_text:
        return ()
    base_paths = dedupe_strings(list(paths) + ([primary_path] if primary_path else []))
    base_symbols = dedupe_strings(symbols)
    claims: List[ProofClaim] = []
    for sentence in _split_sentences(clean_text):
        if not _looks_like_claim(sentence):
            continue
        claim_paths = _extract_paths(sentence)
        if not claim_paths:
            claim_paths = base_paths
        claim_symbols = _extract_symbols(sentence)
        if not claim_symbols:
            claim_symbols = base_symbols
        claim_kind = _claim_kind(sentence)
        claims.append(
            ProofClaim(
                claim_id=_stable_id(
                    "claim",
                    sentence,
                    claim_kind,
                    source_entry_id,
                    str(source_turn_id or ""),
                    timestamp,
                    *claim_paths,
                    *claim_symbols,
                ),
                claim_kind=claim_kind,
                summary=sentence,
                paths=claim_paths,
                symbols=claim_symbols,
                source_entry_id=source_entry_id,
                source_turn_id=source_turn_id,
                status="assumed",
                timestamp=timestamp,
            )
        )
    return tuple(claims)


def is_successful_change_entry(entry: ContextIndexEntry) -> bool:
    if entry.kind != "tool_recall" or entry.is_error:
        return False
    summary_struct = _summary_struct(entry)
    return bool(summary_struct.get("success", True)) and str(summary_struct.get("op") or "").strip().lower() in _CHANGE_OPS


def is_successful_terminal_validation_entry(entry: ContextIndexEntry) -> bool:
    if entry.kind != "tool_recall" or entry.is_error:
        return False
    summary_struct = _summary_struct(entry)
    if not bool(summary_struct.get("success", True)):
        return False
    if str(summary_struct.get("op") or "").strip().lower() != "terminal":
        return False
    return str(summary_struct.get("command_type") or "").strip().lower() in _VALIDATION_COMMAND_TYPES


def is_successful_read_entry(entry: ContextIndexEntry) -> bool:
    if entry.kind != "tool_recall" or entry.is_error:
        return False
    summary_struct = _summary_struct(entry)
    return bool(summary_struct.get("success", True)) and str(summary_struct.get("op") or "").strip().lower() == "read"


def terminal_validation_kind(entry: ContextIndexEntry) -> str:
    summary_struct = _summary_struct(entry)
    command_type = str(summary_struct.get("command_type") or "").strip().lower()
    if command_type == "test":
        return "test_pass"
    if command_type == "lint":
        return "lint_pass"
    if command_type == "build":
        return "build_pass"
    return "manual_confirmation"


def extract_targeted_test_paths(entry: ContextIndexEntry) -> Tuple[str, ...]:
    summary_struct = _summary_struct(entry)
    fragments = [
        str(summary_struct.get("command_preview") or ""),
        str(entry.summary or ""),
        str(entry.text or ""),
    ]
    tests: List[str] = []
    for fragment in fragments:
        for match in _TEST_TARGET_RE.findall(fragment):
            cleaned = str(match or "").split("::", 1)[0].strip().replace("\\", "/")
            if cleaned:
                tests.append(cleaned)
    return dedupe_strings(tests)


def observed_hash_for_entry(entry: ContextIndexEntry) -> str:
    state = entry.state if isinstance(entry.state, Mapping) else {}
    if entry.kind == "file_observation":
        return str(state.get("observed_hash") or "").strip()
    summary_struct = _summary_struct(entry)
    return str(summary_struct.get("observed_hash") or state.get("observed_hash") or "").strip()


def verification_state_to_dict(state: Optional[VerificationState]) -> Optional[Dict[str, object]]:
    if state is None:
        return None
    return {
        "anchor_paths": list(state.anchor_paths),
        "claims": [proof_claim_to_dict(claim) for claim in state.claims],
        "verified": [proof_record_to_dict(record) for record in state.verified_records],
        "invalidated": [proof_record_to_dict(record) for record in state.invalidated_records],
        "gaps": [proof_gap_to_dict(gap) for gap in state.gaps],
    }


def proof_claim_to_dict(claim: ProofClaim) -> Dict[str, object]:
    return {
        "claim_id": claim.claim_id,
        "claim_kind": claim.claim_kind,
        "summary": claim.summary,
        "paths": list(claim.paths),
        "symbols": list(claim.symbols),
        "source_entry_id": claim.source_entry_id,
        "source_turn_id": claim.source_turn_id,
        "status": claim.status,
        "timestamp": claim.timestamp,
    }


def proof_record_to_dict(record: ProofRecord) -> Dict[str, object]:
    return {
        "proof_id": record.proof_id,
        "proof_kind": record.proof_kind,
        "scope_kind": record.scope_kind,
        "scope_value": record.scope_value,
        "paths": list(record.paths),
        "symbols": list(record.symbols),
        "evidence_entry_ids": list(record.evidence_entry_ids),
        "snapshot_hashes": list(record.snapshot_hashes),
        "verified_turn_id": record.verified_turn_id,
        "status": record.status,
        "invalidated_by": record.invalidated_by,
        "summary": record.summary,
        "timestamp": record.timestamp,
    }


def proof_gap_to_dict(gap: ProofGap) -> Dict[str, object]:
    return {
        "gap_id": gap.gap_id,
        "gap_kind": gap.gap_kind,
        "scope_value": gap.scope_value,
        "reason": gap.reason,
        "priority": gap.priority,
    }


def _split_sentences(text: str) -> Tuple[str, ...]:
    normalized = str(text or "").replace("\n", " ").strip()
    if not normalized:
        return ()
    parts = re.split(r"(?<=[.!?])\s+", normalized)
    cleaned = [_clean_sentence(part) for part in parts if _clean_sentence(part)]
    if cleaned:
        return tuple(cleaned)
    fallback = _clean_sentence(normalized)
    return (fallback,) if fallback else ()


def _looks_like_claim(sentence: str) -> bool:
    return bool(
        _FIX_CLAIM_RE.search(sentence)
        or _ASSUMPTION_RE.search(sentence)
        or _VERIFICATION_CLAIM_RE.search(sentence)
    )


def _claim_kind(sentence: str) -> str:
    if _VERIFICATION_CLAIM_RE.search(sentence):
        return "verification_claim"
    if _FIX_CLAIM_RE.search(sentence):
        return "change_claim"
    return "completion_claim"


def _extract_paths(text: str) -> Tuple[str, ...]:
    matches = [match.replace("\\", "/") for match in _FILE_RE.findall(str(text or "")) if str(match or "").strip()]
    return dedupe_strings(matches)


def _extract_symbols(text: str) -> Tuple[str, ...]:
    values: List[str] = []
    for first, second in _SYMBOL_RE.findall(str(text or "")):
        candidate = str(first or second or "").strip()
        if not candidate:
            continue
        if "/" in candidate or "\\" in candidate or ".py" in candidate.lower():
            continue
        if " " in candidate:
            continue
        if not first and not ("_" in candidate or candidate.startswith("test_") or any(char.isupper() for char in candidate)):
            continue
        values.append(candidate)
    return dedupe_strings(values)


def _summary_struct(entry: ContextIndexEntry) -> Dict[str, object]:
    state = entry.state if isinstance(entry.state, Mapping) else {}
    summary_struct = state.get("summary_struct")
    return summary_struct if isinstance(summary_struct, dict) else {}


def _clean_sentence(value: str) -> str:
    return " ".join(str(value or "").strip().split())


def _stable_id(prefix: str, *values: str) -> str:
    payload = "|".join(str(value or "").strip() for value in values if str(value or "").strip())
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


__all__ = [
    "ProofClaim",
    "ProofGap",
    "ProofRecord",
    "VerificationState",
    "extract_proof_claims",
    "extract_targeted_test_paths",
    "is_successful_change_entry",
    "is_successful_read_entry",
    "is_successful_terminal_validation_entry",
    "observed_hash_for_entry",
    "proof_claim_to_dict",
    "proof_gap_to_dict",
    "proof_record_to_dict",
    "should_analyze_verification",
    "terminal_validation_kind",
    "verification_state_to_dict",
]
