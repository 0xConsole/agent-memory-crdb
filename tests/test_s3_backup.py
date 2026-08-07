"""Tests for the S3 backup service."""

import pytest
from agent_memory.aws.s3_backup import S3Backup, BackupResult
from agent_memory.store import MemoryRecord


class TestS3Backup:
    def test_mock_mode_when_no_creds(self):
        """S3Backup should use mock mode when AWS creds are absent."""
        backup = S3Backup(bucket="test")
        assert backup.is_mock

    def test_backup_returns_result(self, s3_backup):
        records = [
            {"id": "1", "session_id": "s1", "content": "hello"},
            {"id": "2", "session_id": "s1", "content": "world"},
        ]
        result = s3_backup.backup(records)
        assert result.succeeded
        assert result.num_records == 2
        assert result.size_bytes > 0
        assert "backup-" in result.key

    def test_backup_compressed(self, s3_backup):
        """Backup should be gzip-compressed."""
        records = [{"content": "test data " * 100}]
        result = s3_backup.backup(records)
        # Compressed should be smaller than raw JSON for repetitive data
        import json
        raw_size = len(json.dumps(records).encode())
        assert result.size_bytes < raw_size

    def test_list_backups(self, s3_backup):
        records = [{"content": "test1"}]
        s3_backup.backup(records)
        s3_backup.backup(records)

        backups = s3_backup.list_backups()
        assert len(backups) >= 2

    def test_restore(self, s3_backup):
        records = [
            {"id": "1", "session_id": "s1", "content": "hello"},
            {"id": "2", "session_id": "s1", "content": "world"},
        ]
        result = s3_backup.backup(records)
        restored = s3_backup.restore(result.key)

        assert len(restored) == 2
        assert restored[0]["content"] == "hello"
        assert restored[1]["content"] == "world"

    def test_restore_nonexistent_key(self, s3_backup):
        restored = s3_backup.restore("nonexistent-key")
        assert len(restored) == 1
        assert "error" in restored[0]

    def test_latest_backup_key(self, s3_backup):
        s3_backup.backup([{"content": "first"}])
        s3_backup.backup([{"content": "second"}])

        latest = s3_backup.latest_backup_key()
        assert latest is not None
        assert "backup-" in latest

    def test_backup_result_to_dict(self):
        result = BackupResult(
            bucket="test",
            key="test-key",
            size_bytes=100,
            num_records=5,
        )
        d = result.to_dict()
        assert d["bucket"] == "test"
        assert d["key"] == "test-key"
        assert d["num_records"] == 5
        assert d["succeeded"] is True

    def test_empty_backup(self, s3_backup):
        result = s3_backup.backup([])
        assert result.succeeded
        assert result.num_records == 0

    def test_multiple_sessions_in_backup(self, s3_backup):
        records = [
            {"session_id": "s1", "content": "a"},
            {"session_id": "s2", "content": "b"},
            {"session_id": "s1", "content": "c"},
        ]
        result = s3_backup.backup(records)
        restored = s3_backup.restore(result.key)
        sessions = {r["session_id"] for r in restored}
        assert sessions == {"s1", "s2"}
