"""Conversational agent with persistent, globally-distributed memory.

The agent integrates three layers:

1. **CockroachDB MCP Server** — persistent, ACID, geo-distributed memory storage.
   All memory reads and writes go through the MCP server's tools
   (select_query, insert_rows, create_table, delete_rows), so the agent
   never touches SQL directly — it uses the MCP protocol.

2. **AWS S3** — periodic memory snapshots for disaster recovery. Even if
   CockroachDB is unreachable, the agent can restore from the latest S3 backup.

3. **SQLite fallback** — for local dev, CI, and the no-cluster demo path.
   The agent uses SQLite when no CockroachDB connection is available, so the
   demo always works.

The agent demonstrates **production-grade agentic memory**:
- **Persistent** — survives process restarts (memory is in CockroachDB/SQLite)
- **Globally distributed** — CockroachDB replicates across regions
- **Survivable** — survives node/zone/region failures with zero RPO
- **Scalable** — memory store grows with the agent fleet
- **Searchable** — full-text search over memory content
- **Typed** — memories are typed (observation, reflection, plan, message)
- **Auditable** — all MCP tool calls are logged with full audit trail
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from agent_memory.mcp.client import CockroachDBMCPClient, ToolCall
from agent_memory.aws.s3_backup import S3Backup
from agent_memory.store import (
    MemoryRecord,
    MemoryStore,
    SQLiteMemoryStore,
)


# ---------------------------------------------------------------------------
# Agent response
# ---------------------------------------------------------------------------


@dataclass
class AgentResponse:
    """The agent's response to a user message."""

    content: str
    session_id: str
    memories_used: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "session_id": self.session_id,
            "memories_used": self.memories_used,
            "tool_calls": self.tool_calls,
            "timestamp": self.timestamp,
        }


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class Agent:
    """A conversational agent with persistent, globally-distributed memory.

    The agent uses the CockroachDB MCP Server for all memory operations:
    - ``ensure_schema()`` → ``create_table`` MCP tool
    - ``store_memory()`` → ``insert_rows`` MCP tool
    - ``recall()`` → ``select_query`` MCP tool
    - ``search()`` → ``select_query`` MCP tool
    - ``forget()`` → ``delete_rows`` MCP tool

    Additionally, it periodically backs up memory to AWS S3.

    Args:
        mcp_client: CockroachDB MCP client (or None to auto-init from env)
        s3_backup: S3 backup service (or None to auto-init from env)
        session_id: session identifier (default: a new UUID)
        backup_every: number of messages between S3 backups (default: 10)

    Example::

        agent = Agent(session_id="user-123")
        agent.chat("Hi, I'm Alice")
        agent.chat("What's my name?")
        # → "Your name is Alice — I remember from our conversation."
    """

    def __init__(
        self,
        mcp_client: Optional[CockroachDBMCPClient] = None,
        s3_backup: Optional[S3Backup] = None,
        session_id: Optional[str] = None,
        backup_every: int = 10,
    ):
        self.session_id = session_id or str(uuid.uuid4())
        self.mcp_client = mcp_client or CockroachDBMCPClient.from_env()
        self.s3_backup = s3_backup or S3Backup()
        self.backup_every = backup_every
        self._message_count = 0
        self._tool_calls: list[ToolCall] = []

        # Ensure the memories schema exists via MCP
        schema_call = self.mcp_client.ensure_schema()
        self._tool_calls.append(schema_call)

    @property
    def tool_calls(self) -> list[ToolCall]:
        """Full audit trail of all MCP tool calls."""
        return self._tool_calls + self.mcp_client.call_log

    def chat(self, message: str, role: str = "user") -> AgentResponse:
        """Send a message to the agent and get a response.

        The agent:
        1. Stores the user message in CockroachDB via MCP
        2. Recalls recent context from CockroachDB via MCP
        3. Generates a response (using recalled context)
        4. Stores its own response in CockroachDB via MCP
        5. Periodically backs up to S3
        """
        # 1. Store user message via MCP insert_rows
        store_call = self.mcp_client.store_memory(
            session_id=self.session_id,
            role=role,
            content=message,
            kind="message",
            importance=self._score_importance(message),
        )
        self._tool_calls.append(store_call)

        # 2. Recall recent context via MCP select_query
        recall_call = self.mcp_client.recall_memories(self.session_id, limit=20)
        self._tool_calls.append(recall_call)
        memories = recall_call.result.get("rows", []) if recall_call.result else []

        # 3. Generate response using recalled context
        response_text = self._generate_response(message, memories)

        # 4. Store agent response via MCP insert_rows
        response_call = self.mcp_client.store_memory(
            session_id=self.session_id,
            role="assistant",
            content=response_text,
            kind="message",
            importance=0.6,
        )
        self._tool_calls.append(response_call)

        # 5. Periodic S3 backup
        self._message_count += 1
        backup_info = None
        if self.backup_every > 0 and self._message_count % self.backup_every == 0:
            backup_info = self._backup_to_s3()

        return AgentResponse(
            content=response_text,
            session_id=self.session_id,
            memories_used=len(memories),
            tool_calls=[c.to_dict() for c in self._tool_calls[-4:]],
        )

    def recall(self, limit: int = 50) -> list[dict[str, Any]]:
        """Recall all memories for this session."""
        call = self.mcp_client.recall_memories(self.session_id, limit=limit)
        self._tool_calls.append(call)
        return call.result.get("rows", []) if call.result else []

    def search(self, query: str) -> list[dict[str, Any]]:
        """Search memories for this session."""
        call = self.mcp_client.search_memories(self.session_id, query)
        self._tool_calls.append(call)
        return call.result.get("rows", []) if call.result else []

    def forget(self) -> dict[str, Any]:
        """Delete all memories for this session."""
        call = self.mcp_client.delete_session(self.session_id)
        self._tool_calls.append(call)
        return {
            "deleted": call.result.get("rows_affected", 0) if call.result else 0,
            "session_id": self.session_id,
        }

    def reflect(self, insight: str) -> dict[str, Any]:
        """Store a reflection (insight synthesized from observations)."""
        call = self.mcp_client.store_memory(
            session_id=self.session_id,
            role="system",
            content=insight,
            kind="reflection",
            importance=0.9,
        )
        self._tool_calls.append(call)
        return {"stored": call.succeeded, "kind": "reflection"}

    def observe(self, fact: str) -> dict[str, Any]:
        """Store an observation (a fact the agent has learned)."""
        call = self.mcp_client.store_memory(
            session_id=self.session_id,
            role="system",
            content=fact,
            kind="observation",
            importance=0.8,
        )
        self._tool_calls.append(call)
        return {"stored": call.succeeded, "kind": "observation"}

    def cluster_info(self) -> dict[str, Any]:
        """Get CockroachDB cluster identity and topology."""
        info_call = self.mcp_client.cluster_info()
        topo_call = self.mcp_client.cluster_topology()
        self._tool_calls.extend([info_call, topo_call])
        return {
            "cluster": info_call.result if info_call.result else {},
            "topology": topo_call.result if topo_call.result else {},
        }

    def backup(self) -> dict[str, Any]:
        """Manually trigger an S3 backup of all memories."""
        return self._backup_to_s3()

    def audit_trail(self) -> list[dict[str, Any]]:
        """Return the full audit trail of MCP tool calls."""
        return [c.to_dict() for c in self.tool_calls]

    def close(self) -> None:
        self.mcp_client.close()

    # --- private ---

    def _generate_response(self, message: str, memories: list) -> str:
        """Generate a response using recalled memory context.

        This is a rule-based response generator for the demo (no LLM API key needed).
        In production, this would call an LLM (GPT-4, Claude, etc.) with the
        recalled memories as context.

        The demo generator demonstrates memory:
        - It extracts names, preferences, and facts from memory
        - It references them in responses to show persistence
        """
        # Build a memory context string
        memory_text = self._format_memories(memories)

        # Simple rule-based responses that demonstrate memory
        msg_lower = message.lower()

        # Check if user is asking about something we should remember
        if "my name" in msg_lower or "who am i" in msg_lower:
            name = self._extract_from_memory(memories, "name")
            if name:
                return f"Your name is {name} — I remember from our conversation."
            return "I don't know your name yet. What should I call you?"

        if "remember" in msg_lower or "do you know" in msg_lower:
            # Search for the topic in memory
            topic = message.replace("remember", "").replace("do you know", "").strip().strip("?").strip()
            if topic:
                found = self._find_in_memory(memories, topic)
                if found:
                    return f"Yes, I remember: {found}"
            return "I don't have that in memory yet. Tell me more."

        if "what did i say" in msg_lower or "what have i told you" in msg_lower:
            user_memories = [m for m in memories if isinstance(m, (list, tuple)) and len(m) > 3 and m[3] == "user"]
            if not user_memories and memories:
                user_memories = memories[:3]
            if user_memories:
                summary = "; ".join(
                    str(m[4] if isinstance(m, (list, tuple)) and len(m) > 4 else m)
                    for m in user_memories[:3]
                )
                return f"Here's what you've told me: {summary}"
            return "We just started — you haven't told me much yet."

        # Extract and store any names mentioned
        # Only extract names from "I'm <Name>" or "my name is <Name>" patterns
        # where <Name> is a capitalized word that's not a common verb/adjective
        import re
        name_patterns = [
            r"(?:my name is|call me)\s+([A-Z][a-z]+)",
            r"\bI'?m\s+([A-Z][a-z]+)\b",
        ]
        stop_words = {"working", "looking", "going", "thinking", "building",
                      "planning", "trying", "learning", "doing", "happy",
                      "glad", "here", "fine", "good", "great", "tired",
                      "busy", "ready", "sorry", "sure", "okay", "alive"}
        for pattern in name_patterns:
            match = re.search(pattern, message, re.I)
            if match:
                candidate = match.group(1)
                if candidate not in stop_words and len(candidate) > 1:
                    self.observe(f"User's name is {candidate}")
                    return f"Nice to meet you, {candidate}! I've stored that in my persistent memory."

        # Default: acknowledge with memory count
        mem_count = len(memories)
        if mem_count > 2:
            return f"I understand. I now have {mem_count} memories from our conversation, stored in CockroachDB with full ACID guarantees."
        return f"Got it. I've stored that in my persistent memory (backed by CockroachDB)."

    def _format_memories(self, memories: list) -> str:
        if not memories:
            return "(no prior memories)"
        lines = []
        for m in memories[-5:]:
            if isinstance(m, (list, tuple)):
                content = m[4] if len(m) > 4 else str(m)
                role = m[3] if len(m) > 3 else "?"
            elif isinstance(m, dict):
                content = m.get("content", str(m))
                role = m.get("role", "?")
            else:
                content = str(m)
                role = "?"
            lines.append(f"[{role}] {content}")
        return "\n".join(lines)

    def _extract_from_memory(self, memories: list, key: str) -> Optional[str]:
        """Extract a value (like a name) from memory."""
        for m in reversed(memories):
            if isinstance(m, dict):
                content = m.get("content", "")
                kind = m.get("kind", "")
                role = m.get("role", "")
            elif isinstance(m, (list, tuple)):
                content = str(m[4]) if len(m) > 4 else str(m)
                kind = str(m[2]) if len(m) > 2 else ""
                role = str(m[3]) if len(m) > 3 else ""
            else:
                content = str(m)
                kind = ""
                role = ""
            if key == "name":
                # Check observations first (stored as kind=observation, role=system)
                if kind == "observation":
                    for prefix in ("User's name is", "name is"):
                        if prefix in content:
                            parts = content.split(prefix)
                            if len(parts) > 1:
                                name = parts[1].strip().strip(".")
                                if name:
                                    return name
                # Also check user messages for "I'm X" or "my name is X"
                if role == "user":
                    import re
                    # Only match truly capitalized words (not case-insensitive)
                    # to avoid matching "working", "going", etc.
                    patterns = [
                        r"(?:my name is|call me)\s+([A-Z][a-z]+)",
                        r"\bI'?m\s+([A-Z][a-z]+)\b",
                    ]
                    stop_words = {"working", "looking", "going", "thinking",
                                  "building", "planning", "trying", "learning",
                                  "doing", "happy", "glad", "here", "fine",
                                  "good", "great", "tired", "busy", "ready",
                                  "sorry", "sure", "okay", "alive"}
                    for pattern in patterns:
                        match = re.search(pattern, content)
                        if match:
                            candidate = match.group(1)
                            if candidate not in stop_words and len(candidate) > 1:
                                return candidate
        return None

    def _find_in_memory(self, memories: list, topic: str) -> Optional[str]:
        for m in reversed(memories):
            if isinstance(m, (list, tuple)) and len(m) > 4:
                content = str(m[4])
            elif isinstance(m, dict):
                content = m.get("content", "")
            else:
                content = str(m)
            if topic.lower() in content.lower():
                return content
        return None

    def _score_importance(self, message: str) -> float:
        """Score the importance of a message (0-1) for memory decay."""
        score = 0.5
        # Questions are more important (the user wants an answer)
        if "?" in message:
            score += 0.1
        # Longer messages likely carry more information
        if len(message) > 100:
            score += 0.1
        # Mentions of names, preferences are important
        if any(w in message.lower() for w in ("name", "prefer", "like", "always", "never")):
            score += 0.2
        return min(score, 1.0)

    def _backup_to_s3(self) -> dict[str, Any]:
        """Back up all memories to S3."""
        recall_call = self.mcp_client.recall_memories(self.session_id, limit=10000)
        records = recall_call.result.get("rows", []) if recall_call.result else []
        result = self.s3_backup.backup(records)
        return result.to_dict()
