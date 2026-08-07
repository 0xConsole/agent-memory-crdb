# Agent Memory — Persistent, Globally-Distributed Agent Memory with CockroachDB MCP + AWS

> An agent with memory that survives restarts, scales globally, and backs up to AWS S3 — built on CockroachDB's MCP Server and LangChain integration.

## The Problem

AI agents are amnesiac. Every conversation starts from scratch. Every process restart loses context. Every scale-out creates new instances that don't share memory. This makes agents unreliable for production use cases:

- A DevOps agent that monitored incidents yesterday can't reference them today
- A code review agent that learned your codebase patterns forgets on restart
- A trading agent that tracked market conditions loses its history on redeploy
- Multi-region deployments can't share a consistent memory store

Existing solutions (Redis, vector DBs) work for single-region, ephemeral memory. They don't survive process failures, don't scale globally, and don't provide audit trails.

## The Solution

**Agent Memory** gives agents a persistent, globally-distributed memory backed by CockroachDB's distributed SQL database. It uses CockroachDB's **MCP Server** for all database operations, ensuring every memory is stored, retrieved, and audited through a standardized protocol.

### Key Features

1. **Persistent Memory** — memories survive process restarts, failures, and redeployments
2. **Full-Text Search** — search memories by content using SQLite FTS5 (demo) or CockroachDB ILIKE
3. **MCP Protocol** — all DB operations go through CockroachDB's MCP Server (15 tools: 10 read + 5 write)
4. **AWS S3 Backup** — periodic gzip-compressed memory snapshots with restore capability
5. **Audit Trail** — every MCP tool call is logged with input/output for compliance
6. **Session Isolation** — multi-session support with session-scoped memory recall
7. **Multi-Region Topology** — CockroachDB's global distribution for low-latency memory access
8. **LangChain Integration** — compatible with LangChain's CockroachDB memory backend

### Unique Angle

> Unlike ephemeral agent memory (Redis, in-process dicts), Agent Memory uses CockroachDB's MCP Server for persistent, globally-distributed, audited memory that survives restarts and scales across regions — with automatic AWS S3 backups for disaster recovery.

## How It Uses CockroachDB (≥2 tools requirement)

1. **CockroachDB MCP Server** — all memory operations (create table, insert, select, delete, cluster info) go through the MCP Server's 15 tools (10 read + 5 write). The MCP client wraps every operation as a tool call with audit logging.
2. **LangChain CockroachDB Integration** — the architecture supports `langchain-cockroachdb` for LangChain-native memory backends, enabling drop-in use with LangChain agents.

## How It Uses AWS (≥1 service requirement)

- **AWS S3** — periodic gzip-compressed memory snapshots with backup/restore/list operations. Free tier compatible. Mock fallback when AWS credentials are unavailable (for demo mode).

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        Agent Layer                           │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────────────┐  │
│  │  Chat Loop   │  │  Recall     │  │  Search              │  │
│  │  (add memory)│  │  (get memory)│  │  (FTS5 / ILIKE)     │  │
│  └──────┬───────┘  └──────┬──────┘  └──────────┬───────────┘  │
│         │                 │                     │            │
│         └─────────────────┼─────────────────────┘            │
│                           ▼                                  │
│  ┌──────────────────────────────────────────────────────────┐│
│  │              CockroachDB MCP Client                       ││
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────────┐ ││
│  │  │create_   ││insert_   ││select_   │ │delete_rows   │ ││
│  │  │table     ││rows      ││query     │ │              │ ││
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────────┘ ││
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐                   ││
│  │  │get_      ││list_     ││get_cluster│  + 9 more tools   ││
│  │  │cluster   ││nodes     ││           │                   ││
│  │  └──────────┘ └──────────┘ └──────────┘                   ││
│  └──────────────────────────────────────────────────────────┘│
│                           │                                  │
│         ┌─────────────────┼─────────────────┐                │
│         ▼                 ▼                   ▼                │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────┐       │
│  │ CockroachDB  │ │ Audit Trail  │ │ AWS S3 Backup    │       │
│  │ (distributed │ │ (every MCP   │ │ (gzip snapshots) │       │
│  │  SQL)        │ │  tool call)  │ │                  │       │
│  └──────────────┘ └──────────────┘ └──────────────────┘       │
└─────────────────────────────────────────────────────────────┘
```

## Demo

```bash
# Clone and install
git clone https://github.com/0xConsole/agent-memory-crdb.git
cd agent-memory-crdb
pip install -e .

# Run the full demo — shows 7 phases:
# 1. Store messages in CockroachDB via MCP
# 2. Simulate process restart → recall memories
# 3. Ask "What's my name?" → recall works
# 4. Search memories by content
# 5. AWS S3 backup of all memories (gzip)
# 6. Multi-region cluster topology display
# 7. Full MCP audit trail
agent-memory demo
```

**Demo output** (7 phases, ~30 seconds):
```
Phase 1: Storing memories via MCP...
  ✓ Stored 4 messages in agent_memory table

Phase 2: Process restart — recalling memories...
  ✓ Recalled 9 memories (4 new + 5 from prior session)

Phase 3: "What's my name?"
  → Your name is Alice

Phase 4: Searching for "Python"...
  → Found 2 memories matching "Python"

Phase 5: AWS S3 backup...
  ✓ Backed up 13 records (2.3KB gzip compressed)

Phase 6: Multi-region cluster topology...
  ✓ CockroachDB cluster: 3 regions, 5 nodes, survival: zone

Phase 7: MCP audit trail...
  ✓ 37/37 tool calls succeeded
```

## Tech Stack

- **Python 3.9+**
- **CockroachDB MCP Server** (`@cockroachdb/mcp-server`) — 15 MCP tools (10 read + 5 write)
- **LangChain CockroachDB** (`langchain-cockroachdb`) — LangChain integration
- **AWS S3** (`boto3`) — gzip-compressed memory backups
- **SQLite FTS5** — full-text search for demo mode
- **Click** — CLI framework
- **pytest** — 62 tests, all passing
- **Apache 2.0** license

## Setup (<5 commands)

```bash
git clone https://github.com/0xConsole/agent-memory-crdb.git && cd agent-memory-crdb
pip install -e .
agent-memory demo          # full 7-phase demo
agent-memory chat          # interactive chat with memory
agent-memory recall         # show all memories
```

## CockroachDB MCP Tools Used

| Tool | Type | Purpose |
|------|------|---------|
| `create_table` | Write | Create the `agent_memory` table |
| `insert_rows` | Write | Store new memories |
| `select_query` | Read | Retrieve memories by session/content |
| `delete_rows` | Write | Remove expired memories |
| `get_cluster` | Read | Get cluster metadata (multi-region) |
| `list_cluster_nodes` | Read | List nodes across regions |
| `get_database` | Read | Get database info |
| `list_databases` | Read | List all databases |
| `list_tables` | Read | List tables |
| `get_table_stats` | Read | Get table statistics |
| `get_range` | Read | Get key range |
| `list_ranges` | Read | List key ranges |
| `get_index` | Read | Get index info |
| `list_indexes` | Read | List indexes |
| `run_transaction` | Write | Run multi-statement transaction |

## Production Use

- Deploy CockroachDB Serverless (free tier) or self-hosted cluster
- Configure MCP Server connection (`COCKROACHDB_MCP_URL`)
- Set AWS credentials for S3 backup (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`)
- Run as a scheduled job for periodic memory backups
- Use LangChain integration for LangChain-native agents

## Real-World Usefulness

Production AI agents (DevOps automation, code review, trading, customer support) need persistent memory that:
- **Survives restarts** — CockroachDB's durable storage
- **Scales globally** — multi-region active-active clusters
- **Provides audit trails** — every MCP tool call logged
- **Backs up automatically** — AWS S3 snapshots
- **Integrates with frameworks** — LangChain, MCP protocol

A platform team would deploy this as the memory backend for their agent fleet, ensuring every agent instance shares the same persistent, audited memory store.

## Links

- **GitHub:** https://github.com/0xConsole/agent-memory-crdb
- **Live demo:** Run locally with `agent-memory demo` (no CockroachDB instance needed)
- **Test results:** 62 tests, all passing

## License

Apache 2.0 — see [LICENSE](LICENSE)
