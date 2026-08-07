# Devpost Submission Text — Agent Memory CRDB

## Project Title

Agent Memory — Persistent, Globally-Distributed Agent Memory with CockroachDB MCP + AWS

## Short Description (140 chars)

Agent Memory gives AI agents persistent, globally-distributed memory via CockroachDB's MCP Server. Memories survive restarts, scale across regions, and back up to AWS S3 — with full audit trails.

## Full Description

### The Problem

AI agents are amnesiac. Every conversation starts from scratch. Every process restart loses context. Every scale-out creates new instances that don't share memory. This makes agents unreliable for production use cases — a DevOps agent that monitored incidents yesterday can't reference them today, a trading agent that tracked market conditions loses its history on redeploy, and multi-region deployments can't share a consistent memory store.

### The Solution

**Agent Memory** gives agents a persistent, globally-distributed memory backed by CockroachDB's distributed SQL database. It uses CockroachDB's **MCP Server** for all database operations, ensuring every memory is stored, retrieved, and audited through a standardized protocol.

### Key Features

1. **Persistent Memory** — memories survive process restarts, failures, and redeployments
2. **Full-Text Search** — search memories by content using FTS5 (demo) or CockroachDB ILIKE
3. **MCP Protocol** — all DB operations go through CockroachDB's MCP Server (15 tools: 10 read + 5 write)
4. **AWS S3 Backup** — periodic gzip-compressed memory snapshots with restore capability
5. **Audit Trail** — every MCP tool call is logged with input/output for compliance
6. **Session Isolation** — multi-session support with session-scoped memory recall
7. **Multi-Region Topology** — CockroachDB's global distribution for low-latency memory access
8. **LangChain Integration** — compatible with LangChain's CockroachDB memory backend

### The Unique Angle

> Unlike ephemeral agent memory (Redis, in-process dicts), Agent Memory uses CockroachDB's MCP Server for persistent, globally-distributed, audited memory that survives restarts and scales across regions — with automatic AWS S3 backups for disaster recovery.

### How It Uses CockroachDB (≥2 tools)

1. **CockroachDB MCP Server** — all memory operations (create table, insert, select, delete, cluster info) go through the MCP Server's 15 tools (10 read + 5 write). The MCP client wraps every operation as a tool call with audit logging.
2. **LangChain CockroachDB Integration** — the architecture supports `langchain-cockroachdb` for LangChain-native memory backends.

### How It Uses AWS (≥1 service)

- **AWS S3** — periodic gzip-compressed memory snapshots with backup/restore/list operations. Free tier compatible. Mock fallback for demo mode.

### Demo

The demo runs 7 phases in ~30 seconds:
1. Store messages in CockroachDB via MCP insert_rows
2. Simulate process restart → recall memories (persistence verified)
3. Ask "What's my name?" → "Your name is Alice" (recall works)
4. Search memories for "Python" → 2 results
5. AWS S3 backup of 13 records (gzip compressed)
6. Multi-region CockroachDB cluster topology display
7. Full MCP audit trail: 37/37 tool calls succeeded

### Tech Stack

- Python 3.9+
- CockroachDB MCP Server (15 tools)
- LangChain CockroachDB integration
- AWS S3 (boto3) for backups
- SQLite FTS5 for demo search
- Click CLI, pytest (62 tests pass)
- Apache 2.0

### Setup (<5 commands)

```bash
git clone https://github.com/0xConsole/agent-memory-crdb.git && cd agent-memory-crdb
pip install -e .
agent-memory demo          # full 7-phase demo
agent-memory chat          # interactive chat with memory
agent-memory recall         # show all memories
```

### Real-World Usefulness

Production AI agents (DevOps automation, code review, trading, customer support) need persistent memory that survives restarts, scales globally, provides audit trails, backs up automatically, and integrates with frameworks like LangChain. A platform team would deploy this as the memory backend for their agent fleet.

### Links

- **GitHub:** https://github.com/0xConsole/agent-memory-crdb
- **Live demo:** Run locally with `agent-memory demo` (no CockroachDB instance needed)
