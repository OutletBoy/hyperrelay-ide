from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry, clamp_importance, dedupe_strings

OUTCOME_ENTRY_KINDS = {
    "failure_outcome",
    "revert_outcome",
    "rejected_change_outcome",
    "success_outcome",
}

_TOMBSTONE_TO_OUTCOME = {
    "revert_tombstone": ("revert_outcome", "reverted", "high"),
    "checkpoint_undo_tombstone": ("revert_outcome", "reverted", "high"),
    "rejected_staged_tombstone": ("rejected_change", "rejected", "medium"),
    "supersession_tombstone": ("superseded_attempt", "superseded", "low"),
}

_FAILURE_TAGS = {"failure", "error", "pytest", "test", "patch", "write", "edit", "fix"}
_OUTCOME_STATUSES = {"failed", "reverted", "rejected", "superseded"}


@dataclass(frozen=True)
class OutcomeRecord:
    outcome_id: str
    outcome_kind: str
    status: str
    summary: str
    strategy_tags: Tuple[str, ...]
    paths: Tuple[str, ...]
    symbols: Tuple[str, ...]
    evidence_entry_ids: Tuple[str, ...]
    source_turn_id: Optional[int]
    replacement_turn_id: Optional[int]
    negative_prior_strength: str
    superseded_by: str = ""
    timestamp: str = ""


@dataclass(frozen=True)
class OutcomeMatch:
    outcome_id: str
    score: float
    reason: str
    should_warn: bool


def derive_outcome_records_from_entry(entry: ContextIndexEntry) -> Tuple[OutcomeRecord, ...]:
    if entry.kind in _TOMBSTONE_TO_OUTCOME:
        record = _derive_tombstone_outcome(entry)
        return (record,) if record is not None else ()
    if _is_failed_tool_entry(entry):
        record = _derive_failed_tool_outcome(entry)
        return (record,) if record is not None else ()
    return ()


def synthesize_outcome_entries(source_entry: ContextIndexEntry) -> Tuple[ContextIndexEntry, ...]:
    records = derive_outcome_records_from_entry(source_entry)
    entries: List[ContextIndexEntry] = []
    for ordinal, record in enumerate(records):
        entries.append(_build_outcome_entry(source_entry=source_entry, record=record, ordinal=ordinal))
    return tuple(entries)


def synthesize_outcome_entries_for_entries(entries: Sequence[ContextIndexEntry]) -> Tuple[ContextIndexEntry, ...]:
    synthesized: List[ContextIndexEntry] = []
    seen = set()
    for entry in entries:
        for outcome_entry in synthesize_outcome_entries(entry):
            if outcome_entry.entry_id in seen:
                continue
            seen.add(outcome_entry.entry_id)
            synthesized.append(outcome_entry)
    return tuple(synthesized)


def should_suppress_positive_failure_recall(entry: ContextIndexEntry) -> bool:
    return _is_failed_tool_entry(entry) and bool(derive_outcome_records_from_entry(entry))


def is_outcome_entry(entry: ContextIndexEntry) -> bool:
    return entry.kind in OUTCOME_ENTRY_KINDS


def _derive_tombstone_outcome(entry: ContextIndexEntry) -> Optional[OutcomeRecord]:
    config = _TOMBSTONE_TO_OUTCOME.get(entry.kind)
    if config is None:
        return None
    outcome_kind, status, strength = config
    state = entry.state if isinstance(entry.state, dict) else {}
    paths = _entry_paths(entry)
    symbols = tuple(entry.symbol_hints or ())
    strategy_tags = _strategy_tags_from_paths(paths)
    strategy_tags += (f"mutation:{str(state.get('mutation_kind') or entry.kind)}",)
    if entry.tool_call_id:
        strategy_tags += (f"tool:{entry.tool_call_id}",)
    summary = _clean_sentence(str(state.get("prior_summary") or entry.summary or entry.text or ""))
    replacement_turn_id = _coerce_int(state.get("replacement_turn_id"))
    return OutcomeRecord(
        outcome_id=f"{entry.entry_id}:outcome:0",
        outcome_kind=outcome_kind,
        status=status,
        summary=summary or _clean_sentence(entry.summary or entry.text),
        strategy_tags=dedupe_strings(strategy_tags),
        paths=paths,
        symbols=symbols,
        evidence_entry_ids=(entry.entry_id,),
        source_turn_id=entry.turn_id,
        replacement_turn_id=replacement_turn_id,
        negative_prior_strength=strength,
        superseded_by=f"turn:{replacement_turn_id}" if replacement_turn_id is not None else "",
        timestamp=str(entry.source_timestamp or ""),
    )


def _derive_failed_tool_outcome(entry: ContextIndexEntry) -> Optional[OutcomeRecord]:
    summary_struct = _summary_struct(entry)
    text = _source_text(entry)
    if not text:
        return None
    paths = _entry_paths(entry)
    symbols = tuple(dedupe_strings(entry.symbol_hints or ()))
    failing_tests = _extract_failing_tests(text)
    command_family = _detect_command_family(entry, text)
    outcome_kind = "test_failure" if command_family == "pytest" or failing_tests else "tool_failure"
    strength = "high" if outcome_kind == "test_failure" else "medium"
    summary = _build_failure_summary(entry=entry, text=text, failing_tests=failing_tests, command_family=command_family)
    strategy_tags: List[str] = []
    if command_family:
        strategy_tags.append(f"command:{command_family}")
    for tag in entry.signal_tags:
        normalized = str(tag or "").strip().lower()
        if normalized in _FAILURE_TAGS:
            strategy_tags.append(f"signal:{normalized}")
    strategy_tags.extend(_strategy_tags_from_paths(paths))
    intent = str(summary_struct.get("intent") or "").strip().lower()
    if intent:
        strategy_tags.append(f"intent:{intent}")
    for symbol in symbols:
        strategy_tags.append(f"symbol:{symbol}")
    return OutcomeRecord(
        outcome_id=f"{entry.entry_id}:outcome:0",
        outcome_kind=outcome_kind,
        status="failed",
        summary=summary,
        strategy_tags=dedupe_strings(strategy_tags),
        paths=paths,
        symbols=symbols,
        evidence_entry_ids=(entry.entry_id,),
        source_turn_id=entry.turn_id,
        replacement_turn_id=None,
        negative_prior_strength=strength,
        timestamp=str(entry.source_timestamp or ""),
    )


def _build_outcome_entry(
    *,
    source_entry: ContextIndexEntry,
    record: OutcomeRecord,
    ordinal: int,
) -> ContextIndexEntry:
    storage_kind = _storage_kind(record.outcome_kind)
    guidance = _guidance_for_record(record)
    result_label = _result_label_for_record(record)
    prior_approach = _prior_approach_for_record(record)
    text = _clip(
        "\n".join(
            line
            for line in [
                f"Outcome kind: {record.outcome_kind}",
                f"Status: {record.status}",
                f"Summary: {record.summary}",
                f"Paths: {', '.join(record.paths)}" if record.paths else "",
                f"Symbols: {', '.join(record.symbols)}" if record.symbols else "",
                f"Strategy tags: {', '.join(record.strategy_tags)}" if record.strategy_tags else "",
                f"Guidance: {guidance}",
            ]
            if line
        ),
        1200,
    )
    importance = _importance_for_strength(record.negative_prior_strength)
    negative_prior = record.status in _OUTCOME_STATUSES
    signal_tags = dedupe_strings(
        [
            f"outcome:{record.outcome_kind}",
            f"status:{record.status}",
            *record.strategy_tags,
        ]
    )
    return ContextIndexEntry(
        entry_id=f"{record.outcome_id}:{storage_kind}:{ordinal}",
        workspace_id=source_entry.workspace_id,
        chat_runtime_id=source_entry.chat_runtime_id,
        chat_file=source_entry.chat_file,
        message_id=source_entry.message_id,
        turn_id=record.source_turn_id if record.source_turn_id is not None else source_entry.turn_id,
        kind=storage_kind,
        ordinal=1000 + ordinal,
        text=text,
        summary=_clip(record.summary, 220),
        importance=importance,
        freshness="stable_session_fact",
        primary_path=record.paths[0] if record.paths else source_entry.primary_path,
        paths=record.paths,
        signal_tags=signal_tags,
        symbol_hints=record.symbols,
        tool_call_id=source_entry.tool_call_id,
        is_error=negative_prior,
        blocks_positive_recall=True,
        negative_prior=negative_prior,
        source_timestamp=record.timestamp or source_entry.source_timestamp,
        message_revision_hash=source_entry.message_revision_hash,
        state={
            "outcome_id": record.outcome_id,
            "outcome_kind": record.outcome_kind,
            "status": record.status,
            "negative_prior_strength": record.negative_prior_strength,
            "evidence_entry_ids": list(record.evidence_entry_ids),
            "strategy_tags": list(record.strategy_tags),
            "symbols": list(record.symbols),
            "paths": list(record.paths),
            "guidance": guidance,
            "result_label": result_label,
            "prior_approach": prior_approach,
            "superseded_by": record.superseded_by,
            "replacement_turn_id": record.replacement_turn_id,
            "source_entry_id": source_entry.entry_id,
            "source_kind": source_entry.kind,
        },
    )


def _build_failure_summary(
    *,
    entry: ContextIndexEntry,
    text: str,
    failing_tests: Tuple[str, ...],
    command_family: str,
) -> str:
    if failing_tests:
        headline = failing_tests[0]
        return _clean_sentence(f"{command_family or 'test'} failed: {headline}")
    first_line = _first_nonempty_line(text)
    if first_line:
        return _clean_sentence(first_line)
    return _clean_sentence(entry.summary or entry.text or "failed tool attempt")


def _storage_kind(outcome_kind: str) -> str:
    if outcome_kind in {"tool_failure", "test_failure", "superseded_attempt"}:
        return "failure_outcome"
    if outcome_kind == "revert_outcome":
        return "revert_outcome"
    if outcome_kind == "rejected_change":
        return "rejected_change_outcome"
    return "success_outcome"


def _guidance_for_record(record: OutcomeRecord) -> str:
    path_label = record.paths[0] if record.paths else "this area"
    if record.outcome_kind == "test_failure":
        return f"Avoid repeating the same change on {path_label} without a materially different validation path."
    if record.outcome_kind == "tool_failure":
        return f"Avoid repeating the same failing tool strategy on {path_label} without changing the approach."
    if record.outcome_kind == "revert_outcome":
        return f"This approach was reverted on {path_label}; do not assume that branch is still safe or live."
    if record.outcome_kind == "rejected_change":
        return f"This change never reached disk for {path_label}; inspect the rejection reason before retrying it."
    if record.outcome_kind == "superseded_attempt":
        return f"A newer attempt replaced this approach on {path_label}; treat it as provenance, not a preferred fix."
    return f"Treat this as prior outcome memory for {path_label}, not current file truth."


def _result_label_for_record(record: OutcomeRecord) -> str:
    if record.outcome_kind == "test_failure":
        return f"failed targeted validation ({record.summary})"
    if record.outcome_kind == "revert_outcome":
        return f"reverted ({record.summary})"
    if record.outcome_kind == "rejected_change":
        return f"rejected before disk write ({record.summary})"
    if record.outcome_kind == "superseded_attempt":
        return f"superseded by a later attempt ({record.summary})"
    return f"failed ({record.summary})"


def _prior_approach_for_record(record: OutcomeRecord) -> str:
    if record.paths:
        return f"Attempt touching {record.paths[0]}"
    return record.summary


def _importance_for_strength(strength: str) -> str:
    normalized = str(strength or "medium").strip().lower()
    if normalized == "high":
        return "critical"
    if normalized == "medium":
        return "high"
    return clamp_importance("medium")


def _is_failed_tool_entry(entry: ContextIndexEntry) -> bool:
    if entry.kind != "tool_recall" or not entry.is_error:
        return False
    tags = {str(tag or "").strip().lower() for tag in entry.signal_tags}
    if tags.intersection(_FAILURE_TAGS):
        return True
    text = _source_text(entry).lower()
    return "failed" in text or "assertionerror" in text or "traceback" in text


def _summary_struct(entry: ContextIndexEntry) -> Dict[str, Any]:
    state = entry.state if isinstance(entry.state, dict) else {}
    summary_struct = state.get("summary_struct")
    return summary_struct if isinstance(summary_struct, dict) else {}


def _source_text(entry: ContextIndexEntry) -> str:
    state = entry.state if isinstance(entry.state, dict) else {}
    content = str(state.get("content") or "").strip()
    return content or str(entry.text or entry.summary or "").strip()


def _entry_paths(entry: ContextIndexEntry) -> Tuple[str, ...]:
    values = list(entry.paths or ())
    if entry.primary_path:
        values.append(entry.primary_path)
    return dedupe_strings(value.replace("\\", "/") for value in values if str(value or "").strip())


def _strategy_tags_from_paths(paths: Iterable[str]) -> Tuple[str, ...]:
    tags: List[str] = []
    for path in paths:
        text = str(path or "").strip().replace("\\", "/")
        if not text:
            continue
        parts = [part for part in text.split("/") if part]
        if parts:
            tags.append(f"file:{parts[-1]}")
        if len(parts) >= 2:
            tags.append(f"subsystem:{parts[-2]}")
    return dedupe_strings(tags)


def _detect_command_family(entry: ContextIndexEntry, text: str) -> str:
    tags = {str(tag or "").strip().lower() for tag in entry.signal_tags}
    lowered = text.lower()
    if "pytest" in lowered or "failed tests/" in lowered or "::" in lowered and "tests/" in lowered or "pytest" in tags:
        return "pytest"
    if "ruff" in lowered or "ruff" in tags:
        return "ruff"
    if "npm test" in lowered:
        return "npm_test"
    if "build" in lowered:
        return "build"
    return "tool"


def _extract_failing_tests(text: str) -> Tuple[str, ...]:
    matches = re.findall(r"(?:FAILED|ERROR)\s+([^\r\n]+)", str(text or ""), flags=re.IGNORECASE)
    cleaned = []
    for match in matches:
        line = _clean_sentence(match)
        if line:
            cleaned.append(line)
    return dedupe_strings(cleaned)


def _first_nonempty_line(text: str) -> str:
    for line in str(text or "").splitlines():
        cleaned = _clean_sentence(line)
        if cleaned:
            return cleaned
    return ""


def _clean_sentence(value: str) -> str:
    return " ".join(str(value or "").strip().replace("\r", " ").replace("\n", " ").split())


def _clip(value: str, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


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


__all__ = [
    "OUTCOME_ENTRY_KINDS",
    "OutcomeMatch",
    "OutcomeRecord",
    "derive_outcome_records_from_entry",
    "is_outcome_entry",
    "should_suppress_positive_failure_recall",
    "synthesize_outcome_entries",
    "synthesize_outcome_entries_for_entries",
]
