from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Dict, Optional, Tuple

from server.engine.context_engine.entry_builders import build_entries_for_message, build_tombstone_entry
from server.engine.context_engine.freshness import synthesize_file_observation_entries_for_entries
from server.engine.context_engine.index_models import ContextIndexSearchHit, RebuildResult
from server.engine.context_engine.index_store import (
    fetch_entries,
    initialize_context_index,
    replace_message_entries,
    search_entries,
    upsert_tombstone_entry,
)
from server.engine.context_engine.mission_tracker import synthesize_mission_entries_for_entries
from server.engine.context_engine.mutation_store import update_chat_index_state
from server.engine.context_engine.mutation_tombstones import MutationTombstone
from server.engine.context_engine.outcome_memory import synthesize_outcome_entries_for_entries
from server.engine.context_engine.raw_history import load_raw_chat_history_with_path
from server.engine.context_engine.rebuild import build_history_snapshot, chat_requires_rebuild, rebuild_chat_index
from server.engine.context_engine.storage_paths import compute_chat_runtime_id, compute_workspace_id, normalize_chat_file

_RUNTIME_CACHE: Dict[Tuple[str, str, str], "SearchRuntime"] = {}
_RUNTIME_LOCK = Lock()


@dataclass(frozen=True)
class SearchRuntime:
    project_root: str
    relay_dir: str
    project_id: Optional[str] = None

    @property
    def workspace_id(self) -> str:
        return compute_workspace_id(self.project_root, self.project_id)

    def ensure_initialized(self) -> str:
        return initialize_context_index(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            project_id=self.project_id,
        )

    def index_saved_message(
        self,
        *,
        chat_file: str,
        message: Dict[str, object],
        workspace_dir: Optional[str] = None,
        chats_dir: Optional[str] = None,
    ) -> Tuple[str, ...]:
        normalized_chat = normalize_chat_file(chat_file)
        chat_runtime_id = compute_chat_runtime_id(self.workspace_id, normalized_chat)
        entries = build_entries_for_message(
            workspace_id=self.workspace_id,
            chat_file=normalized_chat,
            message=message,
        )
        base_entries = tuple(entries)
        entries = (
            base_entries
            + synthesize_outcome_entries_for_entries(base_entries)
            + synthesize_file_observation_entries_for_entries(base_entries, project_root=self.project_root)
            + synthesize_mission_entries_for_entries(base_entries)
        )
        entry_ids = replace_message_entries(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            chat_runtime_id=chat_runtime_id,
            message_id=str(message.get("id") or ""),
            entries=entries,
            project_id=self.project_id,
        )
        self._refresh_chat_snapshot(
            chat_file=normalized_chat,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
        )
        return entry_ids

    def mirror_tombstone(
        self,
        *,
        chat_file: str,
        tombstone: MutationTombstone,
        message_revision_hash: str = "",
    ) -> Tuple[str, ...]:
        normalized_chat = normalize_chat_file(chat_file)
        entry = build_tombstone_entry(
            workspace_id=self.workspace_id,
            chat_file=normalized_chat,
            tombstone=tombstone,
            message_revision_hash=message_revision_hash,
        )
        entries = (entry,) + synthesize_outcome_entries_for_entries((entry,))
        entry_ids = []
        for item in entries:
            entry_ids.append(
                upsert_tombstone_entry(
                    project_root=self.project_root,
                    relay_dir=self.relay_dir,
                    entry=item,
                    project_id=self.project_id,
                )
            )
        return tuple(entry_ids)

    def rebuild_chat(
        self,
        *,
        chat_file: str,
        workspace_dir: Optional[str] = None,
        chats_dir: Optional[str] = None,
    ) -> RebuildResult:
        return rebuild_chat_index(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            chat_file=chat_file,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
            project_id=self.project_id,
        )

    def ensure_chat_current(
        self,
        *,
        chat_file: str,
        workspace_dir: Optional[str] = None,
        chats_dir: Optional[str] = None,
    ) -> Optional[RebuildResult]:
        if not chat_requires_rebuild(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            chat_file=chat_file,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
            project_id=self.project_id,
        ):
            self.ensure_initialized()
            return None
        return self.rebuild_chat(
            chat_file=chat_file,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
        )

    def ensure_workspace_current(
        self,
        *,
        chats_dir: Optional[str],
        workspace_dir: Optional[str] = None,
    ) -> None:
        self.ensure_initialized()
        if not chats_dir:
            return
        chats_path = Path(chats_dir)
        if not chats_path.exists():
            return
        # Dotfile sidecars (.fork-backup-*.json) are not chats; pathlib.glob
        # matches hidden files, so guard explicitly (2026-06-11 fix).
        for chat_path in sorted(p for p in chats_path.glob("*.json") if not p.name.startswith(".")):
            self.ensure_chat_current(
                chat_file=chat_path.name,
                workspace_dir=workspace_dir,
                chats_dir=chats_dir,
            )

    def search(
        self,
        *,
        query: str,
        chat_file: Optional[str] = None,
        limit: int = 10,
        include_blocked: bool = False,
        workspace_dir: Optional[str] = None,
        chats_dir: Optional[str] = None,
    ) -> Tuple[ContextIndexSearchHit, ...]:
        if chat_file:
            self.ensure_chat_current(
                chat_file=chat_file,
                workspace_dir=workspace_dir,
                chats_dir=chats_dir,
            )
        else:
            self.ensure_workspace_current(chats_dir=chats_dir, workspace_dir=workspace_dir)
        return search_entries(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            query=query,
            chat_file=normalize_chat_file(chat_file) if chat_file else None,
            limit=limit,
            project_id=self.project_id,
            include_blocked=include_blocked,
        )

    def _refresh_chat_snapshot(
        self,
        *,
        chat_file: str,
        workspace_dir: Optional[str] = None,
        chats_dir: Optional[str] = None,
    ) -> None:
        raw_messages, chat_path = load_raw_chat_history_with_path(
            chat_file,
            workspace_dir=workspace_dir,
            chats_dir=chats_dir,
            relay_dir=self.relay_dir,
        )
        snapshot = build_history_snapshot(raw_messages)
        update_chat_index_state(
            project_root=self.project_root,
            relay_dir=self.relay_dir,
            chat_file=chat_file,
            index_state={
                **snapshot,
                "indexed_at": datetime.now(timezone.utc).isoformat(),
                "chat_file": normalize_chat_file(chat_file),
                "chat_path": str(chat_path),
                "sqlite_path": self.ensure_initialized(),
                "entry_count": len(
                    fetch_entries(
                        project_root=self.project_root,
                        relay_dir=self.relay_dir,
                        chat_file=normalize_chat_file(chat_file),
                        project_id=self.project_id,
                        include_blocked=True,
                    )
                ),
            },
            project_id=self.project_id,
        )


def get_search_runtime(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> SearchRuntime:
    cache_key = (str(project_root), str(relay_dir), str(project_id or ""))
    with _RUNTIME_LOCK:
        runtime = _RUNTIME_CACHE.get(cache_key)
        if runtime is None:
            runtime = SearchRuntime(project_root=str(project_root), relay_dir=str(relay_dir), project_id=project_id)
            _RUNTIME_CACHE[cache_key] = runtime
    return runtime


def index_saved_user_message(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    message: Dict[str, object],
    project_id: Optional[str] = None,
    chats_dir: Optional[str] = None,
) -> Tuple[str, ...]:
    return get_search_runtime(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ).index_saved_message(chat_file=chat_file, message=message, chats_dir=chats_dir)


def index_saved_assistant_message(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    message: Dict[str, object],
    project_id: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
) -> Tuple[str, ...]:
    return get_search_runtime(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ).index_saved_message(
        chat_file=chat_file,
        message=message,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
    )


def index_saved_system_event(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    message: Dict[str, object],
    project_id: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    chats_dir: Optional[str] = None,
) -> Tuple[str, ...]:
    return get_search_runtime(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ).index_saved_message(
        chat_file=chat_file,
        message=message,
        workspace_dir=workspace_dir,
        chats_dir=chats_dir,
    )


def mirror_mutation_tombstone(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    tombstone: MutationTombstone,
    message_revision_hash: str = "",
    project_id: Optional[str] = None,
) -> Tuple[str, ...]:
    return get_search_runtime(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ).mirror_tombstone(
        chat_file=chat_file,
        tombstone=tombstone,
        message_revision_hash=message_revision_hash,
    )


def search_chat_index_results(
    *,
    project_root: str,
    relay_dir: str,
    query: str,
    chat_file: Optional[str] = None,
    limit: int = 10,
    project_id: Optional[str] = None,
    chats_dir: Optional[str] = None,
) -> Tuple[Dict[str, object], ...]:
    hits = get_search_runtime(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    ).search(
        query=query,
        chat_file=chat_file,
        limit=limit,
        include_blocked=True,
        chats_dir=chats_dir,
    )
    if chats_dir and not chat_file:
        existing = {path.name for path in Path(chats_dir).glob("*.json") if not path.name.startswith(".")}
        hits = tuple(hit for hit in hits if hit.entry.chat_file in existing)
    return tuple(_format_search_result(hit, query) for hit in hits)


def _format_search_result(hit: ContextIndexSearchHit, query: str) -> Dict[str, object]:
    snippet, match_start, match_length = _build_snippet(hit.entry.text or hit.entry.summary, query)
    return {
        "chat_file": hit.entry.chat_file,
        "message_id": hit.entry.message_id,
        "role": _entry_role(hit),
        "sender": _entry_sender(hit),
        "snippet": snippet,
        "match_start": match_start,
        "match_length": match_length,
        "timestamp": hit.entry.source_timestamp,
        "kind": hit.entry.kind,
        "primary_path": hit.entry.primary_path,
        "score": hit.score,
    }


def _entry_role(hit: ContextIndexSearchHit) -> str:
    if hit.entry.kind == "user_request":
        return "user"
    if hit.entry.kind in {"assistant_note", "tool_recall"}:
        return "assistant"
    return "system"


def _entry_sender(hit: ContextIndexSearchHit) -> str:
    if hit.entry.kind == "user_request":
        return "User"
    if hit.entry.kind == "assistant_note":
        return str(hit.entry.state.get("author") or "assistant")
    if hit.entry.kind == "tool_recall":
        return str(hit.entry.state.get("author") or "assistant")
    return "system"


def _build_snippet(text: str, query: str) -> Tuple[str, int, int]:
    content = str(text or "").strip()
    clean = " ".join(content.split())
    query_text = str(query or "").strip()
    if not clean:
        return "", 0, len(query_text)
    match_pos = clean.lower().find(query_text.lower()) if query_text else -1
    if match_pos < 0:
        snippet = clean[:200] + ("…" if len(clean) > 200 else "")
        return snippet, 0, len(query_text)
    start = max(0, match_pos - 100)
    end = min(len(clean), match_pos + len(query_text) + 100)
    snippet = clean[start:end]
    prefix = 1 if start > 0 else 0
    if start > 0:
        snippet = "…" + snippet
    if end < len(clean):
        snippet = snippet + "…"
    return snippet, match_pos - start + prefix, len(query_text)
