from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.core.locks import FileLockManager

from .documents import sha256_text
from .dreams import DreamsCompileResult, build_default_dreams_markdown, compile_dreams_markdown
from .frontmatter import normalize_text
from .paths import get_shared_identity_dir


@dataclass(frozen=True)
class StoredDreamsDocument:
    markdown_text: str
    storage_path: str
    content_hash: str
    compiled: DreamsCompileResult


@dataclass(frozen=True)
class DreamsSaveResult:
    document: StoredDreamsDocument
    changed: bool
    audit_entry: Optional[Dict[str, Any]] = None


class DreamsConflictError(RuntimeError):
    def __init__(self, current_hash: str) -> None:
        super().__init__("Dreams document was modified by another session. Reload and retry.")
        self.current_hash = current_hash


class DreamsMutationForbiddenError(PermissionError):
    pass


def resolve_dreams_path(user_home: Optional[str] = None) -> Path:
    return get_shared_identity_dir(user_home) / "DREAMS.md"


def resolve_dreams_audit_path(user_home: Optional[str] = None) -> Path:
    return get_shared_identity_dir(user_home) / "DREAMS.audit.jsonl"


def load_dreams_if_present(user_home: Optional[str] = None) -> Optional[StoredDreamsDocument]:
    storage_path = resolve_dreams_path(user_home)
    if not storage_path.exists():
        return None
    try:
        markdown_text = storage_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not markdown_text.strip():
        return None
    return _build_stored_document(markdown_text, storage_path)


def load_or_init_dreams(user_home: Optional[str] = None) -> StoredDreamsDocument:
    storage_path = resolve_dreams_path(user_home)
    with FileLockManager.lock(str(storage_path)):
        if storage_path.exists():
            markdown_text = storage_path.read_text(encoding="utf-8")
            if markdown_text.strip():
                return _build_stored_document(markdown_text, storage_path)
        markdown_text = _normalize_markdown(build_default_dreams_markdown())
        _atomic_write_text(storage_path, markdown_text)
        return _build_stored_document(markdown_text, storage_path)


def save_dreams_markdown(
    markdown_text: str,
    *,
    expected_hash: Optional[str] = None,
    actor: str = "user",
    reason: str = "Dreams updated via UI",
    user_home: Optional[str] = None,
) -> DreamsSaveResult:
    if actor != "user":
        raise DreamsMutationForbiddenError(
            "AI must use the approval-gated identity mutation path. Direct Dreams API writes are blocked."
        )

    storage_path = resolve_dreams_path(user_home)
    audit_path = resolve_dreams_audit_path(user_home)
    normalized_markdown = _normalize_markdown(markdown_text)
    compiled = compile_dreams_markdown(normalized_markdown)

    with FileLockManager.lock(str(storage_path)):
        current_text = storage_path.read_text(encoding="utf-8") if storage_path.exists() else ""
        current_hash = sha256_text(current_text) if current_text else ""
        if expected_hash is not None and expected_hash != current_hash:
            raise DreamsConflictError(current_hash)

        new_hash = sha256_text(normalized_markdown)
        stored = StoredDreamsDocument(
            markdown_text=normalized_markdown,
            storage_path=str(storage_path.resolve()),
            content_hash=new_hash,
            compiled=compiled,
        )
        if new_hash == current_hash:
            return DreamsSaveResult(document=stored, changed=False)

        _atomic_write_text(storage_path, normalized_markdown)
        audit_entry = {
            "ts": _utc_now_iso(),
            "actor": actor,
            "action": "save",
            "reason": reason,
            "before_hash": current_hash,
            "after_hash": new_hash,
            "before_text": current_text,
            "after_text": normalized_markdown,
            "storage_path": str(storage_path.resolve()),
        }
        _append_audit_entry(audit_path, audit_entry)
        return DreamsSaveResult(document=stored, changed=True, audit_entry=audit_entry)


def rollback_dreams(
    audit_ts: str,
    *,
    actor: str = "user",
    user_home: Optional[str] = None,
) -> DreamsSaveResult:
    if actor != "user":
        raise DreamsMutationForbiddenError(
            "AI must use the approval-gated identity mutation path. Direct Dreams API writes are blocked."
        )

    storage_path = resolve_dreams_path(user_home)
    audit_path = resolve_dreams_audit_path(user_home)
    target_entry = find_dreams_audit_entry_by_ts(audit_ts, user_home=user_home)
    if target_entry is None:
        raise ValueError("No audit entry found for the requested rollback.")

    with FileLockManager.lock(str(storage_path)):
        current_text = storage_path.read_text(encoding="utf-8") if storage_path.exists() else ""
        current_hash = sha256_text(current_text) if current_text else ""
        expected_after_hash = str(target_entry.get("after_hash") or "")
        if expected_after_hash and current_hash != expected_after_hash:
            raise DreamsConflictError(current_hash)

        rollback_text = _normalize_markdown(str(target_entry.get("before_text") or build_default_dreams_markdown()))
        compiled = compile_dreams_markdown(rollback_text)
        new_hash = sha256_text(rollback_text)
        _atomic_write_text(storage_path, rollback_text)
        audit_entry = {
            "ts": _utc_now_iso(),
            "actor": actor,
            "action": "rollback",
            "reason": f"Rollback to before {audit_ts}",
            "rolled_back_ts": audit_ts,
            "before_hash": current_hash,
            "after_hash": new_hash,
            "before_text": current_text,
            "after_text": rollback_text,
            "storage_path": str(storage_path.resolve()),
        }
        _append_audit_entry(audit_path, audit_entry)
        stored = StoredDreamsDocument(
            markdown_text=rollback_text,
            storage_path=str(storage_path.resolve()),
            content_hash=new_hash,
            compiled=compiled,
        )
        return DreamsSaveResult(document=stored, changed=True, audit_entry=audit_entry)


def load_dreams_audit_entries(*, user_home: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    audit_path = resolve_dreams_audit_path(user_home)
    if not audit_path.exists():
        return []
    entries: List[Dict[str, Any]] = []
    try:
        with audit_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    entries.append(payload)
    except OSError:
        return []
    return list(reversed(entries[-limit:]))


def find_dreams_audit_entry_by_ts(audit_ts: str, *, user_home: Optional[str] = None) -> Optional[Dict[str, Any]]:
    audit_path = resolve_dreams_audit_path(user_home)
    if not audit_path.exists():
        return None
    try:
        with audit_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict) and payload.get("ts") == audit_ts:
                    return payload
    except OSError:
        return None
    return None


def _build_stored_document(markdown_text: str, storage_path: Path) -> StoredDreamsDocument:
    normalized_markdown = _normalize_markdown(markdown_text)
    compiled = compile_dreams_markdown(normalized_markdown)
    return StoredDreamsDocument(
        markdown_text=normalized_markdown,
        storage_path=str(storage_path.resolve()),
        content_hash=sha256_text(normalized_markdown),
        compiled=compiled,
    )


def _normalize_markdown(markdown_text: str) -> str:
    normalized = normalize_text(markdown_text or "")
    normalized = normalized.rstrip() + "\n"
    return normalized


def _append_audit_entry(audit_path: Path, entry: Dict[str, Any]) -> None:
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
