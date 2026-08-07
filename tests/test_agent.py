"""Tests for the Agent class."""

import pytest
from agent_memory.agent import Agent, AgentResponse
from agent_memory.mcp.client import CockroachDBMCPClient, MockMCPTransport
from agent_memory.aws.s3_backup import S3Backup


class TestAgent:
    def test_agent_initialization(self, agent):
        """Agent should initialize and create the schema via MCP."""
        assert agent.session_id == "test-session"
        assert len(agent.tool_calls) > 0  # at least the schema call

    def test_chat_returns_response(self, agent):
        response = agent.chat("Hello, I'm Alice")
        assert isinstance(response, AgentResponse)
        assert response.session_id == "test-session"
        assert response.content  # non-empty
        assert response.memories_used >= 0

    def test_chat_stores_memory(self, agent):
        agent.chat("Hello, I'm Alice")
        memories = agent.recall()
        assert len(memories) > 0

    def test_chat_persists_across_agent_instances(self):
        """Memories should persist across agent instances (simulated restart).

        The mock transport is stateful, so when we pass the same transport to
        a new Agent, the memories stored via insert_rows are still there for
        select_query to retrieve. This simulates CockroachDB persistence.
        """
        transport = MockMCPTransport(enable_writes=True)
        mcp1 = CockroachDBMCPClient(transport=transport)
        s3 = S3Backup(bucket="test")
        agent1 = Agent(mcp_client=mcp1, s3_backup=s3, session_id="persist-test")
        agent1.chat("Hi, I'm Bob and I like Python")
        agent1.close()

        # New agent, SAME transport (simulating same CockroachDB cluster)
        mcp2 = CockroachDBMCPClient(transport=transport)
        agent2 = Agent(mcp_client=mcp2, s3_backup=s3, session_id="persist-test")
        memories = agent2.recall()
        assert len(memories) >= 2  # user message + agent response stored

    def test_remember_name(self, agent):
        """Agent should remember the user's name."""
        agent.chat("Hi, I'm Alice")
        response = agent.chat("What's my name?")
        assert "Alice" in response.content

    def test_recall(self, agent):
        agent.chat("Message 1")
        agent.chat("Message 2")
        memories = agent.recall()
        assert len(memories) >= 4  # 2 user + 2 assistant

    def test_search(self, agent):
        agent.chat("I love Python programming")
        agent.chat("I also like Java")
        results = agent.search("Python")
        assert len(results) > 0

    def test_forget(self, agent):
        agent.chat("Remember this")
        result = agent.forget()
        assert "deleted" in result

    def test_observe(self, agent):
        result = agent.observe("The user prefers morning meetings")
        assert result["stored"]
        assert result["kind"] == "observation"

    def test_reflect(self, agent):
        result = agent.reflect("The user is a Python developer who values persistence")
        assert result["stored"]
        assert result["kind"] == "reflection"

    def test_cluster_info(self, agent):
        info = agent.cluster_info()
        assert "cluster" in info
        assert "topology" in info

    def test_backup(self, agent):
        agent.chat("Some content to back up")
        result = agent.backup()
        assert "succeeded" in result

    def test_audit_trail(self, agent):
        agent.chat("Hello")
        trail = agent.audit_trail()
        assert len(trail) > 0
        # Each entry should have required fields
        for entry in trail:
            assert "name" in entry
            assert "succeeded" in entry
            assert "duration_ms" in entry

    def test_tool_calls_include_mcp_tools(self, agent):
        """Agent should use MCP tools (insert_rows, select_query, create_table)."""
        agent.chat("Hello")
        trail = agent.audit_trail()
        tool_names = {t["name"] for t in trail}
        # The agent should use at least these MCP tools
        assert "create_table" in tool_names  # from schema init
        assert "insert_rows" in tool_names  # from storing messages
        assert "select_query" in tool_names  # from recall

    def test_importance_scoring(self, agent):
        """Important messages should get higher importance scores."""
        normal = agent._score_importance("hello")
        question = agent._score_importance("what is my name?")
        assert question > normal

    def test_response_includes_tool_calls(self, agent):
        response = agent.chat("Hello")
        assert len(response.tool_calls) > 0
        assert all("name" in tc for tc in response.tool_calls)

    def test_multiple_sessions_isolated(self):
        """Memories from different sessions should not leak."""
        mcp = CockroachDBMCPClient(transport=MockMCPTransport(enable_writes=True))
        s3 = S3Backup(bucket="test")

        agent1 = Agent(mcp_client=mcp, s3_backup=s3, session_id="session-a")
        agent1.chat("I'm Alice")

        agent2 = Agent(mcp_client=mcp, s3_backup=s3, session_id="session-b")
        agent2.chat("I'm Bob")

        # agent2 should not see agent1's memories
        memories_b = agent2.recall()
        for m in memories_b:
            if isinstance(m, (list, tuple)) and len(m) > 4:
                content = str(m[4])
            elif isinstance(m, dict):
                content = m.get("content", "")
            else:
                content = str(m)
            assert "Alice" not in content
