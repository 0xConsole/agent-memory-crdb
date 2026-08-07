"""AWS S3 backup service — free-tier memory snapshots.

Uses AWS S3 free tier (5 GB storage, 2,000 PUT, 20,000 GET requests/month) to
persist periodic snapshots of the agent's memory store. This demonstrates
AWS integration and adds a disaster-recovery layer: even if CockroachDB is
unreachable, the agent can restore from the latest S3 snapshot.

The backup is a JSON array of all memory records, compressed with gzip.
In production this would be a Lambda-triggered batch job; for the demo
it runs as a simple synchronous call with boto3 (or is mocked if boto3
is not installed).
"""

from __future__ import annotations

import gzip
import io
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Backup record
# ---------------------------------------------------------------------------


@dataclass
class BackupResult:
    """Result of a backup operation."""

    bucket: str
    key: str
    size_bytes: int
    num_records: int
    timestamp: float = field(default_factory=time.time)
    error: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        return self.error is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "key": self.key,
            "size_bytes": self.size_bytes,
            "num_records": self.num_records,
            "timestamp": self.timestamp,
            "error": self.error,
            "succeeded": self.succeeded,
        }


# ---------------------------------------------------------------------------
# S3 Backup
# ---------------------------------------------------------------------------


class S3Backup:
    """AWS S3 free-tier memory backup service.

    Environment variables:
        AWS_S3_BUCKET       — bucket name for backups
        AWS_REGION          — AWS region (default: us-east-1)
        AWS_ACCESS_KEY_ID   — AWS credentials
        AWS_SECRET_ACCESS_KEY

    If boto3 is not installed or AWS credentials are absent, falls back to
    a mock that stores backups locally in memory (for the demo).
    """

    def __init__(
        self,
        bucket: Optional[str] = None,
        region: str = "us-east-1",
        prefix: str = "agent-memory-backups/",
    ):
        self.bucket = bucket or os.environ.get("AWS_S3_BUCKET", "agent-memory-backups")
        self.region = region
        self.prefix = prefix
        self._client = None
        self._mock_storage: dict[str, bytes] = {}
        self._mock = False
        self._init_client()

    def _init_client(self) -> None:
        """Initialize S3 client. Falls back to mock if boto3/creds unavailable."""
        has_creds = bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))
        has_boto3 = self._check_boto3()

        if has_creds and has_boto3:
            try:
                import boto3
                self._client = boto3.client("s3", region_name=self.region)
                self._mock = False
            except Exception:  # noqa: BLE001
                self._mock = True
        else:
            self._mock = True

    @staticmethod
    def _check_boto3() -> bool:
        try:
            import boto3  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def is_mock(self) -> bool:
        return self._mock

    def backup(self, records: list[dict[str, Any]]) -> BackupResult:
        """Back up a list of memory records to S3 as compressed JSON.

        Args:
            records: list of memory record dicts (from MemoryRecord.to_dict())

        Returns:
            BackupResult with the backup metadata.
        """
        # Serialize + compress
        data = json.dumps(records, default=str).encode("utf-8")
        compressed = gzip.compress(data)
        # Use a monotonic counter + timestamp to avoid key collisions
        timestamp = int(time.time())
        if not hasattr(self, "_backup_counter"):
            self._backup_counter = 0
        self._backup_counter += 1
        key = f"{self.prefix}backup-{timestamp}-{self._backup_counter}.json.gz"

        try:
            if self._mock:
                self._mock_storage[key] = compressed
            else:
                self._client.put_object(  # type: ignore[union-attr]
                    Bucket=self.bucket,
                    Key=key,
                    Body=compressed,
                    ContentType="application/gzip",
                )
            return BackupResult(
                bucket=self.bucket,
                key=key,
                size_bytes=len(compressed),
                num_records=len(records),
            )
        except Exception as exc:  # noqa: BLE001
            return BackupResult(
                bucket=self.bucket,
                key=key,
                size_bytes=0,
                num_records=len(records),
                error=str(exc),
            )

    def list_backups(self) -> list[dict[str, Any]]:
        """List available backups in the bucket."""
        if self._mock:
            return [
                {
                    "key": k,
                    "size_bytes": len(v),
                    "last_modified": time.time(),
                }
                for k, v in sorted(self._mock_storage.items())
            ]
        try:
            response = self._client.list_objects_v2(  # type: ignore[union-attr]
                Bucket=self.bucket,
                Prefix=self.prefix,
            )
            return [
                {
                    "key": obj["Key"],
                    "size_bytes": obj["Size"],
                    "last_modified": obj["LastModified"].isoformat(),
                }
                for obj in response.get("Contents", [])
            ]
        except Exception as exc:  # noqa: BLE001
            return [{"error": str(exc)}]

    def restore(self, key: str) -> list[dict[str, Any]]:
        """Restore memory records from a backup.

        Args:
            key: S3 object key (from list_backups)

        Returns:
            list of memory record dicts.
        """
        try:
            if self._mock:
                compressed = self._mock_storage[key]
            else:
                response = self._client.get_object(  # type: ignore[union-attr]
                    Bucket=self.bucket, Key=key
                )
                compressed = response["Body"].read()

            data = gzip.decompress(compressed)
            return json.loads(data)
        except Exception as exc:  # noqa: BLE001
            return [{"error": str(exc)}]

    def latest_backup_key(self) -> Optional[str]:
        """Return the key of the most recent backup, or None."""
        backups = self.list_backups()
        if not backups or "error" in backups[-1]:
            return None
        return backups[-1]["key"] if backups else None
