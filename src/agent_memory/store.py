"""Persistent memory store with CockroachDB (via MCP or direct connection) and SQLite fallback.

The store abstracts a simple memory table:

    memories(
        id           UUID PRIMARY KEY,
        session_id   STRING NOT NULL,
        role         STRING NOT NULL,       -- 'user' | 'assistant' | 'system'
        content      STRING NOT NULL,
        metadata     JSONB,                 -- arbitrary key-value
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )

CockroachDB gives us:
- Distributed ACID transactions (memory writes are durable across regions)
- Geo-partitioning (memories can be placed close to the user)
- Survivability (survives node/zone/region failures with zero RPO)
- Horizontal scale (memory store grows with the agent fleet)

The same schema works on SQLite for local development and CI, so the demo
runs without a cluster.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Memory:
    """A single memory entry — one row in the memories table."""

    id: str
    session_id: str
    role: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "role": self.role,
            "content": self.content,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class MemoryRecord:
    """A typed memory record that the agent reasons over.

    Memories are not just chat messages — they are typed, queryable knowledge:

    - ``observation``  — facts the agent has learned
    - ``reflection``    — insights the agent has synthesized
    - ``plan``          — commitments the agent has made
    - ``message``      — a conversational turn
    """

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str = "default"
    kind: str = "message"
    role: str = "user"
    content: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    importance: float = 0.5  # 0-1, used for decay / recall ranking

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "kind": self.kind,
            "role": self.role,
            "content": self.content,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
            "importance": self.importance,
        }


# ---------------------------------------------------------------------------
# Transport interface
# ---------------------------------------------------------------------------


class MemoryStore(ABC):
    """Abstract persistent memory store. Implemented by CockroachDB and SQLite transports."""

    @abstractmethod
    def add(self, record: MemoryRecord) -> MemoryRecord:
        """Persist a single memory. Returns the record (with id/created_at filled)."""

    @abstractmethod
    def recall(self, session_id: str, limit: int = 50) -> list[MemoryRecord]:
        """Recall recent memories for a session, ordered oldest-first."""

    @abstractmethod
    def search(self, session_id: str, query: str, limit: int = 10) -> list[MemoryRecord]:
        """Full-text search over memory content."""

    @abstractmethod
    def count(self, session_id: Optional[str] = None) -> int:
        """Count memories, optionally scoped to a session."""

    @abstractmethod
    def delete_session(self, session_id: str) -> int:
        """Delete all memories for a session. Returns count deleted."""

    @abstractmethod
    def list_sessions(self) -> list[str]:
        """List all session IDs that have at least one memory."""

    @abstractmethod
    def close(self) -> None:
        """Release resources."""


# ---------------------------------------------------------------------------
# SQLite transport — local dev, CI, and the no-cluster demo path
# ---------------------------------------------------------------------------


class SQLiteMemoryStore(MemoryStore):
    """SQLite-backed memory store. Same schema semantics as CockroachDB.

    Used for:
    - Local development
    - CI tests
    - The demo when a CockroachDB cluster is not available

    The schema intentionally mirrors the CockroachDB DDL so the same queries
    work against both transports.
    """

    SCHEMA_SQL = """
    CREATE TABLE IF NOT EXISTS memories (
        id           TEXT PRIMARY KEY,
        session_id   TEXT NOT NULL,
        kind         TEXT NOT NULL DEFAULT 'message',
        role         TEXT NOT NULL,
        content      TEXT NOT NULL,
        metadata     TEXT NOT NULL DEFAULT '{}',
        importance   REAL NOT NULL DEFAULT 0.5,
        created_at   TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id);
    CREATE INDEX IF NOT EXISTS idx_memories_session_created ON memories(session_id, created_at);
    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
        content, session_id UNINDEXED, content='memories', content_rowid='rowid'
    );
    """

    # Triggers keep the FTS shadow table in sync
    TRIGGER_SQL = """
    CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
        INSERT INTO memories_fts(rowid, content, session_id)
        VALUES (new.rowid, new.content, new.session_id);
    END;
    CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
        INSERT INTO memories_fts(memories_fts, rowid, content, session_id)
        VALUES ('delete', old.rowid, old.content, old.session_id);
    END;
    CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
        INSERT INTO memories_fts(memories_fts, rowid, content, session_id)
        VALUES ('delete', old.rowid, old.content, old.session_id);
        INSERT INTO memories_fts(rowid, content, session_id)
        VALUES (new.rowid, new.content, new.session_id);
    END;
    """

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(self.SCHEMA_SQL)
        self.conn.executescript(self.TRIGGER_SQL)
        self.conn.commit()

    def add(self, record: MemoryRecord) -> MemoryRecord:
        if not record.id:
            record.id = str(uuid.uuid4())
        if not record.created_at:
            record.created_at = datetime.now(timezone.utc)
        self.conn.execute(
            """INSERT INTO memories (id, session_id, kind, role, content, metadata, importance, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record.id,
                record.session_id,
                record.kind,
                record.role,
                record.content,
                json.dumps(record.metadata),
                record.importance,
                record.created_at.isoformat(),
            ),
        )
        self.conn.commit()
        return record

    def recall(self, session_id: str, limit: int = 50) -> list[MemoryRecord]:
        rows = self.conn.execute(
            """SELECT * FROM memories WHERE session_id = ?
               ORDER BY created_at ASC LIMIT ?""",
            (session_id, limit),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def search(self, session_id: str, query: str, limit: int = 10) -> list[MemoryRecord]:
        rows = self.conn.execute(
            """SELECT m.* FROM memories m
               JOIN memories_fts f ON m.rowid = f.rowid
               WHERE m.session_id = ? AND memories_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (session_id, query, limit),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def count(self, session_id: Optional[str] = None) -> int:
        if session_id:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM memories WHERE session_id = ?", (session_id,)
            ).fetchone()
        else:
            row = self.conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return row[0]

    def delete_session(self, session_id: str) -> int:
        cur = self.conn.execute(
            "DELETE FROM memories WHERE session_id = ?", (session_id,)
        )
        self.conn.commit()
        return cur.rowcount

    def list_sessions(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT session_id FROM memories ORDER BY session_id"
        ).fetchall()
        return [r[0] for r in rows]

    def close(self) -> None:
        self.conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(
            id=row["id"],
            session_id=row["session_id"],
            kind=row["kind"],
            role=row["role"],
            content=row["content"],
            metadata=json.loads(row["metadata"]) if row["metadata"] else {},
            created_at=datetime.fromisoformat(row["created_at"]),
            importance=row["importance"],
        )


# ---------------------------------------------------------------------------
# CockroachDB DDL — used by both the MCP client and a direct psycopg2 transport
# ---------------------------------------------------------------------------

COCKROACHDB_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS memories (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id   STRING NOT NULL,
    kind         STRING NOT NULL DEFAULT 'message',
    role         STRING NOT NULL,
    content      STRING NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}'::JSONB,
    importance   FLOAT NOT NULL DEFAULT 0.5,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id);
CREATE INDEX IF NOT EXISTS idx_memories_session_created ON memories(session_id, created_at);
-- CockroachDB supports inverted indexes on JSONB for metadata queries
CREATE INVERTED INDEX IF NOT EXISTS idx_memories_metadata ON memories(metadata);
"""
