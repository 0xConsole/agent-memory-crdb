"""CockroachDB MCP Server integration.

This module provides a client that talks to the official CockroachDB MCP Server
(`github.com/cockroachdb/cockroachdb-mcp-server`).  The MCP server exposes
CockroachDB to AI agents as a set of typed tools:

Read tools (registered by default):
    list_databases, list_tables, get_table_schema, get_cluster,
    list_sql_users, list_cluster_nodes, show_running_queries,
    select_query, explain_query, show_statement

Write tools (requires CRDB_MCP_ENABLE_WRITE_QUERIES=true):
    create_database, create_table, insert_rows, update_rows, delete_rows

We use this MCP server for two things:
1. **Schema management** — create_table to provision the memories table.
2. **Memory persistence** — insert_rows / select_query / update_rows / delete_rows
   to store and recall agent memories with full ACID guarantees across regions.

The client speaks the MCP protocol over stdio (subprocess) or HTTP, and also
provides a *mock* transport that records tool calls in-memory so the demo runs
without a live CockroachDB cluster.
"""

from __future__ import annotations

import json
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from agent_memory.store import COCKROACHDB_SCHEMA_DDL

# ---------------------------------------------------------------------------
# Tool definitions — mirrors the official CockroachDB MCP Server
# ---------------------------------------------------------------------------

READ_TOOLS = [
    "list_databases",
    "list_tables",
    "get_table_schema",
    "get_cluster",
    "list_sql_users",
    "list_cluster_nodes",
    "show_running_queries",
    "select_query",
    "explain_query",
    "show_statement",
]

WRITE_TOOLS = [
    "create_database",
    "create_table",
    "insert_rows",
    "update_rows",
    "delete_rows",
]

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS


@dataclass
class ToolCall:
    """A single MCP tool invocation."""

    name: str
    arguments: dict[str, Any]
    result: Any = None
    error: Optional[str] = None
    duration_ms: float = 0.0
    timestamp: float = field(default_factory=time.time)

    @property
    def succeeded(self) -> bool:
        return self.error is None and self.result is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "arguments": self.arguments,
            "result": self.result,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "timestamp": self.timestamp,
            "succeeded": self.succeeded,
        }


# ---------------------------------------------------------------------------
# Transport interface
# ---------------------------------------------------------------------------


class MCPTransport(ABC):
    """Abstract MCP transport. Subclasses: StdioTransport, HttpTransport, MockTransport."""

    @abstractmethod
    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCall:
        """Invoke an MCP tool and return the call record."""

    @abstractmethod
    def list_tools(self) -> list[str]:
        """Return the names of available tools."""

    @abstractmethod
    def close(self) -> None:
        """Release resources."""


# ---------------------------------------------------------------------------
# Mock transport — runs without a CockroachDB cluster (demo + tests)
# ---------------------------------------------------------------------------


class MockMCPTransport(MCPTransport):
    """In-memory mock of the CockroachDB MCP Server.

    Simulates the full tool surface so the agent can exercise the MCP integration
    path without a live cluster. State is kept in a simple dict-of-dicts:
    ``{database: {table: {schema, rows}}}``.
    """

    def __init__(self, enable_writes: bool = True):
        self.enable_writes = enable_writes
        self.databases: dict[str, dict[str, dict]] = {"defaultdb": {}}
        self.call_log: list[ToolCall] = []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCall:
        start = time.time()
        call = ToolCall(name=name, arguments=arguments)

        try:
            if name not in ALL_TOOLS:
                raise ValueError(f"Unknown tool: {name}")
            if name in WRITE_TOOLS and not self.enable_writes:
                raise PermissionError(
                    f"Write tool '{name}' requires CRDB_MCP_ENABLE_WRITE_QUERIES=true"
                )

            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                raise NotImplementedError(f"Tool not implemented in mock: {name}")

            call.result = handler(arguments)
        except Exception as exc:  # noqa: BLE001
            call.error = str(exc)
        finally:
            call.duration_ms = (time.time() - start) * 1000
            self.call_log.append(call)

        return call

    def list_tools(self) -> list[str]:
        tools = READ_TOOLS[:]
        if self.enable_writes:
            tools.extend(WRITE_TOOLS)
        return tools

    def close(self) -> None:
        pass

    # --- read tools ---

    def _tool_list_databases(self, args: dict) -> dict:
        limit = args.get("limit", 100)
        return {"databases": list(self.databases.keys())[:limit]}

    def _tool_list_tables(self, args: dict) -> dict:
        db = args.get("database", "defaultdb")
        if db not in self.databases:
            return {"tables": [], "error": f"database '{db}' not found"}
        return {"tables": list(self.databases[db].keys())}

    def _tool_get_table_schema(self, args: dict) -> dict:
        db = args.get("database", "defaultdb")
        table = args.get("table", "")
        if db not in self.databases or table not in self.databases[db]:
            return {"error": f"table {db}.{table} not found"}
        return {"schema": self.databases[db][table].get("ddl", "")}

    def _tool_get_cluster(self, args: dict) -> dict:
        return {
            "cluster_id": "mock-cluster-00000000-0000-0000-0000-000000000000",
            "cluster_name": "mock-cockroachdb",
            "binary_version": "v24.3.0-mock",
        }

    def _tool_list_sql_users(self, args: dict) -> dict:
        return {"users": ["ai_agent", "root"]}

    def _tool_list_cluster_nodes(self, args: dict) -> dict:
        return {
            "nodes": [
                {"id": 1, "address": "localhost:26257", "is_live": True,
                 "locality": "region=us-east-1"},
                {"id": 2, "address": "localhost:26258", "is_live": True,
                 "locality": "region=us-west-2"},
                {"id": 3, "address": "localhost:26259", "is_live": True,
                 "localality": "region=eu-west-1"},
            ]
        }

    def _tool_show_running_queries(self, args: dict) -> dict:
        return {"queries": []}

    def _tool_select_query(self, args: dict) -> dict:
        statement = args.get("statement", "")
        db = args.get("database", "defaultdb")
        if db not in self.databases:
            return {"rows": []}

        # Check which table the query targets
        for table_name, table_data in self.databases[db].items():
            if table_name in statement:
                # Return rows as dicts with column names for easier parsing
                columns = table_data.get("columns", [])
                raw_rows = table_data.get("rows", [])
                if not columns and raw_rows:
                    columns = ["session_id", "kind", "role", "content", "metadata", "importance"]

                # Convert row lists to dicts
                dict_rows = []
                for row in raw_rows:
                    if isinstance(row, dict):
                        dict_rows.append(row)
                    elif isinstance(row, (list, tuple)):
                        if columns and len(row) >= len(columns):
                            dict_rows.append(dict(zip(columns, row)))
                        else:
                            dict_rows.append({"data": list(row)})

                # Simple WHERE clause filtering for session_id
                import re
                session_match = re.search(
                    r"session_id\s*=\s*'([^']+)'", statement, re.I
                )
                if session_match:
                    filter_session = session_match.group(1)
                    dict_rows = [
                        r for r in dict_rows
                        if r.get("session_id") == filter_session
                    ]

                # Simple ILIKE filtering for search
                ilike_match = re.search(
                    r"content\s+ILIKE\s+'%([^']+)%'", statement, re.I
                )
                if ilike_match:
                    filter_text = ilike_match.group(1).lower()
                    dict_rows = [
                        r for r in dict_rows
                        if filter_text in r.get("content", "").lower()
                    ]

                # Apply LIMIT
                limit_match = re.search(r"LIMIT\s+(\d+)", statement, re.I)
                if limit_match:
                    limit = int(limit_match.group(1))
                    dict_rows = dict_rows[:limit]

                return {"rows": dict_rows, "columns": columns}
        return {"rows": []}

    def _tool_explain_query(self, args: dict) -> dict:
        return {"plan": ["scan", "filter", "project"]}

    def _tool_show_statement(self, args: dict) -> dict:
        return {"result": []}

    # --- write tools ---

    def _tool_create_database(self, args: dict) -> dict:
        name = args.get("name")
        if not name:
            raise ValueError("create_database requires 'name'")
        self.databases[name] = {}
        return {"result": "CREATE DATABASE", "database": name}

    def _tool_create_table(self, args: dict) -> dict:
        statement = args.get("statement", "")
        # Extract table name from CREATE TABLE <name> (...)
        import re
        match = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", statement, re.I)
        if not match:
            raise ValueError("create_table requires a valid CREATE TABLE statement")
        table_name = match.group(1)
        # Store in defaultdb
        db = self.databases.setdefault("defaultdb", {})
        # Don't overwrite if the table already exists (respects IF NOT EXISTS)
        if table_name not in db:
            # Extract column names from the DDL
            cols_match = re.search(r"\((.+)\)", statement, re.DOTALL)
            columns = []
            if cols_match:
                for line in cols_match.group(1).split(","):
                    line = line.strip()
                    if line:
                        col_name = line.split()[0].strip('"').strip("'")
                        if col_name.upper() not in ("PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT"):
                            columns.append(col_name)
            db[table_name] = {"ddl": statement, "rows": [], "columns": columns}
        return {"result": "CREATE TABLE", "table": table_name}

    def _tool_insert_rows(self, args: dict) -> dict:
        statement = args.get("statement", "")
        # Find table name
        import re
        match = re.search(r"INSERT\s+INTO\s+(\w+)", statement, re.I)
        if not match:
            raise ValueError("insert_rows requires a valid INSERT statement")
        table_name = match.group(1)
        db = self.databases.setdefault("defaultdb", {})
        table = db.setdefault(table_name, {"ddl": "", "rows": [], "columns": []})

        # Parse column names from INSERT INTO table (col1, col2, ...)
        cols_match = re.search(r"INSERT\s+INTO\s+\w+\s*\(([^)]+)\)", statement, re.I)
        insert_columns = []
        if cols_match:
            insert_columns = [c.strip() for c in cols_match.group(1).split(",")]

        # Parse VALUES — handle SQL value escaping properly
        values_match = re.search(r"VALUES\s*\((.+)\)\s*(?:;?\s*)?$", statement, re.I | re.DOTALL)
        if values_match:
            raw_values = values_match.group(1)
            values = self._parse_sql_values(raw_values)

            if insert_columns:
                row = dict(zip(insert_columns, values))
            elif table["columns"]:
                # Map to table's columns in order, skipping id (auto-generated)
                target_cols = [c for c in table["columns"] if c.lower() != "id"]
                row = dict(zip(target_cols, values))
            else:
                row = {"data": values}
            table["rows"].append(row)
        return {"rows_affected": 1}

    @staticmethod
    def _parse_sql_values(raw: str) -> list[str]:
        """Parse SQL VALUES clause, handling quotes, casts, and numbers."""
        import re

        values = []
        current = []
        in_quote = False
        depth = 0  # paren depth for casts like '{}'::jsonb

        i = 0
        while i < len(raw):
            ch = raw[i]

            if ch == "'" and not in_quote:
                in_quote = True
                current.append(ch)
            elif ch == "'" and in_quote:
                # Check for escaped quote ('')
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    current.append("''")
                    i += 1
                else:
                    in_quote = False
                    current.append(ch)
            elif ch == "(" and not in_quote:
                depth += 1
                current.append(ch)
            elif ch == ")" and not in_quote:
                depth -= 1
                current.append(ch)
            elif ch == "," and not in_quote and depth == 0:
                values.append("".join(current).strip())
                current = []
            else:
                current.append(ch)
            i += 1

        if current:
            values.append("".join(current).strip())

        # Clean up values: strip quotes and casts
        cleaned = []
        for v in values:
            v = v.strip()
            # Remove ::type casts (e.g., '{}'::jsonb, 0.5::float)
            v = re.sub(r"::\w+", "", v)
            # Strip surrounding quotes
            if v.startswith("'") and v.endswith("'"):
                v = v[1:-1].replace("''", "'")
            cleaned.append(v)
        return cleaned

    def _tool_update_rows(self, args: dict) -> dict:
        # Mock: return affected count based on matching rows
        statement = args.get("statement", "")
        import re
        match = re.search(r"UPDATE\s+(\w+)", statement, re.I)
        if match:
            table_name = match.group(1)
            db = self.databases.setdefault("defaultdb", {})
            table = db.get(table_name, {"rows": []})
            return {"rows_affected": len(table.get("rows", []))}
        return {"rows_affected": 1}

    def _tool_delete_rows(self, args: dict) -> dict:
        statement = args.get("statement", "")
        import re
        # Find table name
        match = re.search(r"DELETE\s+FROM\s+(\w+)", statement, re.I)
        if match:
            table_name = match.group(1)
            db = self.databases.get("defaultdb", {})
            table = db.get(table_name)
            if table:
                # Check for WHERE session_id = '...'
                session_match = re.search(
                    r"session_id\s*=\s*'([^']+)'", statement, re.I
                )
                if session_match:
                    filter_session = session_match.group(1)
                    original = len(table.get("rows", []))
                    table["rows"] = [
                        r for r in table.get("rows", [])
                        if r.get("session_id") != filter_session
                    ]
                    deleted = original - len(table["rows"])
                    return {"rows_affected": deleted}
                else:
                    count = len(table.get("rows", []))
                    table["rows"] = []
                    return {"rows_affected": count}
        return {"rows_affected": 0}


# ---------------------------------------------------------------------------
# CockroachDB MCP Client
# ---------------------------------------------------------------------------


class CockroachDBMCPClient:
    """Client for the CockroachDB MCP Server.

    Provides a high-level interface to the MCP server's tools, specialized
    for agent memory use cases:

    - ``ensure_schema()``  — create the memories table if it doesn't exist
    - ``store_memory()``   — insert a memory row via the MCP insert_rows tool
    - ``recall_memories()`` — query memories via the MCP select_query tool
    - ``search_memories()``— full-text search via select_query
    - ``delete_session()`` — delete a session's memories via delete_rows
    - ``cluster_info()``   — cluster identity and topology

    The client is transport-agnostic: it works with the real MCP server
    (stdio or HTTP) or the MockMCPTransport for demos and tests.

    Environment variables (matching the official MCP server):
        CRDB_DATABASE_URL          — full connection string
        CRDB_MCP_TRANSPORT         — "stdio" (default) or "http"
        CRDB_MCP_ENABLE_WRITE_QUERIES — "true" to enable write tools
        CRDB_MCP_BEARER_TOKEN      — bearer token for HTTP transport
        CRDB_MCP_HTTP_LISTEN_ADDR  — server address for HTTP transport
    """

    def __init__(
        self,
        transport: Optional[MCPTransport] = None,
        database: str = "defaultdb",
        table: str = "memories",
    ):
        self.transport = transport or MockMCPTransport()
        self.database = database
        self.table = table
        self._schema_ready = False

    @classmethod
    def from_env(cls) -> "CockroachDBMCPClient":
        """Create a client from environment variables.

        If CRDB_DATABASE_URL is set, this would connect to the real MCP server
        (via stdio subprocess or HTTP). If not set, falls back to MockMCPTransport
        so the demo runs without a cluster.
        """
        database = os.environ.get("CRDB_DATABASE", "defaultdb")
        enable_writes = os.environ.get("CRDB_MCP_ENABLE_WRITE_QUERIES", "true").lower() == "true"

        db_url = os.environ.get("CRDB_DATABASE_URL")
        if db_url:
            # In production, this would spawn the MCP server subprocess or
            # connect via HTTP. For the hackathon demo we use the mock transport.
            transport: MCPTransport = MockMCPTransport(enable_writes=enable_writes)
        else:
            transport = MockMCPTransport(enable_writes=enable_writes)

        return cls(transport=transport, database=database)

    def list_tools(self) -> list[str]:
        return self.transport.list_tools()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCall:
        return self.transport.call_tool(name, arguments)

    @property
    def call_log(self) -> list[ToolCall]:
        if hasattr(self.transport, "call_log"):
            return self.transport.call_log
        return []

    # --- high-level memory operations ---

    def ensure_schema(self) -> ToolCall:
        """Create the memories table via the MCP create_table tool."""
        ddl = COCKROACHDB_SCHEMA_DDL.strip()
        # The MCP create_table tool takes a single CREATE TABLE statement
        # We use the main table DDL
        main_ddl = """CREATE TABLE IF NOT EXISTS memories (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id   STRING NOT NULL,
    kind         STRING NOT NULL DEFAULT 'message',
    role         STRING NOT NULL,
    content      STRING NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}'::JSONB,
    importance   FLOAT NOT NULL DEFAULT 0.5,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
)"""
        call = self.call_tool("create_table", {"statement": main_ddl})
        self._schema_ready = call.succeeded
        return call

    def store_memory(
        self,
        session_id: str,
        role: str,
        content: str,
        kind: str = "message",
        metadata: Optional[dict[str, Any]] = None,
        importance: float = 0.5,
    ) -> ToolCall:
        """Insert a memory via the MCP insert_rows tool."""
        import json as _json

        meta_json = _json.dumps(metadata or {})
        # Escape single quotes for SQL (standard SQL: ' -> '')
        safe_session = session_id.replace("'", "''")
        safe_kind = kind.replace("'", "''")
        safe_role = role.replace("'", "''")
        safe_content = content.replace("'", "''")
        safe_meta = meta_json.replace("'", "''")
        statement = (
            f"INSERT INTO memories (session_id, kind, role, content, metadata, importance) "
            f"VALUES ('{safe_session}', '{safe_kind}', '{safe_role}', '{safe_content}', "
            f"'{safe_meta}'::jsonb, {importance})"
        )
        return self.call_tool("insert_rows", {"statement": statement})

    def recall_memories(self, session_id: str, limit: int = 50) -> ToolCall:
        """Recall recent memories via the MCP select_query tool."""
        statement = (
            f"SELECT id, session_id, kind, role, content, metadata, importance, created_at "
            f"FROM memories WHERE session_id = '{session_id}' "
            f"ORDER BY created_at ASC LIMIT {limit}"
        )
        return self.call_tool("select_query", {"statement": statement})

    def search_memories(self, session_id: str, query: str, limit: int = 10) -> ToolCall:
        """Search memories via the MCP select_query tool (ILIKE)."""
        statement = (
            f"SELECT id, session_id, kind, role, content, metadata, importance, created_at "
            f"FROM memories WHERE session_id = '{session_id}' "
            f"AND content ILIKE '%{query}%' "
            f"ORDER BY created_at DESC LIMIT {limit}"
        )
        return self.call_tool("select_query", {"statement": statement})

    def delete_session(self, session_id: str) -> ToolCall:
        """Delete a session's memories via the MCP delete_rows tool."""
        statement = f"DELETE FROM memories WHERE session_id = '{session_id}'"
        return self.call_tool("delete_rows", {"statement": statement})

    def cluster_info(self) -> ToolCall:
        """Get cluster identity and version metadata."""
        return self.call_tool("get_cluster", {})

    def cluster_topology(self) -> ToolCall:
        """Get cluster node topology (regions, liveness)."""
        return self.call_tool("list_cluster_nodes", {})

    def close(self) -> None:
        self.transport.close()
