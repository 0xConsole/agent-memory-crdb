"""Tests for the CockroachDB MCP client."""

import pytest
from agent_memory.mcp.client import (
    CockroachDBMCPClient,
    MockMCPTransport,
    READ_TOOLS,
    WRITE_TOOLS,
    ALL_TOOLS,
    ToolCall,
)


class TestMockMCPTransport:
    def test_list_tools_includes_all_read_tools(self):
        transport = MockMCPTransport(enable_writes=True)
        tools = transport.list_tools()
        for tool in READ_TOOLS:
            assert tool in tools

    def test_list_tools_includes_write_tools_when_enabled(self):
        transport = MockMCPTransport(enable_writes=True)
        tools = transport.list_tools()
        for tool in WRITE_TOOLS:
            assert tool in tools

    def test_list_tools_excludes_write_tools_when_disabled(self):
        transport = MockMCPTransport(enable_writes=False)
        tools = transport.list_tools()
        for tool in WRITE_TOOLS:
            assert tool not in tools

    def test_call_tool_list_databases(self):
        transport = MockMCPTransport()
        call = transport.call_tool("list_databases", {})
        assert call.succeeded
        assert "databases" in call.result

    def test_call_tool_get_cluster(self):
        transport = MockMCPTransport()
        call = transport.call_tool("get_cluster", {})
        assert call.succeeded
        assert "cluster_id" in call.result
        assert "binary_version" in call.result

    def test_call_tool_create_table(self):
        transport = MockMCPTransport(enable_writes=True)
        call = transport.call_tool("create_table", {
            "statement": "CREATE TABLE test (id INT PRIMARY KEY)"
        })
        assert call.succeeded
        assert call.result["table"] == "test"

    def test_call_tool_insert_rows(self):
        transport = MockMCPTransport(enable_writes=True)
        transport.call_tool("create_table", {
            "statement": "CREATE TABLE test (id INT PRIMARY KEY, name STRING)"
        })
        call = transport.call_tool("insert_rows", {
            "statement": "INSERT INTO test VALUES (1, 'Alice')"
        })
        assert call.succeeded
        assert call.result["rows_affected"] == 1

    def test_write_tool_blocked_when_disabled(self):
        transport = MockMCPTransport(enable_writes=False)
        call = transport.call_tool("create_table", {
            "statement": "CREATE TABLE test (id INT)"
        })
        assert not call.succeeded
        assert "CRDB_MCP_ENABLE_WRITE_QUERIES" in call.error

    def test_unknown_tool_returns_error(self):
        transport = MockMCPTransport()
        call = transport.call_tool("nonexistent_tool", {})
        assert not call.succeeded
        assert "Unknown tool" in call.error

    def test_call_log_records_all_calls(self):
        transport = MockMCPTransport()
        transport.call_tool("list_databases", {})
        transport.call_tool("get_cluster", {})
        assert len(transport.call_log) == 2

    def test_tool_call_duration_measured(self):
        transport = MockMCPTransport()
        call = transport.call_tool("get_cluster", {})
        assert call.duration_ms >= 0


class TestCockroachDBMCPClient:
    def test_ensure_schema(self, mcp_client):
        call = mcp_client.ensure_schema()
        assert call.succeeded

    def test_store_memory(self, mcp_client):
        mcp_client.ensure_schema()
        call = mcp_client.store_memory(
            session_id="s1",
            role="user",
            content="Hello world",
        )
        assert call.succeeded

    def test_recall_memories(self, mcp_client):
        mcp_client.ensure_schema()
        mcp_client.store_memory(session_id="s1", role="user", content="Memory 1")
        mcp_client.store_memory(session_id="s1", role="assistant", content="Response 1")
        mcp_client.store_memory(session_id="s2", role="user", content="Other session")

        call = mcp_client.recall_memories("s1")
        assert call.succeeded

    def test_search_memories(self, mcp_client):
        mcp_client.ensure_schema()
        mcp_client.store_memory(session_id="s1", role="user", content="I love Python")
        mcp_client.store_memory(session_id="s1", role="user", content="I love Java")

        call = mcp_client.search_memories("s1", "Python")
        assert call.succeeded

    def test_delete_session(self, mcp_client):
        mcp_client.ensure_schema()
        mcp_client.store_memory(session_id="s1", role="user", content="test")
        call = mcp_client.delete_session("s1")
        assert call.succeeded

    def test_cluster_info(self, mcp_client):
        call = mcp_client.cluster_info()
        assert call.succeeded
        assert "cluster_id" in call.result

    def test_cluster_topology(self, mcp_client):
        call = mcp_client.cluster_topology()
        assert call.succeeded
        assert "nodes" in call.result

    def test_from_env_without_url_uses_mock(self):
        import os
        old = os.environ.pop("CRDB_DATABASE_URL", None)
        try:
            client = CockroachDBMCPClient.from_env()
            assert isinstance(client.transport, MockMCPTransport)
        finally:
            if old:
                os.environ["CRDB_DATABASE_URL"] = old

    def test_list_tools_returns_all_when_writes_enabled(self, mcp_client):
        tools = mcp_client.list_tools()
        for tool in READ_TOOLS:
            assert tool in tools
        for tool in WRITE_TOOLS:
            assert tool in tools

    def test_audit_trail_via_call_log(self, mcp_client):
        mcp_client.ensure_schema()
        mcp_client.store_memory(session_id="s1", role="user", content="test")
        assert len(mcp_client.call_log) >= 2
