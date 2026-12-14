"""Tests for Unified Single-Box Memory Store (`MemoryStoreSpec.mcp_server`) and Memory-to-Memory Flows (`MemoryFlowSpec`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import resolve_compiled_mcp_registry
from app.db.storage import blueprint_to_yaml, get_blueprint, yaml_to_blueprint
from app.evaluator.trajectory import analyze_trajectory_and_topology
from app.importers.directory_importer import preview_import_directory
from app.mcp.catalog import MCP_PRESETS
from app.mcp.server import (
    _collect_blueprint_warnings,
    describe_and_build_system,
    remove_blueprint_memory,
    upsert_blueprint_memory,
)
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    BlueprintMetadata,
    MCPServerSpec,
    MemoryFlowSpec,
    MemoryStoreSpec,
    OrchestratorSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
    resolve_memory_mcp_server_id,
)
from app.schemas.evaluation import TelemetryEvent


def _build_single_box_blueprint(
    *,
    arch_id: str = "unified-mem-arch",
    require_stop_gate: bool = True,
    with_obsidian: bool = True,
    with_collision: bool = False,
    required_edges: bool = True,
) -> AgentArchitecture:
    vault_srv = MCP_PRESETS["memory-obsidian-vault"].model_copy(deep=True)
    kg_srv = MCP_PRESETS["memory-kg"].model_copy(deep=True)
    mem_srv = vault_srv if with_obsidian else kg_srv

    top_mcps = []
    if with_collision:
        # Standalone MCP with same ID triggers clean memory namespacing without clobbering
        top_mcps.append(mem_srv.model_copy(deep=True))

    target_store_id = "obsidian_vault" if with_obsidian else "kg_memory"
    target_store = MemoryStoreSpec(
        id=target_store_id,
        name="Persistent Memory Vault" if with_obsidian else "Persistent KG Memory",
        backend="mcp",
        kind="semantic" if with_obsidian else "episodic",
        lifetime="persistent",
        mcp_server=mem_srv,
        mcp_write_scope="AgentMemory/Unified" if with_obsidian else None,
        flush_on_compact=True,
        flush_on_stop=True,
        auto_generate_skills=True,
    )
    session_store = MemoryStoreSpec(
        id="session_notes",
        name="Session Scratchpad",
        backend="file",
        kind="working",
        lifetime="session",
        path=".harness-eval/memory/session_notes.json",
        format="json",
        flush_on_compact=True,
    )
    priv_mem = MemoryStoreSpec(
        id="coder_kv",
        name="Coder Private Graph",
        backend="mcp",
        kind="procedural",
        lifetime="persistent",
        mcp_server=kg_srv.model_copy(deep=True),
    )

    flow = MemoryFlowSpec(
        id="promote_session_to_target",
        source_memory_id="session_notes",
        target_memory_id=target_store_id,
        flow_type="promote",
        trigger="on_stop_or_compact",
        executor_agent_id="coder",
        require_target_write_on_stop=require_stop_gate,
        instructions="Summarize verified session findings into the persistent store.",
    )

    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id=arch_id,
            name="Unified Memory Flow System",
            description="Test unified single-box memory store and memory-to-memory flow blueprint.",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            name="Lead Orchestrator",
            role="Coordinator",
            system_prompt="Coordinate coder and observer and manage shared memory flows.",
            memory_access=[
                AgentMemoryBinding(memory_id=target_store_id, access="read_write"),
                AgentMemoryBinding(memory_id="session_notes", access="read_write"),
            ],
        ),
        subagents=[
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements changes and updates memory",
                system_prompt="Implement changes and promote durable notes between memory stores.",
                tools=["read", "write", "edit"],
                memory_access=[
                    AgentMemoryBinding(memory_id=target_store_id, access="read_write"),
                    AgentMemoryBinding(memory_id="session_notes", access="read_write"),
                ],
                private_memory=[priv_mem],
            ),
            SubagentSpec(
                id="observer",
                name="Unbound Observer",
                role="Code reviewer without persistent memory access",
                system_prompt="Review code read-only without persistent memory store tools.",
                tools=["read"],
                memory_access=[],
            ),
        ],
        mcp_servers=top_mcps,
        memory_stores=[session_store, target_store],
        memory_flows=[flow],
        auto_generate_memory_skills=True,
        topology=TopologySpec(
            pattern="sequential-pipeline",
            enforcement_mode="dual",
            entry_node="lead_orch",
            edges=[
                TopologyEdge(id="e1", source="lead_orch", target="coder", condition="Implement", required=required_edges),
                TopologyEdge(id="e2", source="coder", target="observer", condition="Review", required=required_edges),
            ],
        ),
    )


def _run_hook(ws: Path, event: str, payload: dict) -> subprocess.CompletedProcess[str]:
    runner = ws / ".harness-eval" / "hook_runner.py"
    return subprocess.run(
        [sys.executable, str(runner), event],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=str(ws),
        env={**os.environ, "HARNESS_READ_STDIN": "1"},
        timeout=15,
    )


def test_schema_validation_inline_mcp_and_memory_flows():
    bp = _build_single_box_blueprint()
    vault = next(m for m in bp.memory_stores if m.id == "obsidian_vault")
    assert vault.mcp_server is not None
    assert vault.mcp_server.id == "memory-obsidian-vault"
    assert vault.mcp_server_id == "memory-obsidian-vault"
    assert resolve_memory_mcp_server_id(vault) == "memory-obsidian-vault"
    assert bp.mcp_servers == []

    # YAML round-trip preserves inline mcp_server and memory_flows, and omits empty memory_flows
    yaml_str = blueprint_to_yaml(bp)
    reparsed = yaml_to_blueprint(yaml_str)
    assert len(reparsed.memory_flows) == 1
    assert reparsed.memory_flows[0].id == "promote_session_to_target"
    assert next(m for m in reparsed.memory_stores if m.id == "obsidian_vault").mcp_server is not None

    no_flows = bp.model_copy(update={"memory_flows": []})
    assert "memory_flows:" not in blueprint_to_yaml(no_flows)

    # Self-loop rejection
    with pytest.raises(ValueError, match="cannot target itself"):
        MemoryFlowSpec(id="self_loop", source_memory_id="session_notes", target_memory_id="session_notes")

    # Duplicate flow IDs rejection
    dup_flow = bp.memory_flows[0].model_copy()
    with pytest.raises(ValueError, match="Duplicate memory flow id"):
        AgentArchitecture.model_validate({**bp.model_dump(), "memory_flows": [bp.memory_flows[0].model_dump(), dup_flow.model_dump()]})

    # Dict-style inline normalization must NOT hoist MemoryStoreSpec.mcp_server into bp.mcp_servers
    raw = bp.model_dump()
    validated = AgentArchitecture.model_validate(raw)
    assert validated.mcp_servers == []
    assert validated.memory_stores[1].mcp_server is not None


def test_compiled_mcp_registry_and_multi_harness_scoping():
    bp = _build_single_box_blueprint(with_obsidian=True)
    reg = resolve_compiled_mcp_registry(bp)
    shared_mem_cid = reg.compiled_id_for_memory_store("obsidian_vault")
    priv_mem_cid = reg.compiled_id_for_memory_store("coder_kv", owner_agent_id="coder")
    assert shared_mem_cid == "memory-obsidian-vault"
    assert priv_mem_cid == "memory-kg"

    # Unbound observer must NOT receive scope="memory" MCP tools!
    assert "memory-obsidian-vault" in reg.agent_compiled_ids("lead_orch")
    assert "memory-obsidian-vault" in reg.agent_compiled_ids("coder")
    assert "memory-kg" in reg.agent_compiled_ids("coder")
    assert reg.agent_compiled_ids("observer") == []

    # Collision namespaces cleanly while preserving raw_id
    col_bp = _build_single_box_blueprint(with_obsidian=True, with_collision=True)
    col_reg = resolve_compiled_mcp_registry(col_bp)
    assert col_reg.compiled_id_for_memory_store("obsidian_vault") == "mem__obsidian_vault__memory-obsidian-vault"

    # Claude Code compilation
    cc = compile_architecture(bp, "claude_code")
    cc_files = {f.relative_path: f.content for f in cc.files}
    cc_mcp = json.loads(cc_files[".mcp.json"])["mcpServers"]
    assert "memory-obsidian-vault" in cc_mcp
    assert "memory-kg" in cc_mcp
    assert "## Memory-to-Memory Flows" in cc_files["CLAUDE.md"]
    assert "promote_session_to_target" in cc_files["CLAUDE.md"]
    assert "### Memory-to-Memory Flows" in cc_files["CLAUDE.md"]
    assert "## Memory-to-Memory Flows" in cc_files[".claude/skills/remember/SKILL.md"]
    assert "mcp__memory-obsidian-vault__*" in cc_files[".claude/agents/coder.md"]
    assert "memory-obsidian-vault" not in cc_files[".claude/agents/observer.md"]

    # Antigravity compilation + global dedup + rules/MEMORY.md
    agy = compile_architecture(bp, "antigravity", skip_global_mcp_duplicates=False)
    agy_files = {f.relative_path: f.content for f in agy.files}
    mem_md = next(c for p, c in agy_files.items() if p.endswith("rules/MEMORY.md"))
    assert "memory-obsidian-vault" in mem_md
    assert "## Memory-to-Memory Flows" in mem_md
    assert "session_notes" in mem_md and "obsidian_vault" in mem_md

    # Antigravity dedup when global mcp_config.json already declares memory-obsidian-vault
    from app.compilers.antigravity import AntigravityAdapter

    agy_dedup = AntigravityAdapter().compile(
        bp,
        skip_global_mcp_duplicates=True,
        global_mcp_sources_override={"memory-obsidian-vault": "~/.gemini/antigravity/mcp_config.json"},
    )
    assert "memory-obsidian-vault" in agy_dedup.skipped_global_mcps
    mcp_cfg_file = next(
        f for f in agy_dedup.files if f.relative_path.endswith("/mcp_config.json") or f.relative_path == "mcp_config.json"
    )
    assert "memory-obsidian-vault" not in json.loads(mcp_cfg_file.content).get("mcpServers", {})
    assert "memory-kg" in json.loads(mcp_cfg_file.content).get("mcpServers", {})

    # OpenCode compilation: strict _build_agent_mcp_tools scoping & plugin MEMORY_FLOWS
    oc = compile_architecture(bp, "opencode")
    oc_files = {f.relative_path: f.content for f in oc.files}
    oc_json = json.loads(oc_files["opencode.json"])
    assert oc_json["mcp"]["memory-obsidian-vault"]["enabled"] is True
    assert oc_json["mcp"]["memory-kg"]["enabled"] is True
    assert oc_json["agent"]["coder"]["tools"]["memory-obsidian-vault*"] is True
    assert oc_json["agent"]["coder"]["tools"]["memory-kg*"] is True
    assert oc_json["agent"]["observer"]["tools"]["memory-obsidian-vault*"] is False
    assert oc_json["agent"]["observer"]["tools"]["memory-kg*"] is False
    plugin_ts = oc_files[".opencode/plugin/harness_eval_telemetry.ts"]
    assert "MEMORY_FLOWS" in plugin_ts
    assert "promote_session_to_target" in plugin_ts
    assert "memory-obsidian-vault" in plugin_ts


def test_runtime_hooks_precompact_and_stop_flow_enforcement(tmp_path: Path):
    # Test strict Stop gate & clearing after target write on both Claude Code and Antigravity
    for harness in ("claude_code", "antigravity"):
        bp = _build_single_box_blueprint(arch_id=f"rt-{harness}", require_stop_gate=True, required_edges=False)
        comp = compile_architecture(bp, harness, run_id=f"run-{harness}")
        ws = tmp_path / f"ws_{harness}"
        deploy_compiled_files(comp, ws, preserve_existing_memory=False)

        # 1. PreCompact includes MCP store ID + active memory flow reminder
        if harness == "claude_code":
            res_pc = _run_hook(ws, "PreCompact", {})
            assert res_pc.returncode == 0
            pc_out = json.loads(res_pc.stdout)
            ctx = pc_out["systemMessage"]
            assert "MCP:memory-obsidian-vault (AgentMemory/Unified/)" in ctx
            assert "session_notes -> obsidian_vault (promote, by coder)" in ctx

        # 2. Seed SessionStart + Stop BEFORE target write -> MUST BLOCK
        conv_id = f"conv-{harness}-1"
        ss_payload = {"conversationId": conv_id} if harness == "antigravity" else {}
        assert _run_hook(ws, "SessionStart", ss_payload).returncode == 0

        stop_payload = {"conversationId": conv_id, "fullyIdle": True} if harness == "antigravity" else {}
        res_stop_blocked = _run_hook(ws, "Stop", stop_payload)
        if harness == "claude_code":
            assert res_stop_blocked.returncode == 2
            assert "session_notes -> obsidian_vault" in res_stop_blocked.stderr
            assert "promote" in res_stop_blocked.stderr
        else:
            assert res_stop_blocked.returncode == 0
            out_json = json.loads(res_stop_blocked.stdout)
            assert out_json["decision"] == "continue"
            assert "session_notes -> obsidian_vault" in out_json["reason"]

        # 3. Record target write via PostToolUse
        if harness == "claude_code":
            write_payload = {
                "tool_name": "mcp__memory-obsidian-vault__edit_note",
                "tool_input": {"path": "AgentMemory/Unified/adr.md", "content": "decision"},
            }
        else:
            write_payload = {
                "conversationId": conv_id,
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ServerName": "memory-obsidian-vault",
                        "ToolName": "edit_note",
                        "Arguments": {"path": "AgentMemory/Unified/adr.md", "content": "decision"},
                    },
                },
            }
        assert _run_hook(ws, "PostToolUse", write_payload).returncode == 0
        state = json.loads((ws / ".harness-eval" / "state.json").read_text(encoding="utf-8"))
        assert "obsidian_vault" in state.get("written_memory_store_ids", [])

        # 4. Stop AFTER target write -> MUST ALLOW
        res_stop_ok = _run_hook(ws, "Stop", stop_payload)
        assert res_stop_ok.returncode == 0
        if harness == "antigravity":
            assert json.loads(res_stop_ok.stdout)["decision"] == "allow"

    # Non-strict flow: Stop must NOT block and should emit reminder message to SessionStop telemetry
    captured: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                captured.append(json.loads(body))
            except Exception:
                pass
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thr = threading.Thread(target=server.serve_forever, daemon=True)
    thr.start()
    try:
        bp_soft = _build_single_box_blueprint(arch_id="rt-soft", require_stop_gate=False, required_edges=False)
        comp_soft = compile_architecture(bp_soft, "claude_code", run_id="run-soft", server_url=f"http://127.0.0.1:{port}")
        ws_soft = tmp_path / "ws_soft"
        deploy_compiled_files(comp_soft, ws_soft, preserve_existing_memory=False)
        assert _run_hook(ws_soft, "SessionStart", {}).returncode == 0
        res_soft = _run_hook(ws_soft, "Stop", {})
        assert res_soft.returncode == 0
        stop_evs = [ev for ev in captured if ev.get("event_type") == "SessionStop"]
        assert stop_evs
        assert "session_notes -> obsidian_vault (promote)" in stop_evs[-1]["message"]
    finally:
        server.shutdown()
        server.server_close()


def test_trajectory_and_directory_importer_lossless_and_markdown_fallback(tmp_path: Path):
    bp = _build_single_box_blueprint(arch_id="imp-unified")

    # 1. Trajectory detects inline memory MCP writes without bp.mcp_servers
    evs = [
        TelemetryEvent(
            run_id="r1",
            timestamp="2026-12-09T06:00:00Z",
            event_type="PostToolUse",
            agent_id="coder",
            tool_name="mcp__memory-obsidian-vault__edit_note",
            tool_input={"path": "AgentMemory/Unified/note.md"},
        )
    ]
    traj = analyze_trajectory_and_topology(bp, evs)
    assert traj.memory_writes_count == 1

    # 2. Lossless directory importer round-trip across all 3 harnesses without duplicating mcp_servers
    for harness in ("claude_code", "antigravity", "opencode", "opencode_v2"):
        ws = tmp_path / f"rt_{harness}"
        comp = compile_architecture(bp, harness)
        deploy_compiled_files(comp, ws, preserve_existing_memory=False)
        prev = preview_import_directory(str(ws))
        assert prev.diagnostics.used_topology_config is True
        assert prev.blueprint.mcp_servers == []
        assert prev.blueprint.orchestrator.mcp_servers == []
        obs = next(m for m in prev.blueprint.memory_stores if m.id == "obsidian_vault")
        assert obs.mcp_server is not None and obs.mcp_server.id == "memory-obsidian-vault"
        assert len(prev.blueprint.memory_flows) == 1
        assert prev.blueprint.memory_flows[0].target_memory_id == "obsidian_vault"

    # 3. Markdown Section 6b/6c fallback (delete topology_config.json) still recovers inline mcp_server and memory_flows!
    ws_md = tmp_path / "md_fallback"
    comp_cc = compile_architecture(bp, "claude_code")
    deploy_compiled_files(comp_cc, ws_md, preserve_existing_memory=False)
    (ws_md / ".harness-eval" / "topology_config.json").unlink()
    prev_md = preview_import_directory(str(ws_md), harness="claude_code")
    assert prev_md.diagnostics.used_topology_config is False
    assert prev_md.blueprint.mcp_servers == []
    obs_md = next(m for m in prev_md.blueprint.memory_stores if m.id == "obsidian_vault")
    assert obs_md.mcp_server is not None and obs_md.mcp_server.id == "memory-obsidian-vault"
    assert obs_md.mcp_write_scope == "AgentMemory/Unified"
    assert len(prev_md.blueprint.memory_flows) == 1
    assert prev_md.blueprint.memory_flows[0].id == "promote_session_to_target"
    assert prev_md.blueprint.memory_flows[0].require_target_write_on_stop is True


def test_fastmcp_inline_memory_and_warnings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app import config as cfg
    from app.db import database as db_mod
    from app.db import storage as st
    from app.mcp import server as srv

    bp_dir = tmp_path / "bps"
    bp_dir.mkdir(parents=True, exist_ok=True)
    for mod in (cfg, db_mod, st, srv):
        if hasattr(mod, "BLUEPRINTS_DIR"):
            monkeypatch.setattr(mod, "BLUEPRINTS_DIR", bp_dir)

    res_build = json.loads(
        describe_and_build_system(
            description="Single box memory system",
            system_id="fastmcp-single-box",
            target_harness="claude_code",
            topology_pattern="generator-verifier-loop",
            save=True,
        )
    )
    assert res_build["status"] == "success"

    res_upsert = json.loads(
        upsert_blueprint_memory(
            blueprint_id="fastmcp-single-box",
            memory_id="obsidian_vault",
            backend="mcp",
            mcp_server_json=json.dumps({"id": "memory-obsidian-vault"}),
            mcp_write_scope="AgentMemory/FastMCP",
            agent_bindings_json=json.dumps({"implementation_specialist": "read_write"}),
            flush_on_compact=True,
        )
    )
    assert res_upsert["status"] == "success"
    assert res_upsert["warnings"] == []
    bp = get_blueprint("fastmcp-single-box")[0]
    assert bp.mcp_servers == []
    obs_fastmcp = next(m for m in bp.memory_stores if m.id == "obsidian_vault")
    assert obs_fastmcp.mcp_server is not None
    assert obs_fastmcp.mcp_server.id == "memory-obsidian-vault"
    assert _collect_blueprint_warnings(bp) == []

    # Invalid memory flow target produces clear warning if present
    bp.memory_flows.append(
        MemoryFlowSpec(id="bad_flow", source_memory_id="obsidian_vault", target_memory_id="missing_store")
    )
    warns = _collect_blueprint_warnings(bp)
    assert any("missing_store" in w for w in warns)

    # Removing store prunes referencing flows
    res_rm = json.loads(remove_blueprint_memory("fastmcp-single-box", "obsidian_vault"))
    assert res_rm["status"] == "success"
    assert res_rm["memory_flows"] == []


@pytest.mark.parametrize(
    "bp_id,expected_top_mcps,mem_id,expected_mcp_id,flow_target",
    [
        ("obsidian-knowledge-team", set(), "obsidian_vault", "memory-obsidian-vault", "obsidian_vault"),
        ("obsidian-memory-sdlc", {"code-graph"}, "obsidian_vault", "memory-obsidian-vault", "obsidian_vault"),
        ("memory-augmented-sdlc", {"code-graph", "playwright", "harnessforge"}, "kg_memory", "memory-kg", "project_memory"),
        ("memory-augmented-sdlc-react-python", {"code-graph", "harnessforge"}, "kg_memory", "memory-kg", "project_memory"),
    ],
)
def test_all_four_migrated_blueprints_single_box_and_flows(
    bp_id: str,
    expected_top_mcps: set[str],
    mem_id: str,
    expected_mcp_id: str,
    flow_target: str,
):
    loaded = get_blueprint(bp_id)
    assert loaded is not None
    bp, raw_yaml, _ = loaded
    assert {m.id for m in bp.mcp_servers} == expected_top_mcps
    store = next(m for m in bp.memory_stores if m.id == mem_id)
    assert store.mcp_server is not None
    assert store.mcp_server.id == expected_mcp_id
    assert store.mcp_server_id == expected_mcp_id
    assert any(f.source_memory_id == "session_notes" and f.target_memory_id == flow_target for f in bp.memory_flows)
    assert _collect_blueprint_warnings(bp) == []
    assert yaml_to_blueprint(raw_yaml).metadata.id == bp_id
    for harness in ("claude_code", "antigravity", "opencode", "opencode_v2"):
        comp = compile_architecture(bp, harness)
        assert comp.files
