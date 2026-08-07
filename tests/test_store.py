"""Tests for the memory store (SQLite transport)."""

import pytest
from agent_memory.store import SQLiteMemoryStore, MemoryRecord, Memory
from datetime import datetime, timezone


class TestMemoryRecord:
    def test_create_memory_record(self):
        record = MemoryRecord(
            session_id="s1",
            role="user",
            content="Hello world",
            kind="message",
        )
        assert record.session_id == "s1"
        assert record.role == "user"
        assert record.content == "Hello world"
        assert record.kind == "message"
        assert record.id  # auto-generated UUID
        assert record.created_at  # auto-generated timestamp

    def test_to_dict(self):
        record = MemoryRecord(session_id="s1", role="user", content="test")
        d = record.to_dict()
        assert d["session_id"] == "s1"
        assert d["role"] == "user"
        assert d["content"] == "test"
        assert "id" in d
        assert "created_at" in d

    def test_default_importance(self):
        record = MemoryRecord(session_id="s1", role="user", content="test")
        assert record.importance == 0.5

    def test_custom_metadata(self):
        record = MemoryRecord(
            session_id="s1", role="user", content="test",
            metadata={"source": "api", "score": 0.9}
        )
        assert record.metadata["source"] == "api"
        assert record.metadata["score"] == 0.9


class TestSQLiteMemoryStore:
    def test_add_and_recall(self, memory_store):
        record = MemoryRecord(session_id="s1", role="user", content="Hello")
        memory_store.add(record)

        memories = memory_store.recall("s1")
        assert len(memories) == 1
        assert memories[0].content == "Hello"
        assert memories[0].role == "user"

    def test_recall_empty_session(self, memory_store):
        memories = memory_store.recall("nonexistent")
        assert memories == []

    def test_recall_multiple_ordered(self, memory_store):
        for i in range(5):
            memory_store.add(MemoryRecord(
                session_id="s1", role="user", content=f"Message {i}"
            ))
        memories = memory_store.recall("s1")
        assert len(memories) == 5
        # Should be ordered oldest-first
        assert memories[0].content == "Message 0"
        assert memories[4].content == "Message 4"

    def test_recall_limit(self, memory_store):
        for i in range(10):
            memory_store.add(MemoryRecord(
                session_id="s1", role="user", content=f"Message {i}"
            ))
        memories = memory_store.recall("s1", limit=3)
        assert len(memories) == 3

    def test_search(self, memory_store):
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="I love Python"))
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="I love Java"))
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="Hello world"))

        results = memory_store.search("s1", "love")
        assert len(results) == 2

    def test_count_total(self, memory_store):
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="a"))
        memory_store.add(MemoryRecord(session_id="s2", role="user", content="b"))
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="c"))

        assert memory_store.count() == 3
        assert memory_store.count("s1") == 2
        assert memory_store.count("s2") == 1

    def test_delete_session(self, memory_store):
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="a"))
        memory_store.add(MemoryRecord(session_id="s2", role="user", content="b"))
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="c"))

        deleted = memory_store.delete_session("s1")
        assert deleted == 2
        assert memory_store.count("s1") == 0
        assert memory_store.count("s2") == 1

    def test_list_sessions(self, memory_store):
        memory_store.add(MemoryRecord(session_id="s1", role="user", content="a"))
        memory_store.add(MemoryRecord(session_id="s2", role="user", content="b"))

        sessions = memory_store.list_sessions()
        assert set(sessions) == {"s1", "s2"}

    def test_persistence_across_connections(self, temp_db):
        """Memories should survive close/reopen (SQLite file-based)."""
        store1 = SQLiteMemoryStore(temp_db)
        store1.add(MemoryRecord(session_id="s1", role="user", content="persistent"))
        store1.close()

        store2 = SQLiteMemoryStore(temp_db)
        memories = store2.recall("s1")
        assert len(memories) == 1
        assert memories[0].content == "persistent"
        store2.close()

    def test_metadata_round_trip(self, memory_store):
        record = MemoryRecord(
            session_id="s1", role="user", content="test",
            metadata={"key": "value", "num": 42}
        )
        memory_store.add(record)
        memories = memory_store.recall("s1")
        assert memories[0].metadata["key"] == "value"
        assert memories[0].metadata["num"] == 42
