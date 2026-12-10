"""Comprehensive tests for Obsidian MCP memory presets, mcp_write_scope, fail-closed guards, and showcase blueprints."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Dict

import pytest
from pydantic import ValidationError

from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import resolve_effective_skills_with_memory
from app.db.database import init_db
from app.db.storage import blueprint_to_yaml, get_blueprint, list_blueprints, yaml_to_blueprint
from app.evaluator.trajectory import analyze_trajectory_and_topology, is_mcp_write_action
from app.importers import preview_import_directory
from app.mcp.catalog import MCP_PRESETS, get_mcp_presets
from app.mcp.server import describe_and_build_system, upsert_blueprint_memory
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    AgentPermissions,
    BlueprintMetadata,
    ExecutionBudgets,
    HookSpec,
    MCPServerSpec,
    MemoryStoreSpec,
    OrchestratorSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
    resolve_effective_memory_path,
)
from app.schemas.evaluation import TelemetryEvent


def _setup_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    from app import config as cfg
    from app.db import database as db_mod
    from app.db import storage as st_mod
    from app.evaluator import advisor as adv_mod
    from app.mcp import server as mcp_srv_mod
    from app.runner import sandbox as sbx_mod

    bp_dir = tmp_path / "blueprints"
    tsk_dir = tmp_path / "tasks"
    ws_dir = tmp_path / "workspaces"
    data_dir = tmp_path / "data"
    for d in (bp_dir, tsk_dir, ws_dir, data_dir):
        d.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "test.db"

    for mod in (cfg, db_mod, st_mod, mcp_srv_mod, sbx_mod, adv_mod):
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


def _build_obsidian_test_blueprint(arch_id: str = "obs-test-arch") -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id=arch_id,
            name="Obsidian Test Architecture",
            version="1.0.0",
            description="Test blueprint with scoped Obsidian MCP memory",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_coordinator",
            name="Lead Coordinator",
            role="Coordinates research and authoring",
            tools=["read", "grep", "subagent"],
            mcp_servers=["memory-obsidian-vault"],
            memory_access=[
                AgentMemoryBinding(memory_id="obsidian_vault", access="read_write"),
            ],
            permissions=AgentPermissions(allow_write=False, allow_shell=False),
            budgets=ExecutionBudgets(max_turns=30, context_compaction_threshold_pct=75),
        ),
        subagents=[
            SubagentSpec(
                id="researcher",
                name="Research Analyst",
                role="Read-only vault researcher",
                system_prompt="Search vault notes read-only.",
                tools=["read", "grep"],
                mcp_servers=["memory-obsidian-vault"],
                memory_access=[
                    AgentMemoryBinding(memory_id="obsidian_vault", access="read"),
                ],
                permissions=AgentPermissions(allow_write=False, allow_shell=False),
                max_turns=12,
            ),
            SubagentSpec(
                id="author",
                name="Knowledge Author",
                role="Writes scoped vault notes",
                system_prompt="Write notes inside AgentMemory/Team/.",
                tools=["read", "write", "edit", "grep"],
                mcp_servers=["memory-obsidian-vault"],
                memory_access=[
                    AgentMemoryBinding(memory_id="obsidian_vault", access="read_write"),
                ],
                permissions=AgentPermissions(allow_write=True, allow_shell=False),
                max_turns=15,
            ),
        ],
        hooks=[
            HookSpec(
                id="enforce_orchestrator_delegation",
                event="PreToolUse",
                matcher="Write|Edit|MultiEdit",
                target_agent="lead_coordinator",
                action="block",
                message="Coordinator cannot edit workspace files directly.",
            )
        ],
        mcp_servers=[MCP_PRESETS["memory-obsidian-vault"]],
        memory_stores=[
            MemoryStoreSpec(
                id="obsidian_vault",
                name="Obsidian Vault",
                description="Shared Obsidian knowledge vault",
                backend="mcp",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                mcp_server_id="memory-obsidian-vault",
                mcp_write_scope="AgentMemory/Team",
                flush_on_compact=True,
                flush_on_stop=True,
                auto_generate_skills=True,
            )
        ],
        auto_generate_memory_skills=True,
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            enforcement_mode="dual",
            entry_node="lead_coordinator",
            edges=[
                TopologyEdge(id="e1", source="lead_coordinator", target="researcher", order=1, required=True),
                TopologyEdge(id="e2", source="researcher", target="author", order=2, required=True),
            ],
        ),
    )


def test_obsidian_mcp_catalog_presets():
    presets = get_mcp_presets()
    assert len(MCP_PRESETS) == 13
    assert len(presets) == 13

    vault = MCP_PRESETS["memory-obsidian-vault"]
    assert vault.transport == "stdio"
    assert vault.command == "npx"
    assert vault.args == ["-y", "@bitbonsai/mcpvault@latest", "${OBSIDIAN_VAULT_PATH}"]
    assert vault.env == {"OBSIDIAN_VAULT_PATH": ""}
    assert "MCPVault" in vault.description

    rest = MCP_PRESETS["memory-obsidian-rest"]
    assert rest.transport == "stdio"
    assert rest.command == "uvx"
    assert rest.args == ["mcp-obsidian"]
    assert rest.env == {
        "OBSIDIAN_API_KEY": "",
        "OBSIDIAN_HOST": "127.0.0.1",
        "OBSIDIAN_PORT": "27124",
    }
    assert "mcp-obsidian" in rest.description


def test_mcp_write_scope_schema_validation_and_effective_path():
    for bad in [
        "/abs/folder",
        "~/vault",
        "C:\\Vault\\AgentMemory",
        "../escape",
        "AgentMemory/../escape",
        ".",
        "AgentMemory/bad\x00name",
    ]:
        with pytest.raises(ValidationError):
            MemoryStoreSpec(
                id="obs",
                backend="mcp",
                mcp_server_id="memory-obsidian-vault",
                mcp_write_scope=bad,
            )

    s_norm = MemoryStoreSpec(
        id="obs",
        backend="mcp",
        mcp_server_id="memory-obsidian-vault",
        mcp_write_scope=" AgentMemory\\KnowledgeTeam/ ",
    )
    assert s_norm.mcp_write_scope == "AgentMemory/KnowledgeTeam"
    assert resolve_effective_memory_path(s_norm) is None

    s_empty = MemoryStoreSpec(
        id="obs2",
        backend="mcp",
        mcp_server_id="memory-obsidian-vault",
        mcp_write_scope="   ",
    )
    assert s_empty.mcp_write_scope is None


def test_prompt_compilation_skills_and_antigravity_rules_include_scope_and_obsidian_guidance():
    bp = _build_obsidian_test_blueprint()
    skills, _ = resolve_effective_skills_with_memory(bp)
    by_id = {s.id: s for s in skills}
    assert "recall" in by_id and "remember" in by_id

    # Domain-agnostic + scoped + Obsidian frontmatter/wikilinks guidance
    assert "MCP server `memory-obsidian-vault` (writes scoped to `AgentMemory/Team/`)" in by_id["recall"].instructions
    assert "[[wikilinks]]" in by_id["recall"].instructions
    assert "MCP server `memory-obsidian-vault` (writes scoped to `AgentMemory/Team/`)" in by_id["remember"].instructions
    assert "YAML frontmatter" in by_id["remember"].instructions
    assert "[[wikilinks]]" in by_id["remember"].instructions
    assert "pathless active-file write tools" in by_id["remember"].instructions

    # Claude Code compilation: no @import for MCP store, scope rendered in CLAUDE.md and agent prompts
    cc_res = compile_architecture(bp, "claude_code")
    cc_map = {f.relative_path: f.content for f in cc_res.files}
    assert "<!-- HarnessForge Memory Imports -->" not in cc_map["CLAUDE.md"]
    assert "(writes scoped to `AgentMemory/Team/`)" in cc_map["CLAUDE.md"]
    assert "[[wikilinks]]" in cc_map["CLAUDE.md"]
    assert "MCP server `memory-obsidian-vault` (writes scoped to `AgentMemory/Team/`)" in cc_map[".claude/agents/author.md"]
    assert "pathless active-file write tools" in cc_map[".claude/agents/author.md"]

    # Antigravity compilation: rules/MEMORY.md includes scope & Obsidian guidance
    agy_res = compile_architecture(bp, "antigravity")
    agy_map = {f.relative_path: f.content for f in agy_res.files}
    mem_md = agy_map[".agents/plugins/obs-test-arch/rules/MEMORY.md"]
    assert "MCP server `memory-obsidian-vault` (writes scoped to `AgentMemory/Team/`)" in mem_md
    assert "pathless active-file write tools" in mem_md
    assert "YAML frontmatter" in mem_md
    assert "[[wikilinks]]" in mem_md


def test_tokenized_write_verb_classification():
    write_actions = [
        "patch_content",
        "put_content",
        "edit_note",
        "replace_content",
        "move_note",
        "rename_note",
        "delete_file",
        "patchContent",
        "putContent",
        "obsidian_append_content",
        "obsidian_patch_content",
        "create_entities",
        "add_observations",
    ]
    read_actions = [
        "get_output",
        "compute_stats",
        "read_note",
        "search_notes",
        "list_files",
        "offset",
        "get_recent_updates",
        "obsidian_get_file_contents",
        "obsidian_list_files_in_vault",
        "search_nodes",
    ]
    for act in write_actions:
        assert is_mcp_write_action(act) is True, f"Expected write for {act}"
    for act in read_actions:
        assert is_mcp_write_action(act) is False, f"Expected read for {act}"


def test_claude_hook_runner_fail_closed_mcp_write_scope(tmp_path: Path):
    bp = _build_obsidian_test_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="obs-cc-guard")
    ws = tmp_path / "cc_obs_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)

    topo_cfg = json.loads((ws / ".harness-eval" / "topology_config.json").read_text(encoding="utf-8"))
    assert topo_cfg["agent_memories"]["author"]["mcp_memory_stores"][0]["mcp_write_scope"] == "AgentMemory/Team"

    hook_script = ws / ".harness-eval" / "hook_runner.py"
    state_path = ws / ".harness-eval" / "state.json"
    telemetry_log = ws / ".harness-eval" / "telemetry.jsonl"

    def _run(event: str, payload: dict) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(hook_script), event],
            cwd=str(ws),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    # 1. lead_coordinator has allow_write=False + Write|Edit hook, yet authorized in-scope MCP write is ALLOWED
    assert _run(
        "PreToolUse",
        {
            "tool_name": "mcp__memory-obsidian-vault__edit_note",
            "tool_input": {"path": "AgentMemory/Team/summary.md", "content": "ok"},
        },
    ).returncode == 0

    # 2. Switch to researcher (read-only) -> read allowed, in-scope write BLOCKED
    st = json.loads(state_path.read_text(encoding="utf-8"))
    st["active_agent"] = "researcher"
    state_path.write_text(json.dumps(st), encoding="utf-8")

    assert _run(
        "PreToolUse",
        {"tool_name": "mcp__memory-obsidian-vault__get_recent_updates", "tool_input": {}},
    ).returncode == 0
    assert _run(
        "PreToolUse",
        {"tool_name": "mcp__memory-obsidian-vault__edit_note", "tool_input": {"path": "AgentMemory/Team/note.md"}},
    ).returncode == 2

    # 3. Switch to author (read_write + mcp_write_scope = AgentMemory/Team)
    st["active_agent"] = "author"
    state_path.write_text(json.dumps(st), encoding="utf-8")

    # Allowed in-scope writes (including single leading '/', backslash, case-insensitive, and scoped move_note)
    for ok_tool, ok_args in [
        ("mcp__memory-obsidian-vault__patch_content", {"path": "AgentMemory/Team/adr.md"}),
        ("mcp__memory-obsidian-vault__putContent", {"filepath": "/AgentMemory/Team/spec.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"note_path": "agentmemory\\team\\Sub/note.md"}),
        (
            "mcp__memory-obsidian-vault__move_note",
            {"source": "AgentMemory/Team/old.md", "destination": "AgentMemory/Team/new.md"},
        ),
    ]:
        assert _run("PreToolUse", {"tool_name": ok_tool, "tool_input": ok_args}).returncode == 0
        assert _run("PostToolUse", {"tool_name": ok_tool, "tool_input": ok_args}).returncode == 0

    # Full-vault reads outside mcp_write_scope are ALLOWED
    assert _run(
        "PreToolUse",
        {"tool_name": "mcp__memory-obsidian-vault__read_note", "tool_input": {"path": "CompanyWiki/Handbook.md"}},
    ).returncode == 0

    # Fail-closed blocks: pathless active-file tools, out-of-scope, prefix boundary, traversal, UNC, drive, ~, NUL, partial move
    blocked_cases = [
        ("mcp__memory-obsidian-vault__patch_active_file", {"content": "x"}),
        ("mcp__memory-obsidian-vault__delete_active_file", {}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "DailyNotes/2026.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "AgentMemory/TeamExtra/note.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "AgentMemory/Team/../../Secrets.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "//server/share/AgentMemory/Team/a.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "~/AgentMemory/Team/a.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "C:\\Vault\\AgentMemory\\Team\\a.md"}),
        ("mcp__memory-obsidian-vault__edit_note", {"path": "AgentMemory/Team/bad\x00.md"}),
        (
            "mcp__memory-obsidian-vault__move_note",
            {"source": "AgentMemory/Team/a.md", "destination": "Public/a.md"},
        ),
        (
            "mcp__memory-obsidian-vault__move_note",
            {"source": "Private/a.md", "destination": "AgentMemory/Team/a.md"},
        ),
    ]
    for bad_tool, bad_args in blocked_cases:
        res = _run("PreToolUse", {"tool_name": bad_tool, "tool_input": bad_args})
        assert res.returncode == 2, f"Expected block (rc=2) for {bad_tool} with {bad_args}"

    # PreCompact displays MCP server and write scope
    res_cmp = _run("PreCompact", {})
    assert res_cmp.returncode == 0
    assert "MCP:memory-obsidian-vault (AgentMemory/Team/)" in res_cmp.stdout

    events = [json.loads(line) for line in telemetry_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    post_writes = [e for e in events if e.get("event_type") == "PostToolUse" and e.get("metadata", {}).get("memory_write")]
    assert any(e["metadata"].get("memory_path") == "AgentMemory/Team/adr.md" for e in post_writes)
    scoped_blocks = [
        e
        for e in events
        if e.get("event_type") == "TopologyViolation"
        and e.get("metadata", {}).get("memory_write_blocked")
        and e.get("metadata", {}).get("mcp_write_scope") == "AgentMemory/Team"
    ]
    assert len(scoped_blocks) == len(blocked_cases)


def test_antigravity_call_mcp_tool_fail_closed_scope_dict_and_json_args(tmp_path: Path):
    bp = _build_obsidian_test_blueprint(arch_id="agy-obs-arch")
    comp = compile_architecture(bp, "antigravity", run_id="agy-obs-run")
    ws = tmp_path / "agy_obs_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    plugin_dir = ws / ".agents" / "plugins" / "agy-obs-arch"
    hook = plugin_dir / ".harness-eval" / "hook_runner.py"

    def _run_agy(event: str, payload: dict) -> dict:
        proc = subprocess.run(
            [sys.executable, str(hook), event],
            cwd=str(plugin_dir),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip())

    _run_agy("SessionStart", {"conversationId": "conv-root"})
    _run_agy(
        "PreToolUse",
        {"conversationId": "conv-root", "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "author"}}},
    )
    _run_agy("SessionStart", {"conversationId": "conv-author"})

    # 1. Dict Arguments in-scope -> allow
    out_ok_dict = _run_agy(
        "PreToolUse",
        {
            "conversationId": "conv-author",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "agy-obs-arch_memory-obsidian-vault",
                    "ToolName": "obsidian_patch_content",
                    "Arguments": {"filepath": "AgentMemory/Team/note.md", "content": "updated"},
                },
            },
        },
    )
    assert out_ok_dict["decision"] == "allow"

    # 2. JSON-string Arguments in-scope -> allow + PostToolUse tags memory_path
    out_ok_str = _run_agy(
        "PreToolUse",
        {
            "conversationId": "conv-author",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-obsidian-vault",
                    "ToolName": "patchContent",
                    "Arguments": json.dumps({"notePath": "/AgentMemory/Team/str-note.md"}),
                },
            },
        },
    )
    assert out_ok_str["decision"] == "allow"
    _run_agy(
        "PostToolUse",
        {
            "conversationId": "conv-author",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-obsidian-vault",
                    "ToolName": "patchContent",
                    "Arguments": json.dumps({"notePath": "/AgentMemory/Team/str-note.md"}),
                },
            },
        },
    )

    # 3. Pathless active-file write -> deny
    out_active = _run_agy(
        "PreToolUse",
        {
            "conversationId": "conv-author",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-obsidian-vault",
                    "ToolName": "patch_active_file",
                    "Arguments": {},
                },
            },
        },
    )
    assert out_active["decision"] == "deny"

    # 4. Out-of-scope / traversal via JSON string Arguments -> deny
    out_trav = _run_agy(
        "PreToolUse",
        {
            "conversationId": "conv-author",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "memory-obsidian-vault",
                    "ToolName": "obsidian_append_content",
                    "Arguments": json.dumps({"path": "AgentMemory/Team/../Other/leak.md"}),
                },
            },
        },
    )
    assert out_trav["decision"] == "deny"

    events = [
        json.loads(line)
        for line in (ws / ".harness-eval" / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        e.get("event_type") == "PostToolUse"
        and e.get("metadata", {}).get("memory_write") is True
        and e.get("metadata", {}).get("memory_path") == "/AgentMemory/Team/str-note.md"
        for e in events
    )


def test_opencode_ts_plugin_generation_and_trajectory_opencode_counting():
    bp = _build_obsidian_test_blueprint()
    oc_res = compile_architecture(bp, "opencode", run_id="oc-obs-run")
    oc_map = {f.relative_path: f.content for f in oc_res.files}
    ts = oc_map[".opencode/plugin/harness_eval_telemetry.ts"]

    for expected in (
        "MCP_MEMORY_BY_AGENT",
        "SHARED_MCP_MEMORY_STORES",
        '"mcp_write_scope": "AgentMemory/Team"',
        '"mcp_server_id": "memory-obsidian-vault"',
        "isMcpWriteAction",
        "extractMcpTargetPaths",
        "isPathWithinScope",
        "memory_write_blocked: true",
        "memory_path: targets[0]",
    ):
        assert expected in ts

    # Trajectory fallback inference across Claude, Antigravity, and OpenCode tool-name conventions
    events = [
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:00Z", event_type="PostToolUse", agent_id="author", tool_name="memory-obsidian-vault_patch_content", tool_input={"path": "AgentMemory/Team/a.md"}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:01Z", event_type="PostToolUse", agent_id="author", tool_name="memory-obsidian-vault:putContent", tool_input={"path": "AgentMemory/Team/b.md"}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:02Z", event_type="PostToolUse", agent_id="author", tool_name="memory-obsidian-vault-move_note", tool_input={"source": "AgentMemory/Team/b.md", "destination": "AgentMemory/Team/c.md"}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:03Z", event_type="PostToolUse", agent_id="researcher", tool_name="memory-obsidian-vault_get_recent_updates", tool_input={}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:04Z", event_type="PostToolUse", agent_id="researcher", tool_name="memory-obsidian-vault_read_note", tool_input={"path": "Notes/ref.md"}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:05Z", event_type="PostToolUse", agent_id="researcher", tool_name="memory-obsidian-vault_get_output", tool_input={}),
        TelemetryEvent(run_id="r1", timestamp="2026-12-08T10:00:06Z", event_type="PostToolUse", agent_id="researcher", tool_name="memory-obsidian-vault_compute_stats", tool_input={}),
    ]
    traj = analyze_trajectory_and_topology(bp, events)
    assert traj.memory_writes_count == 3
    assert traj.memory_reads_count == 4


def test_directory_importer_obsidian_heuristics_and_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)

    # 1. Heuristic detection for MCPVault and mcp-obsidian in handcrafted Claude Code dir
    hc = tmp_path / "hc_obsidian"
    (hc / ".claude" / "agents").mkdir(parents=True)
    (hc / "CLAUDE.md").write_text("# Knowledge Workspace\nUse Obsidian.\n", encoding="utf-8")
    (hc / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notes-vault": {
                        "command": "npx",
                        "args": ["-y", "@bitbonsai/mcpvault@latest", "/vault"],
                    },
                    "live-rest": {
                        "command": "uvx",
                        "args": ["mcp-obsidian"],
                        "env": {"OBSIDIAN_API_KEY": ""},
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    prev = preview_import_directory(str(hc), harness="claude_code")
    mcp_mem_by_srv = {m.mcp_server_id: m for m in prev.blueprint.memory_stores if m.backend == "mcp"}
    assert "notes-vault" in mcp_mem_by_srv
    assert "live-rest" in mcp_mem_by_srv
    for store in mcp_mem_by_srv.values():
        assert store.kind == "semantic"
        assert store.lifetime == "persistent"
        assert store.format == "markdown"

    # 2. Lossless topology_config.json roundtrip preserves mcp_write_scope across all 3 harnesses
    bp = _build_obsidian_test_blueprint()
    for harness in ("claude_code", "antigravity", "opencode"):
        ws = tmp_path / f"obs_rt_{harness}"
        comp = compile_architecture(bp, harness)
        deploy_compiled_files(comp, ws, preserve_existing_memory=False)
        rt = preview_import_directory(str(ws))
        assert rt.diagnostics.used_topology_config is True
        obs_store = next(m for m in rt.blueprint.memory_stores if m.id == "obsidian_vault")
        assert obs_store.mcp_write_scope == "AgentMemory/Team"
        assert obs_store.mcp_server_id == "memory-obsidian-vault"


def test_mcp_upsert_blueprint_memory_with_write_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)

    res_build = json.loads(
        describe_and_build_system(
            description="Knowledge research system",
            system_id="obs-mcp-crud",
            system_name="Obsidian MCP CRUD",
            target_harness="antigravity",
            topology_pattern="generator-verifier-loop",
            save=True,
        )
    )
    assert res_build["status"] == "success"

    res_bad = json.loads(
        upsert_blueprint_memory(
            blueprint_id="obs-mcp-crud",
            memory_id="bad_obs",
            backend="mcp",
            mcp_server_id="memory-obsidian-vault",
            mcp_write_scope="../escape",
        )
    )
    assert res_bad["status"] == "error"

    res_ok = json.loads(
        upsert_blueprint_memory(
            blueprint_id="obs-mcp-crud",
            memory_id="obsidian_vault",
            backend="mcp",
            kind="semantic",
            lifetime="persistent",
            mcp_server_id="memory-obsidian-vault",
            mcp_write_scope="AgentMemory/Research/",
            flush_on_compact=True,
            flush_on_stop=True,
            auto_generate_skills=True,
        )
    )
    assert res_ok["status"] == "success"
    assert res_ok["mcp_write_scope"] == "AgentMemory/Research"
    reloaded = get_blueprint("obs-mcp-crud")[0]
    assert reloaded.memory_stores[0].mcp_write_scope == "AgentMemory/Research"


def test_showcase_obsidian_blueprints_load_and_compile_all_harnesses():
    bps = {bp.metadata.id: bp for bp in list_blueprints()}
    assert "obsidian-knowledge-team" in bps
    assert "obsidian-memory-sdlc" in bps

    kt_bp, kt_yaml, _ = get_blueprint("obsidian-knowledge-team")
    assert kt_bp.orchestrator.id == "lead_coordinator"
    assert kt_bp.orchestrator.permissions.allow_shell is False
    assert all(sa.permissions.allow_shell is False for sa in kt_bp.subagents)
    kt_obs = next(m for m in kt_bp.memory_stores if m.id == "obsidian_vault")
    assert kt_bp.mcp_servers == []
    assert kt_obs.mcp_server is not None
    assert kt_obs.mcp_server.id == "memory-obsidian-vault"
    assert kt_obs.mcp_server_id == "memory-obsidian-vault"
    assert kt_obs.mcp_write_scope == "AgentMemory/KnowledgeTeam"
    assert any(
        f.source_memory_id == "session_notes" and f.target_memory_id == "obsidian_vault"
        for f in kt_bp.memory_flows
    )
    assert yaml_to_blueprint(kt_yaml).metadata.id == "obsidian-knowledge-team"

    sdlc_bp, sdlc_yaml, _ = get_blueprint("obsidian-memory-sdlc")
    assert sdlc_bp.orchestrator.id == "root_orchestrator"
    sdlc_obs = next(m for m in sdlc_bp.memory_stores if m.id == "obsidian_vault")
    assert sdlc_obs.mcp_server is not None
    assert sdlc_obs.mcp_server.id == "memory-obsidian-vault"
    assert sdlc_obs.mcp_server_id == "memory-obsidian-vault"
    assert sdlc_obs.mcp_write_scope == "AgentMemory/SDLC"
    assert {m.id for m in sdlc_bp.mcp_servers} == {"code-graph"}
    assert any(
        f.source_memory_id == "session_notes" and f.target_memory_id == "obsidian_vault"
        for f in sdlc_bp.memory_flows
    )
    assert yaml_to_blueprint(sdlc_yaml).metadata.id == "obsidian-memory-sdlc"

    for bp in (kt_bp, sdlc_bp):
        # Verify round-trip YAML serialization cleanly validates
        reparsed = yaml_to_blueprint(blueprint_to_yaml(bp))
        assert reparsed.metadata.id == bp.metadata.id
        for harness in ("claude_code", "antigravity", "opencode"):
            comp = compile_architecture(bp, harness)
            paths = {f.relative_path for f in comp.files}
            assert ".harness-eval/hook_runner.py" in paths
            assert ".harness-eval/topology_config.json" in paths
