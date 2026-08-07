"""Test fixtures for Agent Memory."""

import pytest
import tempfile
import os

from agent_memory.store import SQLiteMemoryStore, MemoryRecord
from agent_memory.mcp.client import CockroachDBMCPClient, MockMCPTransport
from agent_memory.aws.s3_backup import S3Backup
from agent_memory.agent import Agent


@pytest.fixture
def memory_store():
    """A fresh SQLite memory store."""
    store = SQLiteMemoryStore(":memory:")
    yield store
    store.close()


@pytest.fixture
def mcp_client():
    """A CockroachDB MCP client with mock transport."""
    client = CockroachDBMCPClient(transport=MockMCPTransport(enable_writes=True))
    yield client
    client.close()


@pytest.fixture
def s3_backup():
    """An S3 backup service (mock mode)."""
    return S3Backup(bucket="test-backups")


@pytest.fixture
def agent(mcp_client, s3_backup):
    """An agent with mock MCP and mock S3."""
    a = Agent(mcp_client=mcp_client, s3_backup=s3_backup, session_id="test-session")
    yield a
    a.close()


@pytest.fixture
def temp_db():
    """A temporary file-based SQLite DB."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield path
    os.unlink(path)
