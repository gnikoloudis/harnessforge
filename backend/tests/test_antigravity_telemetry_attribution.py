"""Tests for Antigravity plugin-nested hooks, memory attribution, async/parallel subagent tracking, and PLANNER_RESPONSE accounting."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict

import pytest
from fastapi.testclient import TestClient

from app.compilers import compile_architecture, deploy_compiled_files
from app.db.database import append_telemetry_event, list_telemetry_events, save_run, utc_now_iso
from app.db.storage import save_blueprint, save_task
from app.evaluator.advisor import evaluate_completed_run
from app.evaluator.trajectory import analyze_trajectory_and_topology
from app.main import app
from app.mcp.catalog import MCP_PRESETS
from app.patterns import build_blueprint_from_pattern
from app.runner.transcript_parsers import (
    _detect_provider_and_tier,
    collect_antigravity_transcript_usage,
    estimate_cost_usd,
    filter_events_to_latest_root_conversation,
    ingest_local_telemetry_jsonl,
    load_harness_eval_state,
    locate_harness_eval_file,
)
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    AgentPermissions,
    BlueprintMetadata,
    ExecutionBudgets,
    HookSpec,
    MemoryStoreSpec,
    OrchestratorSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
)
from app.schemas.evaluation import RunRecordSchema, TelemetryEvent
from app.schemas.task import TaskSpec, VerificationCheck


def _build_agy_memory_blueprint(arch_id: str = "agy-mem-sdlc") -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id=arch_id,
            name="Antigravity Memory SDLC",
            version="1.0.0",
            description="Test blueprint for Antigravity telemetry attribution",
        ),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            name="Lead Orchestrator",
            role="Routes workflow across planner, coder, and verifier",
            model="reasoning",
            tools=["read", "grep", "subagent"],
            mcp_servers=["memory-kg"],
            memory_access=[
                AgentMemoryBinding(memory_id="project_memory", access="read_write"),
                AgentMemoryBinding(memory_id="kg_memory", access="read_write"),
            ],
            permissions=AgentPermissions(allow_write=False, allow_shell=False),
            budgets=ExecutionBudgets(max_turns=30),
        ),
        subagents=[
            SubagentSpec(
                id="planner",
                name="Planner",
                role="Plans architecture",
                model="reasoning",
                system_prompt="Plan changes.",
                tools=["read", "grep", "glob"],
                mcp_servers=["memory-kg"],
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read"),
                    AgentMemoryBinding(memory_id="kg_memory", access="read"),
                ],
                permissions=AgentPermissions(allow_write=False, allow_shell=False),
                max_turns=10,
            ),
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements changes",
                model="coding",
                system_prompt="Implement cleanly.",
                tools=["read", "write", "edit", "bash"],
                mcp_servers=["memory-kg"],
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read_write"),
                    AgentMemoryBinding(memory_id="kg_memory", access="read_write"),
                ],
                private_memory=[
                    MemoryStoreSpec(
                        id="coder_notes",
                        backend="file",
                        kind="procedural",
                        lifetime="persistent",
                        format="json",
                    )
                ],
                permissions=AgentPermissions(allow_write=True, allow_shell=True),
                max_turns=15,
            ),
            SubagentSpec(
                id="verifier",
                name="Verifier",
                role="Runs pytest and inspects git diff",
                model="fast",
                system_prompt="Verify tests.",
                tools=["read", "grep", "bash"],
                mcp_servers=["memory-kg"],
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read"),
                    AgentMemoryBinding(memory_id="kg_memory", access="read"),
                ],
                private_memory=[
                    MemoryStoreSpec(
                        id="verifier_history",
                        backend="file",
                        kind="episodic",
                        lifetime="persistent",
                        format="markdown",
                    )
                ],
                permissions=AgentPermissions(allow_write=False, allow_shell=True),
                max_turns=10,
            ),
        ],
        hooks=[
            HookSpec(
                id="enforce_orchestrator_delegation",
                event="PreToolUse",
                matcher="Write|Edit|MultiEdit",
                target_agent="root_orchestrator",
                action="block",
                message="Root orchestrator cannot edit source files directly.",
            )
        ],
        mcp_servers=[MCP_PRESETS["memory-kg"]],
        memory_stores=[
            MemoryStoreSpec(
                id="project_memory",
                name="Project Memory",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                track_in_git=False,
                flush_on_compact=True,
                flush_on_stop=True,
            ),
            MemoryStoreSpec(
                id="kg_memory",
                name="KG Memory",
                backend="mcp",
                kind="episodic",
                lifetime="persistent",
                mcp_server_id="memory-kg",
            ),
        ],
        auto_generate_memory_skills=True,
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            enforcement_mode="dual",
            entry_node="root_orchestrator",
            edges=[
                TopologyEdge(id="e1", source="root_orchestrator", target="planner", order=1, required=True),
                TopologyEdge(id="e2", source="planner", target="coder", order=2, required=True),
                TopologyEdge(id="e3", source="coder", target="verifier", order=3, required=True),
            ],
        ),
    )


def _run_hook_script(hook_script: Path, cwd: Path, event: str, payload: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(hook_script), event],
        cwd=str(cwd),
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _setup_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    from app import config as cfg
    from app.db import database as db_mod
    from app.db import storage as st_mod
    from app.evaluator import advisor as adv_mod
    from app.runner import sandbox as sbx_mod

    bp_dir = tmp_path / "blueprints"
    tsk_dir = tmp_path / "tasks"
    ws_dir = tmp_path / "workspaces"
    data_dir = tmp_path / "data"
    for d in (bp_dir, tsk_dir, ws_dir, data_dir):
        d.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "test_agy.db"

    for mod in (cfg, db_mod, st_mod, sbx_mod, adv_mod):
        if hasattr(mod, "BLUEPRINTS_DIR"):
            monkeypatch.setattr(mod, "BLUEPRINTS_DIR", bp_dir)
        if hasattr(mod, "TASKS_DIR"):
            monkeypatch.setattr(mod, "TASKS_DIR", tsk_dir)
        if hasattr(mod, "WORKSPACES_DIR"):
            monkeypatch.setattr(mod, "WORKSPACES_DIR", ws_dir)
        if hasattr(mod, "DATA_DIR"):
            monkeypatch.setattr(mod, "DATA_DIR", data_dir)
        if hasattr(mod, "DB_PATH"):
            monkeypatch.setattr(mod, "DB_PATH", db_path)
    db_mod.init_db()
    return {"bp_dir": bp_dir, "tsk_dir": tsk_dir, "ws_dir": ws_dir, "data_dir": data_dir}


def test_antigravity_plugin_nested_hook_path_resolution_and_hooks_json(tmp_path: Path):
    """1. Plugin-nested hook_runner.py resolves workspace root across all layouts, and hooks.json includes flat SessionStart."""
    bp = _build_agy_memory_blueprint()
    comp = compile_architecture(bp, "antigravity", run_id="agy-nested-1")
    files_map = {f.relative_path: f.content for f in comp.files}

    hooks_json = json.loads(files_map[f".agents/plugins/{bp.metadata.id}/hooks.json"])
    telemetry_hooks = hooks_json["harnessforge-telemetry"]
    assert "SessionStart" in telemetry_hooks
    assert isinstance(telemetry_hooks["SessionStart"], list)
    assert telemetry_hooks["SessionStart"][0]["type"] == "command"
    assert ".harness-eval/hook_runner.py SessionStart" in telemetry_hooks["SessionStart"][0]["command"]

    # Layout A: workspace root `.harness-eval/` exists + plugin-nested `.agents/plugins/<arch_id>/.harness-eval/hook_runner.py`
    ws_root = tmp_path / "ws_with_root"
    deploy_compiled_files(comp, ws_root, preserve_existing_memory=False)
    plugin_dir = ws_root / ".agents" / "plugins" / bp.metadata.id
    plugin_hook = plugin_dir / ".harness-eval" / "hook_runner.py"
    assert plugin_hook.is_file()

    res = _run_hook_script(
        plugin_hook,
        plugin_dir,
        "SessionStart",
        {"conversationId": "conv-root-a", "workspacePaths": [str(ws_root)]},
    )
    assert res.returncode == 0
    assert json.loads(res.stdout.strip()) == {}

    root_telemetry = ws_root / ".harness-eval" / "telemetry.jsonl"
    assert root_telemetry.is_file()
    assert not (plugin_dir / ".harness-eval" / "telemetry.jsonl").exists()
    root_state = json.loads((ws_root / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    plugin_state = json.loads((plugin_dir / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert root_state["root_conversation_id"] == "conv-root-a"
    assert plugin_state["root_conversation_id"] == "conv-root-a"

    # Layout B: `.agents/.harness-eval/hook_runner.py` with root `.harness-eval/`
    ws_agents = tmp_path / "ws_agents_eval"
    deploy_compiled_files(comp, ws_agents, preserve_existing_memory=False)
    agents_eval = ws_agents / ".agents" / ".harness-eval"
    agents_eval.mkdir(parents=True, exist_ok=True)
    for fn in ("hook_runner.py", "topology_config.json", "state.json"):
        (agents_eval / fn).write_text((ws_agents / ".harness-eval" / fn).read_text(encoding="utf-8"), encoding="utf-8")
    res_b = _run_hook_script(
        agents_eval / "hook_runner.py",
        ws_agents / ".agents",
        "SessionStart",
        {"conversationId": "conv-root-b"},
    )
    assert res_b.returncode == 0
    assert (ws_agents / ".harness-eval" / "telemetry.jsonl").is_file()

    # Layout C: plugin-only (no root `.harness-eval/` directory) falls back to EVAL_DIR
    ws_plugin_only = tmp_path / "ws_plugin_only"
    for cf in comp.files:
        if cf.relative_path.startswith(f".agents/plugins/{bp.metadata.id}/"):
            dest = ws_plugin_only / cf.relative_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(cf.content, encoding="utf-8")
    po_dir = ws_plugin_only / ".agents" / "plugins" / bp.metadata.id
    res_c = _run_hook_script(
        po_dir / ".harness-eval" / "hook_runner.py",
        po_dir,
        "SessionStart",
        {"conversationId": "conv-root-c"},
    )
    assert res_c.returncode == 0
    assert (po_dir / ".harness-eval" / "telemetry.jsonl").is_file()
    assert (po_dir / ".harness-eval" / "state.json").is_file()


def test_antigravity_capitalized_paths_tools_and_memory_guardrails(tmp_path: Path):
    """2. Capitalized Path/TargetFile/AbsolutePath, Antigravity read/write tools, workspacePaths, and load_json retry."""
    bp = _build_agy_memory_blueprint()
    comp = compile_architecture(bp, "antigravity", run_id="agy-paths-1")
    ws = tmp_path / "ws_paths"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    plugin_dir = ws / ".agents" / "plugins" / bp.metadata.id
    hook = plugin_dir / ".harness-eval" / "hook_runner.py"

    # Root orchestrator can write writable_paths via Antigravity `write_to_file` + `TargetFile`
    abs_proj_mem = str(ws / ".harness-eval" / "memory" / "project_memory.md")
    res_allow_mem = _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {
            "conversationId": "conv-root",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": abs_proj_mem}},
        },
    )
    assert res_allow_mem.returncode == 0
    assert json.loads(res_allow_mem.stdout.strip())["decision"] == "allow"

    res_post_mem = _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-root",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": abs_proj_mem}},
        },
    )
    assert res_post_mem.returncode == 0

    # Root orchestrator is blocked writing source code via `replace_file_content` + `TargetFile`
    res_block_src = _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {
            "conversationId": "conv-root",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "replace_file_content", "args": {"TargetFile": str(ws / "src" / "app.py")}},
        },
    )
    assert res_block_src.returncode == 0
    assert json.loads(res_block_src.stdout.strip())["decision"] == "deny"

    # Delegate to planner -> coder -> verifier, bind verifier conv, test verifier read-only block & view_code_item read
    for sub_id, c_id in (("planner", "conv-p"), ("coder", "conv-c"), ("verifier", "conv-v")):
        assert _run_hook_script(
            hook,
            plugin_dir,
            "PreToolUse",
            {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": sub_id}}},
        ).returncode == 0
        assert _run_hook_script(hook, plugin_dir, "SessionStart", {"conversationId": c_id}).returncode == 0

    res_ver_block = _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {
            "conversationId": "conv-v",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "multi_replace_file_content", "args": {"TargetFile": abs_proj_mem}},
        },
    )
    assert res_ver_block.returncode == 0
    assert json.loads(res_ver_block.stdout.strip())["decision"] == "deny"

    # Windows-style case-insensitive path matching via AbsolutePath + view_file_outline / read_file
    mem_path_case = abs_proj_mem.upper() if os.name == "nt" else abs_proj_mem
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-v",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "read_file", "args": {"Path": mem_path_case}},
        },
    ).returncode == 0
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-v",
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "view_file_outline", "args": {"AbsolutePath": abs_proj_mem}},
        },
    ).returncode == 0

    events = [
        json.loads(line)
        for line in (ws / ".harness-eval" / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        ev.get("event_type") == "PostToolUse"
        and ev.get("metadata", {}).get("memory_write") is True
        and ev.get("metadata", {}).get("memory_store_id") == "project_memory"
        and ev.get("metadata", {}).get("memory_path") == ".harness-eval/memory/project_memory.md"
        for ev in events
    )
    assert any(
        ev.get("event_type") == "TopologyViolation"
        and ev.get("agent_id") == "verifier"
        and ev.get("metadata", {}).get("memory_write_blocked") is True
        for ev in events
    )
    read_evs = [
        ev
        for ev in events
        if ev.get("event_type") == "PostToolUse"
        and ev.get("agent_id") == "verifier"
        and ev.get("metadata", {}).get("memory_read") is True
        and ev.get("metadata", {}).get("memory_store_id") == "project_memory"
    ]
    assert len(read_evs) == 2

    # Verify load_json 2-attempt retry on transient JSONDecodeError
    import importlib.util

    spec = importlib.util.spec_from_file_location("hf_hook_runner_test", str(hook))
    assert spec and spec.loader
    hr_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hr_mod)
    retry_file = tmp_path / "flaky_state.json"
    retry_file.write_text('{"ok": true}', encoding="utf-8")
    calls = {"n": 0}
    orig_read_text = Path.read_text

    def _flaky_read(self: Path, *args, **kwargs) -> str:
        if self == retry_file and calls["n"] == 0:
            calls["n"] += 1
            return "{truncated"
        return orig_read_text(self, *args, **kwargs)

    monkeypatch_ctx = pytest.MonkeyPatch()
    try:
        monkeypatch_ctx.setattr(Path, "read_text", _flaky_read)
        loaded = hr_mod.load_json(retry_file, {"fallback": True})
        assert loaded == {"ok": True}
        assert calls["n"] == 1
    finally:
        monkeypatch_ctx.undo()


def test_antigravity_call_mcp_tool_memory_guardrails_and_telemetry(tmp_path: Path):
    """3. call_mcp_tool with plugin-prefixed ServerName enforces read-only MCP memory and tags reads/writes."""
    bp = _build_agy_memory_blueprint(arch_id="memory-augmented-sdlc-react-python")
    comp = compile_architecture(bp, "antigravity", run_id="agy-mcp-1")
    ws = tmp_path / "ws_mcp"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    plugin_dir = ws / ".agents" / "plugins" / bp.metadata.id
    hook = plugin_dir / ".harness-eval" / "hook_runner.py"

    assert _run_hook_script(hook, plugin_dir, "SessionStart", {"conversationId": "conv-root"}).returncode == 0
    for sub_id, c_id in (("planner", "conv-p"), ("coder", "conv-c"), ("verifier", "conv-v")):
        _run_hook_script(
            hook,
            plugin_dir,
            "PreToolUse",
            {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": sub_id}}},
        )
        _run_hook_script(hook, plugin_dir, "SessionStart", {"conversationId": c_id})

    # Verifier (read-only kg_memory) calling create_entities via plugin-prefixed ServerName -> blocked
    res_block = _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {
            "conversationId": "conv-v",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-augmented-sdlc-react-python_memory-kg",
                    "ToolName": "create_entities",
                    "Arguments": {"entities": []},
                },
            },
        },
    )
    assert res_block.returncode == 0
    assert json.loads(res_block.stdout.strip())["decision"] == "deny"

    # Verifier calling search_nodes with hyphen-prefixed ServerName -> allowed + PostToolUse tags memory_read
    res_read_pre = _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {
            "conversationId": "conv-v",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-augmented-sdlc-react-python-memory-kg",
                    "ToolName": "search_nodes",
                    "Arguments": {"query": "auth"},
                },
            },
        },
    )
    assert json.loads(res_read_pre.stdout.strip())["decision"] == "allow"
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-v",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-augmented-sdlc-react-python-memory-kg",
                    "ToolName": "search_nodes",
                },
            },
        },
    ).returncode == 0

    # Coder (read_write kg_memory) calling add_observations -> allowed + PostToolUse tags memory_write
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-c",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-augmented-sdlc-react-python_memory-kg",
                    "ToolName": "add_observations",
                },
            },
        },
    ).returncode == 0

    # Non-memory MCP server `code-graph` must not tag memory_read/memory_write
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PostToolUse",
        {
            "conversationId": "conv-c",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "code-graph", "ToolName": "semantic_code_search"},
            },
        },
    ).returncode == 0

    events = [
        json.loads(line)
        for line in (ws / ".harness-eval" / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        ev.get("event_type") == "TopologyViolation"
        and ev.get("agent_id") == "verifier"
        and ev.get("metadata", {}).get("memory_write_blocked") is True
        and ev.get("metadata", {}).get("memory_store_id") == "kg_memory"
        for ev in events
    )
    assert any(
        ev.get("event_type") == "PostToolUse"
        and ev.get("agent_id") == "verifier"
        and ev.get("metadata", {}).get("memory_read") is True
        and ev.get("metadata", {}).get("memory_store_id") == "kg_memory"
        for ev in events
    )
    assert any(
        ev.get("event_type") == "PostToolUse"
        and ev.get("agent_id") == "coder"
        and ev.get("metadata", {}).get("memory_write") is True
        and ev.get("metadata", {}).get("memory_store_id") == "kg_memory"
        for ev in events
    )
    cg_evs = [
        ev for ev in events if ev.get("event_type") == "PostToolUse" and (ev.get("tool_input") or {}).get("ServerName") == "code-graph"
    ]
    assert len(cg_evs) == 1
    assert "memory_read" not in cg_evs[0].get("metadata", {})
    assert "memory_write" not in cg_evs[0].get("metadata", {})


def test_antigravity_async_parallel_subagent_attribution_and_stop_contracts(tmp_path: Path):
    """4 & 6. Parallel out-of-order subagent attribution, async invoke_subagent PostToolUse, fullyIdle=false, and Stop continue."""
    # Part A: orchestrator-workers parallel out-of-order attribution
    ow = build_blueprint_from_pattern("orchestrator-workers")
    ow.subagents[0].model = "reasoning"
    ow.subagents[1].model = "fast"
    for edge in ow.topology.edges:
        edge.max_loops = 5
    comp_ow = compile_architecture(ow, "antigravity", run_id="agy-par-1")
    ws_ow = tmp_path / "ws_ow"
    deploy_compiled_files(comp_ow, ws_ow, preserve_existing_memory=False)
    pdir_ow = ws_ow / ".agents" / "plugins" / ow.metadata.id
    hook_ow = pdir_ow / ".harness-eval" / "hook_runner.py"

    assert _run_hook_script(
        hook_ow,
        pdir_ow,
        "SessionStart",
        {"conversationId": "conv-root", "transcriptPath": str(tmp_path / "t_root.jsonl")},
    ).returncode == 0

    # Root dispatches worker_a (pro) and worker_b (flash) concurrently before either starts
    assert _run_hook_script(
        hook_ow,
        pdir_ow,
        "PreToolUse",
        {
            "conversationId": "conv-root",
            "toolCall": {
                "name": "invoke_subagent",
                "args": {"TypeName": "worker_a", "Prompt": "Implement backend parser module", "Model": "pro"},
            },
        },
    ).returncode == 0
    assert _run_hook_script(
        hook_ow,
        pdir_ow,
        "PreToolUse",
        {
            "conversationId": "conv-root",
            "toolCall": {
                "name": "invoke_subagent",
                "args": {"TypeName": "worker_b", "Prompt": "Audit frontend accessibility", "Model": "flash"},
            },
        },
    ).returncode == 0

    state_mid = json.loads((ws_ow / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert state_mid["active_agent"] == ow.orchestrator.id
    assert state_mid["conversation_agents"] == {"conv-root": ow.orchestrator.id}
    assert len(state_mid["pending_subagents"]) == 2

    # worker_b starts FIRST out-of-order; matched via prompt + model tier
    t_wb = tmp_path / "t_wb.jsonl"
    t_wa = tmp_path / "t_wa.jsonl"
    assert _run_hook_script(
        hook_ow,
        pdir_ow,
        "SessionStart",
        {
            "conversationId": "conv-wb",
            "lastUserInput": "Audit frontend accessibility",
            "modelName": "gemini-3.8-flash-medium",
            "transcriptPath": str(t_wb),
        },
    ).returncode == 0
    assert _run_hook_script(
        hook_ow,
        pdir_ow,
        "SessionStart",
        {
            "conversationId": "conv-wa",
            "lastUserInput": "Implement backend parser module",
            "modelName": "gemini-4-neon-high",
            "transcriptPath": str(t_wa),
        },
    ).returncode == 0

    state_bound = json.loads((ws_ow / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert state_bound["conversation_agents"]["conv-wb"] == "worker_b"
    assert state_bound["conversation_agents"]["conv-wa"] == "worker_a"
    assert state_bound["pending_subagents"] == []
    assert state_bound["transcript_paths"]["conv-wb"] == {"agent_id": "worker_b", "path": str(t_wb)}
    assert state_bound["transcript_paths"]["conv-wa"] == {"agent_id": "worker_a", "path": str(t_wa)}

    # PostToolUse on invoke_subagent in Antigravity emits {} WITHOUT emitting SubagentStop
    res_post_inv = _run_hook_script(
        hook_ow,
        pdir_ow,
        "PostToolUse",
        {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "worker_a"}}},
    )
    assert res_post_inv.returncode == 0
    assert json.loads(res_post_inv.stdout.strip()) == {}

    # Root Stop with fullyIdle=False returns allow and does NOT emit SessionStop
    res_not_idle = _run_hook_script(
        hook_ow,
        pdir_ow,
        "Stop",
        {"conversationId": "conv-root", "fullyIdle": False},
    )
    assert res_not_idle.returncode == 0
    assert json.loads(res_not_idle.stdout.strip()) == {"decision": "allow"}

    # Subagent Stop emits SubagentStop for worker_b and worker_a (NOT SessionStop)
    for c_id in ("conv-wb", "conv-wa"):
        res_sub_stop = _run_hook_script(hook_ow, pdir_ow, "Stop", {"conversationId": c_id})
        assert res_sub_stop.returncode == 0
        assert json.loads(res_sub_stop.stdout.strip()) == {"decision": "allow"}

    events_mid = [
        json.loads(line)
        for line in (ws_ow / ".harness-eval" / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert not any(ev["event_type"] == "SessionStop" for ev in events_mid)
    sub_stops = [ev for ev in events_mid if ev["event_type"] == "SubagentStop"]
    assert [ev["agent_id"] for ev in sub_stops] == ["worker_b", "worker_a"]
    assert sub_stops[0]["metadata"]["conversation_id"] == "conv-wb"
    assert sub_stops[0]["metadata"]["root_conversation_id"] == "conv-root"

    # Model-tier tie-breaker when prompts are empty, plus FIFO tie-breaker when both match
    for model_arg, sub_id in (("pro", "worker_a"), ("flash", "worker_b")):
        res_tier_pre = _run_hook_script(
            hook_ow,
            pdir_ow,
            "PreToolUse",
            {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": sub_id, "Model": model_arg}}},
        )
        assert json.loads(res_tier_pre.stdout.strip())["decision"] == "allow"
    _run_hook_script(
        hook_ow,
        pdir_ow,
        "SessionStart",
        {"conversationId": "conv-wb-tier", "modelName": "gemini-3.8-flash-medium"},
    )
    _run_hook_script(
        hook_ow,
        pdir_ow,
        "SessionStart",
        {"conversationId": "conv-wa-tier", "modelName": "gemini-4-neon-high"},
    )
    state_tier = json.loads((ws_ow / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert state_tier["conversation_agents"]["conv-wb-tier"] == "worker_b"
    assert state_tier["conversation_agents"]["conv-wa-tier"] == "worker_a"

    # FIFO tie-breaker when prompt and model both tie
    for sub_id in ("worker_a", "worker_b"):
        res_fifo_pre = _run_hook_script(
            hook_ow,
            pdir_ow,
            "PreToolUse",
            {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": sub_id, "Model": "pro"}}},
        )
        assert json.loads(res_fifo_pre.stdout.strip())["decision"] == "allow"
    _run_hook_script(hook_ow, pdir_ow, "SessionStart", {"conversationId": "conv-fifo-1", "modelName": "gemini-4-neon-high"})
    _run_hook_script(hook_ow, pdir_ow, "SessionStart", {"conversationId": "conv-fifo-2", "modelName": "gemini-4-neon-high"})
    state_fifo = json.loads((ws_ow / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert state_fifo["conversation_agents"]["conv-fifo-1"] == "worker_a"
    assert state_fifo["conversation_agents"]["conv-fifo-2"] == "worker_b"

    # Root Stop with fullyIdle=True emits SessionStop
    res_final_stop = _run_hook_script(
        hook_ow,
        pdir_ow,
        "Stop",
        {"conversationId": "conv-root", "fullyIdle": True},
    )
    assert res_final_stop.returncode == 0
    assert json.loads(res_final_stop.stdout.strip()) == {"decision": "allow"}
    events_end = [
        json.loads(line)
        for line in (ws_ow / ".harness-eval" / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(ev["event_type"] == "SessionStop" for ev in events_end)

    # Part B: Stop block under Antigravity emits decision="continue" (not "deny")
    dc = build_blueprint_from_pattern("debate-consensus")
    comp_dc = compile_architecture(dc, "antigravity", run_id="agy-dc-1")
    ws_dc = tmp_path / "ws_dc"
    deploy_compiled_files(comp_dc, ws_dc, preserve_existing_memory=False)
    pdir_dc = ws_dc / ".agents" / "plugins" / dc.metadata.id
    hook_dc = pdir_dc / ".harness-eval" / "hook_runner.py"
    _run_hook_script(hook_dc, pdir_dc, "SessionStart", {"conversationId": "conv-dc-root"})
    res_dc_block = _run_hook_script(hook_dc, pdir_dc, "Stop", {"conversationId": "conv-dc-root", "fullyIdle": True})
    assert res_dc_block.returncode == 0
    dc_out = json.loads(res_dc_block.stdout.strip())
    assert dc_out["decision"] == "continue"
    assert "Consensus Judge" in dc_out["reason"]


def test_antigravity_auto_reset_on_new_root_conversation_and_filtering(tmp_path: Path):
    """5. New root conversationId auto-resets stale state; filter_events_to_latest_root_conversation scopes properly."""
    bp = _build_agy_memory_blueprint()
    comp = compile_architecture(bp, "antigravity", run_id="agy-reset-1")
    ws = tmp_path / "ws_reset"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    plugin_dir = ws / ".agents" / "plugins" / bp.metadata.id
    hook = plugin_dir / ".harness-eval" / "hook_runner.py"

    # Session 1
    assert _run_hook_script(
        hook,
        plugin_dir,
        "SessionStart",
        {"conversationId": "conv-root-1", "transcriptPath": str(tmp_path / "t1.jsonl")},
    ).returncode == 0
    assert _run_hook_script(
        hook,
        plugin_dir,
        "PreToolUse",
        {"conversationId": "conv-root-1", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "planner"}}},
    ).returncode == 0
    assert _run_hook_script(hook, plugin_dir, "SessionStart", {"conversationId": "conv-plan-1"}).returncode == 0
    assert _run_hook_script(hook, plugin_dir, "Stop", {"conversationId": "conv-plan-1"}).returncode == 0
    assert _run_hook_script(hook, plugin_dir, "Stop", {"conversationId": "conv-root-1", "fullyIdle": True}).returncode == 0

    # Session 2 starts with new root conversationId while pending_subagents is empty -> auto-reset!
    t2_path = tmp_path / "t2.jsonl"
    assert _run_hook_script(
        hook,
        plugin_dir,
        "SessionStart",
        {"conversationId": "conv-root-2", "transcriptPath": str(t2_path)},
    ).returncode == 0

    state_after = json.loads((ws / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
    assert state_after["root_conversation_id"] == "conv-root-2"
    assert state_after["conversation_agents"] == {"conv-root-2": "root_orchestrator"}
    assert state_after["visited_nodes"] == ["root_orchestrator"]
    assert state_after["edge_counts"] == {}
    assert state_after["tool_calls_count"] == 0
    assert state_after["violations_blocked"] == 0
    assert state_after["transcript_paths"] == {"conv-root-2": {"agent_id": "root_orchestrator", "path": str(t2_path)}}

    ingested = ingest_local_telemetry_jsonl("run-reset", ws)
    runner_ev = TelemetryEvent(
        run_id="run-reset",
        timestamp=utc_now_iso(),
        source="runner",
        event_type="SessionStart",
        agent_id="root_orchestrator",
    )
    scoped = filter_events_to_latest_root_conversation([runner_ev, *ingested], preferred_root_conv_id="conv-root-2")
    assert runner_ev in scoped
    hook_scoped = [ev for ev in scoped if ev.source != "runner"]
    assert len(hook_scoped) == 1
    assert hook_scoped[0].metadata["root_conversation_id"] == "conv-root-2"

    # Legacy events without root_conversation_id are returned unchanged
    legacy_evs = [
        TelemetryEvent(run_id="r", timestamp=utc_now_iso(), source="hook", event_type="PreToolUse", agent_id="coder")
    ]
    assert filter_events_to_latest_root_conversation(legacy_evs) == legacy_evs


def test_antigravity_planner_response_transcript_usage_and_xhigh_tier(tmp_path: Path):
    """7. _detect_provider_and_tier('xhigh'), collect_antigravity_transcript_usage, and trajectory replacement."""
    assert _detect_provider_and_tier("gemini-4-neon-xhigh") == ("google", "reasoning")
    assert _detect_provider_and_tier("custom-xhigh-model") == ("anthropic", "reasoning")

    bp = _build_agy_memory_blueprint()
    ws = tmp_path / "ws_transcript"
    eval_dir = ws / ".harness-eval"
    eval_dir.mkdir(parents=True)

    t_orch = tmp_path / "orch_transcript_full.jsonl"
    t_coder_1 = tmp_path / "coder1_transcript_full.jsonl"
    t_coder_2 = tmp_path / "coder2_transcript_full.jsonl"
    t_ver = tmp_path / "ver_transcript_full.jsonl"

    t_orch.write_text(
        "\n".join(
            [
                json.dumps({"type": "USER_INPUT", "text": "Start"}),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon-xhigh",
                        "input_tokens": 10_000,
                        "output_tokens": 2_000,
                        "cache_read_tokens": 5_000,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    t_coder_1.write_text(
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3-argon-high",
                "input_tokens": 4_000,
                "output_tokens": 1_000,
                "cache_read_tokens": 500,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    t_coder_2.write_text(
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3-argon-high",
                "input_tokens": 2_000,
                "output_tokens": 500,
                "cache_read_tokens": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    t_ver.write_text(
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "model": "gemini-3.8-flash-medium",
                "input_tokens": 3_000,
                "output_tokens": 400,
                "cache_read_tokens": 1_000,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    state_payload = {
        "root_conversation_id": "conv-root-tx",
        "last_event_epoch": time.time(),
        "conversation_agents": {
            "conv-root-tx": "root_orchestrator",
            "conv-c1": "coder",
            "conv-c2": "coder",
            "conv-v": "verifier",
        },
        "transcript_paths": {
            "conv-root-tx": {"agent_id": "root_orchestrator", "path": str(t_orch)},
            "conv-c1": {"agent_id": "coder", "path": str(t_coder_1)},
            "conv-c2": {"agent_id": "coder", "path": str(t_coder_2)},
            "conv-v": {"agent_id": "verifier", "path": str(t_ver)},
            "conv-missing": {"agent_id": "planner", "path": str(tmp_path / "does_not_exist.jsonl")},
        },
    }
    (eval_dir / "state.json").write_text(json.dumps(state_payload), encoding="utf-8")

    usage = collect_antigravity_transcript_usage(ws, root_conversation_id="conv-root-tx")
    assert set(usage.keys()) == {"root_orchestrator", "coder", "verifier"}
    assert usage["root_orchestrator"]["turns"] == 1
    assert usage["root_orchestrator"]["input_tokens"] == 10_000
    assert usage["root_orchestrator"]["output_tokens"] == 2_000
    assert usage["root_orchestrator"]["cache_read_tokens"] == 5_000
    assert usage["root_orchestrator"]["total_tokens"] == 17_000
    assert usage["root_orchestrator"]["cost_usd"] == estimate_cost_usd(10_000, 2_000, 5_000, "gemini-4-neon-xhigh")

    assert usage["coder"]["turns"] == 2
    assert usage["coder"]["input_tokens"] == 6_000
    assert usage["coder"]["output_tokens"] == 1_500
    assert usage["coder"]["cache_read_tokens"] == 500
    assert usage["coder"]["total_tokens"] == 8_000

    # Include an extra dynamic node in transcript_usage_by_agent to verify NodeMetricsBreakdown auto-creation
    usage["dynamic_reviewer"] = {
        "input_tokens": 1000,
        "output_tokens": 200,
        "cache_read_tokens": 0,
        "total_tokens": 1200,
        "turns": 1,
        "cost_usd": 0.01,
    }
    hook_events = [
        TelemetryEvent(
            run_id="r-tx",
            timestamp="2026-12-06T12:00:00Z",
            event_type="PreToolUse",
            agent_id="root_orchestrator",
            tool_name="read_file",
            input_tokens=340,
            output_tokens=210,
            cost_usd=0.004,
        ),
        TelemetryEvent(
            run_id="r-tx",
            timestamp="2026-12-06T12:00:01Z",
            event_type="SubagentStart",
            agent_id="coder",
            tool_name="invoke_subagent",
            input_tokens=400,
            output_tokens=620,
            cost_usd=0.01,
        ),
    ]
    traj = analyze_trajectory_and_topology(bp, hook_events, transcript_usage_by_agent=usage)
    by_node = {n.node_id: n for n in traj.per_node_breakdown}
    assert by_node["root_orchestrator"].input_tokens == 10_000
    assert by_node["root_orchestrator"].cache_read_tokens == 5_000
    assert by_node["coder"].total_tokens == 8_000
    assert by_node["verifier"].total_tokens == 4_400
    assert "dynamic_reviewer" in by_node
    assert traj.total_input_tokens == 10_000 + 6_000 + 3_000 + 1_000
    assert traj.total_output_tokens == 2_000 + 1_500 + 400 + 200
    assert traj.total_cache_read_tokens == 5_000 + 500 + 1_000
    assert traj.total_tokens == 17_000 + 8_000 + 4_400 + 1_200


def test_trajectory_fallback_memory_inference_and_line_range_redundant_reads():
    """8a. Trajectory fallback memory inference (no Pre/Post double-count) and StartLine/EndLine redundant_reads_count."""
    bp = _build_agy_memory_blueprint()

    # Case 1: PostToolUse present -> infer ONLY from PostToolUse (no Pre/Post double-count), ignore blocked
    events_with_post = [
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:00Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="read_file",
            tool_input={"Path": "D:\\repo\\.harness-eval\\memory\\project_memory.md", "StartLine": 1, "EndLine": 100},
        ),
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:01Z",
            event_type="PostToolUse",
            agent_id="coder",
            tool_name="read_file",
            tool_input={"Path": "D:\\repo\\.harness-eval\\memory\\project_memory.md", "StartLine": 1, "EndLine": 100},
        ),
        # Different StartLine/EndLine slice on same Path -> NOT redundant
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:02Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="read_file",
            tool_input={"Path": "D:\\repo\\.harness-eval\\memory\\project_memory.md", "StartLine": 101, "EndLine": 200},
        ),
        # Exact repeat of (0, 50) -> 1 redundant read
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:03Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="read_file",
            tool_input={"Path": "src/app.py", "StartLine": 0, "EndLine": 50},
        ),
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:04Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="read_file",
            tool_input={"Path": "src/app.py", "StartLine": 0, "EndLine": 50},
        ),
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:05Z",
            event_type="PostToolUse",
            agent_id="coder",
            tool_name="write_to_file",
            tool_input={"TargetFile": "D:\\repo\\.harness-eval\\memory\\coder\\coder_notes.json"},
        ),
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:06Z",
            event_type="PostToolUse",
            agent_id="coder",
            tool_name="call_mcp_tool",
            tool_input={"ServerName": "agy-mem-sdlc_memory-kg", "ToolName": "create_entities"},
        ),
        TelemetryEvent(
            run_id="r-mem",
            timestamp="2026-12-06T12:00:07Z",
            event_type="PostToolUse",
            agent_id="verifier",
            tool_name="write_to_file",
            tool_input={"TargetFile": "D:\\repo\\.harness-eval\\memory\\project_memory.md"},
            status="blocked",
        ),
    ]
    traj = analyze_trajectory_and_topology(bp, events_with_post)
    assert traj.memory_reads_count == 1
    assert traj.memory_writes_count == 2
    assert traj.redundant_reads_count == 1

    # Case 2: PreToolUse-only events (no PostToolUse) -> fallback infers from PreToolUse
    events_pre_only = [
        TelemetryEvent(
            run_id="r-pre",
            timestamp="2026-12-06T12:00:00Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="view_file",
            tool_input={"AbsolutePath": "/repo/.harness-eval/memory/project_memory.md"},
        ),
        TelemetryEvent(
            run_id="r-pre",
            timestamp="2026-12-06T12:00:01Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="call_mcp_tool",
            tool_input={"ServerName": "memory-kg", "ToolName": "read_graph"},
        ),
    ]
    traj_pre = analyze_trajectory_and_topology(bp, events_pre_only)
    assert traj_pre.memory_reads_count == 2
    assert traj_pre.memory_writes_count == 0


def test_trajectory_redundant_reads_byte_offset_pagination_and_target_file():
    """8c. Paginated ByteOffset/byte_offset reads and TargetFile paths in redundant_reads_count."""
    bp = _build_agy_memory_blueprint()
    events = [
        # Page 1: omitted ByteOffset (implicit 0)
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:00Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="read_file",
            tool_input={"Path": "logs/telemetry.jsonl", "StartLine": 1, "EndLine": 76},
        ),
        # Page 2: same StartLine/EndLine with ByteOffset=46080 -> NOT redundant
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:01Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="read_file",
            tool_input={"Path": "logs/telemetry.jsonl", "StartLine": 1, "EndLine": 76, "ByteOffset": 46080},
        ),
        # Page 3: same StartLine/EndLine with lowercase byte_offset=92160 -> NOT redundant
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:02Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="read_file",
            tool_input={"Path": "logs/telemetry.jsonl", "StartLine": 1, "EndLine": 76, "byte_offset": 92160},
        ),
        # Repeat Page 2 (ByteOffset=46080) -> 1 redundant read
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:03Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="read_file",
            tool_input={"Path": "logs/telemetry.jsonl", "StartLine": 1, "EndLine": 76, "ByteOffset": 46080},
        ),
        # Explicit ByteOffset=0 matches implicit Page 1 -> 1 redundant read
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:04Z",
            event_type="PreToolUse",
            agent_id="planner",
            tool_name="read_file",
            tool_input={"Path": "logs/telemetry.jsonl", "StartLine": 1, "EndLine": 76, "ByteOffset": 0},
        ),
        # TargetFile key support: first read, distinct ByteOffset read, and exact repeat -> 1 redundant read
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:05Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="view_file",
            tool_input={"TargetFile": "src/helper.py", "StartLine": 1, "EndLine": 40},
        ),
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:06Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="view_file",
            tool_input={"TargetFile": "src/helper.py", "StartLine": 1, "EndLine": 40, "ByteOffset": 4096},
        ),
        TelemetryEvent(
            run_id="r-page",
            timestamp="2026-12-06T12:00:07Z",
            event_type="PreToolUse",
            agent_id="coder",
            tool_name="view_file",
            tool_input={"TargetFile": "src/helper.py", "StartLine": 1, "EndLine": 40},
        ),
    ]
    traj_pages = analyze_trajectory_and_topology(bp, events[:3])
    assert traj_pages.redundant_reads_count == 0

    traj_target_only = analyze_trajectory_and_topology(bp, events[5:])
    assert traj_target_only.redundant_reads_count == 1

    traj = analyze_trajectory_and_topology(bp, events)
    assert traj.redundant_reads_count == 3


def test_end_to_end_evaluate_run_and_evaluate_directory_antigravity_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """8b. Plugin-nested discovery, deduplication, latest root_conversationId scoping, and transcript usage in advisor & runs."""
    _setup_isolated_env(tmp_path, monkeypatch)
    bp = _build_agy_memory_blueprint(arch_id="agy-e2e-plugin")
    save_blueprint(bp)

    task = TaskSpec(
        id="agy-e2e-task",
        name="Antigravity E2E Task",
        prompt="Verify deliverable",
        workspace_source=str(tmp_path),
        expected_subagents=["planner", "coder", "verifier"],
        verifiers=[
            VerificationCheck(
                id="chk_deliv",
                name="DELIVERABLE.md exists",
                type="file_exists",
                target_path="DELIVERABLE.md",
                required=True,
                weight=1.0,
            )
        ],
    )
    save_task(task)

    # Deploy ONLY plugin-nested files (no root `.harness-eval/`) to verify locate_harness_eval_file across `.agents/plugins/*/`
    proj_dir = tmp_path / "deployed_proj"
    comp = compile_architecture(bp, "antigravity", run_id="deploy-agy-e2e")
    for cf in comp.files:
        if cf.relative_path.startswith(".harness-eval/"):
            continue
        dest = proj_dir / cf.relative_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(cf.content, encoding="utf-8")
    (proj_dir / "DELIVERABLE.md").write_text("# Deliverable\nReady.\n", encoding="utf-8")

    # Also test newest-mtime selection when a second plugin directory has an older telemetry.jsonl
    older_plugin_eval = proj_dir / ".agents" / "plugins" / "older-plugin" / ".harness-eval"
    older_plugin_eval.mkdir(parents=True, exist_ok=True)
    older_tel = older_plugin_eval / "telemetry.jsonl"
    older_tel.write_text('{"timestamp":"2026-01-01T00:00:00Z","event_type":"SessionStart"}\n', encoding="utf-8")
    os.utime(older_tel, (1_000_000_000, 1_000_000_000))

    plugin_eval = proj_dir / ".agents" / "plugins" / bp.metadata.id / ".harness-eval"
    t_orch = tmp_path / "e2e_orch.jsonl"
    t_plan = tmp_path / "e2e_plan.jsonl"
    t_coder = tmp_path / "e2e_coder.jsonl"
    t_orch.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-xhigh", "input_tokens": 5000, "output_tokens": 800, "cache_read_tokens": 200}) + "\n",
        encoding="utf-8",
    )
    t_plan.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 3000, "output_tokens": 500, "cache_read_tokens": 100}) + "\n",
        encoding="utf-8",
    )
    t_coder.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-3-argon-high", "input_tokens": 7000, "output_tokens": 1200, "cache_read_tokens": 300}) + "\n",
        encoding="utf-8",
    )

    state_obj = {
        "run_id": "deploy-agy-e2e",
        "active_agent": "root_orchestrator",
        "visited_nodes": ["root_orchestrator", "planner", "coder", "verifier"],
        "root_conversation_id": "conv-latest",
        "last_event_epoch": time.time(),
        "conversation_agents": {
            "conv-latest": "root_orchestrator",
            "conv-plan": "planner",
            "conv-coder": "coder",
        },
        "transcript_paths": {
            "conv-latest": {"agent_id": "root_orchestrator", "path": str(t_orch)},
            "conv-plan": {"agent_id": "planner", "path": str(t_plan)},
            "conv-coder": {"agent_id": "coder", "path": str(t_coder)},
        },
    }
    (plugin_eval / "state.json").write_text(json.dumps(state_obj), encoding="utf-8")

    # Multi-session telemetry.jsonl: conv-stale has an unwanted subagent event; conv-latest has planner & coder
    telemetry_rows = [
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T10:00:00Z",
            "source": "hook",
            "event_type": "SessionStart",
            "agent_id": "root_orchestrator",
            "metadata": {"conversation_id": "conv-stale", "root_conversation_id": "conv-stale"},
        },
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T10:00:01Z",
            "source": "hook",
            "event_type": "SubagentStart",
            "agent_id": "stale_ghost_agent",
            "tool_name": "invoke_subagent",
            "metadata": {"conversation_id": "conv-stale", "root_conversation_id": "conv-stale"},
        },
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T12:00:00Z",
            "source": "hook",
            "event_type": "SessionStart",
            "agent_id": "root_orchestrator",
            "metadata": {"conversation_id": "conv-latest", "root_conversation_id": "conv-latest"},
        },
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T12:00:01Z",
            "source": "hook",
            "event_type": "SubagentStart",
            "agent_id": "planner",
            "tool_name": "invoke_subagent",
            "metadata": {"conversation_id": "conv-latest", "root_conversation_id": "conv-latest"},
        },
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T12:00:02Z",
            "source": "hook",
            "event_type": "SubagentStart",
            "agent_id": "coder",
            "tool_name": "invoke_subagent",
            "metadata": {"conversation_id": "conv-latest", "root_conversation_id": "conv-latest"},
        },
        {
            "run_id": "deploy-agy-e2e",
            "timestamp": "2026-12-06T12:00:03Z",
            "source": "hook",
            "event_type": "PostToolUse",
            "agent_id": "coder",
            "tool_name": "write_to_file",
            "tool_input": {"TargetFile": str(proj_dir / ".harness-eval" / "memory" / "project_memory.md")},
            "metadata": {"conversation_id": "conv-coder", "root_conversation_id": "conv-latest", "memory_write": True},
        },
    ]
    tel_file = plugin_eval / "telemetry.jsonl"
    tel_file.write_text("\n".join(json.dumps(r) for r in telemetry_rows) + "\n", encoding="utf-8")

    assert locate_harness_eval_file(proj_dir, "telemetry.jsonl") == tel_file
    assert locate_harness_eval_file(proj_dir, "telemetry.jsonl", architecture_id=bp.metadata.id) == tel_file
    assert load_harness_eval_state(proj_dir, architecture_id=bp.metadata.id)["root_conversation_id"] == "conv-latest"

    # 1. Test direct evaluate_completed_run with a pre-existing duplicate event in DB
    direct_run_id = "run-agy-direct-eval"
    save_run(
        RunRecordSchema(
            id=direct_run_id,
            architecture_id=bp.metadata.id,
            architecture_name=bp.metadata.name,
            architecture_version=bp.metadata.version,
            task_id=task.id,
            task_name=task.name,
            harness="antigravity",
            mode="interactive",
            status="completed",
            sandbox_path=str(proj_dir),
            cli_command="agy",
            started_at=utc_now_iso(),
        ),
        blueprint_snapshot=bp.model_dump(mode="json"),
    )
    append_telemetry_event(
        TelemetryEvent(
            run_id=direct_run_id,
            timestamp="2026-12-06T12:00:01Z",
            source="hook",
            event_type="SubagentStart",
            agent_id="planner",
            tool_name="invoke_subagent",
            metadata={"conversation_id": "conv-latest", "root_conversation_id": "conv-latest"},
        )
    )
    rep = evaluate_completed_run(direct_run_id)
    by_node = {n.node_id: n for n in rep.trajectory.per_node_breakdown}
    assert "stale_ghost_agent" not in by_node
    assert by_node["planner"].invocations == 1  # Deduplicated!
    assert by_node["root_orchestrator"].input_tokens == 5000
    assert by_node["planner"].input_tokens == 3000
    assert by_node["coder"].input_tokens == 7000
    assert rep.trajectory.memory_writes_count == 1

    # 2. Test POST /api/runs/evaluate-directory with plugin-nested files & synthetic verifier fallback stamped with root_conversation_id
    with TestClient(app) as client:
        resp = client.post(
            "/api/runs/evaluate-directory",
            json={
                "project_directory": str(proj_dir),
                "task_id": task.id,
                "architecture_id": bp.metadata.id,
                "harness": "antigravity",
            },
        )
    assert resp.status_code == 200
    run_data = resp.json()
    ev_rep = run_data["evaluation"]
    assert ev_rep["deterministic_score"] == 100.0
    ev_nodes = {n["node_id"]: n for n in ev_rep["trajectory"]["per_node_breakdown"]}
    assert "stale_ghost_agent" not in ev_nodes
    assert ev_nodes["planner"]["invocations"] == 1
    assert ev_nodes["coder"]["invocations"] == 1
    assert ev_nodes["verifier"]["invocations"] == 1
    assert ev_nodes["root_orchestrator"]["input_tokens"] == 5000
    assert ev_nodes["coder"]["input_tokens"] == 7000

    persisted_evs = list_telemetry_events(run_data["id"])
    ver_starts = [e for e in persisted_evs if e.event_type == "SubagentStart" and e.agent_id == "verifier"]
    assert len(ver_starts) == 1
    assert ver_starts[0].metadata.get("root_conversation_id") == "conv-latest"
