
import sqlite3
import json
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime
from contextlib import contextmanager

class MemoryStore:
    """
    Persistence Layer for HyperRelay (The Hippocampus).
    Layer 2 of Ghost Memory Architecture.
    
    Manages a SQLite database with FTS5 for full-text search of chat history.
    """
    
    def __init__(self, workspace_path: str):
        self.workspace_root = Path(workspace_path).resolve()
        # Phase 18 M0: Use centralized storage_paths for .pinpals/ consolidation
        from server.engine.storage_paths import memory_db_path
        self.db_path = memory_db_path(str(self.workspace_root))
        self.db_dir = self.db_path.parent
        
        self._ensure_directory()
        self._init_db()
        
    def _ensure_directory(self):
        """Ensure parent directory of memory.db exists."""
        self.db_dir.mkdir(parents=True, exist_ok=True)
        
    @contextmanager
    def _get_conn(self):
        """
        Get a thread-safe database connection.
        Enables WAL mode for better concurrency.
        """
        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=5.0)
            conn.row_factory = sqlite3.Row
            # Enable Write-Ahead Logging for concurrency safety
            conn.execute("PRAGMA journal_mode=WAL;") 
            yield conn
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            raise e
        finally:
            if conn:
                conn.close()

    def _init_db(self):
        """Initialize database schema idempotently."""
        schema_messages = """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            role TEXT NOT NULL,
            agent_name TEXT,
            content TEXT NOT NULL,
            token_count INTEGER,
            tool_name TEXT,
            tool_success BOOLEAN,
            file_paths TEXT
        );
        """
        
        schema_fts = """
        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
            content,
            content='messages',
            content_rowid='id'
        );
        """
        
        # Triggers for FTS Sync
        # Note: 'INSERT OR REPLACE' isn't standard trigger syntax, handling separately
        triggers = [
            """
            CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
                INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
            END;
            """
        ]
        
        schema_sessions = """
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            ended_at DATETIME,
            workspace_path TEXT,
            total_messages INTEGER DEFAULT 0,
            summary TEXT
        );
        """
        
        indices = [
            "CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);",
            "CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);"
        ]
        
        try:
            with self._get_conn() as conn:
                conn.execute(schema_messages)
                conn.execute(schema_fts)
                for trigger in triggers:
                    conn.execute(trigger)
                conn.execute(schema_sessions)
                for index in indices:
                    conn.execute(index)
        except Exception as e:
            print(f"❌ [MemoryStore] Schema initialization failed: {e}")

    def start_session(self, session_id: str):
        """Record the start of a new session."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO sessions (session_id, workspace_path)
                    VALUES (?, ?)
                    """,
                    (session_id, str(self.workspace_root))
                )
        except Exception as e:
             print(f"⚠️ [MemoryStore] Failed to start session: {e}")

    def log_message(
        self, 
        session_id: str, 
        role: str, 
        content: str, 
        agent_name: Optional[str] = None,
        tool_name: Optional[str] = None,
        file_paths: Optional[List[str]] = None
    ):
        """
        Log a message to the permanent archive.
        
        Args:
            session_id: Current session UUID
            role: 'user', 'assistant', 'system', 'tool'
            content: Text content
            agent_name: Name of agent (if applicable)
            tool_name: Name of tool (if applicable)
            file_paths: List of files touched/referenced
        """
        if not content:
            return

        try:
            files_json = json.dumps(file_paths) if file_paths else None
            
            with self._get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO messages (
                        session_id, role, content, agent_name, 
                        tool_name, file_paths
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, role, content, agent_name, tool_name, files_json)
                )
                
                # Update session count
                conn.execute(
                    """
                    UPDATE sessions 
                    SET total_messages = total_messages + 1 
                    WHERE session_id = ?
                    """,
                    (session_id,)
                )
        except Exception as e:
            print(f"⚠️ [MemoryStore] Failed to log message: {e}")

    def search(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        """
        Search chat history using FTS5.
        
        Returns:
            List of dicts containing message content and metadata.
        """
        try:
            with self._get_conn() as conn:
                # Use snippet for highlighting? Maybe later. For now complete rows.
                # JOIN sessions to get date.
                cursor = conn.execute(
                    """
                    SELECT 
                        m.content, 
                        m.role, 
                        m.timestamp, 
                        m.session_id, 
                        s.started_at
                    FROM messages m
                    JOIN messages_fts f ON m.id = f.rowid
                    LEFT JOIN sessions s ON m.session_id = s.session_id
                    WHERE messages_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (query, limit)
                )
                
                results = []
                for row in cursor:
                    results.append({
                        "content": row["content"],
                        "role": row["role"],
                        "timestamp": row["timestamp"],
                        "session_id": row["session_id"],
                        "session_date": row["started_at"]
                    })
                return results
                
        except Exception as e:
            print(f"⚠️ [MemoryStore] Search failed: {e}")
            return []
