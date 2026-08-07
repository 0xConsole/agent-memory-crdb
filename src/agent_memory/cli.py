"""Command-line interface for the Agent Memory demo.

Usage::

    # Interactive chat with persistent memory
    agent-memory chat --session alice

    # Recall all memories for a session
    agent-memory recall --session alice

    # Search memories
    agent-memory search --session alice --query "name"

    # Show cluster info + topology
    agent-memory cluster

    # Show the full MCP audit trail
    agent-memory audit --session alice

    # Back up memory to S3
    agent-memory backup --session alice

    # Run the automated demo (no user input needed)
    agent-memory demo
"""

from __future__ import annotations

import sys
import json
import time
from typing import Optional

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.json import JSON

from agent_memory.agent import Agent
from agent_memory.mcp.client import CockroachDBMCPClient
from agent_memory.aws.s3_backup import S3Backup

console = Console()


@click.group()
@click.version_option(version="0.1.0")
def main() -> None:
    """Agent Memory — persistent, globally-distributed agent memory powered by CockroachDB MCP + AWS."""


@main.command()
@click.option("--session", "-s", default="default", help="Session ID")
@click.option("--mcp", is_flag=True, help="Show MCP tool calls after each turn")
def chat(session: str, mcp: bool) -> None:
    """Interactive chat with persistent memory."""
    agent = Agent(session_id=session)
    console.print(Panel.fit(
        f"[bold green]Agent Memory[/bold green] — session: {session}\n"
        f"Memory backend: CockroachDB MCP Server\n"
        f"Backup: AWS S3\n"
        f"Type 'exit' to quit.",
        title="🧠 Agent Memory",
    ))
    console.print()

    while True:
        try:
            message = console.input("[bold cyan]You>[/bold cyan] ")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye![/dim]")
            break

        if message.strip().lower() in ("exit", "quit", ":q"):
            console.print("[dim]Goodbye![/dim]")
            break
        if not message.strip():
            continue

        response = agent.chat(message)
        console.print(f"\n[bold magenta]Agent>[/bold magenta] {response.content}")
        console.print(f"[dim]  ({response.memories_used} memories recalled)[/dim]\n")

        if mcp:
            table = Table(title="MCP Tool Calls", show_lines=True)
            table.add_column("Tool", style="cyan")
            table.add_column("Status", style="green")
            table.add_column("Duration (ms)", justify="right")
            for tc in response.tool_calls:
                status = "✓" if tc.get("succeeded") else "✗"
                table.add_row(tc["name"], status, f"{tc['duration_ms']:.1f}")
            console.print(table)
            console.print()

    agent.close()


@main.command()
@click.option("--session", "-s", default="default", help="Session ID")
@click.option("--limit", "-l", default=50, help="Max memories to show")
def recall(session: str, limit: int) -> None:
    """Recall all memories for a session."""
    agent = Agent(session_id=session)
    memories = agent.recall(limit=limit)

    table = Table(title=f"Memories for session '{session}' ({len(memories)} total)")
    table.add_column("#", justify="right", style="dim")
    table.add_column("Role", style="cyan")
    table.add_column("Kind", style="magenta")
    table.add_column("Content")
    table.add_column("Importance", justify="right")
    table.add_column("Created At", style="dim")

    for i, m in enumerate(memories, 1):
        if isinstance(m, (list, tuple)):
            role, kind, content, importance = m[3], m[2], m[4], m[6]
            created = m[7] if len(m) > 7 else ""
        elif isinstance(m, dict):
            role = m.get("role", "?")
            kind = m.get("kind", "?")
            content = m.get("content", "?")
            importance = m.get("importance", "?")
            created = m.get("created_at", "")
        else:
            role = kind = content = "?"
            importance = created = ""
        table.add_row(str(i), str(role), str(kind), str(content)[:60], str(importance), str(created)[:19])

    console.print(table)
    agent.close()


@main.command()
@click.option("--session", "-s", default="default", help="Session ID")
@click.option("--query", "-q", required=True, help="Search query")
def search(session: str, query: str) -> None:
    """Search memories for a session."""
    agent = Agent(session_id=session)
    results = agent.search(query)

    console.print(f"[bold]Search results for '{query}'[/bold] ({len(results)} found):")
    for m in results:
        if isinstance(m, (list, tuple)):
            content = m[4] if len(m) > 4 else str(m)
        elif isinstance(m, dict):
            content = m.get("content", str(m))
        else:
            content = str(m)
        console.print(f"  • {content}")

    agent.close()


@main.command()
@click.option("--session", "-s", default="default", help="Session ID")
def audit(session: str) -> None:
    """Show the full MCP audit trail."""
    agent = Agent(session_id=session)
    agent.chat("audit trail request")  # generate some calls
    trail = agent.audit_trail()

    table = Table(title=f"MCP Audit Trail ({len(trail)} tool calls)")
    table.add_column("#", justify="right")
    table.add_column("Tool", style="cyan")
    table.add_column("Status", style="green")
    table.add_column("Duration (ms)", justify="right")
    table.add_column("Error", style="red")

    for i, tc in enumerate(trail, 1):
        status = "✓" if tc.get("succeeded") else "✗"
        error = tc.get("error", "") or ""
        table.add_row(str(i), tc["name"], status, f"{tc['duration_ms']:.1f}", error[:40])

    console.print(table)
    agent.close()


@main.command()
def cluster() -> None:
    """Show CockroachDB cluster info and topology."""
    agent = Agent(session_id="cluster-info")
    info = agent.cluster_info()

    console.print(Panel.fit(
        f"[bold]Cluster ID:[/bold] {info['cluster'].get('cluster_id', 'N/A')}\n"
        f"[bold]Cluster Name:[/bold] {info['cluster'].get('cluster_name', 'N/A')}\n"
        f"[bold]Version:[/bold] {info['cluster'].get('binary_version', 'N/A')}",
        title="🗄️  CockroachDB Cluster",
    ))

    topo = info.get("topology", {})
    nodes = topo.get("nodes", [])
    if nodes:
        table = Table(title="Cluster Topology (multi-region)")
        table.add_column("Node ID", justify="right")
        table.add_column("Address", style="cyan")
        table.add_column("Live", style="green")
        table.add_column("Locality", style="magenta")
        for node in nodes:
            table.add_row(
                str(node.get("id", "?")),
                str(node.get("address", "?")),
                "✓" if node.get("is_live") else "✗",
                str(node.get("locality", "?")),
            )
        console.print(table)

    agent.close()


@main.command()
@click.option("--session", "-s", default="default", help="Session ID")
def backup(session: str) -> None:
    """Back up memory to AWS S3."""
    agent = Agent(session_id=session)
    result = agent.backup()

    if result.get("succeeded"):
        console.print(Panel.fit(
            f"[bold green]✓ Backup successful[/bold green]\n"
            f"Bucket: {result['bucket']}\n"
            f"Key: {result['key']}\n"
            f"Size: {result['size_bytes']} bytes (compressed)\n"
            f"Records: {result['num_records']}",
            title="📦 AWS S3 Backup",
        ))
    else:
        console.print(f"[red]Backup failed: {result.get('error', 'unknown error')}[/red]")

    agent.close()


@main.command()
def demo() -> None:
    """Run the automated demo — no user input needed.

    Demonstrates:
    1. Agent stores memories in CockroachDB via MCP
    2. Agent recalls memories across a simulated restart
    3. Agent searches memories
    4. Agent backs up to AWS S3
    5. Full MCP audit trail
    """
    console.print(Panel.fit(
        "[bold green]Agent Memory — Automated Demo[/bold green]\n"
        "Persistent, globally-distributed agent memory\n"
        "Powered by CockroachDB MCP Server + AWS S3",
        title="🧠 Demo",
    ))
    console.print()

    session = "demo-session"

    # Create a shared mock transport that simulates a persistent CockroachDB cluster
    from agent_memory.mcp.client import MockMCPTransport
    shared_transport = MockMCPTransport(enable_writes=True)
    shared_s3 = S3Backup(bucket="demo-backups")

    # --- Phase 1: Store memories ---
    console.print("[bold cyan]Phase 1:[/bold cyan] Storing memories in CockroachDB via MCP")
    agent = Agent(
        mcp_client=CockroachDBMCPClient(transport=shared_transport),
        s3_backup=shared_s3,
        session_id=session,
    )

    messages = [
        "Hi, I'm Alice and I live in Tokyo",
        "I prefer my meetings in the morning",
        "I'm working on a fintech project using CockroachDB",
        "Remember that my favorite language is Python",
    ]

    for msg in messages:
        response = agent.chat(msg)
        console.print(f"  [dim]You:[/dim] {msg}")
        console.print(f"  [dim]Agent:[/dim] {response.content}")
        console.print(f"  [dim]  → {response.memories_used} memories recalled, "
                      f"{len(response.tool_calls)} MCP tool calls[/dim]")
        console.print()

    agent.close()
    console.print("[green]✓ Phase 1 complete — memories stored in CockroachDB[/green]\n")

    # --- Phase 2: Simulate restart and recall ---
    console.print("[bold cyan]Phase 2:[/bold cyan] Simulating agent restart (new process)")
    console.print("[dim]  ...agent process dies and restarts...[/dim]")
    console.print("[dim]  ...memories persist because they're in CockroachDB...[/dim]")
    console.print()

    # New agent with SAME transport (simulating the same persistent CockroachDB cluster)
    agent2 = Agent(
        mcp_client=CockroachDBMCPClient(transport=shared_transport),
        s3_backup=shared_s3,
        session_id=session,
    )
    memories = agent2.recall(limit=20)
    console.print(f"[green]✓ Agent restarted and recalled {len(memories)} memories[/green]")
    console.print("[dim]  (memories survived because CockroachDB is persistent + distributed)[/dim]\n")

    # --- Phase 3: Test memory ---
    console.print("[bold cyan]Phase 3:[/bold cyan] Testing memory persistence")
    response = agent2.chat("What's my name?")
    console.print(f"  [dim]You:[/dim] What's my name?")
    console.print(f"  [dim]Agent:[/dim] {response.content}")
    console.print()

    response = agent2.chat("Do you remember what I'm working on?")
    console.print(f"  [dim]You:[/dim] Do you remember what I'm working on?")
    console.print(f"  [dim]Agent:[/dim] {response.content}")
    console.print()

    # --- Phase 4: Search ---
    console.print("[bold cyan]Phase 4:[/bold cyan] Searching memories")
    results = agent2.search("Python")
    console.print(f"  Search for 'Python': {len(results)} results")
    for r in results:
        if isinstance(r, (list, tuple)):
            content = r[4] if len(r) > 4 else str(r)
        elif isinstance(r, dict):
            content = r.get("content", str(r))
        else:
            content = str(r)
        console.print(f"    [dim]• {content}[/dim]")
    console.print()

    # --- Phase 5: AWS S3 backup ---
    console.print("[bold cyan]Phase 5:[/bold cyan] Backing up to AWS S3")
    backup_result = agent2.backup()
    if backup_result.get("succeeded"):
        console.print(f"  [green]✓ Backed up {backup_result['num_records']} records[/green]")
        console.print(f"  [dim]  Bucket: {backup_result['bucket']}[/dim]")
        console.print(f"  [dim]  Key: {backup_result['key']}[/dim]")
        console.print(f"  [dim]  Size: {backup_result['size_bytes']} bytes (gzipped)[/dim]")
    else:
        console.print(f"  [yellow]⚠ Backup simulated (mock mode): {backup_result.get('error', '')}[/yellow]")
    console.print()

    # --- Phase 6: Cluster info ---
    console.print("[bold cyan]Phase 6:[/bold cyan] CockroachDB cluster info")
    info = agent2.cluster_info()
    cluster = info.get("cluster", {})
    console.print(f"  [dim]Cluster: {cluster.get('cluster_name', 'N/A')}[/dim]")
    console.print(f"  [dim]Version: {cluster.get('binary_version', 'N/A')}[/dim]")
    topo = info.get("topology", {})
    nodes = topo.get("nodes", [])
    if nodes:
        console.print(f"  [dim]Nodes: {len(nodes)} (multi-region)[/dim]")
        for n in nodes:
            console.print(f"    [dim]• Node {n.get('id')}: {n.get('locality', '?')} {'✓' if n.get('is_live') else '✗'}[/dim]")
    console.print()

    # --- Phase 7: Audit trail ---
    console.print("[bold cyan]Phase 7:[/bold cyan] MCP audit trail")
    trail = agent2.audit_trail()
    console.print(f"  Total MCP tool calls: {len(trail)}")
    succeeded = sum(1 for t in trail if t.get("succeeded"))
    console.print(f"  Succeeded: {succeeded}/{len(trail)}")
    console.print()

    # Tools used
    from collections import Counter
    tool_counts = Counter(t["name"] for t in trail)
    for tool, count in tool_counts.most_common():
        console.print(f"    [dim]• {tool}: {count} calls[/dim]")
    console.print()

    console.print(Panel.fit(
        "[bold green]✓ Demo complete[/bold green]\n\n"
        "Key takeaways:\n"
        "• Agent memories persist in CockroachDB (survives restarts, failures)\n"
        "• All memory ops go through the CockroachDB MCP Server (15 tools)\n"
        "• AWS S3 provides disaster-recovery backups\n"
        "• Full audit trail of every MCP tool call",
        title="🎉 Demo Complete",
    ))

    agent2.close()


@main.command()
def tools() -> None:
    """List all CockroachDB MCP Server tools."""
    client = CockroachDBMCPClient.from_env()
    available = client.list_tools()

    table = Table(title="CockroachDB MCP Server Tools")
    table.add_column("Tool", style="cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Description")

    from agent_memory.mcp.client import READ_TOOLS, WRITE_TOOLS
    descriptions = {
        "list_databases": "List all databases (limit, offset)",
        "list_tables": "List tables in a database",
        "get_table_schema": "Get CREATE TABLE DDL for a table",
        "get_cluster": "Cluster identity and version metadata",
        "list_sql_users": "List SQL users in the cluster",
        "list_cluster_nodes": "Cluster nodes with locality/liveness",
        "show_running_queries": "Currently executing statements",
        "select_query": "Execute a SELECT statement (memory recall)",
        "explain_query": "EXPLAIN plan for a statement",
        "show_statement": "Execute SHOW statements",
        "create_database": "Create a database",
        "create_table": "Execute CREATE TABLE (memory schema)",
        "insert_rows": "Execute INSERT (store memory)",
        "update_rows": "Execute UPDATE (modify memory)",
        "delete_rows": "Execute DELETE (forget session)",
    }

    for tool in available:
        ttype = "read" if tool in READ_TOOLS else "write"
        table.add_row(tool, ttype, descriptions.get(tool, ""))
    console.print(table)


if __name__ == "__main__":
    main()
