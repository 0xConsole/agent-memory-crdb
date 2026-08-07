"""Agent Memory — persistent, globally-distributed agent memory powered by CockroachDB MCP Server + AWS.

This package provides:
- :class:`MemoryStore` — a persistent memory backend with CockroachDB and SQLite transports.
- :class:`CockroachDBMCPClient` — a client for the CockroachDB MCP Server (read + write tools).
- :class:`S3Backup` — AWS S3 free-tier memory backup/snapshot service.
- :class:`Agent` — a conversational agent that remembers across sessions, failures, and scale.
"""

__version__ = "0.1.0"

from agent_memory.agent import Agent, AgentResponse
from agent_memory.store import Memory, MemoryRecord, MemoryStore
from agent_memory.mcp.client import CockroachDBMCPClient
from agent_memory.aws.s3_backup import S3Backup

__all__ = [
    "Agent",
    "AgentResponse",
    "Memory",
    "MemoryRecord",
    "MemoryStore",
    "CockroachDBMCPClient",
    "S3Backup",
    "__version__",
]
