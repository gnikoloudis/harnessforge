"""Typer CLI for HarnessForge (`harnessforge serve | list | compile | import-dir | run | evaluate-dir`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List, Optional
import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from app.compilers import compile_architecture, deploy_compiled_files
from app.config import settings
from app.db.database import init_db
from app.db.storage import get_blueprint, list_blueprints, list_tasks
from app.evaluator.advisor import (
    compare_runs_ab,
    evaluate_completed_run,
    generate_advisor_suggestion,
)
from app.importers import import_architecture_from_directory
from app.runner.executor import start_execution_run
from app.schemas.blueprint import HarnessType
from app.schemas.evaluation import RunMode

app = typer.Typer(
    name="harnessforge",
    help="HarnessForge — Multi-Harness Agent Architecture Design & Evaluation CLI (Claude Code, Antigravity, OpenCode)",
)
console = Console()


@app.command("serve")
def cmd_serve(
    host: str = typer.Option(settings.host, "--host", "-h", help="Host interface to bind"),
    port: int = typer.Option(settings.port, "--port", "-p", help="Port for backend API server"),
    reload: bool = typer.Option(False, "--reload", help="Enable auto-reload for development"),
) -> None:
    """Start the HarnessForge FastAPI backend server."""
    init_db()
    console.print(f"[bold cyan]Starting HarnessForge API Server on http://{host}:{port}[/bold cyan]")
    uvicorn.run("app.main:app", host=host, port=port, reload=reload)


@app.command("list")
def cmd_list() -> None:
    """List available architecture blueprints and benchmark tasks."""
    init_db()
    bps = list_blueprints()
    bp_table = Table(title="Architecture Blueprints (blueprints/*.yaml)")
    bp_table.add_column("ID", style="cyan", no_wrap=True)
    bp_table.add_column("Name", style="bold")
    bp_table.add_column("Version")
    bp_table.add_column("Topology Pattern", style="magenta")
    bp_table.add_column("Subagents", justify="right")
    for bp in bps:
        bp_table.add_row(
            bp.metadata.id,
            bp.metadata.name,
            bp.metadata.version,
            bp.topology.pattern,
            str(len(bp.subagents)),
        )
    console.print(bp_table)

    tasks = list_tasks()
    t_table = Table(title="Benchmark Tasks (tasks/*.yaml)")
    t_table.add_column("ID", style="green", no_wrap=True)
    t_table.add_column("Name", style="bold")
    t_table.add_column("Category")
    t_table.add_column("Difficulty")
    t_table.add_column("Verifiers", justify="right")
    for t in tasks:
        t_table.add_row(t.id, t.name, t.category, t.difficulty, str(len(t.verifiers)))
    console.print(t_table)


@app.command("compile")
def cmd_compile(
    architecture_id: str = typer.Argument(..., help="Blueprint ID (e.g. planner-coder-verifier)"),
    harness: str = typer.Option("claude_code", "--harness", "-t", help="claude_code | antigravity | opencode | opencode_v2"),
    output_dir: Optional[str] = typer.Option(None, "--output", "-o", help="Optional target directory to deploy files"),
    skip_global_mcp_duplicates: bool = typer.Option(
        True,
        "--skip-global-mcp-duplicates/--include-global-mcp-duplicates",
        help="Reuse global Antigravity MCP servers instead of duplicating them in plugin mcp_config.json",
    ),
    preserve_existing_memory: bool = typer.Option(
        True,
        "--preserve-existing-memory/--no-preserve-existing-memory",
        help="Preserve existing persistent memory files when deploying to --output (pass --no-preserve-existing-memory to purge and re-seed).",
    ),
) -> None:
    """Compile an architecture blueprint to native harness files (Claude Code, Antigravity, or OpenCode)."""
    found = get_blueprint(architecture_id)
    if not found:
        console.print(f"[red]Blueprint '{architecture_id}' not found.[/red]")
        raise typer.Exit(code=1)
    bp, _, _ = found
    dest = Path(output_dir).resolve() if output_dir else None
    res = compile_architecture(
        bp,
        harness=harness,  # type: ignore[arg-type]
        workspace_dir=str(dest) if dest else None,
        skip_global_mcp_duplicates=skip_global_mcp_duplicates,
    )

    table = Table(title=f"Compiled `{bp.metadata.name}` for `{harness}`")
    table.add_column("Relative File Path", style="cyan")
    table.add_column("Description")
    table.add_column("Size (chars)", justify="right")
    for f in res.files:
        table.add_row(f.relative_path, f.description, str(len(f.content)))
    console.print(table)
    if res.notes:
        for note in res.notes:
            console.print(f"[dim]• {note}[/dim]")
    console.print(f"[bold]Headless CLI Preview:[/bold] `{res.cli_preview_command}`")

    if dest:
        summary = deploy_compiled_files(
            res,
            dest,
            preserve_existing_memory=preserve_existing_memory,
        )
        console.print(f"[bold green]Deployed {len(summary['files_written'])} files to {dest}[/bold green]")
        if summary["preserved_memory_files"]:
            console.print(
                f"[dim]Preserved {len(summary['preserved_memory_files'])} existing memory file(s): "
                f"{', '.join(summary['preserved_memory_files'])}[/dim]"
            )
        if summary["purged_memory_files"]:
            console.print(
                f"[dim]Purged {len(summary['purged_memory_files'])} memory file(s) before re-seeding: "
                f"{', '.join(summary['purged_memory_files'])}[/dim]"
            )


@app.command("import-dir")
def cmd_import_dir(
    directory: str = typer.Argument(
        ...,
        help="Path to a directory containing Claude Code, Antigravity, OpenCode, or generic AGENTS.md files",
    ),
    harness: str = typer.Option(
        "auto",
        "--harness",
        "-t",
        help="auto | antigravity | claude_code | opencode | opencode_v2 | generic",
    ),
    plugin: Optional[str] = typer.Option(
        None,
        "--plugin",
        help="Specific Antigravity plugin ID under .agents/plugins/ when multiple plugins exist",
    ),
    blueprint_id: Optional[str] = typer.Option(
        None,
        "--id",
        help="Override imported blueprint slug ID",
    ),
    name: Optional[str] = typer.Option(
        None,
        "--name",
        help="Override imported blueprint display name",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview reverse-compilation without saving blueprints/*.yaml",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Overwrite existing blueprint YAML with the same ID",
    ),
    redact: bool = typer.Option(
        True,
        "--redact/--no-redact",
        help="Redact literal MCP env/header secrets into ${ENV_VAR} placeholders",
    ),
    link_skills: bool = typer.Option(
        True,
        "--link-skills/--no-link-skills",
        help="Link multi-file skill bundles via SkillSpec.source_dir",
    ),
) -> None:
    """Reverse-compile an existing project directory into a HarnessForge architecture blueprint."""
    init_db()
    try:
        res = import_architecture_from_directory(
            directory_path=directory,
            harness=harness,  # type: ignore[arg-type]
            plugin_id=plugin,
            blueprint_id=blueprint_id,
            name=name,
            overwrite=overwrite,
            redact_secrets=redact,
            link_skill_source_dirs=link_skills,
            save=not dry_run,
        )
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        console.print(f"[red]Import failed: {exc}[/red]")
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        console.print(f"[red]Unexpected import error: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    bp = res.blueprint
    diag = res.diagnostics
    emb_count = len(bp.orchestrator.embedded_mcp_servers) + sum(
        len(sa.embedded_mcp_servers) for sa in bp.subagents
    )

    table = Table(title=f"Directory Import ({res.action.upper()}): {bp.metadata.name}")
    table.add_column("Field", style="cyan", no_wrap=True)
    table.add_column("Value", style="bold")
    table.add_row("Blueprint ID", bp.metadata.id)
    table.add_row("Name", bp.metadata.name)
    table.add_row("Selected Harness", diag.selected_harness)
    table.add_row("Detected Harnesses", ", ".join(diag.detected_harnesses))
    if diag.selected_plugin:
        table.add_row("Selected Plugin", diag.selected_plugin)
    table.add_row(
        "Topology Pattern",
        f"{bp.topology.pattern} ({'Lossless topology_config.json' if diag.used_topology_config else 'Inferred'})",
    )
    table.add_row("Enforcement Mode", bp.topology.enforcement_mode)
    table.add_row("Orchestrator", f"{bp.orchestrator.id} ({bp.orchestrator.model})")
    table.add_row("Subagents", ", ".join(sa.id for sa in bp.subagents) or "None")
    table.add_row("Roles", ", ".join(r.id for r in bp.roles) or "None")
    table.add_row("Skills", ", ".join(sk.id for sk in bp.skills) or "None")
    table.add_row("Commands", ", ".join(f"/{c.id}" for c in bp.commands) or "None")
    table.add_row("Hooks", ", ".join(h.id for h in bp.hooks) or "None")
    table.add_row("Independent MCPs", ", ".join(m.id for m in bp.mcp_servers) or "None")
    table.add_row("Embedded MCPs", str(emb_count))
    priv_mem_count = len(bp.orchestrator.private_memory) + sum(len(sa.private_memory) for sa in bp.subagents)
    shared_mem_str = ", ".join(m.id for m in bp.memory_stores) or "None"
    mem_display = f"{shared_mem_str} (+{priv_mem_count} private)" if priv_mem_count else shared_mem_str
    table.add_row("Memory Stores", mem_display)
    table.add_row("Redacted Secrets", str(len(diag.redacted_secrets)))
    table.add_row("File Path", res.file_path or "(dry-run preview — not written)")
    console.print(table)

    if diag.inferred_pattern_reason:
        console.print(f"[dim]Pattern Rationale:[/dim] {diag.inferred_pattern_reason}")
    for w in diag.warnings:
        console.print(f"[yellow]Warning:[/yellow] {w}")


@app.command("run")
def cmd_run(
    architecture_id: str = typer.Argument(..., help="Architecture blueprint ID"),
    task_id: str = typer.Argument(..., help="Benchmark task ID"),
    harness: str = typer.Option("claude_code", "--harness", "-t", help="claude_code | antigravity | opencode | opencode_v2"),
    mode: str = typer.Option("simulated_benchmark", "--mode", "-m", help="headless | interactive | simulated_benchmark"),
    advisor: bool = typer.Option(True, "--advisor/--no-advisor", help="Generate AI Architecture Advisor v2 diff"),
) -> None:
    """Execute a benchmark task in an isolated Git sandbox and run the 4-layer evaluation engine."""
    init_db()

    async def _run_and_eval():
        async def _eval_cb(rid: str):
            await asyncio.to_thread(evaluate_completed_run, rid)

        run_rec = await start_execution_run(
            architecture_id=architecture_id,
            task_id=task_id,
            harness=harness,  # type: ignore[arg-type]
            mode=mode,  # type: ignore[arg-type]
            auto_evaluate_callback=_eval_cb,
        )
        # Wait for background task if headless/simulated
        from app.runner.executor import _active_tasks

        bg = _active_tasks.get(run_rec.id)
        if bg:
            await bg
        return run_rec.id

    run_id = asyncio.run(_run_and_eval())
    report = evaluate_completed_run(run_id)

    console.print(f"\n[bold green]Evaluation Complete for Run `{run_id}`[/bold green]")
    console.print(
        f"Composite Score: [bold cyan]{report.overall_composite_score:.1f}/100[/bold cyan] | "
        f"Deterministic: {report.deterministic_score:.1f}% | "
        f"Topology Adherence: {report.topology_adherence_pct:.1f}% | "
        f"Efficiency: {report.efficiency_pct:.1f}% | "
        f"Judge: {report.judge_score:.1f}/100"
    )

    if advisor:
        sug = generate_advisor_suggestion(run_id)
        console.print(f"\n[bold yellow]AI Architecture Advisor ({sug.proposed_version}):[/bold yellow] {sug.summary}")
        for chg in sug.changes_made:
            console.print(f"  • {chg}")


@app.command("evaluate-dir")
def cmd_evaluate_dir(
    project_dir: str = typer.Argument(..., help="Path to deployed project directory (e.g. test_application_docs)"),
    task_id: Optional[str] = typer.Option(None, "--task", "-k", help="Optional benchmark task ID for verifier checks"),
) -> None:
    """Evaluate a deployed project directory using its .harness-eval telemetry & deliverables, and run the AI Advisor."""
    init_db()
    from app.api.runs import EvaluateDirectoryRequest, api_evaluate_deployed_directory

    req = EvaluateDirectoryRequest(project_directory=project_dir, task_id=task_id)
    run_rec = asyncio.run(api_evaluate_deployed_directory(req))
    report = run_rec.evaluation
    assert report is not None

    console.print(f"\n[bold green]Evaluated Deployed Project `{run_rec.sandbox_path}` (Run `{run_rec.id}`)[/bold green]")
    console.print(
        f"Composite Score: [bold cyan]{report.overall_composite_score:.1f}/100[/bold cyan] | "
        f"Deterministic Verifiers: {report.deterministic_score:.1f}% | "
        f"Topology Adherence: {report.topology_adherence_pct:.1f}% | "
        f"Efficiency: {report.efficiency_pct:.1f}% | "
        f"Judge: {report.judge_score:.1f}/100"
    )
    for vr in report.verifier_results:
        badge = "[green]PASS[/green]" if vr.passed else "[red]FAIL[/red]"
        console.print(f"  {badge} {vr.name}: {vr.output.splitlines()[0] if vr.output else ''}")

    sug = generate_advisor_suggestion(run_rec.id)
    console.print(f"\n[bold yellow]AI Architecture Advisor Project Improvements (v{sug.proposed_version}):[/bold yellow]")
    for d in sug.diagnoses:
        console.print(f"  • [{d.severity.upper()}] {d.target_component}: {d.finding}")
        console.print(f"    [cyan]-> Recommendation:[/cyan] {d.recommendation}")


mcp_app = typer.Typer(help="Model Context Protocol (MCP) server & catalog commands")
app.add_typer(mcp_app, name="mcp")


@mcp_app.command("start")
def cmd_mcp_start(
    transport: str = typer.Option("stdio", "--transport", "-t", help="stdio | sse | streamable-http"),
    port: int = typer.Option(8766, "--port", "-p", help="Port for HTTP/SSE server"),
) -> None:
    """Start the HarnessForge MCP server."""
    from app.mcp.server import mcp_server

    init_db()
    if transport != "stdio":
        console.print(f"[bold cyan]Starting HarnessForge MCP Server ({transport}) on port {port}...[/bold cyan]")
        mcp_server.run(transport=transport, port=port)  # type: ignore[arg-type]
    else:
        mcp_server.run(transport="stdio")


@mcp_app.command("memory-start")
def cmd_mcp_memory_start() -> None:
    """Start the standalone TaskOutcomeMemory MCP server over stdio."""
    from app.mcp.memory_mcp_server import main as memory_mcp_main

    memory_mcp_main()


@mcp_app.command("list")
def cmd_mcp_list() -> None:
    """List available MCP presets and host-detected servers."""
    from app.mcp.catalog import get_all_available_mcp_servers

    init_db()
    servers = get_all_available_mcp_servers()
    table = Table(title="Available MCP Servers (Presets + Host Detected)")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Transport", style="magenta")
    table.add_column("Command / Target")
    table.add_column("Description")
    for s in servers:
        cmd_str = f"{s.command} {' '.join(s.args)}".strip() if s.command else (s.url or "-")
        table.add_row(s.id, s.transport, cmd_str, s.description)
    console.print(table)


if __name__ == "__main__":
    app()
