from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from server.engine.context_engine.freshness_sources import (
    load_freshness_authority,
    normalize_observation_path,
    read_disk_snapshot,
    slice_snapshot,
)
from server.engine.context_engine.index_models import ContextIndexEntry, clamp_importance, dedupe_strings
from server.engine.context_engine.index_store import fetch_entries

FILE_OBSERVATION_KIND = "file_observation"


@dataclass(frozen=True)
class FileObservation:
    path: str
    observed_turn_id: Optional[int]
    observed_via: str
    observed_hash: str
    observed_mtime_ns: int
    observed_size: int
    observed_source: str
    timestamp: str
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    source_entry_id: str = ""
    source_message_id: str = ""


@dataclass(frozen=True)
class FreshnessState:
    path: str
    status: str
    current_hash: str
    current_mtime_ns: int
    current_size: int
    reason: str
    last_observed_turn_id: Optional[int]


@dataclass(frozen=True)
class FreshnessFeatureFlags:
    warnings_enabled: bool = True
    staged_divergence_enabled: bool = True


def derive_file_observations_from_entry(
    entry: ContextIndexEntry,
    *,
    project_root: str,
) -> Tuple[FileObservation, ...]:
    if entry.kind == FILE_OBSERVATION_KIND:
        observation = _observation_from_state(entry)
        return (observation,) if observation is not None else ()
    if entry.kind != "tool_recall" or entry.is_error:
        return ()
    summary_struct = _summary_struct(entry)
    if not summary_struct:
        return ()
    op = str(summary_struct.get("op") or "").strip().lower()
    if op == "read":
        observation = _derive_read_observation(entry=entry, summary_struct=summary_struct, project_root=project_root)
        return (observation,) if observation is not None else ()
    if op in {"write", "create", "append", "patch", "delete"}:
        observation = _derive_write_observation(entry=entry, summary_struct=summary_struct, project_root=project_root)
        return (observation,) if observation is not None else ()
    return ()


def synthesize_file_observation_entries_for_entries(
    entries: Sequence[ContextIndexEntry],
    *,
    project_root: str,
) -> Tuple[ContextIndexEntry, ...]:
    synthesized: List[ContextIndexEntry] = []
    seen = set()
    for entry in entries:
        observations = derive_file_observations_from_entry(entry, project_root=project_root)
        for ordinal, observation in enumerate(observations):
            observation_entry = _build_observation_entry(source_entry=entry, observation=observation, ordinal=ordinal)
            if observation_entry.entry_id in seen:
                continue
            seen.add(observation_entry.entry_id)
            synthesized.append(observation_entry)
    return tuple(synthesized)


def load_latest_observations_for_paths(
    *,
    project_root: str,
    relay_dir: str,
    paths: Sequence[str],
    project_id: Optional[str] = None,
    chat_file: Optional[str] = None,
) -> Dict[str, FileObservation]:
    requested = tuple(
        path
        for path in dedupe_strings(normalize_observation_path(project_root, value) for value in paths)
        if path
    )
    if not requested:
        return {}
    observations: Dict[str, FileObservation] = {}
    chat_entries = fetch_entries(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        kind=FILE_OBSERVATION_KIND,
        include_blocked=True,
        project_id=project_id,
    )
    _collect_latest_observations(
        entries=chat_entries,
        requested=requested,
        observations=observations,
        project_root=project_root,
    )
    missing = [path for path in requested if path not in observations]
    if missing:
        workspace_entries = fetch_entries(
            project_root=project_root,
            relay_dir=relay_dir,
            kind=FILE_OBSERVATION_KIND,
            include_blocked=True,
            project_id=project_id,
        )
        _collect_latest_observations(
            entries=workspace_entries,
            requested=tuple(missing),
            observations=observations,
            project_root=project_root,
        )
    return observations


def evaluate_freshness_for_paths(
    *,
    project_root: str,
    relay_dir: str,
    paths: Sequence[str],
    session_id: Optional[str],
    project_id: Optional[str] = None,
    chat_file: Optional[str] = None,
    staged_divergence_enabled: bool = True,
) -> Dict[str, FreshnessState]:
    latest = load_latest_observations_for_paths(
        project_root=project_root,
        relay_dir=relay_dir,
        paths=paths,
        project_id=project_id,
        chat_file=chat_file,
    )
    result: Dict[str, FreshnessState] = {}
    for path, observation in latest.items():
        result[path] = evaluate_freshness_state(
            observation=observation,
            project_root=project_root,
            session_id=session_id,
            staged_divergence_enabled=staged_divergence_enabled,
        )
    return result


def evaluate_freshness_state(
    *,
    observation: FileObservation,
    project_root: str,
    session_id: Optional[str],
    staged_divergence_enabled: bool = True,
) -> FreshnessState:
    authority = load_freshness_authority(
        project_root=project_root,
        path=observation.path,
        session_id=session_id,
    )
    disk_snapshot = slice_snapshot(
        authority.disk,
        line_start=observation.line_start,
        line_end=observation.line_end,
    )
    staged_snapshot = None
    if authority.staged is not None:
        staged_snapshot = slice_snapshot(
            authority.staged,
            line_start=observation.line_start,
            line_end=observation.line_end,
        )
    if staged_divergence_enabled and staged_snapshot is not None and _snapshot_hash(staged_snapshot) != _snapshot_hash(disk_snapshot):
        if observation.observed_source == "staged" and _snapshot_matches_observation(staged_snapshot, observation):
            return FreshnessState(
                path=observation.path,
                status="fresh",
                current_hash=staged_snapshot.content_hash,
                current_mtime_ns=staged_snapshot.mtime_ns,
                current_size=staged_snapshot.size,
                reason="",
                last_observed_turn_id=observation.observed_turn_id,
            )
        return FreshnessState(
            path=observation.path,
            status="staged_divergent",
            current_hash=staged_snapshot.content_hash,
            current_mtime_ns=staged_snapshot.mtime_ns,
            current_size=staged_snapshot.size,
            reason=_staged_divergent_reason(observation),
            last_observed_turn_id=observation.observed_turn_id,
        )
    current = staged_snapshot if observation.observed_source == "staged" and staged_snapshot is not None else disk_snapshot
    if not current.exists:
        return FreshnessState(
            path=observation.path,
            status="missing",
            current_hash="",
            current_mtime_ns=0,
            current_size=0,
            reason=_missing_reason(observation),
            last_observed_turn_id=observation.observed_turn_id,
        )
    if _snapshot_matches_observation(current, observation):
        return FreshnessState(
            path=observation.path,
            status="fresh",
            current_hash=current.content_hash,
            current_mtime_ns=current.mtime_ns,
            current_size=current.size,
            reason="",
            last_observed_turn_id=observation.observed_turn_id,
        )
    return FreshnessState(
        path=observation.path,
        status="stale",
        current_hash=current.content_hash,
        current_mtime_ns=current.mtime_ns,
        current_size=current.size,
        reason=_stale_reason(observation),
        last_observed_turn_id=observation.observed_turn_id,
    )


def load_freshness_feature_flags(relay_dir: str) -> FreshnessFeatureFlags:
    config_path = Path(str(relay_dir)) / "config.json"
    if not config_path.exists():
        return FreshnessFeatureFlags()
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return FreshnessFeatureFlags()
    feature_flags = payload.get("feature_flags") if isinstance(payload, dict) else {}
    if not isinstance(feature_flags, dict):
        feature_flags = {}
    return FreshnessFeatureFlags(
        warnings_enabled=_flag_value(feature_flags, payload, "context_freshness_warnings", True),
        staged_divergence_enabled=_flag_value(feature_flags, payload, "context_staged_divergence_checks", True),
    )


def _derive_read_observation(
    *,
    entry: ContextIndexEntry,
    summary_struct: Mapping[str, Any],
    project_root: str,
) -> Optional[FileObservation]:
    path = normalize_observation_path(project_root, str(summary_struct.get("primary_path") or entry.primary_path or ""))
    if not path:
        return None
    explicit = _observation_from_summary_struct(entry=entry, summary_struct=summary_struct, path=path, observed_via="read")
    if explicit is not None:
        return explicit
    content = _source_content(entry)
    if not content:
        return None
    line_start = _coerce_int(summary_struct.get("line_start"))
    line_end = _coerce_int(summary_struct.get("line_end"))
    disk_snapshot = read_disk_snapshot(project_root=project_root, path=path)
    comparison_snapshot = slice_snapshot(disk_snapshot, line_start=line_start, line_end=line_end)
    observed_hash = _hash_text(content)
    observed_source = "disk" if comparison_snapshot.exists and comparison_snapshot.content_hash == observed_hash else "staged"
    return FileObservation(
        path=path,
        observed_turn_id=entry.turn_id,
        observed_via="read",
        observed_hash=observed_hash,
        observed_mtime_ns=disk_snapshot.mtime_ns,
        observed_size=len(content.encode("utf-8")),
        observed_source=observed_source,
        timestamp=str(entry.source_timestamp or ""),
        line_start=line_start,
        line_end=line_end,
        source_entry_id=entry.entry_id,
        source_message_id=entry.message_id,
    )


def _derive_write_observation(
    *,
    entry: ContextIndexEntry,
    summary_struct: Mapping[str, Any],
    project_root: str,
) -> Optional[FileObservation]:
    path = normalize_observation_path(project_root, str(summary_struct.get("primary_path") or entry.primary_path or ""))
    if not path:
        return None
    observed_via = str(summary_struct.get("op") or "write").strip().lower() or "write"
    explicit = _observation_from_summary_struct(entry=entry, summary_struct=summary_struct, path=path, observed_via=observed_via)
    if explicit is not None:
        return explicit
    return None


def _observation_from_summary_struct(
    *,
    entry: ContextIndexEntry,
    summary_struct: Mapping[str, Any],
    path: str,
    observed_via: str,
) -> Optional[FileObservation]:
    observed_hash = str(summary_struct.get("observed_hash") or "").strip()
    observed_size = _coerce_int(summary_struct.get("observed_size"))
    observed_mtime_ns = _coerce_int(summary_struct.get("observed_mtime_ns"))
    observed_source = str(summary_struct.get("observed_source") or "").strip().lower() or "disk"
    if not observed_hash and observed_size is None and observed_mtime_ns is None:
        return None
    return FileObservation(
        path=path,
        observed_turn_id=entry.turn_id,
        observed_via=observed_via,
        observed_hash=observed_hash,
        observed_mtime_ns=observed_mtime_ns or 0,
        observed_size=observed_size or 0,
        observed_source=observed_source,
        timestamp=str(entry.source_timestamp or ""),
        line_start=_coerce_int(summary_struct.get("line_start")),
        line_end=_coerce_int(summary_struct.get("line_end")),
        source_entry_id=entry.entry_id,
        source_message_id=entry.message_id,
    )


def _build_observation_entry(
    *,
    source_entry: ContextIndexEntry,
    observation: FileObservation,
    ordinal: int,
) -> ContextIndexEntry:
    text = "\n".join(
        line
        for line in [
            f"Observed path: {observation.path}",
            f"Observed via: {observation.observed_via}",
            f"Observed source: {observation.observed_source}",
            f"Observed turn: {observation.observed_turn_id}" if observation.observed_turn_id is not None else "",
            f"Observed hash: {observation.observed_hash}" if observation.observed_hash else "",
            f"Observed size: {observation.observed_size}",
            f"Observed mtime_ns: {observation.observed_mtime_ns}",
        ]
        if line
    )
    basename = Path(observation.path).name if observation.path else "file"
    signal_tags = dedupe_strings(("freshness", "observation", observation.observed_via, basename))
    return ContextIndexEntry(
        entry_id=f"{source_entry.entry_id}:observation:{ordinal}",
        workspace_id=source_entry.workspace_id,
        chat_runtime_id=source_entry.chat_runtime_id,
        chat_file=source_entry.chat_file,
        message_id=source_entry.message_id,
        turn_id=observation.observed_turn_id if observation.observed_turn_id is not None else source_entry.turn_id,
        kind=FILE_OBSERVATION_KIND,
        ordinal=2000 + ordinal,
        text=text,
        summary=_clip(f"Observed {observation.path} via {observation.observed_via}", 220),
        importance=clamp_importance("medium"),
        freshness="stable_until_file_changes",
        primary_path=observation.path,
        paths=(observation.path,),
        signal_tags=signal_tags,
        symbol_hints=(),
        tool_call_id=source_entry.tool_call_id,
        is_error=False,
        blocks_positive_recall=True,
        negative_prior=False,
        source_timestamp=observation.timestamp or source_entry.source_timestamp,
        message_revision_hash=source_entry.message_revision_hash,
        state={
            "path": observation.path,
            "observed_turn_id": observation.observed_turn_id,
            "observed_via": observation.observed_via,
            "observed_hash": observation.observed_hash,
            "observed_mtime_ns": observation.observed_mtime_ns,
            "observed_size": observation.observed_size,
            "observed_source": observation.observed_source,
            "timestamp": observation.timestamp,
            "line_start": observation.line_start,
            "line_end": observation.line_end,
            "source_entry_id": observation.source_entry_id or source_entry.entry_id,
            "source_message_id": observation.source_message_id or source_entry.message_id,
        },
    )


def _collect_latest_observations(
    *,
    entries: Sequence[ContextIndexEntry],
    requested: Sequence[str],
    observations: Dict[str, FileObservation],
    project_root: str,
) -> None:
    wanted = {normalize_observation_path(project_root, path) for path in requested}
    for entry in entries:
        observation = _observation_from_state(entry)
        if observation is None or observation.path not in wanted:
            continue
        existing = observations.get(observation.path)
        if existing is None or _observation_is_newer(observation, existing):
            observations[observation.path] = observation


def _observation_from_state(entry: ContextIndexEntry) -> Optional[FileObservation]:
    state = entry.state if isinstance(entry.state, dict) else {}
    path = str(state.get("path") or entry.primary_path or "").strip().replace("\\", "/")
    if not path:
        return None
    return FileObservation(
        path=path,
        observed_turn_id=_coerce_int(state.get("observed_turn_id")) if state.get("observed_turn_id") is not None else entry.turn_id,
        observed_via=str(state.get("observed_via") or "read").strip() or "read",
        observed_hash=str(state.get("observed_hash") or "").strip(),
        observed_mtime_ns=_coerce_int(state.get("observed_mtime_ns")) or 0,
        observed_size=_coerce_int(state.get("observed_size")) or 0,
        observed_source=str(state.get("observed_source") or "disk").strip().lower() or "disk",
        timestamp=str(state.get("timestamp") or entry.source_timestamp or ""),
        line_start=_coerce_int(state.get("line_start")),
        line_end=_coerce_int(state.get("line_end")),
        source_entry_id=str(state.get("source_entry_id") or entry.entry_id),
        source_message_id=str(state.get("source_message_id") or entry.message_id),
    )


def _snapshot_matches_observation(snapshot, observation: FileObservation) -> bool:
    if not snapshot.exists:
        return False
    if observation.observed_hash and snapshot.content_hash:
        return observation.observed_hash == snapshot.content_hash
    if observation.observed_mtime_ns and snapshot.mtime_ns and observation.observed_mtime_ns == snapshot.mtime_ns:
        return True
    return bool(observation.observed_size) and observation.observed_size == snapshot.size


def _snapshot_hash(snapshot) -> str:
    return snapshot.content_hash if snapshot.exists else ""


def _observation_is_newer(left: FileObservation, right: FileObservation) -> bool:
    left_stamp = _timestamp_value(left.timestamp)
    right_stamp = _timestamp_value(right.timestamp)
    if left_stamp != right_stamp:
        return left_stamp > right_stamp
    left_turn = int(left.observed_turn_id or 0)
    right_turn = int(right.observed_turn_id or 0)
    if left_turn != right_turn:
        return left_turn > right_turn
    return left.source_entry_id > right.source_entry_id


def _timestamp_value(value: str) -> str:
    return str(value or "").strip()


def _summary_struct(entry: ContextIndexEntry) -> Dict[str, Any]:
    state = entry.state if isinstance(entry.state, dict) else {}
    summary_struct = state.get("summary_struct")
    return summary_struct if isinstance(summary_struct, dict) else {}


def _source_content(entry: ContextIndexEntry) -> str:
    state = entry.state if isinstance(entry.state, dict) else {}
    return str(state.get("content") or "")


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


def _flag_value(feature_flags: Mapping[str, Any], payload: Mapping[str, Any], key: str, default: bool) -> bool:
    if key in feature_flags:
        return bool(feature_flags.get(key))
    if key in payload:
        return bool(payload.get(key))
    return default


def _stale_reason(observation: FileObservation) -> str:
    turn = f" on turn {observation.observed_turn_id}" if observation.observed_turn_id is not None else ""
    if observation.observed_via == "read":
        return f"{observation.path} changed on disk after the model last read it{turn}. Re-read before relying on old content."
    return f"{observation.path} changed after the model last observed it{turn}. Re-validate before relying on old content."


def _missing_reason(observation: FileObservation) -> str:
    return f"{observation.path} is missing now. Do not trust earlier file-content recall until you confirm its new location or restore it."


def _staged_divergent_reason(observation: FileObservation) -> str:
    return f"{observation.path} has pending staged changes that differ from disk. Prefer staged-aware reasoning or re-read before acting."


def _hash_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _clip(value: str, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


__all__ = [
    "FILE_OBSERVATION_KIND",
    "FileObservation",
    "FreshnessFeatureFlags",
    "FreshnessState",
    "derive_file_observations_from_entry",
    "evaluate_freshness_for_paths",
    "evaluate_freshness_state",
    "load_freshness_feature_flags",
    "load_latest_observations_for_paths",
    "synthesize_file_observation_entries_for_entries",
]
