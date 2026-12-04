"""Durable local persistence for documents, ingestion jobs and conversations."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class SQLiteStore:
    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or os.getenv("MEDIX_DB_PATH", "data/medix.db"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                disabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
            CREATE TABLE IF NOT EXISTS user_model_settings (
                user_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                provider TEXT NOT NULL DEFAULT 'custom',
                base_url TEXT NOT NULL DEFAULT '',
                model_name TEXT NOT NULL DEFAULT '',
                strong_model TEXT NOT NULL DEFAULT '',
                fast_model TEXT NOT NULL DEFAULT '',
                api_key_ciphertext TEXT NOT NULL DEFAULT '',
                temperature REAL NOT NULL DEFAULT 0.7,
                max_tokens INTEGER NOT NULL DEFAULT 8192,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '新会话',
                owner_id TEXT NOT NULL DEFAULT 'anonymous',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES sessions(id)
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL,
                path TEXT NOT NULL, owner_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'uploaded',
                category TEXT NOT NULL DEFAULT 'unclassified', tags_json TEXT NOT NULL DEFAULT '[]',
                source_type TEXT NOT NULL DEFAULT 'internal', authority_level TEXT NOT NULL DEFAULT 'unknown', mime_type TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '', publisher TEXT NOT NULL DEFAULT '', license TEXT NOT NULL DEFAULT '',
                external_id TEXT NOT NULL DEFAULT '', corpus_id TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT '', published_at TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0, sha256 TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1, progress INTEGER NOT NULL DEFAULT 0,
                current_stage TEXT NOT NULL DEFAULT 'uploaded', total_chunks INTEGER NOT NULL DEFAULT 0,
                indexed_chunks INTEGER NOT NULL DEFAULT 0, error_code TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '', retry_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
            CREATE TABLE IF NOT EXISTS kb_collections (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(owner_id, name)
            );
            CREATE INDEX IF NOT EXISTS idx_kb_collections_owner ON kb_collections(owner_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS ingest_jobs (
                id TEXT PRIMARY KEY, document_id INTEGER NOT NULL, operation TEXT NOT NULL,
                status TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
                stage TEXT NOT NULL DEFAULT 'queued', error_code TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
                FOREIGN KEY(document_id) REFERENCES documents(id)
            );
            CREATE INDEX IF NOT EXISTS idx_ingest_jobs_document ON ingest_jobs(document_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS document_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL,
                chunk_index INTEGER NOT NULL, content TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'parsed',
                created_at TEXT NOT NULL, FOREIGN KEY(document_id) REFERENCES documents(id),
                UNIQUE(document_id, chunk_index)
            );
            CREATE INDEX IF NOT EXISTS idx_chunks_document ON document_chunks(document_id, chunk_index);
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                memory_type TEXT NOT NULL DEFAULT 'fact',
                content TEXT NOT NULL,
                source_session_id TEXT NOT NULL DEFAULT '',
                source_message_id INTEGER,
                confidence REAL NOT NULL DEFAULT 0.5,
                status TEXT NOT NULL DEFAULT 'active',
                version INTEGER NOT NULL DEFAULT 1,
                valid_from TEXT NOT NULL,
                expires_at TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memories_user_status ON memories(user_id, status);
            CREATE INDEX IF NOT EXISTS idx_memories_source_session ON memories(source_session_id);
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL DEFAULT '',
                owner_id TEXT NOT NULL DEFAULT 'anonymous',
                title TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'quick',
                collection_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued',
                input TEXT NOT NULL DEFAULT '',
                result_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                budget_tools INTEGER NOT NULL DEFAULT 40,
                budget_ms INTEGER NOT NULL DEFAULT 1200000,
                used_tools INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tasks_owner ON tasks(owner_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);
            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE TABLE IF NOT EXISTS task_steps (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                parent_id TEXT,
                seq INTEGER NOT NULL,
                kind TEXT NOT NULL DEFAULT 'step',
                name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                input_json TEXT NOT NULL DEFAULT '{}',
                output_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            );
            CREATE INDEX IF NOT EXISTS idx_task_steps_task ON task_steps(task_id, seq);
            CREATE TABLE IF NOT EXISTS task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id),
                UNIQUE(task_id, seq)
            );
            CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, seq);
            CREATE TABLE IF NOT EXISTS task_artifacts (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'file',
                name TEXT NOT NULL DEFAULT '',
                path TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            );
            CREATE INDEX IF NOT EXISTS idx_task_artifacts_task ON task_artifacts(task_id, created_at);
            """)
            # Migrate databases created by the initial MVP.
            columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
            if "metadata_json" not in columns:
                db.execute("ALTER TABLE messages ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}' ")
            columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
            if "owner_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'anonymous'")
            columns = {row[1] for row in db.execute("PRAGMA table_info(documents)")}
            migrations = {
                "owner_id": "TEXT NOT NULL DEFAULT ''",
                "category": "TEXT NOT NULL DEFAULT 'unclassified'", "tags_json": "TEXT NOT NULL DEFAULT '[]'",
                "source_type": "TEXT NOT NULL DEFAULT 'internal'", "authority_level": "TEXT NOT NULL DEFAULT 'unknown'", "mime_type": "TEXT NOT NULL DEFAULT ''",
                "source_url": "TEXT NOT NULL DEFAULT ''", "publisher": "TEXT NOT NULL DEFAULT ''", "license": "TEXT NOT NULL DEFAULT ''",
                "external_id": "TEXT NOT NULL DEFAULT ''", "corpus_id": "TEXT NOT NULL DEFAULT ''", "language": "TEXT NOT NULL DEFAULT ''", "published_at": "TEXT NOT NULL DEFAULT ''",
                "size_bytes": "INTEGER NOT NULL DEFAULT 0", "sha256": "TEXT NOT NULL DEFAULT ''",
                "version": "INTEGER NOT NULL DEFAULT 1", "progress": "INTEGER NOT NULL DEFAULT 0",
                "current_stage": "TEXT NOT NULL DEFAULT 'uploaded'", "total_chunks": "INTEGER NOT NULL DEFAULT 0",
                "indexed_chunks": "INTEGER NOT NULL DEFAULT 0", "error_code": "TEXT NOT NULL DEFAULT ''",
                "error_message": "TEXT NOT NULL DEFAULT ''", "retry_count": "INTEGER NOT NULL DEFAULT 0",
                "updated_at": "TEXT NOT NULL DEFAULT ''", "started_at": "TEXT", "finished_at": "TEXT",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE documents ADD COLUMN {name} {definition}")
            db.execute("UPDATE documents SET updated_at=created_at WHERE updated_at='' OR updated_at IS NULL")
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            if "collection_id" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN collection_id TEXT NOT NULL DEFAULT ''")

    def ensure_session(self, session_id: str, title: str = "新会话", owner_id: str = "anonymous") -> None:
        now = self._now()
        with self._lock, self._connect() as db:
            existing = db.execute("SELECT owner_id FROM sessions WHERE id=?", (session_id,)).fetchone()
            if existing is not None and existing["owner_id"] != owner_id:
                raise PermissionError("session owner mismatch")
            db.execute("INSERT OR IGNORE INTO sessions(id,title,owner_id,created_at,updated_at) VALUES(?,?,?,?,?)", (session_id, title, owner_id, now, now))
            db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))

    def get_session_owner(self, session_id: str) -> Optional[str]:
        with self._connect() as db:
            row = db.execute("SELECT owner_id FROM sessions WHERE id=?", (session_id,)).fetchone()
            return str(row["owner_id"]) if row else None

    def append_message(self, session_id: str, role: str, content: str, metadata: Optional[Dict[str, Any]] = None, owner_id: str = "anonymous") -> None:
        self.ensure_session(session_id, content[:30] if role == "user" else "新会话", owner_id=owner_id)
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO messages(session_id,role,content,metadata_json,created_at) VALUES(?,?,?,?,?)", (session_id, role, content, json.dumps(metadata or {}, ensure_ascii=False), self._now()))

    def add_memory(
        self,
        user_id: str,
        content: str,
        memory_type: str = "fact",
        source_session_id: str = "",
        source_message_id: Optional[int] = None,
        confidence: float = 0.5,
        expires_at: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Create a user-scoped memory record."""
        now = self._now()
        with self._lock, self._connect() as db:
            cursor = db.execute(
                "INSERT INTO memories(user_id,memory_type,content,source_session_id,source_message_id,confidence,status,version,valid_from,expires_at,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(user_id), str(memory_type), str(content), str(source_session_id), source_message_id,
                 max(0.0, min(1.0, float(confidence))), "active", 1, now, expires_at,
                 json.dumps(metadata or {}, ensure_ascii=False), now, now),
            )
            row = db.execute("SELECT * FROM memories WHERE id=?", (cursor.lastrowid,)).fetchone()
            return self._memory_dict(row)

    def list_memories(self, user_id: str, status: Optional[str] = "active") -> List[Dict[str, Any]]:
        query = "SELECT * FROM memories WHERE user_id=?"
        params: List[Any] = [str(user_id)]
        if status:
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY updated_at DESC, id DESC"
        with self._connect() as db:
            return [self._memory_dict(row) for row in db.execute(query, params).fetchall()]

    def update_memory(self, memory_id: int, user_id: str, **changes: Any) -> Optional[Dict[str, Any]]:
        allowed = {"content", "memory_type", "confidence", "status", "expires_at", "metadata_json"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if not values:
            return self.get_memory(memory_id, user_id)
        values["version"] = "version + 1"
        values["updated_at"] = self._now()
        assignments = []
        params: List[Any] = []
        for key, value in values.items():
            if key == "version":
                assignments.append("version=version+1")
            else:
                assignments.append(f"{key}=?")
                params.append(value)
        params.extend([int(memory_id), str(user_id)])
        with self._lock, self._connect() as db:
            db.execute(f"UPDATE memories SET {', '.join(assignments)} WHERE id=? AND user_id=?", params)
            row = db.execute("SELECT * FROM memories WHERE id=? AND user_id=?", (int(memory_id), str(user_id))).fetchone()
            return self._memory_dict(row) if row else None

    def get_memory(self, memory_id: int, user_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM memories WHERE id=? AND user_id=?", (int(memory_id), str(user_id))).fetchone()
            return self._memory_dict(row) if row else None

    def delete_memory(self, memory_id: int, user_id: str) -> bool:
        return self.update_memory(memory_id, user_id, status="deleted") is not None

    @staticmethod
    def _memory_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        try:
            data["metadata"] = json.loads(data.pop("metadata_json", "{}") or "{}")
        except json.JSONDecodeError:
            data["metadata"] = {}
        return data

    @staticmethod
    def _user_dict(row: Optional[sqlite3.Row], include_hash: bool = False) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["disabled"] = bool(data.get("disabled"))
        if not include_hash:
            data.pop("password_hash", None)
        return data

    def count_users(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    def create_user(self, username: str, password_hash: str, role: Optional[str] = None) -> Dict[str, Any]:
        """Create a user; when role is omitted the first account becomes admin."""
        import uuid

        now, user_id = self._now(), str(uuid.uuid4())
        with self._lock, self._connect() as db:
            # BEGIN IMMEDIATE keeps the bootstrap-role decision atomic when two
            # registrations arrive at an empty database at the same time.
            db.execute("BEGIN IMMEDIATE")
            if role is None:
                role = "admin" if int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0]) == 0 else "user"
            db.execute(
                "INSERT INTO users(id,username,password_hash,role,disabled,created_at,updated_at) VALUES(?,?,?,?,0,?,?)",
                (user_id, str(username), str(password_hash), str(role), now, now),
            )
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return self._user_dict(row, include_hash=True)

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE username=?", (str(username),)).fetchone()
            return self._user_dict(row, include_hash=True)

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (str(user_id),)).fetchone()
            return self._user_dict(row)

    def list_users(self) -> List[Dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM users ORDER BY created_at, id").fetchall()
            return [self._user_dict(row) for row in rows]

    def get_user_model_settings(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM user_model_settings WHERE user_id=?", (str(user_id),)).fetchone()
            return dict(row) if row else None

    def upsert_user_model_settings(self, user_id: str, **values: Any) -> Dict[str, Any]:
        now = self._now()
        fields = (
            "enabled", "provider", "base_url", "model_name", "strong_model", "fast_model",
            "api_key_ciphertext", "temperature", "max_tokens",
        )
        with self._lock, self._connect() as db:
            db.execute(
                """
                INSERT INTO user_model_settings(
                    user_id,enabled,provider,base_url,model_name,strong_model,fast_model,
                    api_key_ciphertext,temperature,max_tokens,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    enabled=excluded.enabled,provider=excluded.provider,base_url=excluded.base_url,
                    model_name=excluded.model_name,strong_model=excluded.strong_model,
                    fast_model=excluded.fast_model,api_key_ciphertext=excluded.api_key_ciphertext,
                    temperature=excluded.temperature,max_tokens=excluded.max_tokens,updated_at=excluded.updated_at
                """,
                (str(user_id), *(values[name] for name in fields), now, now),
            )
            row = db.execute("SELECT * FROM user_model_settings WHERE user_id=?", (str(user_id),)).fetchone()
            return dict(row)

    def update_user_password(self, user_id: str, password_hash: str) -> bool:
        with self._lock, self._connect() as db:
            cursor = db.execute(
                "UPDATE users SET password_hash=?, updated_at=? WHERE id=?",
                (str(password_hash), self._now(), str(user_id)),
            )
            return cursor.rowcount > 0

    def first_admin(self) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM users WHERE role='admin' AND disabled=0 ORDER BY created_at, id LIMIT 1"
            ).fetchone()
            return self._user_dict(row)

    def claim_anonymous_data(self, owner_id: str) -> Dict[str, int]:
        """Move pre-auth data to the bootstrap administrator."""
        with self._lock, self._connect() as db:
            sessions = db.execute(
                "UPDATE sessions SET owner_id=? WHERE owner_id='anonymous'", (str(owner_id),)
            ).rowcount
            memories = db.execute(
                "UPDATE memories SET user_id=? WHERE user_id='anonymous'", (str(owner_id),)
            ).rowcount
            documents = db.execute(
                "UPDATE documents SET owner_id=? WHERE owner_id='anonymous'", (str(owner_id),)
            ).rowcount
            collections = db.execute(
                "UPDATE OR IGNORE kb_collections SET owner_id=? WHERE owner_id='anonymous'", (str(owner_id),)
            ).rowcount
            return {"sessions": sessions, "memories": memories, "documents": documents, "collections": collections}

    def get_messages(self, session_id: str, owner_id: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        session_filter, params = "SELECT owner_id FROM sessions WHERE id=?", [session_id]
        with self._connect() as db:
            session = db.execute(session_filter, params).fetchone()
            if session is None:
                return None
            if owner_id is not None and str(session["owner_id"]) != str(owner_id):
                return None
            rows = db.execute("SELECT role,content,metadata_json,created_at FROM messages WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
            return [{"role": row["role"], "content": row["content"], "metadata": json.loads(row["metadata_json"] or "{}"), "created_at": row["created_at"]} for row in rows]

    def list_sessions(self, owner_id: Optional[str] = None) -> List[Dict[str, Any]]:
        query, params = "SELECT id,title,created_at,updated_at FROM sessions", []
        if owner_id is not None:
            query += " WHERE owner_id=?"
            params.append(str(owner_id))
        query += " ORDER BY updated_at DESC"
        with self._connect() as db:
            return [dict(row) for row in db.execute(query, params)]

    def rename_session(self, session_id: str, title: str, owner_id: Optional[str] = None) -> bool:
        title = title.strip()[:80]
        if not title:
            return False
        query = "UPDATE sessions SET title=?,updated_at=? WHERE id=?"
        params: List[Any] = [title, self._now(), session_id]
        if owner_id is not None:
            query += " AND owner_id=?"
            params.append(str(owner_id))
        with self._lock, self._connect() as db:
            cursor = db.execute(query, params)
            return cursor.rowcount > 0

    def delete_session(self, session_id: str, owner_id: Optional[str] = None) -> bool:
        access, params = "SELECT 1 FROM sessions WHERE id=?", [session_id]
        if owner_id is not None:
            access += " AND owner_id=?"
            params.append(str(owner_id))
        with self._lock, self._connect() as db:
            if db.execute(access, params).fetchone() is None:
                return False
            db.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            return True

    def add_document(self, filename: str, path: str, status: str = "uploaded", **metadata: Any) -> Dict[str, Any]:
        now = self._now()
        values = (
            filename, path, str(metadata.get("owner_id") or ""), status, metadata.get("category", "unclassified"),
            json.dumps(metadata.get("tags", []), ensure_ascii=False),
            metadata.get("source_type", "internal"), metadata.get("authority_level", "unknown"),
            metadata.get("mime_type", ""), metadata.get("source_url", ""), metadata.get("publisher", ""),
            metadata.get("license", ""), metadata.get("external_id", ""), metadata.get("corpus_id", ""),
            metadata.get("language", ""), metadata.get("published_at", ""),
            int(metadata.get("size_bytes", 0) or 0), metadata.get("sha256", ""), now, now, status,
        )
        with self._lock, self._connect() as db:
            cursor = db.execute(
                "INSERT INTO documents(filename,path,owner_id,status,category,tags_json,source_type,authority_level,mime_type,source_url,publisher,license,external_id,corpus_id,language,published_at,size_bytes,sha256,created_at,updated_at,current_stage) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                values,
            )
            row = db.execute("SELECT * FROM documents WHERE id=?", (cursor.lastrowid,)).fetchone()
            return self._document_dict(row)

    def get_document(self, document_id: int, owner_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Fetch a document; owner_id=None keeps the admin/internal view."""
        query, params = "SELECT * FROM documents WHERE id=?", [document_id]
        if owner_id is not None:
            query += " AND (owner_id='' OR owner_id=?)"
            params.append(str(owner_id))
        with self._connect() as db:
            row = db.execute(query, params).fetchone()
            return self._document_dict(row) if row else None

    def list_documents(self, owner_id: Optional[str] = None) -> List[Dict[str, Any]]:
        query, params = "SELECT * FROM documents", []
        if owner_id is not None:
            query += " WHERE owner_id='' OR owner_id=?"
            params.append(str(owner_id))
        query += " ORDER BY id DESC"
        with self._connect() as db:
            return [self._document_dict(row) for row in db.execute(query, params)]

    def find_document_by_sha256(self, sha256: str) -> Optional[Dict[str, Any]]:
        if not sha256:
            return None
        with self._connect() as db:
            row = db.execute("SELECT * FROM documents WHERE sha256=? ORDER BY id DESC LIMIT 1", (sha256,)).fetchone()
            return self._document_dict(row) if row else None

    def find_document_by_path(self, path: str) -> Optional[Dict[str, Any]]:
        """Find the latest registered document for a stable batch-import path."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM documents WHERE path=? ORDER BY id DESC LIMIT 1", (path,)).fetchone()
            return self._document_dict(row) if row else None

    @staticmethod
    def _document_dict(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        try:
            data["tags"] = json.loads(data.pop("tags_json", "[]") or "[]")
        except json.JSONDecodeError:
            data["tags"] = []
        return data

    def update_document(self, document_id: int, **changes: Any) -> bool:
        allowed = {"status", "category", "tags_json", "source_type", "authority_level", "source_url", "publisher", "license", "external_id", "corpus_id", "language", "published_at", "mime_type", "size_bytes", "sha256", "version", "progress", "current_stage", "total_chunks", "indexed_chunks", "error_code", "error_message", "retry_count", "started_at", "finished_at", "updated_at"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if not values:
            return False
        values.setdefault("updated_at", self._now())
        assignments = ", ".join(f"{key}=?" for key in values)
        with self._lock, self._connect() as db:
            cursor = db.execute(f"UPDATE documents SET {assignments} WHERE id=?", (*values.values(), document_id))
            return cursor.rowcount > 0

    def update_document_status(self, document_id: int, status: str, **changes: Any) -> bool:
        changes["status"] = status
        changes.setdefault("current_stage", status)
        return self.update_document(document_id, **changes)

    # ------------------------------------------------------------------
    # Knowledge collections: owner-scoped groupings used by retrieval
    # ------------------------------------------------------------------
    @staticmethod
    def _collection_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return dict(row)

    def create_collection(self, owner_id: str, name: str, description: str = "") -> Dict[str, Any]:
        collection_id, now = uuid.uuid4().hex, self._now()
        with self._lock, self._connect() as db:
            try:
                db.execute(
                    "INSERT INTO kb_collections(id,owner_id,name,description,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (collection_id, str(owner_id), str(name)[:80], str(description)[:500], now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("集合名称已存在") from exc
            row = db.execute("SELECT * FROM kb_collections WHERE id=?", (collection_id,)).fetchone()
            return self._collection_dict(row)

    def get_collection(self, collection_id: str, owner_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        query, params = "SELECT * FROM kb_collections WHERE id=?", [collection_id]
        if owner_id is not None:
            query += " AND owner_id=?"
            params.append(str(owner_id))
        with self._connect() as db:
            row = db.execute(query, params).fetchone()
            return self._collection_dict(row) if row else None

    def list_collections(self, owner_id: Optional[str] = None) -> List[Dict[str, Any]]:
        query = """
            SELECT c.*, (
                SELECT COUNT(*) FROM documents d
                WHERE d.corpus_id=c.id AND (d.owner_id='' OR d.owner_id=c.owner_id)
            ) AS document_count
            FROM kb_collections c
        """
        params: List[Any] = []
        if owner_id is not None:
            query += " WHERE c.owner_id=?"
            params.append(str(owner_id))
        query += " ORDER BY c.updated_at DESC"
        with self._connect() as db:
            return [self._collection_dict(row) for row in db.execute(query, params)]

    def update_collection(self, collection_id: str, owner_id: str, **changes: Any) -> Optional[Dict[str, Any]]:
        allowed = {"name", "description"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if not values:
            return self.get_collection(collection_id, owner_id=owner_id)
        values["updated_at"] = self._now()
        assignments = ", ".join(f"{key}=?" for key in values)
        with self._lock, self._connect() as db:
            try:
                cursor = db.execute(
                    f"UPDATE kb_collections SET {assignments} WHERE id=? AND owner_id=?",
                    (*values.values(), collection_id, str(owner_id)),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("集合名称已存在") from exc
            if cursor.rowcount == 0:
                return None
            row = db.execute("SELECT * FROM kb_collections WHERE id=?", (collection_id,)).fetchone()
            return self._collection_dict(row) if row else None

    def delete_collection(self, collection_id: str, owner_id: str) -> bool:
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM kb_collections WHERE id=? AND owner_id=?", (collection_id, str(owner_id))
            ).fetchone()
            if row is None:
                return False
            db.execute(
                "UPDATE documents SET corpus_id='', updated_at=? WHERE corpus_id=? AND (owner_id=? OR owner_id='')",
                (self._now(), collection_id, str(owner_id)),
            )
            db.execute("DELETE FROM kb_collections WHERE id=?", (collection_id,))
            return True

    def collection_belongs_to(self, collection_id: str, owner_id: str) -> bool:
        return self.get_collection(collection_id, owner_id=owner_id) is not None

    def create_job(self, document_id: int, operation: str) -> str:
        import uuid
        job_id, now = str(uuid.uuid4()), self._now()
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO ingest_jobs(id,document_id,operation,status,created_at,updated_at) VALUES(?,?,?,?,?,?)", (job_id, document_id, operation, "queued", now, now))
        return job_id

    def update_job(self, job_id: str, **changes: Any) -> bool:
        allowed = {"status", "progress", "stage", "error_code", "error_message", "started_at", "finished_at"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if not values:
            return False
        values["updated_at"] = self._now()
        assignments = ", ".join(f"{key}=?" for key in values)
        with self._lock, self._connect() as db:
            cursor = db.execute(f"UPDATE ingest_jobs SET {assignments} WHERE id=?", (*values.values(), job_id))
            return cursor.rowcount > 0

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM ingest_jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def list_jobs(self, document_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._connect() as db:
            query = "SELECT * FROM ingest_jobs ORDER BY created_at DESC"
            params: tuple = ()
            if document_id is not None:
                query = "SELECT * FROM ingest_jobs WHERE document_id=? ORDER BY created_at DESC"
                params = (document_id,)
            return [dict(row) for row in db.execute(query, params)]

    def replace_chunks(self, document_id: int, chunks: List[Dict[str, Any]]) -> None:
        now = self._now()
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM document_chunks WHERE document_id=?", (document_id,))
            for index, chunk in enumerate(chunks):
                db.execute("INSERT INTO document_chunks(document_id,chunk_index,content,metadata_json,status,created_at) VALUES(?,?,?,?,?,?)", (document_id, index, str(chunk.get("content", "")), json.dumps(chunk.get("metadata", {}), ensure_ascii=False), "parsed", now))

    def list_chunks(self, document_id: int) -> List[Dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM document_chunks WHERE document_id=? ORDER BY chunk_index", (document_id,)).fetchall()
            return [dict(row, metadata=json.loads(row["metadata_json"] or "{}")) for row in rows]

    def search_chunks(self, document_id: int, query: str = "", page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        page = max(1, int(page))
        page_size = min(100, max(1, int(page_size)))
        query = query.strip()
        where = "document_id=?"
        params: List[Any] = [document_id]
        if query:
            where += " AND (content LIKE ? OR metadata_json LIKE ?)"
            pattern = f"%{query}%"
            params.extend([pattern, pattern])
        with self._connect() as db:
            total = int(db.execute(f"SELECT COUNT(*) FROM document_chunks WHERE {where}", params).fetchone()[0])
            rows = db.execute(
                f"SELECT * FROM document_chunks WHERE {where} ORDER BY chunk_index LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return {
            "items": [dict(row, metadata=json.loads(row["metadata_json"] or "{}")) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size),
        }

    def delete_document(self, document_id: int, owner_id: Optional[str] = None) -> bool:
        access = "SELECT 1 FROM documents WHERE id=?"
        params: List[Any] = [document_id]
        if owner_id is not None:
            access += " AND (owner_id='' OR owner_id=?)"
            params.append(str(owner_id))
        with self._lock, self._connect() as db:
            if db.execute(access, params).fetchone() is None:
                return False
            db.execute("DELETE FROM document_chunks WHERE document_id=?", (document_id,))
            db.execute("DELETE FROM ingest_jobs WHERE document_id=?", (document_id,))
            db.execute("DELETE FROM documents WHERE id=?", (document_id,))
            return True

    def document_stats(self, owner_id: Optional[str] = None) -> Dict[str, int]:
        query, params = "SELECT status,COUNT(*) AS count FROM documents", []
        if owner_id is not None:
            query += " WHERE owner_id='' OR owner_id=?"
            params.append(str(owner_id))
        query += " GROUP BY status"
        with self._connect() as db:
            stats = {str(row["status"]): int(row["count"]) for row in db.execute(query, params)}
            stats["total"] = sum(stats.values())
            return stats

    def recover_incomplete_jobs(self) -> int:
        now = self._now()
        with self._lock, self._connect() as db:
            cursor = db.execute("UPDATE ingest_jobs SET status='interrupted',error_code='service_restarted',error_message='服务重启，中断任务可重试',updated_at=?,finished_at=? WHERE status IN ('queued','running')", (now, now))
            db.execute("UPDATE documents SET status='interrupted',current_stage='interrupted',error_code='service_restarted',error_message='服务重启，中断任务可重试',updated_at=? WHERE status IN ('processing','indexing')", (now,))
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Tasks: one user message produces one task with steps, events, artifacts
    # ------------------------------------------------------------------

    TASK_TRANSITIONS: Dict[str, set] = {
        "queued": {"running", "cancelled"},
        "running": {"paused", "waiting_approval", "completed", "failed", "cancelled", "interrupted"},
        "paused": {"running", "cancelled"},
        "waiting_approval": {"running", "cancelled"},
        "interrupted": {"queued", "running", "cancelled"},
        "failed": {"queued"},
        "cancelled": {"queued"},
        "completed": set(),
    }

    @staticmethod
    def _task_dict(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["result"] = json.loads(data.pop("result_json") or "{}")
        return data

    @staticmethod
    def _task_step_dict(row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["input"] = json.loads(data.pop("input_json") or "{}")
        data["output"] = json.loads(data.pop("output_json") or "{}")
        return data

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)

    def create_task(
        self,
        *,
        session_id: str = "",
        owner_id: str = "anonymous",
        title: str = "",
        mode: str = "quick",
        input_text: str = "",
        budget_tools: int = 40,
        budget_ms: int = 1_200_000,
        collection_id: str = "",
        task_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        task_id = task_id or uuid.uuid4().hex
        now = self._now()
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO tasks(id,session_id,owner_id,title,mode,collection_id,status,input,budget_tools,budget_ms,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, str(session_id), str(owner_id), str(title)[:200], str(mode), str(collection_id or ""), "queued", str(input_text), int(budget_tools), int(budget_ms), now, now),
            )
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._task_dict(row)

    def get_task(self, task_id: str, owner_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        query, params = "SELECT * FROM tasks WHERE id=?", [task_id]
        if owner_id is not None:
            query += " AND owner_id=?"
            params.append(str(owner_id))
        with self._connect() as db:
            row = db.execute(query, params).fetchone()
            return self._task_dict(row) if row else None

    def list_tasks(
        self,
        owner_id: Optional[str] = None,
        *,
        status: Optional[str] = None,
        mode: Optional[str] = None,
        session_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        for column, value in (("owner_id", owner_id), ("status", status), ("mode", mode), ("session_id", session_id)):
            if value is not None:
                clauses.append(f"{column}=?")
                params.append(str(value))
        query = "SELECT * FROM tasks"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
        with self._connect() as db:
            return [self._task_dict(row) for row in db.execute(query, params)]

    def update_task_status(self, task_id: str, status: str, owner_id: Optional[str] = None, **fields: Any) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as db:
            query, params = "SELECT * FROM tasks WHERE id=?", [task_id]
            if owner_id is not None:
                query += " AND owner_id=?"
                params.append(str(owner_id))
            row = db.execute(query, params).fetchone()
            if row is None:
                return None
            current = str(row["status"])
            if status != current and status not in self.TASK_TRANSITIONS.get(current, set()):
                raise ValueError(f"非法任务状态迁移: {current} -> {status}")
            now = self._now()
            updates: Dict[str, Any] = {"status": status, "updated_at": now}
            if status == "running" and not row["started_at"]:
                updates["started_at"] = now
            if status in {"completed", "failed", "cancelled"}:
                updates["finished_at"] = now
            allowed = {"result", "error", "used_tools", "budget_tools", "budget_ms", "title", "mode"}
            for key, value in fields.items():
                if key not in allowed:
                    raise ValueError(f"不支持的任务字段: {key}")
                updates["result_json" if key == "result" else key] = self._json(value) if key == "result" else value
            assignments = ", ".join(f"{key}=?" for key in updates)
            db.execute(f"UPDATE tasks SET {assignments} WHERE id=?", [*updates.values(), task_id])
            updated = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._task_dict(updated)

    def requeue_task(self, task_id: str, owner_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Reset a failed/interrupted/cancelled task for a fresh P0 rerun."""
        task = self.get_task(task_id, owner_id=owner_id)
        if task is None:
            return None
        if str(task["status"]) not in {"failed", "interrupted", "cancelled"}:
            raise ValueError(f"当前状态不可重跑: {task['status']}")
        with self._lock, self._connect() as db:
            now = self._now()
            db.execute(
                "UPDATE tasks SET status='queued',error='',result_json='{}',used_tools=0,started_at=NULL,finished_at=NULL,updated_at=? WHERE id=?",
                (now, task_id),
            )
            db.execute("DELETE FROM task_steps WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM task_events WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM task_artifacts WHERE task_id=?", (task_id,))
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return self._task_dict(row)

    def recover_incomplete_tasks(self) -> int:
        """Mark tasks whose in-process runner died at restart as interrupted."""
        now = self._now()
        with self._lock, self._connect() as db:
            cursor = db.execute(
                "UPDATE tasks SET status='interrupted',error='服务重启，任务已中断',updated_at=? WHERE status IN ('running','paused','waiting_approval')",
                (now,),
            )
            return cursor.rowcount

    def delete_task(self, task_id: str, owner_id: Optional[str] = None) -> bool:
        with self._lock, self._connect() as db:
            query, params = "SELECT 1 FROM tasks WHERE id=?", [task_id]
            if owner_id is not None:
                query += " AND owner_id=?"
                params.append(str(owner_id))
            if db.execute(query, params).fetchone() is None:
                return False
            db.execute("DELETE FROM task_steps WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM task_events WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM task_artifacts WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            return True

    def add_task_step(
        self,
        task_id: str,
        *,
        kind: str = "step",
        name: str = "",
        parent_id: Optional[str] = None,
        status: str = "pending",
        input: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        step_id = uuid.uuid4().hex
        now = self._now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT COALESCE(MAX(seq),0)+1 AS seq FROM task_steps WHERE task_id=?", (task_id,)).fetchone()
            seq = int(row["seq"])
            db.execute(
                "INSERT INTO task_steps(id,task_id,parent_id,seq,kind,name,status,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (step_id, task_id, parent_id, seq, str(kind), str(name)[:200], str(status), self._json(input), now, now),
            )
            db.commit()
            created = db.execute("SELECT * FROM task_steps WHERE id=?", (step_id,)).fetchone()
            return self._task_step_dict(created)

    def update_task_step(self, step_id: str, *, status: Optional[str] = None, output: Optional[Dict[str, Any]] = None, error: Optional[str] = None, input: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT * FROM task_steps WHERE id=?", (step_id,)).fetchone()
            if row is None:
                return None
            now = self._now()
            updates: Dict[str, Any] = {"updated_at": now}
            if status is not None:
                updates["status"] = str(status)
                if status == "running" and not row["started_at"]:
                    updates["started_at"] = now
                if status in {"completed", "failed", "skipped"}:
                    updates["finished_at"] = now
            if output is not None:
                updates["output_json"] = self._json(output)
            if input is not None:
                updates["input_json"] = self._json(input)
            if error is not None:
                updates["error"] = str(error)[:2000]
            assignments = ", ".join(f"{key}=?" for key in updates)
            db.execute(f"UPDATE task_steps SET {assignments} WHERE id=?", [*updates.values(), step_id])
            updated = db.execute("SELECT * FROM task_steps WHERE id=?", (step_id,)).fetchone()
            return self._task_step_dict(updated)

    def list_task_steps(self, task_id: str) -> List[Dict[str, Any]]:
        with self._connect() as db:
            return [self._task_step_dict(row) for row in db.execute("SELECT * FROM task_steps WHERE task_id=? ORDER BY seq", (task_id,))]

    def append_task_event(self, task_id: str, event_type: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Assign the next per-task sequence number atomically for SSE replay."""
        now = self._now()
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT COALESCE(MAX(seq),0)+1 AS seq FROM task_events WHERE task_id=?", (task_id,)).fetchone()
            seq = int(row["seq"])
            cursor = db.execute(
                "INSERT INTO task_events(task_id,seq,type,payload_json,created_at) VALUES(?,?,?,?,?)",
                (task_id, seq, str(event_type), self._json(payload), now),
            )
            db.commit()
            return {
                "id": int(cursor.lastrowid),
                "task_id": task_id,
                "seq": seq,
                "type": str(event_type),
                "payload": payload or {},
                "created_at": now,
            }

    def list_task_events(self, task_id: str, after_seq: int = 0, limit: int = 500) -> List[Dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM task_events WHERE task_id=? AND seq>? ORDER BY seq LIMIT ?",
                (task_id, max(0, int(after_seq)), max(1, min(int(limit), 2000))),
            )
            events = []
            for row in rows:
                data = dict(row)
                data["payload"] = json.loads(data.pop("payload_json") or "{}")
                events.append(data)
            return events

    def add_task_artifact(
        self,
        task_id: str,
        *,
        kind: str = "file",
        name: str = "",
        path: str = "",
        mime_type: str = "",
        size_bytes: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        artifact_id = uuid.uuid4().hex
        now = self._now()
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO task_artifacts(id,task_id,kind,name,path,mime_type,size_bytes,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (artifact_id, task_id, str(kind), str(name)[:200], str(path), str(mime_type), int(size_bytes), self._json(metadata), now),
            )
            row = db.execute("SELECT * FROM task_artifacts WHERE id=?", (artifact_id,)).fetchone()
            data = dict(row)
            data["metadata"] = json.loads(data.pop("metadata_json") or "{}")
            return data

    def list_task_artifacts(self, task_id: str) -> List[Dict[str, Any]]:
        with self._connect() as db:
            items = []
            for row in db.execute("SELECT * FROM task_artifacts WHERE task_id=? ORDER BY created_at", (task_id,)):
                data = dict(row)
                data["metadata"] = json.loads(data.pop("metadata_json") or "{}")
                items.append(data)
            return items

    def clear_task_artifacts(self, task_id: str, kind: Optional[str] = None) -> int:
        """Remove a task's artifacts (optionally only one kind), returning the count."""
        with self._lock, self._connect() as db:
            if kind is None:
                rows = db.execute("SELECT COUNT(*) FROM task_artifacts WHERE task_id=?", (task_id,)).fetchone()
                db.execute("DELETE FROM task_artifacts WHERE task_id=?", (task_id,))
            else:
                rows = db.execute(
                    "SELECT COUNT(*) FROM task_artifacts WHERE task_id=? AND kind=?", (task_id, str(kind))
                ).fetchone()
                db.execute("DELETE FROM task_artifacts WHERE task_id=? AND kind=?", (task_id, str(kind)))
            return int(rows[0]) if rows else 0
