from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import get_settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id, id DESC);

        CREATE TABLE IF NOT EXISTS memory_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            session_id TEXT,
            scope TEXT NOT NULL,
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            importance INTEGER NOT NULL DEFAULT 3,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_memory_workspace ON memory_items(workspace_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_memory_session2 ON memory_items(session_id, id DESC);

        CREATE TABLE IF NOT EXISTS workspaces (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_sessions (
            id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_app_sessions_workspace ON app_sessions(workspace_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS workspace_files (
            id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            storage_path TEXT NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_workspace_files_workspace ON workspace_files(workspace_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS workspace_vector_stores (
            workspace_id TEXT PRIMARY KEY,
            vector_store_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS prepared_segment_index (
            workspace_id TEXT NOT NULL,
            segment_id TEXT NOT NULL,
            collection_name TEXT NOT NULL,
            segment_path TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            openai_file_id TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            PRIMARY KEY (workspace_id, segment_id)
        );
        CREATE INDEX IF NOT EXISTS idx_prepared_segment_workspace ON prepared_segment_index(workspace_id, collection_name);

        CREATE TABLE IF NOT EXISTS workspace_folders (
            workspace_id TEXT NOT NULL,
            path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (workspace_id, path)
        );
        CREATE INDEX IF NOT EXISTS idx_workspace_folders_workspace ON workspace_folders(workspace_id, path);

        CREATE TABLE IF NOT EXISTS workspace_instructions (
            workspace_id TEXT NOT NULL,
            folder_path TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (workspace_id, folder_path)
        );
        CREATE INDEX IF NOT EXISTS idx_workspace_instructions_workspace ON workspace_instructions(workspace_id, folder_path);

        CREATE TABLE IF NOT EXISTS file_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            file_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            text TEXT NOT NULL,
            source_label TEXT NOT NULL,
            embedding_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_file_chunks_workspace ON file_chunks(workspace_id, file_id);

        CREATE TABLE IF NOT EXISTS gmail_credentials (
            session_id TEXT PRIMARY KEY,
            credentials_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS google_credentials (
            workspace_id TEXT PRIMARY KEY,
            credentials_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS contacts (
            id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            name TEXT NOT NULL,
            email TEXT NOT NULL COLLATE NOCASE,
            UNIQUE(workspace_id, email)
        );

        CREATE TABLE IF NOT EXISTS oauth_states (
            state TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS background_jobs (
            id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            prompt TEXT NOT NULL,
            cadence_minutes INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            next_run_at TEXT NOT NULL,
            last_run_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_background_jobs_due ON background_jobs(enabled, next_run_at);

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_workspace ON notifications(workspace_id, is_read, id DESC);

        CREATE TABLE IF NOT EXISTS session_snapshots (
            session_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            history_json TEXT NOT NULL,
            compacted_at TEXT,
            updated_at TEXT NOT NULL
        );
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(workspace_files)")}
        for name, default in (
            ("relative_path", ""), ("project", ""), ("solution", ""),
            ("file_kind", "document"), ("chart_title", ""),
            ("openai_file_id", ""), ("index_status", "pending"), ("index_error", ""),
        ):
            if name not in columns:
                conn.execute(f"ALTER TABLE workspace_files ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'")
        oauth_columns = {row["name"] for row in conn.execute("PRAGMA table_info(oauth_states)")}
        if "code_verifier" not in oauth_columns:
            conn.execute("ALTER TABLE oauth_states ADD COLUMN code_verifier TEXT")
        conn.execute("UPDATE workspace_files SET relative_path=filename WHERE relative_path=''")
        # One-time conversion of previously uploaded Project/Solution paths.
        # Keep logical names, file IDs, storage files, and embeddings intact.
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
        # Gmail and Calendar share one Google OAuth grant. Keep the legacy table
        # readable during migration, but make the provider-level table canonical.
        conn.execute(
            "INSERT OR IGNORE INTO google_credentials(workspace_id, credentials_json, updated_at) "
            "SELECT session_id, credentials_json, updated_at FROM gmail_credentials"
        )
        migration = "solution_project_paths_v1"
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (migration,)).fetchone():
            rows = conn.execute("SELECT id, relative_path, project, solution FROM workspace_files WHERE project<>'' AND solution<>''").fetchall()
            for row in rows:
                old_path = row["relative_path"]
                prefix = f"{row['project']}/{row['solution']}/"
                if not old_path.startswith(prefix):
                    continue
                new_path = f"{row['solution']}/{row['project']}/" + old_path[len(prefix):]
                conn.execute("UPDATE workspace_files SET relative_path=? WHERE id=?", (new_path, row["id"]))
                old_header = f"File: {old_path}\n"
                new_header = f"File: {new_path}\n"
                conn.execute(
                    "UPDATE file_chunks SET text=? || substr(text, ?) WHERE file_id=? AND substr(text, 1, ?)=?",
                    (new_header, len(old_header) + 1, row["id"], len(old_header), old_header),
                )
            conn.execute("INSERT INTO schema_migrations(name) VALUES (?)", (migration,))
        # Materialize every parent directory so older uploads appear in the
        # free-form folder browser and empty folders can be stored alongside them.
        for row in conn.execute("SELECT workspace_id, relative_path, created_at FROM workspace_files").fetchall():
            parts = row["relative_path"].split("/")[:-1]
            for end in range(1, len(parts) + 1):
                conn.execute(
                    "INSERT OR IGNORE INTO workspace_folders(workspace_id, path, created_at) VALUES (?, ?, ?)",
                    (row["workspace_id"], "/".join(parts[:end]), row["created_at"]),
                )
        conn.commit()


@contextmanager
def connect():
    conn = sqlite3.connect(get_settings().db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def ensure_workspace(workspace_id: str, name: str = "My Workspace") -> dict:
    now = _now()
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO workspaces(id, name, created_at) VALUES (?, ?, ?)", (workspace_id, name, now))
        row = conn.execute("SELECT * FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        conn.commit()
    return dict(row)


def ensure_app_session(session_id: str, workspace_id: str, title: str = "New conversation") -> dict:
    now = _now()
    ensure_workspace(workspace_id)
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO app_sessions(id, workspace_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, workspace_id, title, now, now),
        )
        conn.execute("UPDATE app_sessions SET updated_at=? WHERE id=?", (now, session_id))
        row = conn.execute("SELECT * FROM app_sessions WHERE id=?", (session_id,)).fetchone()
        conn.commit()
    return dict(row)


def list_app_sessions(workspace_id: str, limit: int = 20) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM app_sessions WHERE workspace_id=? ORDER BY updated_at DESC LIMIT ?", (workspace_id, limit)).fetchall()
    return [dict(r) for r in rows]


def add_scoped_memory(workspace_id: str, session_id: str, scope: str, kind: str, content: str, importance: int = 3) -> dict:
    created_at = _now()
    session_value = session_id if scope == "session" else None
    with connect() as conn:
        cursor = conn.execute(
            "INSERT INTO memory_items(workspace_id, session_id, scope, kind, content, importance, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (workspace_id, session_value, scope, kind, content, importance, created_at),
        )
        conn.commit()
    return {"id": cursor.lastrowid, "workspace_id": workspace_id, "session_id": session_value, "scope": scope, "kind": kind, "content": content, "importance": importance, "created_at": created_at}


def list_scoped_memories(workspace_id: str, session_id: str, query: str | None = None, limit: int = 30) -> list[dict]:
    clauses = ["workspace_id=?", "(scope='workspace' OR session_id=?)"]
    params: list = [workspace_id, session_id]
    if query:
        clauses.append("lower(content) LIKE ?")
        params.append(f"%{query.lower()}%")
    params.append(limit)
    sql = f"SELECT * FROM memory_items WHERE {' AND '.join(clauses)} ORDER BY importance DESC, id DESC LIMIT ?"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def create_file_record(workspace_id: str, file_id: str, filename: str, mime_type: str, size_bytes: int, storage_path: str, chunk_count: int, *, relative_path: str = "", project: str = "", solution: str = "", file_kind: str = "document", chart_title: str = "", openai_file_id: str = "", index_status: str = "pending", index_error: str = "", chunks: list[dict] | None = None) -> dict:
    created_at = _now()
    logical_path = relative_path or filename
    with connect() as conn:
        path_parts = logical_path.split("/")
        parent_paths = ["/".join(path_parts[:end]) for end in range(1, len(path_parts))]
        if conn.execute(
            "SELECT 1 FROM workspace_folders WHERE workspace_id=? AND path=? LIMIT 1",
            (workspace_id, logical_path),
        ).fetchone():
            raise ValueError("A folder already uses this file path")
        if parent_paths:
            placeholders = ",".join("?" for _ in parent_paths)
            if conn.execute(
                f"SELECT 1 FROM workspace_files WHERE workspace_id=? AND relative_path IN ({placeholders}) LIMIT 1",
                (workspace_id, *parent_paths),
            ).fetchone():
                raise ValueError("A file already uses part of this file path")
        for parent_path in parent_paths:
            conn.execute(
                "INSERT OR IGNORE INTO workspace_folders(workspace_id, path, created_at) VALUES (?, ?, ?)",
                (workspace_id, parent_path, created_at),
            )
        conn.execute(
            "INSERT INTO workspace_files(id, workspace_id, filename, mime_type, size_bytes, storage_path, chunk_count, created_at, relative_path, project, solution, file_kind, chart_title, openai_file_id, index_status, index_error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, workspace_id, filename, mime_type, size_bytes, storage_path, chunk_count, created_at, logical_path, project, solution, file_kind, chart_title, openai_file_id, index_status, index_error),
        )
        if chunks:
            conn.executemany(
                "INSERT INTO file_chunks(workspace_id, file_id, chunk_index, text, source_label, embedding_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(workspace_id, file_id, c["chunk_index"], c["text"], c["source_label"], c["embedding_json"], created_at) for c in chunks],
            )
        conn.commit()
    return {"relative_path": logical_path, "project": project, "solution": solution, "file_kind": file_kind, "chart_title": chart_title, "openai_file_id": openai_file_id, "index_status": index_status, "index_error": index_error, "id": file_id, "workspace_id": workspace_id, "filename": filename, "mime_type": mime_type, "size_bytes": size_bytes, "chunk_count": chunk_count, "created_at": created_at}


def create_workspace_folder(workspace_id: str, path: str) -> dict:
    created_at = _now()
    parts = path.split("/")
    paths = ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]
    with connect() as conn:
        file_paths = {row["relative_path"] for row in conn.execute(
            "SELECT relative_path FROM workspace_files WHERE workspace_id=?",
            (workspace_id,),
        ).fetchall()}
        if any(candidate in file_paths for candidate in paths):
            raise ValueError("A file already uses part of this folder path")
        for folder_path in paths:
            conn.execute(
                "INSERT OR IGNORE INTO workspace_folders(workspace_id, path, created_at) VALUES (?, ?, ?)",
                (workspace_id, folder_path, created_at),
            )
        conn.commit()
        row = conn.execute(
            "SELECT workspace_id, path, created_at FROM workspace_folders WHERE workspace_id=? AND path=?",
            (workspace_id, path),
        ).fetchone()
    return dict(row)


def list_workspace_folders(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT workspace_id, path, created_at FROM workspace_folders WHERE workspace_id=? ORDER BY path COLLATE NOCASE",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_workspace_folder_tree(workspace_id: str, path: str) -> int:
    """Delete a folder, its descendants, and guidance scoped to that tree."""
    with connect() as conn:
        folder_cursor = conn.execute(
            "DELETE FROM workspace_folders WHERE workspace_id=? AND (path=? OR substr(path, 1, length(?) + 1)=? || '/')",
            (workspace_id, path, path, path),
        )
        conn.execute(
            "DELETE FROM workspace_instructions WHERE workspace_id=? AND (folder_path=? OR substr(folder_path, 1, length(?) + 1)=? || '/')",
            (workspace_id, path, path, path),
        )
        conn.commit()
    return folder_cursor.rowcount


def get_workspace_instruction(workspace_id: str, folder_path: str = "") -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT workspace_id, folder_path, content, enabled, updated_at FROM workspace_instructions WHERE workspace_id=? AND folder_path=?",
            (workspace_id, folder_path),
        ).fetchone()
    return dict(row) if row else None


def list_effective_workspace_instructions(workspace_id: str, folder_path: str = "") -> list[dict]:
    parts = [part for part in folder_path.split("/") if part]
    scopes = [""] + ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]
    placeholders = ",".join("?" for _ in scopes)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT workspace_id, folder_path, content, enabled, updated_at FROM workspace_instructions "
            f"WHERE workspace_id=? AND folder_path IN ({placeholders}) AND enabled=1 AND trim(content)<>''",
            (workspace_id, *scopes),
        ).fetchall()
    by_scope = {row["folder_path"]: dict(row) for row in rows}
    return [by_scope[scope] for scope in scopes if scope in by_scope]


def upsert_workspace_instruction(workspace_id: str, folder_path: str, content: str, enabled: bool) -> dict:
    ensure_workspace(workspace_id)
    updated_at = _now()
    with connect() as conn:
        conn.execute(
            "INSERT INTO workspace_instructions(workspace_id, folder_path, content, enabled, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(workspace_id, folder_path) DO UPDATE SET content=excluded.content, enabled=excluded.enabled, updated_at=excluded.updated_at",
            (workspace_id, folder_path, content, int(enabled), updated_at),
        )
        conn.commit()
    return get_workspace_instruction(workspace_id, folder_path) or {}


def delete_workspace_instruction(workspace_id: str, folder_path: str = "") -> bool:
    with connect() as conn:
        cursor = conn.execute(
            "DELETE FROM workspace_instructions WHERE workspace_id=? AND folder_path=?",
            (workspace_id, folder_path),
        )
        conn.commit()
    return cursor.rowcount > 0


def add_file_chunks(workspace_id: str, file_id: str, chunks: list[dict]) -> None:
    now = _now()
    with connect() as conn:
        conn.executemany(
            "INSERT INTO file_chunks(workspace_id, file_id, chunk_index, text, source_label, embedding_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(workspace_id, file_id, c["chunk_index"], c["text"], c["source_label"], c["embedding_json"], now) for c in chunks],
        )
        conn.commit()


def list_file_records(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT id, workspace_id, filename, mime_type, size_bytes, chunk_count, created_at, relative_path, project, solution, file_kind, chart_title, openai_file_id, index_status, index_error FROM workspace_files WHERE workspace_id=? ORDER BY created_at DESC", (workspace_id,)).fetchall()
    return [dict(r) for r in rows]


def get_workspace_vector_store(workspace_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT vector_store_id FROM workspace_vector_stores WHERE workspace_id=?",
            (workspace_id,),
        ).fetchone()
    return row["vector_store_id"] if row else None


def set_workspace_vector_store(workspace_id: str, vector_store_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO workspace_vector_stores(workspace_id, vector_store_id, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(workspace_id) DO UPDATE SET vector_store_id=excluded.vector_store_id",
            (workspace_id, vector_store_id, _now()),
        )
        conn.commit()


def update_file_index(workspace_id: str, file_id: str, *, openai_file_id: str = "", status: str, error: str = "") -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE workspace_files SET openai_file_id=?, index_status=?, index_error=? WHERE workspace_id=? AND id=?",
            (openai_file_id, status, error, workspace_id, file_id),
        )
        conn.commit()


def list_prepared_segment_index(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM prepared_segment_index WHERE workspace_id=? ORDER BY collection_name, segment_path",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def upsert_prepared_segment_index(workspace_id: str, segment_id: str, collection_name: str, segment_path: str, content_hash: str, openai_file_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO prepared_segment_index(workspace_id, segment_id, collection_name, segment_path, content_hash, openai_file_id, indexed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(workspace_id, segment_id) DO UPDATE SET "
            "collection_name=excluded.collection_name, segment_path=excluded.segment_path, content_hash=excluded.content_hash, "
            "openai_file_id=excluded.openai_file_id, indexed_at=excluded.indexed_at",
            (workspace_id, segment_id, collection_name, segment_path, content_hash, openai_file_id, _now()),
        )
        conn.commit()


def delete_prepared_segment_index(workspace_id: str, segment_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM prepared_segment_index WHERE workspace_id=? AND segment_id=?",
            (workspace_id, segment_id),
        ).fetchone()
        if row:
            conn.execute("DELETE FROM prepared_segment_index WHERE workspace_id=? AND segment_id=?", (workspace_id, segment_id))
            conn.commit()
    return dict(row) if row else None


def get_file_chunks(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.*, f.filename, f.relative_path, f.project, f.solution, f.file_kind, f.chart_title FROM file_chunks c JOIN workspace_files f ON f.id=c.file_id WHERE c.workspace_id=?",
            (workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_file_record(workspace_id: str, file_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM workspace_files WHERE workspace_id=? AND id=?", (workspace_id, file_id)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM file_chunks WHERE workspace_id=? AND file_id=?", (workspace_id, file_id))
        conn.execute("DELETE FROM workspace_files WHERE workspace_id=? AND id=?", (workspace_id, file_id))
        conn.commit()
    return dict(row)


# Legacy session-only memory helpers kept for compatibility.
def add_memory(session_id: str, kind: str, content: str) -> dict:
    created_at = _now()
    with connect() as conn:
        cursor = conn.execute("INSERT INTO memories(session_id, kind, content, created_at) VALUES (?, ?, ?, ?)", (session_id, kind, content, created_at))
        conn.commit()
        return {"id": cursor.lastrowid, "session_id": session_id, "kind": kind, "content": content, "created_at": created_at}


def list_memories(session_id: str, query: str | None = None, limit: int = 30) -> list[dict]:
    with connect() as conn:
        if query:
            rows = conn.execute("SELECT * FROM memories WHERE session_id=? AND lower(content) LIKE ? ORDER BY id DESC LIMIT ?", (session_id, f"%{query.lower()}%", limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM memories WHERE session_id=? ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
    return [dict(r) for r in rows]


def save_google_credentials(workspace_id: str, credentials_json: str) -> None:
    now = _now()
    with connect() as conn:
        conn.execute(
            "INSERT INTO google_credentials(workspace_id, credentials_json, updated_at) VALUES (?, ?, ?) ON CONFLICT(workspace_id) DO UPDATE SET credentials_json=excluded.credentials_json, updated_at=excluded.updated_at",
            (workspace_id, credentials_json, now),
        )
        conn.commit()


def get_google_credentials(workspace_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT credentials_json FROM google_credentials WHERE workspace_id=?", (workspace_id,)).fetchone()
        if not row:
            row = conn.execute("SELECT credentials_json FROM gmail_credentials WHERE session_id=?", (workspace_id,)).fetchone()
    return row["credentials_json"] if row else None


def delete_google_credentials(workspace_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM google_credentials WHERE workspace_id=?", (workspace_id,))
        conn.execute("DELETE FROM gmail_credentials WHERE session_id=?", (workspace_id,))
        conn.commit()


# Compatibility aliases for older callers and installations.
save_gmail_credentials = save_google_credentials
get_gmail_credentials = get_google_credentials
delete_gmail_credentials = delete_google_credentials


def save_oauth_state(state: str, session_id: str, code_verifier: str) -> None:
    now = _now()
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO oauth_states(state, session_id, created_at, code_verifier) VALUES (?, ?, ?, ?)", (state, session_id, now, code_verifier))
        conn.commit()


def consume_oauth_state(state: str) -> dict | None:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT session_id, code_verifier FROM oauth_states WHERE state=?", (state,)).fetchone()
        conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))
        conn.commit()
    return dict(row) if row else None

# V4: background tasks, notifications, and session intelligence ------------------------
def create_background_job(workspace_id: str, job_id: str, kind: str, prompt: str, cadence_minutes: int, next_run_at: str, enabled: bool = True) -> dict:
    now = _now()
    ensure_workspace(workspace_id)
    with connect() as conn:
        conn.execute(
            "INSERT INTO background_jobs(id, workspace_id, kind, prompt, cadence_minutes, enabled, next_run_at, last_run_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
            (job_id, workspace_id, kind, prompt, cadence_minutes, 1 if enabled else 0, next_run_at, now),
        )
        conn.commit()
    return get_background_job(job_id) or {}


def get_background_job(job_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM background_jobs WHERE id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def list_background_jobs(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM background_jobs WHERE workspace_id=? ORDER BY created_at DESC", (workspace_id,)).fetchall()
    return [dict(r) for r in rows]


def list_due_background_jobs(now_iso: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM background_jobs WHERE enabled=1 AND next_run_at<=? ORDER BY next_run_at ASC", (now_iso,)).fetchall()
    return [dict(r) for r in rows]


def update_background_job_run(job_id: str, last_run_at: str, next_run_at: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE background_jobs SET last_run_at=?, next_run_at=? WHERE id=?", (last_run_at, next_run_at, job_id))
        conn.commit()


def set_background_job_enabled(job_id: str, enabled: bool) -> bool:
    with connect() as conn:
        cur = conn.execute("UPDATE background_jobs SET enabled=? WHERE id=?", (1 if enabled else 0, job_id))
        conn.commit()
    return cur.rowcount > 0


def create_notification(workspace_id: str, title: str, body: str, kind: str = "briefing", metadata_json: str = "{}") -> dict:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO notifications(workspace_id, kind, title, body, metadata_json, is_read, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
            (workspace_id, kind, title, body, metadata_json, now),
        )
        conn.commit()
    return {"id": cur.lastrowid, "workspace_id": workspace_id, "kind": kind, "title": title, "body": body, "metadata_json": metadata_json, "is_read": 0, "created_at": now}


def list_notifications(workspace_id: str, unread_only: bool = False, limit: int = 50) -> list[dict]:
    where = "workspace_id=?" + (" AND is_read=0" if unread_only else "")
    with connect() as conn:
        rows = conn.execute(f"SELECT * FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?", (workspace_id, limit)).fetchall()
    return [dict(r) for r in rows]


def mark_notification_read(workspace_id: str, notification_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("UPDATE notifications SET is_read=1 WHERE workspace_id=? AND id=?", (workspace_id, notification_id))
        conn.commit()
    return cur.rowcount > 0


def save_session_snapshot(workspace_id: str, session_id: str, history_json: str) -> None:
    now = _now()
    ensure_app_session(session_id, workspace_id)
    with connect() as conn:
        conn.execute(
            "INSERT INTO session_snapshots(session_id, workspace_id, history_json, compacted_at, updated_at) VALUES (?, ?, ?, NULL, ?) ON CONFLICT(session_id) DO UPDATE SET history_json=excluded.history_json, updated_at=excluded.updated_at",
            (session_id, workspace_id, history_json, now),
        )
        conn.execute("UPDATE app_sessions SET updated_at=? WHERE id=?", (now, session_id))
        conn.commit()


def get_session_snapshot(workspace_id: str, session_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM session_snapshots WHERE workspace_id=? AND session_id=?", (workspace_id, session_id)).fetchone()
    return dict(row) if row else None


def mark_session_compacted(session_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE session_snapshots SET compacted_at=? WHERE session_id=?", (_now(), session_id))
        conn.commit()


def get_file_record(workspace_id: str, file_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM workspace_files WHERE workspace_id=? AND id=?", (workspace_id, file_id)).fetchone()
    return dict(row) if row else None
