import json
import sqlite3
from contextlib import contextmanager
from typing import Any
from .config import settings


@contextmanager
def connect():
    """Open a thread-safe SQLite connection with foreign keys and WAL enabled."""
    conn = sqlite3.connect(settings.database_path, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def _ensure_columns(conn: sqlite3.Connection, table: str, migrations: list[tuple[str, str]]) -> None:
    cols = _existing_columns(conn, table)
    for col_name, col_def in migrations:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_db() -> None:
    """Create and migrate all SQLite tables and indexes idempotently."""
    with connect() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                summary TEXT DEFAULT '',
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT DEFAULT '{}',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                conversation_id TEXT,
                file_type TEXT DEFAULT '',
                file_size INTEGER DEFAULT 0,
                sha256 TEXT DEFAULT '',
                scope TEXT DEFAULT 'conversation',
                page_count INTEGER DEFAULT 1,
                chunk_count INTEGER DEFAULT 0,
                summary TEXT DEFAULT '',
                entities_json TEXT DEFAULT '[]',
                status TEXT DEFAULT 'INDEXED',
                error_message TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                page_number INTEGER DEFAULT 1,
                section_title TEXT DEFAULT '',
                content TEXT NOT NULL,
                keywords TEXT DEFAULT '',
                embedding TEXT,
                FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                conversation_id TEXT,
                file_type TEXT DEFAULT 'csv',
                file_size INTEGER DEFAULT 0,
                row_count INTEGER DEFAULT 0,
                col_count INTEGER DEFAULT 0,
                profile_json TEXT DEFAULT '{}',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                conversation_id TEXT,
                parent_task_id TEXT,
                agent_name TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                input_summary TEXT DEFAULT '',
                output_summary TEXT DEFAULT '',
                confidence REAL DEFAULT 0.0,
                error_message TEXT DEFAULT '',
                duration_ms INTEGER DEFAULT 0,
                prompt_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                started_at TEXT DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                run_id TEXT,
                agent_name TEXT NOT NULL,
                level TEXT DEFAULT 'INFO',
                message TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS execution_plans (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                conversation_id TEXT,
                objective TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                status TEXT DEFAULT 'PENDING',
                replanned_count INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS memory_items (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL DEFAULT 'conversation',
                conversation_id TEXT,
                memory_key TEXT NOT NULL,
                content TEXT NOT NULL,
                tags_json TEXT DEFAULT '[]',
                pinned INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS user_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS embedding_cache (
                text_hash TEXT PRIMARY KEY,
                model_name TEXT NOT NULL,
                embedding TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        # Safe additive migrations for existing databases
        _ensure_columns(
            c,
            "conversations",
            [("summary", "TEXT DEFAULT ''"), ("updated_at", "TEXT DEFAULT ''")],
        )
        c.execute("UPDATE conversations SET updated_at = created_at WHERE updated_at IS NULL OR updated_at = ''")
        _ensure_columns(c, "messages", [("metadata_json", "TEXT DEFAULT '{}'")] )
        _ensure_columns(
            c,
            "documents",
            [
                ("file_type", "TEXT DEFAULT ''"),
                ("file_size", "INTEGER DEFAULT 0"),
                ("sha256", "TEXT DEFAULT ''"),
                ("scope", "TEXT DEFAULT 'conversation'"),
                ("page_count", "INTEGER DEFAULT 1"),
                ("chunk_count", "INTEGER DEFAULT 0"),
                ("summary", "TEXT DEFAULT ''"),
                ("entities_json", "TEXT DEFAULT '[]'"),
                ("status", "TEXT DEFAULT 'INDEXED'"),
                ("error_message", "TEXT DEFAULT ''"),
            ],
        )
        _ensure_columns(
            c,
            "chunks",
            [
                ("page_number", "INTEGER DEFAULT 1"),
                ("section_title", "TEXT DEFAULT ''"),
                ("keywords", "TEXT DEFAULT ''"),
            ],
        )

        c.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_documents_conv ON documents(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_documents_sha ON documents(sha256);
            CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);
            CREATE INDEX IF NOT EXISTS idx_datasets_conv ON datasets(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_task ON agent_runs(task_id);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_conv ON agent_runs(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_agent ON agent_runs(agent_name);
            CREATE INDEX IF NOT EXISTS idx_agent_logs_task ON agent_logs(task_id);
            CREATE INDEX IF NOT EXISTS idx_memory_scope_conv ON memory_items(scope, conversation_id);
            """
        )


def get_setting(key: str, default: Any = None) -> Any:
    with connect() as c:
        row = c.execute("SELECT value_json FROM user_settings WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value_json"])
    except Exception:
        return default


def set_setting(key: str, value: Any) -> None:
    payload = json.dumps(value)
    with connect() as c:
        c.execute(
            """
            INSERT INTO user_settings(key, value_json, updated_at)
            VALUES(?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, payload),
        )
