from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from server.engine.staging import get_all_staging_areas


@dataclass(frozen=True)
class FileSourceSnapshot:
    exists: bool
    content_hash: str
    mtime_ns: int
    size: int
    content: str
    source: str


@dataclass(frozen=True)
class FreshnessAuthorityState:
    path: str
    disk: FileSourceSnapshot
    staged: Optional[FileSourceSnapshot]


def normalize_observation_path(project_root: str, path: str) -> str:
    text = str(path or "").strip().replace("\\", "/")
    if not text:
        return ""
    root = Path(project_root).resolve()
    candidate = Path(text)
    try:
        if candidate.is_absolute():
            return candidate.resolve().relative_to(root).as_posix()
        return (root / candidate).resolve().relative_to(root).as_posix()
    except Exception:
        return text.lstrip("./")


def resolve_project_path(project_root: str, path: str) -> Path:
    root = Path(project_root).resolve()
    candidate = Path(str(path or "").strip())
    if candidate.is_absolute():
        return candidate.resolve()
    return (root / candidate).resolve()


def read_disk_snapshot(*, project_root: str, path: str) -> FileSourceSnapshot:
    resolved = resolve_project_path(project_root, path)
    if not resolved.exists() or not resolved.is_file():
        return FileSourceSnapshot(False, "", 0, 0, "", "disk")
    content = resolved.read_text(encoding="utf-8", errors="replace")
    stat_result = resolved.stat()
    mtime_ns = int(getattr(stat_result, "st_mtime_ns", int(stat_result.st_mtime * 1_000_000_000)))
    return FileSourceSnapshot(
        exists=True,
        content_hash=_hash_text(content),
        mtime_ns=mtime_ns,
        size=int(stat_result.st_size),
        content=content,
        source="disk",
    )


def read_staged_snapshot(
    *,
    project_root: str,
    path: str,
    session_id: Optional[str],
) -> Optional[FileSourceSnapshot]:
    if not session_id:
        return None
    area = get_all_staging_areas().get(str(session_id))
    if area is None:
        return None
    resolved = resolve_project_path(project_root, path)
    content = area.get_effective_content(str(path))
    if content is None:
        content = area.get_effective_content(str(resolved))
    if content is None:
        return None
    return FileSourceSnapshot(
        exists=True,
        content_hash=_hash_text(content),
        mtime_ns=0,
        size=len(content.encode("utf-8")),
        content=content,
        source="staged",
    )


def load_freshness_authority(
    *,
    project_root: str,
    path: str,
    session_id: Optional[str],
) -> FreshnessAuthorityState:
    normalized_path = normalize_observation_path(project_root, path)
    disk = read_disk_snapshot(project_root=project_root, path=normalized_path)
    staged = read_staged_snapshot(project_root=project_root, path=normalized_path, session_id=session_id)
    return FreshnessAuthorityState(path=normalized_path, disk=disk, staged=staged)


def slice_snapshot(
    snapshot: FileSourceSnapshot,
    *,
    line_start: Optional[int],
    line_end: Optional[int],
) -> FileSourceSnapshot:
    if not snapshot.exists:
        return snapshot
    if line_start is None and line_end is None:
        return snapshot
    lines = snapshot.content.splitlines(keepends=True)
    start = max(0, int(line_start or 1) - 1)
    end = int(line_end) if line_end is not None else len(lines)
    sliced = "".join(lines[start:end])
    return FileSourceSnapshot(
        exists=True,
        content_hash=_hash_text(sliced),
        mtime_ns=snapshot.mtime_ns,
        size=len(sliced.encode("utf-8")),
        content=sliced,
        source=snapshot.source,
    )


def _hash_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


__all__ = [
    "FileSourceSnapshot",
    "FreshnessAuthorityState",
    "load_freshness_authority",
    "normalize_observation_path",
    "read_disk_snapshot",
    "read_staged_snapshot",
    "resolve_project_path",
    "slice_snapshot",
]
