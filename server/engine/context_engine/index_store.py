from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry, ContextIndexSearchHit, INDEX_SCHEMA_VERSION, importance_rank
from server.engine.context_engine.storage_paths import normalize_chat_file, resolve_context_index_path

_FTS_METADATA_KEY = "fts_enabled"
_SCHEMA_METADATA_KEY = "schema_version"


@contextmanager
def _open_connection(index_path: Path):
    connection = sqlite3.connect(str(index_path))
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _resolve_index_path(project_root: str, relay_dir: str, project_id: Optional[str] = None) -> Path:
    return resolve_context_index_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )


def initialize_context_index(
    *,
    project_root: str,
    relay_dir: str,
    project_id: Optional[str] = None,
) -> str:
    index_path = _resolve_index_path(project_root, relay_dir, project_id)
    with _open_connection(index_path) as connection:
        _ensure_schema(connection)
    return str(index_path)


def replace_message_entries(
    *,
    project_root: str,
    relay_dir: str,
    chat_runtime_id: str,
    message_id: str,
    entries: Sequence[ContextIndexEntry],
    project_id: Optional[str] = None,
) -> Tuple[str, ...]:
    index_path = _resolve_index_path(project_root, relay_dir, project_id)
    with _open_connection(index_path) as connection:
        _ensure_schema(connection)
        _delete_message_entries_tx(connection, chat_runtime_id=chat_runtime_id, message_id=message_id)
        _upsert_entries_tx(connection, entries)
    return tuple(entry.entry_id for entry in entries)


def upsert_tombstone_entry(
    *,
    project_root: str,
    relay_dir: str,
    entry: ContextIndexEntry,
    project_id: Optional[str] = None,
) -> str:
    index_path = _resolve_index_path(project_root, relay_dir, project_id)
    with _open_connection(index_path) as connection:
        _ensure_schema(connection)
        _upsert_entries_tx(connection, [entry])
    return entry.entry_id


def replace_chat_entries(
    *,
    project_root: str,
    relay_dir: str,
    chat_runtime_id: str,
    entries: Sequence[ContextIndexEntry],
    project_id: Optional[str] = None,
) -> Tuple[str, ...]:
    index_path = _resolve_index_path(project_root, relay_dir, project_id)
    with _open_connection(index_path) as connection:
        _ensure_schema(connection)
        _delete_chat_entries_tx(connection, chat_runtime_id=chat_runtime_id)
        _upsert_entries_tx(connection, entries)
    return tuple(entry.entry_id for entry in entries)


def fetch_entries(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: Optional[str] = None,
    message_id: Optional[str] = None,
    kind: Optional[str] = None,
    project_id: Optional[str] = None,
    include_blocked: bool = True,
    limit: Optional[int] = None,
) -> Tuple[ContextIndexEntry, ...]:
    index_path = resolve_context_index_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    if not index_path.exists():
        return ()

    normalized_chat = normalize_chat_file(chat_file) if chat_file else None
    clauses = []
    params: List[object] = []
    if normalized_chat:
        clauses.append("chat_file = ?")
        params.append(normalized_chat)
    if message_id:
        clauses.append("message_id = ?")
        params.append(message_id)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if not include_blocked:
        clauses.append("blocks_positive_recall = 0")

    sql = "SELECT * FROM entries"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY source_timestamp ASC, message_id ASC, ordinal ASC, entry_id ASC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))

    with _open_connection(index_path) as connection:
        rows = connection.execute(sql, params).fetchall()
    return tuple(ContextIndexEntry.from_db_row(dict(row)) for row in rows)


def search_entries(
    *,
    project_root: str,
    relay_dir: str,
    query: str,
    chat_file: Optional[str] = None,
    limit: int = 10,
    project_id: Optional[str] = None,
    include_blocked: bool = False,
) -> Tuple[ContextIndexSearchHit, ...]:
    search_text = str(query or "").strip()
    if not search_text:
        return ()

    normalized_chat = normalize_chat_file(chat_file) if chat_file else None
    index_path = resolve_context_index_path(
        project_root=project_root,
        relay_dir=relay_dir,
        project_id=project_id,
    )
    if not index_path.exists():
        return ()

    with _open_connection(index_path) as connection:
        _ensure_schema(connection)
        if _fts_enabled(connection):
            try:
                return _search_entries_fts(
                    connection,
                    query=search_text,
                    chat_file=normalized_chat,
                    limit=limit,
                    include_blocked=include_blocked,
                )
            except sqlite3.OperationalError:
                pass
        return _search_entries_like(
            connection,
            query=search_text,
            chat_file=normalized_chat,
            limit=limit,
            include_blocked=include_blocked,
        )


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS entries (
            entry_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            chat_runtime_id TEXT NOT NULL,
            chat_file TEXT NOT NULL,
            message_id TEXT NOT NULL,
            turn_id INTEGER,
            kind TEXT NOT NULL,
            ordinal INTEGER NOT NULL DEFAULT 0,
            text TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            importance TEXT NOT NULL DEFAULT 'low',
            freshness TEXT NOT NULL DEFAULT '',
            primary_path TEXT NOT NULL DEFAULT '',
            paths_json TEXT NOT NULL DEFAULT '[]',
            signal_tags_json TEXT NOT NULL DEFAULT '[]',
            symbol_hints_json TEXT NOT NULL DEFAULT '[]',
            tool_call_id TEXT NOT NULL DEFAULT '',
            is_error INTEGER NOT NULL DEFAULT 0,
            blocks_positive_recall INTEGER NOT NULL DEFAULT 0,
            negative_prior INTEGER NOT NULL DEFAULT 0,
            source_timestamp TEXT NOT NULL DEFAULT '',
            message_revision_hash TEXT NOT NULL DEFAULT '',
            state_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_entries_chat_runtime ON entries(chat_runtime_id, message_id, ordinal)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_entries_chat_file ON entries(chat_file, kind, source_timestamp)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_entries_primary_path ON entries(primary_path)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_entries_negative_prior ON entries(negative_prior, blocks_positive_recall)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    _set_metadata(connection, _SCHEMA_METADATA_KEY, str(INDEX_SCHEMA_VERSION))
    try:
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                entry_id UNINDEXED,
                text,
                summary,
                primary_path,
                signal_tags
            )
            """
        )
        _set_metadata(connection, _FTS_METADATA_KEY, "1")
    except sqlite3.OperationalError:
        _set_metadata(connection, _FTS_METADATA_KEY, "0")


def _set_metadata(connection: sqlite3.Connection, key: str, value: str) -> None:
    connection.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES(?, ?)", (key, value))


def _fts_enabled(connection: sqlite3.Connection) -> bool:
    row = connection.execute("SELECT value FROM metadata WHERE key = ?", (_FTS_METADATA_KEY,)).fetchone()
    return bool(row and str(row[0]) == "1")


def _delete_message_entries_tx(
    connection: sqlite3.Connection,
    *,
    chat_runtime_id: str,
    message_id: str,
) -> None:
    rows = connection.execute(
        "SELECT entry_id FROM entries WHERE chat_runtime_id = ? AND message_id = ?",
        (chat_runtime_id, message_id),
    ).fetchall()
    entry_ids = [str(row[0]) for row in rows]
    if entry_ids:
        _delete_fts_entries_tx(connection, entry_ids)
    connection.execute(
        "DELETE FROM entries WHERE chat_runtime_id = ? AND message_id = ?",
        (chat_runtime_id, message_id),
    )


def _delete_chat_entries_tx(connection: sqlite3.Connection, *, chat_runtime_id: str) -> None:
    rows = connection.execute(
        "SELECT entry_id FROM entries WHERE chat_runtime_id = ?",
        (chat_runtime_id,),
    ).fetchall()
    entry_ids = [str(row[0]) for row in rows]
    if entry_ids:
        _delete_fts_entries_tx(connection, entry_ids)
    connection.execute("DELETE FROM entries WHERE chat_runtime_id = ?", (chat_runtime_id,))


def _delete_fts_entries_tx(connection: sqlite3.Connection, entry_ids: Sequence[str]) -> None:
    if not entry_ids or not _fts_enabled(connection):
        return
    placeholders = ", ".join("?" for _ in entry_ids)
    connection.execute(f"DELETE FROM entries_fts WHERE entry_id IN ({placeholders})", list(entry_ids))


def _upsert_entries_tx(connection: sqlite3.Connection, entries: Sequence[ContextIndexEntry]) -> None:
    if not entries:
        return
    now = datetime.now(UTC).isoformat()
    for entry in entries:
        row = entry.to_db_row()
        row["updated_at"] = now
        connection.execute(
            """
            INSERT OR REPLACE INTO entries (
                entry_id,
                workspace_id,
                chat_runtime_id,
                chat_file,
                message_id,
                turn_id,
                kind,
                ordinal,
                text,
                summary,
                importance,
                freshness,
                primary_path,
                paths_json,
                signal_tags_json,
                symbol_hints_json,
                tool_call_id,
                is_error,
                blocks_positive_recall,
                negative_prior,
                source_timestamp,
                message_revision_hash,
                state_json,
                updated_at
            ) VALUES (
                :entry_id,
                :workspace_id,
                :chat_runtime_id,
                :chat_file,
                :message_id,
                :turn_id,
                :kind,
                :ordinal,
                :text,
                :summary,
                :importance,
                :freshness,
                :primary_path,
                :paths_json,
                :signal_tags_json,
                :symbol_hints_json,
                :tool_call_id,
                :is_error,
                :blocks_positive_recall,
                :negative_prior,
                :source_timestamp,
                :message_revision_hash,
                :state_json,
                :updated_at
            )
            """,
            row,
        )
        if _fts_enabled(connection):
            connection.execute("DELETE FROM entries_fts WHERE entry_id = ?", (entry.entry_id,))
            connection.execute(
                "INSERT INTO entries_fts(entry_id, text, summary, primary_path, signal_tags) VALUES(?, ?, ?, ?, ?)",
                (
                    entry.entry_id,
                    entry.text,
                    entry.summary,
                    entry.primary_path,
                    " ".join(entry.signal_tags),
                ),
            )


def _search_entries_fts(
    connection: sqlite3.Connection,
    *,
    query: str,
    chat_file: Optional[str],
    limit: int,
    include_blocked: bool,
) -> Tuple[ContextIndexSearchHit, ...]:
    tokens = [token for token in _tokenize_query(query) if token]
    if not tokens: return ()
    fts_query = " OR ".join(tokens)
    clauses = ["entries_fts MATCH ?"]
    params: List[object] = [fts_query]
    if chat_file:
        clauses.append("e.chat_file = ?")
        params.append(chat_file)
    if not include_blocked:
        clauses.append("e.blocks_positive_recall = 0")
    sql = (
        "SELECT e.*, bm25(entries_fts) AS score "
        "FROM entries_fts JOIN entries e ON e.entry_id = entries_fts.entry_id "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY score ASC, e.source_timestamp DESC LIMIT ?"
    )
    params.append(int(limit))
    rows = connection.execute(sql, params).fetchall()
    hits = [
        ContextIndexSearchHit(
            entry=ContextIndexEntry.from_db_row(dict(row)),
            score=float(-(row["score"] or 0.0)),
        )
        for row in rows
    ]
    return tuple(hits)


def _search_entries_like(
    connection: sqlite3.Connection,
    *,
    query: str,
    chat_file: Optional[str],
    limit: int,
    include_blocked: bool,
) -> Tuple[ContextIndexSearchHit, ...]:
    clauses = []
    params: List[object] = []
    if chat_file:
        clauses.append("chat_file = ?")
        params.append(chat_file)
    if not include_blocked:
        clauses.append("blocks_positive_recall = 0")

    sql = "SELECT * FROM entries"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    rows = connection.execute(sql, params).fetchall()

    hits: List[ContextIndexSearchHit] = []
    for row in rows:
        entry = ContextIndexEntry.from_db_row(dict(row))
        score = _score_entry(entry, query)
        if score > 0:
            hits.append(ContextIndexSearchHit(entry=entry, score=score))
    hits.sort(key=lambda item: (item.score, importance_rank(item.entry.importance), item.entry.source_timestamp), reverse=True)
    return tuple(hits[:limit])


def _score_entry(entry: ContextIndexEntry, query: str) -> float:
    tokens = _tokenize_query(query)
    haystacks = [
        entry.summary.lower(),
        entry.text.lower(),
        entry.primary_path.lower(),
        " ".join(entry.signal_tags).lower(),
    ]
    score = 0.0
    for token in tokens:
        if token in haystacks[0]:
            score += 4.0
        if token in haystacks[1]:
            score += 3.0
        if token in haystacks[2]:
            score += 2.5
        if token in haystacks[3]:
            score += 1.0
    if score > 0:
        score += importance_rank(entry.importance) * 0.1
    return score


def _tokenize_query(query: str) -> Tuple[str, ...]:
    normalized = []
    current = []
    for char in str(query or "").lower():
        if char.isalnum() or char in {"_", "-", "/", "."}:
            current.append(char)
        elif current:
            token = "".join(current).strip()
            if token:
                normalized.append(token)
            current = []
    if current:
        token = "".join(current).strip()
        if token:
            normalized.append(token)
    seen = []
    for token in normalized:
        if token not in seen:
            seen.append(token)
    return tuple(seen)
