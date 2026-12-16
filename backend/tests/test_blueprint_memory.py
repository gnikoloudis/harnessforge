"""Comprehensive test suite for first-class Blueprint Memory (Pass A)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from app.cli import app as cli_app
from app.compilers import (
    _cleanup_path,
    _resolve_safe_workspace_memory_path,
    compile_architecture,
    deploy_compiled_files,
)
from app.compilers.base import AUTO_MEMORY_SKILL_MARKER, resolve_effective_skills_with_memory
from app.db.database import append_telemetry_event, init_db, save_run, utc_now_iso
from app.db.storage import blueprint_to_yaml, get_blueprint, save_blueprint, save_task, yaml_to_blueprint
from app.evaluator.advisor import generate_advisor_suggestion
from app.evaluator.deterministic import run_deterministic_verifiers
from app.evaluator.judge import _build_judge_prompt
from app.evaluator.trajectory import analyze_trajectory_and_topology
from app.importers import preview_import_directory
from app.main import app as fastapi_app
from app.mcp.catalog import MCP_PRESETS
from app.mcp.server import (
    _collect_blueprint_warnings,
    compile_and_deploy_system,
    describe_and_build_system,
    inspect_blueprint,
    remove_blueprint_memory,
    update_blueprint,
    upsert_blueprint_memory,
)
from app.runner.executor import _run_architecture_simulation
from app.runner.sandbox import create_isolated_sandbox, extract_sandbox_git_diff
from app.schemas.blueprint import (
    MEMORY_PRELOAD_MAX_SEED_BYTES,
    TOPOLOGY_CONFIG_MAX_SEED_BYTES,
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
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    should_preload_memory_store,
)
from app.schemas.evaluation import RunRecordSchema, TelemetryEvent
from app.schemas.task import TaskSpec, VerificationCheck


def _build_memory_blueprint() -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id="mem-test-arch",
            name="Memory Test Architecture",
            version="1.0.0",
            description="Test blueprint for memory subsystems",
        ),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            name="Orchestrator",
            role="Coordinator",
            tools=["read", "grep", "subagent"],
            mcp_servers=["memory-kg"],
            memory_access=[
                AgentMemoryBinding(memory_id="project_memory", access="read_write", instructions="Recall and summarize."),
                AgentMemoryBinding(memory_id="kg_store", access="read_write"),
            ],
            native_memory_scope="project",
            permissions=AgentPermissions(allow_write=False, allow_shell=False),
            budgets=ExecutionBudgets(max_turns=30, context_compaction_threshold_pct=72),
        ),
        subagents=[
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements changes",
                system_prompt="Write code cleanly.",
                mcp_servers=["memory-kg"],
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read_write"),
                    AgentMemoryBinding(memory_id="kg_store", access="read_write"),
                ],
                private_memory=[
                    MemoryStoreSpec(
                        id="coder_notes",
                        backend="file",
                        kind="procedural",
                        lifetime="persistent",
                        format="json",
                        flush_on_compact=True,
                    )
                ],
                native_memory_scope="project",
                permissions=AgentPermissions(allow_write=True, allow_shell=True),
                max_turns=15,
            ),
            SubagentSpec(
                id="verifier",
                name="Verifier",
                role="Verifies tests and git diff",
                system_prompt="Run pytest and check diff.",
                tools=["read", "grep", "bash"],
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read"),
                    AgentMemoryBinding(memory_id="kg_store", access="read"),
                ],
                private_memory=[
                    MemoryStoreSpec(
                        id="verifier_log",
                        backend="file",
                        kind="episodic",
                        lifetime="session",
                        format="markdown",
                    )
                ],
                native_memory_scope="local",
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
                message="Orchestrator cannot write regular source code files directly.",
            )
        ],
        mcp_servers=[MCP_PRESETS["memory-kg"]],
        memory_stores=[
            MemoryStoreSpec(
                id="project_memory",
                name="Shared Project Memory",
                description="Architectural invariants",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                track_in_git=False,
                auto_memory_enabled=True,
                flush_on_compact=True,
                flush_on_stop=True,
            ),
            MemoryStoreSpec(
                id="external_notes",
                name="Untracked Notes",
                backend="file",
                kind="working",
                lifetime="persistent",
                path="docs/scratch_memory.md",
                track_in_git=False,
            ),
            MemoryStoreSpec(
                id="tracked_adr",
                name="Tracked ADR Log",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path="docs/ADR_MEMORY.md",
                track_in_git=True,
            ),
            MemoryStoreSpec(
                id="kg_store",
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
                TopologyEdge(id="e1", source="root_orchestrator", target="coder", order=1, required=True),
                TopologyEdge(id="e2", source="coder", target="verifier", order=2, required=True),
            ],
        ),
    )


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


# =============================================================================
# 1A. Schema, Path Safety & Serialization Tests
# =============================================================================


def test_memory_schema_path_validation_and_dedup():
    # Reject unsafe paths
    for bad_path in ["/etc/passwd", "C:\\Windows\\system32\\mem.md", "~/secret.md", "../../escape.md", "sub/../escape.md", "."]:
        with pytest.raises(ValidationError):
            MemoryStoreSpec(id="bad", path=bad_path)

    # Reject invalid IDs
    with pytest.raises(ValidationError):
        MemoryStoreSpec(id="../bad")

    # Normalize backslashes & empty string -> None
    s_norm = MemoryStoreSpec(id="ok_store", path=" docs\\mem.md ")
    assert s_norm.path == "docs/mem.md"
    assert s_norm.name == "ok_store"

    s_empty = MemoryStoreSpec(id="empty_path", path="   ")
    assert s_empty.path is None
    assert resolve_effective_memory_path(s_empty) == ".harness-eval/memory/empty_path.md"
    assert resolve_effective_memory_path(s_empty, owner_agent_id="coder") == ".harness-eval/memory/coder/empty_path.md"

    # Last-wins binding dedup + first-wins private memory dedup + implicit binding
    bp = _build_memory_blueprint()
    sub = SubagentSpec(
        id="tester",
        name="Tester",
        system_prompt="Test.",
        memory_access=[
            AgentMemoryBinding(memory_id="project_memory", access="read_write"),
            AgentMemoryBinding(memory_id="project_memory", access="read", instructions="Read only final"),
        ],
        private_memory=[
            MemoryStoreSpec(id="scratch", description="first", format="json"),
            MemoryStoreSpec(id="scratch", description="second", format="markdown"),
        ],
    )
    assert len(sub.memory_access) == 1
    assert sub.memory_access[0].access == "read"
    assert len(sub.private_memory) == 1
    assert sub.private_memory[0].description == "first"

    bp.subagents.append(sub)
    resolved = effective_memory_bindings_for_agent(bp, "tester")
    by_id = {b.store.id: b for b in resolved}
    assert by_id["project_memory"].access == "read"
    assert by_id["project_memory"].is_private is False
    assert by_id["scratch"].access == "read_write"
    assert by_id["scratch"].is_private is True
    assert by_id["scratch"].resolved_path == ".harness-eval/memory/tester/scratch.json"

    # Duplicate shared store IDs rejected
    with pytest.raises(ValidationError):
        AgentArchitecture(
            metadata=BlueprintMetadata(id="dup-mem", name="Dup"),
            memory_stores=[MemoryStoreSpec(id="dup"), MemoryStoreSpec(id="dup")],
        )


def test_blueprint_yaml_backward_compatibility():
    plain_bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="plain-bp", name="Plain BP"),
        orchestrator=OrchestratorSpec(id="root_orchestrator"),
        subagents=[SubagentSpec(id="coder", name="Coder", system_prompt="Code.")],
    )
    raw_yaml = blueprint_to_yaml(plain_bp)
    assert "memory_stores:" not in raw_yaml
    assert "auto_generate_memory_skills:" not in raw_yaml
    assert "memory_access:" not in raw_yaml
    assert "private_memory:" not in raw_yaml
    assert "native_memory_scope:" not in raw_yaml

    comp_claude = compile_architecture(plain_bp, "claude_code")
    fmap = {f.relative_path: f.content for f in comp_claude.files}
    assert "## 6c. Memory Architecture" not in fmap["CLAUDE.md"]
    assert "<!-- HarnessForge Memory Imports -->" not in fmap["CLAUDE.md"]
    assert "memory:" not in fmap[".claude/agents/coder.md"]
    settings_json = json.loads(fmap[".claude/settings.local.json"])
    assert "autoMemoryEnabled" not in settings_json
    assert "SessionStart" not in settings_json["hooks"]
    assert "PreCompact" not in settings_json["hooks"]

    comp_agy = compile_architecture(plain_bp, "antigravity")
    assert not any(f.relative_path.endswith("rules/MEMORY.md") for f in comp_agy.files)

    comp_oc = compile_architecture(plain_bp, "opencode")
    oc_cfg = json.loads({f.relative_path: f.content for f in comp_oc.files}["opencode.json"])
    assert oc_cfg["instructions"] == ["AGENTS.md"]


# =============================================================================
# 1B. Auto-Memory Skills, Compilers, Deploy & Sandbox Diff Exclusions
# =============================================================================


def test_auto_memory_skills_least_privilege_and_user_override():
    bp = _build_memory_blueprint()
    skills, edges = resolve_effective_skills_with_memory(bp)
    # Original blueprint is not mutated
    assert bp.skills == []
    skill_ids = {s.id for s in skills}
    assert {"recall", "remember"} <= skill_ids
    for s in skills:
        assert AUTO_MEMORY_SKILL_MARKER in s.instructions

    edge_pairs = {(e.source, e.target) for e in edges}
    assert ("root_orchestrator", "recall") in edge_pairs
    assert ("root_orchestrator", "remember") in edge_pairs
    assert ("coder", "recall") in edge_pairs
    assert ("coder", "remember") in edge_pairs
    # verifier has private verifier_log (read_write), so let's also verify strict read-only agent without private stores!
    bp_strict = AgentArchitecture(
        metadata=BlueprintMetadata(id="strict-ro", name="Strict RO"),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            memory_access=[AgentMemoryBinding(memory_id="shared_mem", access="read_write")],
        ),
        subagents=[
            SubagentSpec(
                id="reader_only",
                name="Reader Only",
                system_prompt="Read only.",
                memory_access=[AgentMemoryBinding(memory_id="shared_mem", access="read")],
            )
        ],
        memory_stores=[MemoryStoreSpec(id="shared_mem", auto_generate_skills=True)],
        auto_generate_memory_skills=False,
    )
    _, strict_edges = resolve_effective_skills_with_memory(bp_strict)
    strict_pairs = {(e.source, e.target) for e in strict_edges}
    assert ("root_orchestrator", "recall") in strict_pairs
    assert ("root_orchestrator", "remember") in strict_pairs
    assert ("reader_only", "recall") in strict_pairs
    assert ("reader_only", "remember") not in strict_pairs

    # User-defined recall skill is never overwritten
    from app.schemas.blueprint import SkillSpec

    bp_strict.skills.append(SkillSpec(id="recall", name="Custom Recall", description="User custom", instructions="My custom body"))
    skills_custom, _ = resolve_effective_skills_with_memory(bp_strict)
    recalls = [s for s in skills_custom if s.id == "recall"]
    assert len(recalls) == 1
    assert recalls[0].instructions == "My custom body"


def test_compilers_claude_antigravity_opencode_emit_memory_artifacts(tmp_path: Path):
    bp = _build_memory_blueprint()

    # 1. Claude Code
    cc_res = compile_architecture(bp, "claude_code")
    cc_map = {f.relative_path: f.content for f in cc_res.files}
    assert "Context Compaction Threshold**: `72%`" in cc_map["CLAUDE.md"]
    assert "## 6c. Memory Architecture" in cc_map["CLAUDE.md"]
    assert "<!-- HarnessForge Memory Imports -->" in cc_map["CLAUDE.md"]
    assert "@.harness-eval/memory/project_memory.md" in cc_map["CLAUDE.md"]
    assert "@docs/ADR_MEMORY.md" in cc_map["CLAUDE.md"]
    assert "@docs/scratch_memory.md" not in cc_map["CLAUDE.md"]
    assert "memory: project" in cc_map[".claude/agents/coder.md"]
    assert "## Memory Access" in cc_map[".claude/agents/coder.md"]
    assert "memory: local" in cc_map[".claude/agents/verifier.md"]
    assert ".claude/skills/recall/SKILL.md" in cc_map
    assert ".claude/skills/remember/SKILL.md" in cc_map
    cc_settings = json.loads(cc_map[".claude/settings.local.json"])
    assert cc_settings["autoMemoryEnabled"] is True
    assert "SessionStart" in cc_settings["hooks"]
    assert "PreCompact" in cc_settings["hooks"]

    # 2. Antigravity (seed files NOT duplicated inside plugin folder)
    agy_res = compile_architecture(bp, "antigravity")
    agy_paths = [f.relative_path for f in agy_res.files]
    agy_map = {f.relative_path: f.content for f in agy_res.files}
    assert ".agents/plugins/mem-test-arch/rules/MEMORY.md" in agy_map
    assert ".agents/plugins/mem-test-arch/skills/recall/SKILL.md" in agy_map
    assert ".harness-eval/memory/project_memory.md" in agy_map
    assert ".harness-eval/memory/coder/coder_notes.json" in agy_map
    assert not any(
        p.startswith(".agents/plugins/mem-test-arch/.harness-eval/memory/") or p.startswith(".agents/plugins/mem-test-arch/docs/")
        for p in agy_paths
    )
    assert agy_paths.count("docs/scratch_memory.md") == 1

    # 3. OpenCode V1
    oc_res = compile_architecture(bp, "opencode")
    oc_map = {f.relative_path: f.content for f in oc_res.files}
    oc_cfg = json.loads(oc_map["opencode.json"])
    assert oc_cfg["instructions"] == [
        "AGENTS.md",
        ".harness-eval/memory/project_memory.md",
        "docs/ADR_MEMORY.md",
    ]
    assert "docs/scratch_memory.md" not in oc_cfg["instructions"]
    ts_plugin = oc_map[".opencode/plugin/harness_eval_telemetry.ts"]
    for ident in (
        "READONLY_MEMORY_BY_AGENT",
        "WRITABLE_MEMORY_BY_AGENT",
        "ALL_MEMORY_PATHS",
        "COMPACTION_FLUSH_STORES",
        "CONTEXT_COMPACTION_PCT",
        "export const HarnessForgeEvalPlugin",
        '"tool.execute.before"',
        '"tool.execute.after"',
        '"experimental.session.compacting"',
        '"session.idle"',
        "output.context.push",
        "runHookRunner",
    ):
        assert ident in ts_plugin
    assert "ctx.session.hook(" not in ts_plugin

    # 3b. OpenCode V2
    oc2_res = compile_architecture(bp, "opencode_v2")
    oc2_map = {f.relative_path: f.content for f in oc2_res.files}
    oc2_cfg = json.loads(oc2_map["opencode.json"])
    assert oc2_cfg["instructions"] == oc_cfg["instructions"]
    ts2_plugin = oc2_map[".opencode/plugins/harness_eval_telemetry.ts"]
    for ident in (
        "READONLY_MEMORY_BY_AGENT",
        "WRITABLE_MEMORY_BY_AGENT",
        "ALL_MEMORY_PATHS",
        "COMPACTION_FLUSH_STORES",
        "CONTEXT_COMPACTION_PCT",
        "export default {",
        'id: "harness-eval-telemetry"',
        "async setup(",
        'ctx.tool.hook("execute.before"',
        'ctx.tool.hook("execute.after"',
        'ctx.session.hook("compaction"',
        "experimental.stopping",
        "session.execution.succeeded",
        '{ type: "text", text: ctxText }',
        "runHookRunner",
    ):
        assert ident in ts2_plugin
    assert "experimental.idle" not in ts2_plugin

    # 4. deploy_compiled_files preserve_existing_memory behavior & return summary
    ws = tmp_path / "deploy_ws"
    summary_init = deploy_compiled_files(cc_res, ws, preserve_existing_memory=True)
    assert summary_init["preserved_memory_files"] == []
    assert summary_init["purged_memory_files"] == []
    assert ".harness-eval/memory/project_memory.md" in summary_init["files_written"]
    pm_file = ws / ".harness-eval/memory/project_memory.md"
    ver_file = ws / ".harness-eval/memory/verifier/verifier_log.md"
    pm_file.write_text("# User Accumulated Memory\n- Kept across redeploy\n", encoding="utf-8")
    ver_file.write_text("# Session-only modified\n", encoding="utf-8")

    # Persistent preserved, session overwritten
    summary_preserve = deploy_compiled_files(cc_res, ws, preserve_existing_memory=True)
    assert "Kept across redeploy" in pm_file.read_text(encoding="utf-8")
    assert "Session-only modified" not in ver_file.read_text(encoding="utf-8")
    assert ".harness-eval/memory/project_memory.md" in summary_preserve["preserved_memory_files"]
    assert "docs/scratch_memory.md" in summary_preserve["preserved_memory_files"]
    assert ".harness-eval/memory/coder/coder_notes.json" in summary_preserve["preserved_memory_files"]
    assert ".harness-eval/memory/project_memory.md" not in summary_preserve["files_written"]
    assert ".harness-eval/memory/verifier/verifier_log.md" in summary_preserve["files_written"]
    assert summary_preserve["purged_memory_files"] == []

    # preserve_existing_memory=False purges and overwrites persistent too
    summary_purge = deploy_compiled_files(cc_res, ws, preserve_existing_memory=False)
    assert "Kept across redeploy" not in pm_file.read_text(encoding="utf-8")
    assert summary_purge["preserved_memory_files"] == []
    assert ".harness-eval/memory/project_memory.md" in summary_purge["purged_memory_files"]
    assert ".harness-eval/memory/verifier/verifier_log.md" in summary_purge["purged_memory_files"]
    assert "docs/scratch_memory.md" in summary_purge["purged_memory_files"]
    assert ".harness-eval/memory/project_memory.md" in summary_purge["files_written"]


def test_sandbox_git_diff_excludes_untracked_memory_and_keeps_tracked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)
    src_repo = tmp_path / "sample_repo"
    src_repo.mkdir()
    (src_repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    bp = _build_memory_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="sbx-mem-run")
    assert "docs/scratch_memory.md" in comp.memory_excludes
    assert "docs/ADR_MEMORY.md" not in comp.memory_excludes
    assert ".harness-eval/memory/project_memory.md" not in comp.memory_excludes

    sandbox_dir = create_isolated_sandbox("sbx-mem-run", str(src_repo), comp)
    assert (sandbox_dir / ".harness-eval/memory/project_memory.md").exists()
    assert (sandbox_dir / "docs/scratch_memory.md").exists()

    # Mutate task file, untracked memory file, AND tracked ADR memory file
    (sandbox_dir / "app.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    (sandbox_dir / "docs/scratch_memory.md").write_text("# modified untracked scratch\n", encoding="utf-8")
    (sandbox_dir / "docs/ADR_MEMORY.md").write_text("# tracked ADR entry\n", encoding="utf-8")

    diff_text, changed_files = extract_sandbox_git_diff(sandbox_dir)
    assert "app.py" in changed_files
    assert "docs/ADR_MEMORY.md" in changed_files
    assert "docs/scratch_memory.md" not in changed_files
    assert ".harness-eval/memory/project_memory.md" not in changed_files
    assert "modified untracked scratch" not in diff_text
    assert "tracked ADR entry" in diff_text


# =============================================================================
# 1B Runtime Hook Runner Enforcement & Telemetry Tests
# =============================================================================


def test_hook_runner_memory_guardrails_and_telemetry(tmp_path: Path):
    bp = _build_memory_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="hook-mem-run")
    ws = tmp_path / "hook_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    hook_script = ws / ".harness-eval" / "hook_runner.py"
    state_path = ws / ".harness-eval" / "state.json"
    telemetry_log = ws / ".harness-eval" / "telemetry.jsonl"

    def _run_hook(event: str, payload: dict) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(hook_script), event],
            cwd=str(ws),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    # 1. SessionStart emits recall context
    res_start = _run_hook("SessionStart", {})
    assert res_start.returncode == 0
    out_start = json.loads(res_start.stdout.strip())
    assert "Recall" in out_start["hookSpecificOutput"]["additionalContext"]

    # 2. root_orchestrator (allow_write=False + Write|Edit hook) CAN write authorized project_memory.md!
    res_orch_mem = _run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": ".harness-eval/memory/project_memory.md"}})
    assert res_orch_mem.returncode == 0
    res_orch_mem_post = _run_hook("PostToolUse", {"tool_name": "Write", "tool_input": {"file_path": ".harness-eval/memory/project_memory.md"}})
    assert res_orch_mem_post.returncode == 0

    # 3. root_orchestrator is STILL BLOCKED writing regular source code file foo.py!
    res_orch_foo = _run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": "foo.py"}})
    assert res_orch_foo.returncode == 2

    # 4. verifier has read-only access to project_memory.md -> BLOCKED + metadata.memory_write_blocked=True
    state_obj = json.loads(state_path.read_text(encoding="utf-8"))
    state_obj["active_agent"] = "verifier"
    state_path.write_text(json.dumps(state_obj), encoding="utf-8")

    res_ver_block = _run_hook("PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": ".harness-eval/memory/project_memory.md"}})
    assert res_ver_block.returncode == 2

    # verifier CAN read project_memory.md and PostToolUse tags memory_read=True
    res_ver_read = _run_hook("PostToolUse", {"tool_name": "Read", "tool_input": {"file_path": ".harness-eval/memory/project_memory.md"}})
    assert res_ver_read.returncode == 0

    # verifier CAN write its private verifier_log even though verifier.permissions.allow_write=False!
    res_ver_priv = _run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": ".harness-eval/memory/verifier/verifier_log.md"}})
    assert res_ver_priv.returncode == 0

    # MCP memory read-only blocking vs read tagging
    res_mcp_block = _run_hook("PreToolUse", {"tool_name": "mcp__memory-kg__create_entities", "tool_input": {"entities": []}})
    assert res_mcp_block.returncode == 2
    res_mcp_read = _run_hook("PostToolUse", {"tool_name": "mcp__memory-kg__search_nodes", "tool_input": {"query": "auth"}})
    assert res_mcp_read.returncode == 0

    # 5. PreCompact emits threshold and flush guidance
    res_compact = _run_hook("PreCompact", {})
    assert res_compact.returncode == 0
    assert "72%" in res_compact.stdout

    events = [json.loads(line) for line in telemetry_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    blocked_evs = [e for e in events if e.get("event_type") == "TopologyViolation" and e.get("metadata", {}).get("memory_write_blocked")]
    assert len(blocked_evs) == 2
    assert any(e.get("metadata", {}).get("memory_write") for e in events)
    assert any(e.get("metadata", {}).get("memory_read") and e.get("metadata", {}).get("memory_store_id") == "project_memory" for e in events)
    assert any(e.get("metadata", {}).get("memory_read") and e.get("metadata", {}).get("memory_store_id") == "kg_store" for e in events)
    assert any(e.get("event_type") == "PreCompact" and "72%" in (e.get("message") or "") for e in events)


# =============================================================================
# 1C. Catalog, Importer Roundtrip & Heuristics, MCP CRUD Tools
# =============================================================================


def test_mcp_memory_presets_and_roundtrip_imports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)
    for preset_id in ("memory-kg", "memory-sqlite", "memory-mem0"):
        assert preset_id in MCP_PRESETS

    bp = _build_memory_blueprint()

    # Roundtrip all 3 harnesses (lossless topology_config.json + auto-skill stripping)
    for harness in ("claude_code", "antigravity", "opencode"):
        ws = tmp_path / f"rt_{harness}"
        comp = compile_architecture(bp, harness)
        deploy_compiled_files(comp, ws, preserve_existing_memory=False)
        prev = preview_import_directory(str(ws))
        imp = prev.blueprint

        assert prev.diagnostics.used_topology_config is True
        assert imp.auto_generate_memory_skills is True
        assert imp.orchestrator.budgets.context_compaction_threshold_pct == 72
        assert {m.id for m in imp.memory_stores} == {"project_memory", "external_notes", "tracked_adr", "kg_store"}
        assert "recall" not in {s.id for s in imp.skills}
        assert "remember" not in {s.id for s in imp.skills}
        assert "recall" not in {c.id for c in imp.commands}
        coder_imp = next(sa for sa in imp.subagents if sa.id == "coder")
        assert [pm.id for pm in coder_imp.private_memory] == ["coder_notes"]
        assert coder_imp.native_memory_scope == "project"
        for mem in imp.memory_stores:
            assert f"memory:{mem.id}" in imp.visual_layout.nodes

    # Heuristic Claude Code directory import (hand-crafted, NO topology_config.json)
    hc_claude = tmp_path / "handcrafted_claude"
    (hc_claude / ".claude" / "agents").mkdir(parents=True)
    (hc_claude / "CLAUDE.md").write_text("# Custom Repo\nAlways run pytest.\n@MEMORY.md\n", encoding="utf-8")
    (hc_claude / "MEMORY.md").write_text("# Learned Facts\n- Use UTC.\n", encoding="utf-8")
    (hc_claude / "CLAUDE.local.md").write_text("# Local overrides\n", encoding="utf-8")
    (hc_claude / ".claude" / "settings.local.json").write_text(
        json.dumps({"autoMemoryEnabled": True, "permissions": {"allow": ["Read", "Write"]}}),
        encoding="utf-8",
    )
    (hc_claude / ".claude" / "agents" / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviewer\nmemory: user\ntools: Read\n---\n\nReview carefully.\n",
        encoding="utf-8",
    )
    prev_cc = preview_import_directory(str(hc_claude), harness="claude_code")
    assert prev_cc.diagnostics.used_topology_config is False
    imp_paths = {m.path for m in prev_cc.blueprint.memory_stores}
    assert "MEMORY.md" in imp_paths
    assert "CLAUDE.local.md" in imp_paths
    rev_sa = next(sa for sa in prev_cc.blueprint.subagents if sa.id == "reviewer")
    assert rev_sa.native_memory_scope == "user"

    # Heuristic OpenCode instruction memory import
    hc_oc = tmp_path / "handcrafted_opencode"
    hc_oc.mkdir(parents=True)
    (hc_oc / "AGENTS.md").write_text("# OpenCode Project\n", encoding="utf-8")
    (hc_oc / "opencode.json").write_text(
        json.dumps({"instructions": ["AGENTS.md", "MEMORY.md", ".opencode/notes.md"]}),
        encoding="utf-8",
    )
    prev_oc = preview_import_directory(str(hc_oc), harness="opencode")
    oc_paths = {m.path for m in prev_oc.blueprint.memory_stores}
    assert {"MEMORY.md", ".opencode/notes.md"} <= oc_paths

    # Heuristic MCP memory detection
    hc_mcp = tmp_path / "handcrafted_mcp"
    hc_mcp.mkdir(parents=True)
    (hc_mcp / "CLAUDE.md").write_text("# MCP Repo\n", encoding="utf-8")
    (hc_mcp / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"memory-kg": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"]}}}),
        encoding="utf-8",
    )
    prev_mcp = preview_import_directory(str(hc_mcp), harness="claude_code")
    assert any(m.backend == "mcp" and m.mcp_server_id == "memory-kg" for m in prev_mcp.blueprint.memory_stores)


def test_mcp_memory_tools_upsert_remove_and_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)

    # Create base blueprint via describe_and_build_system
    res_build = json.loads(
        describe_and_build_system(
            description="Test coding system",
            system_id="mcp-mem-sys",
            system_name="MCP Mem Sys",
            target_harness="claude_code",
            topology_pattern="generator-verifier-loop",
            save=True,
        )
    )
    assert res_build["status"] == "success"

    # Invalid path rejected cleanly by upsert_blueprint_memory
    res_bad = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-mem-sys",
            memory_id="bad_mem",
            path="../escape.md",
        )
    )
    assert res_bad["status"] == "error"

    # Valid shared upsert + agent bindings
    res_up = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-mem-sys",
            memory_id="project_decisions",
            scope="shared",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            flush_on_compact=True,
            auto_generate_memory_skills=True,
            agent_bindings_json=json.dumps([{"agent_id": "orchestrator", "access": "read_write"}]),
        )
    )
    assert res_up["status"] == "success"
    assert "project_decisions" in res_up["memory_stores"]
    assert res_up["auto_generate_memory_skills"] is True

    # Valid private memory upsert
    res_priv = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-mem-sys",
            memory_id="orch_scratch",
            scope="private",
            owner_agent_id="orchestrator",
            kind="working",
            lifetime="session",
            format="json",
        )
    )
    assert res_priv["status"] == "success"
    assert res_priv["resolved_path"] == ".harness-eval/memory/mcp_mem_sys_orchestrator/orch_scratch.json"

    # Verify visual_layout memory node exists & inspect_blueprint reports memory summary
    inspected = json.loads(inspect_blueprint("mcp-mem-sys"))
    assert "memory:project_decisions" in inspected["blueprint"]["visual_layout"]["nodes"]
    assert "project_decisions" in inspected["memory_stores"]

    # update_blueprint merges memory_stores by id cleanly
    res_patch = json.loads(
        update_blueprint(
            blueprint_id="mcp-mem-sys",
            patch_spec={"memory_stores": [{"id": "project_decisions", "retention_policy": "Top 50 items"}]},
        )
    )
    assert res_patch["status"] == "success"
    reloaded = get_blueprint("mcp-mem-sys")[0]
    assert reloaded.memory_stores[0].retention_policy == "Top 50 items"

    # remove private + remove shared cleanly prunes layout & bindings
    res_rm_priv = json.loads(remove_blueprint_memory("mcp-mem-sys", "orch_scratch", scope="private", owner_agent_id="orchestrator"))
    assert res_rm_priv["status"] == "success"
    res_rm_shared = json.loads(remove_blueprint_memory("mcp-mem-sys", "project_decisions"))
    assert res_rm_shared["status"] == "success"
    assert res_rm_shared["memory_stores"] == []
    reloaded_after = get_blueprint("mcp-mem-sys")[0]
    assert "memory:project_decisions" not in reloaded_after.visual_layout.nodes


# =============================================================================
# 1D & 1E. Deterministic Verifier, Trajectory, Executor, Judge, Advisor & YAML
# =============================================================================


def test_deterministic_memory_updated_and_judge_and_advisor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)
    bp = _build_memory_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="eval-mem-run")
    ws = tmp_path / "eval_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)

    check = VerificationCheck(
        id="chk_mem",
        name="Project memory updated",
        type="memory_updated",
        target_path=".harness-eval/memory/project_memory.md",
        pattern="Learned:",
    )

    # Unmodified seed fails
    res_fail, _, all_ok_fail = run_deterministic_verifiers([check], ws, "")
    assert all_ok_fail is False
    assert res_fail[0].passed is False

    # Updated seed passes (including Windows CRLF roundtrip tolerance!)
    mem_p = ws / ".harness-eval/memory/project_memory.md"
    mem_p.write_text(mem_p.read_text(encoding="utf-8") + "\nLearned: Always validate paths.\n", encoding="utf-8")
    res_pass, _, all_ok_pass = run_deterministic_verifiers([check], ws, "")
    assert all_ok_pass is True
    assert res_pass[0].passed is True

    # Judge prompt mentions Memory Architecture & Usage
    events = [
        TelemetryEvent(run_id="r1", timestamp=utc_now_iso(), event_type="PreToolUse", agent_id="coder", tool_name="Read"),
        TelemetryEvent(run_id="r1", timestamp=utc_now_iso(), event_type="PostToolUse", agent_id="coder", tool_name="Read", metadata={"memory_read": True}),
        TelemetryEvent(run_id="r1", timestamp=utc_now_iso(), event_type="PostToolUse", agent_id="coder", tool_name="Write", metadata={"memory_write": True}),
        TelemetryEvent(run_id="r1", timestamp=utc_now_iso(), event_type="TopologyViolation", agent_id="verifier", status="blocked", metadata={"memory_write_blocked": True}),
    ]
    traj = analyze_trajectory_and_topology(bp, events)
    assert traj.memory_reads_count == 1
    assert traj.memory_writes_count == 1
    assert traj.memory_blocked_writes_count == 1
    assert any("Memory guardrail blocked 1 unauthorized write" in w for w in traj.bottleneck_warnings)

    task_obj = TaskSpec(id="t1", name="Test Task", prompt="Fix bug", workspace_source="tasks/sample_repos/bugfix_auth")
    judge_prompt = _build_judge_prompt(bp, task_obj, res_pass, traj, git_diff="")
    assert "## Memory Architecture & Usage:" in judge_prompt
    assert "reads=1, writes=1, blocked_writes=1" in judge_prompt

    # Advisor Diagnosis 5 on memoryless blueprint with redundant_reads >= 3
    no_mem_bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="no-mem-adv", name="No Mem Adv", version="1.0.0"),
        orchestrator=OrchestratorSpec(id="root_orchestrator", permissions=AgentPermissions(allow_write=False)),
        subagents=[
            SubagentSpec(id="planner", name="Planner", system_prompt="Plan.", permissions=AgentPermissions(allow_write=False), max_turns=10),
            SubagentSpec(id="coder", name="Coder", system_prompt="Code.", permissions=AgentPermissions(allow_write=True), max_turns=15),
        ],
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            edges=[
                TopologyEdge(id="e1", source="root_orchestrator", target="planner", order=1, required=True),
                TopologyEdge(id="e2", source="planner", target="coder", order=2, required=True),
            ],
        ),
    )
    save_blueprint(no_mem_bp)
    save_task(task_obj)
    run_rec = RunRecordSchema(
        id="adv-run-1",
        architecture_id="no-mem-adv",
        architecture_name="No Mem Adv",
        architecture_version="1.0.0",
        task_id=task_obj.id,
        task_name=task_obj.name,
        harness="claude_code",
        mode="simulated_benchmark",
        status="completed",
        sandbox_path=str(ws),
        cli_command="claude -p test",
        started_at=utc_now_iso(),
    )
    save_run(run_rec, blueprint_snapshot=no_mem_bp.model_dump(mode="json"))
    for i in range(4):
        append_telemetry_event(
            TelemetryEvent(
                run_id="adv-run-1",
                timestamp=utc_now_iso(),
                event_type="PreToolUse",
                agent_id="planner",
                tool_name="Read",
                tool_input={"path": "same_file.py"},
            )
        )
    append_telemetry_event(
        TelemetryEvent(run_id="adv-run-1", timestamp=utc_now_iso(), event_type="SubagentStart", agent_id="planner", tool_name="Task")
    )
    append_telemetry_event(
        TelemetryEvent(run_id="adv-run-1", timestamp=utc_now_iso(), event_type="SubagentStart", agent_id="coder", tool_name="Task")
    )

    suggestion = generate_advisor_suggestion("adv-run-1")
    assert any(d.target_component == "memory_stores" for d in suggestion.diagnoses)
    prop = suggestion.proposed_blueprint
    assert any(m.id == "project_memory" for m in prop.memory_stores)
    assert "memory:project_memory" in prop.visual_layout.nodes
    assert prop.orchestrator.budgets.context_compaction_threshold_pct == 70
    planner_p = next(sa for sa in prop.subagents if sa.id == "planner")
    coder_p = next(sa for sa in prop.subagents if sa.id == "coder")
    assert planner_p.memory_access[0].access == "read"
    assert coder_p.memory_access[0].access == "read_write"


@pytest.mark.asyncio
async def test_showcase_memory_augmented_sdlc_blueprint_and_simulation(tmp_path: Path):
    loaded = get_blueprint("memory-augmented-sdlc")
    assert loaded is not None
    bp, raw_yaml, _ = loaded
    assert bp.metadata.id == "memory-augmented-sdlc"
    assert {m.id for m in bp.memory_stores} == {"project_memory", "session_notes", "kg_memory"}
    assert "memory:project_memory" in bp.visual_layout.nodes

    # Re-parse YAML cleanly
    reparsed = yaml_to_blueprint(raw_yaml)
    assert reparsed.auto_generate_memory_skills is True

    # Compiles cleanly across all 3 harnesses
    for h in ("claude_code", "antigravity", "opencode"):
        res = compile_architecture(bp, h)
        assert any(f.relative_path == ".harness-eval/memory/project_memory.md" for f in res.files)

    # Simulated execution updates writable memory in sandbox & publishes memory read/write events
    from app.runner.executor import event_bus

    comp = compile_architecture(bp, "claude_code", run_id="sim-mem-sdlc")
    ws = tmp_path / "sim_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    published = []

    class _MockBus:
        def publish(self, ev):
            published.append(ev)

    task_obj = TaskSpec(id="bugfix-auth-token", name="Auth Token Fix", prompt="Fix expiry check.", workspace_source="tasks/sample_repos/bugfix_auth")
    # Monkeypatch event_bus temporarily in executor module
    import app.runner.executor as exec_mod

    orig_bus = exec_mod.event_bus
    exec_mod.event_bus = _MockBus()
    try:
        # Provide minimal workspace files so pytest -v in simulation stays self-contained
        (ws / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        await _run_architecture_simulation("sim-mem-sdlc", bp, task_obj, "claude_code", ws)
    finally:
        exec_mod.event_bus = orig_bus

    traj = analyze_trajectory_and_topology(bp, published)
    assert traj.memory_reads_count >= 1
    assert traj.memory_writes_count >= 1
    chk = VerificationCheck(id="c_mem", name="Updated memory", type="memory_updated")
    ver_res, _, all_ok = run_deterministic_verifiers([chk], ws, "")
    assert all_ok is True
    assert ver_res[0].passed is True


def test_deploy_purge_cleans_stale_memory_and_blocks_path_traversal(tmp_path: Path):
    bp = _build_memory_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="purge-guard-run")
    ws = tmp_path / "ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=True)

    # Create outside secret & .git/HEAD that must NEVER be touched
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("do-not-delete", encoding="utf-8")
    git_dir = ws / ".git"
    git_dir.mkdir(parents=True, exist_ok=True)
    git_head = git_dir / "HEAD"
    git_head.write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Create stale files in .harness-eval/memory and a stale prior custom path
    stale_mem = ws / ".harness-eval" / "memory" / "stale_notes.md"
    stale_mem.write_text("stale", encoding="utf-8")
    stale_nested = ws / ".harness-eval" / "memory" / "old_agent" / "log.md"
    stale_nested.parent.mkdir(parents=True, exist_ok=True)
    stale_nested.write_text("stale nested", encoding="utf-8")
    old_custom = ws / "docs" / "old_custom_mem.md"
    old_custom.parent.mkdir(parents=True, exist_ok=True)
    old_custom.write_text("old custom", encoding="utf-8")

    # Inject safe + malicious entries into prior topology_config.json all_memory_paths
    topo_cfg_path = ws / ".harness-eval" / "topology_config.json"
    topo_cfg = json.loads(topo_cfg_path.read_text(encoding="utf-8"))
    topo_cfg["all_memory_paths"] = [
        "docs/old_custom_mem.md",
        "../outside_secret.txt",
        "/etc/passwd",
        r"C:\Windows\win.ini",
        "~/secret.md",
        ".",
        ".git/HEAD",
        123,
    ]
    topo_cfg_path.write_text(json.dumps(topo_cfg), encoding="utf-8")

    # Verify _resolve_safe_workspace_memory_path rejects unsafe inputs
    for unsafe_path in (
        "../outside_secret.txt",
        "/etc/passwd",
        r"C:\Windows\win.ini",
        "~/secret.md",
        ".",
        ".git/HEAD",
        ".GIT/config",
        None,
        123,
    ):
        assert _resolve_safe_workspace_memory_path(ws, unsafe_path) is None
    assert _resolve_safe_workspace_memory_path(ws, "docs/scratch_memory.md") == (
        ws.resolve() / "docs" / "scratch_memory.md"
    )

    summary = deploy_compiled_files(comp, ws, preserve_existing_memory=False)
    assert not stale_mem.exists()
    assert not stale_nested.exists()
    assert not old_custom.exists()
    assert ".harness-eval/memory/stale_notes.md" in summary["purged_memory_files"]
    assert ".harness-eval/memory/old_agent/log.md" in summary["purged_memory_files"]
    assert "docs/old_custom_mem.md" in summary["purged_memory_files"]
    assert ".git/HEAD" not in summary["purged_memory_files"]
    assert outside_secret.read_text(encoding="utf-8") == "do-not-delete"
    assert git_head.read_text(encoding="utf-8") == "ref: refs/heads/main\n"
    assert (ws / ".harness-eval" / "memory" / "project_memory.md").is_file()
    assert (ws / "docs" / "scratch_memory.md").is_file()


def test_deploy_windows_readonly_and_symlink_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bp = _build_memory_blueprint()
    comp = compile_architecture(bp, "claude_code", run_id="win-safety-run")
    ws = tmp_path / "ro_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)

    pm_file = ws / ".harness-eval" / "memory" / "project_memory.md"
    ver_file = ws / ".harness-eval" / "memory" / "verifier" / "verifier_log.md"
    scratch_file = ws / "docs" / "scratch_memory.md"
    adr_file = ws / "docs" / "ADR_MEMORY.md"

    # Mark persistent and session files read-only; preserve_existing_memory=True must still overwrite session file
    pm_file.chmod(stat.S_IREAD)
    ver_file.chmod(stat.S_IREAD)
    scratch_file.chmod(stat.S_IREAD)
    try:
        summary_pres = deploy_compiled_files(comp, ws, preserve_existing_memory=True)
        assert ".harness-eval/memory/project_memory.md" in summary_pres["preserved_memory_files"]
        assert ".harness-eval/memory/verifier/verifier_log.md" in summary_pres["files_written"]

        # Purge with read-only files must succeed without PermissionError
        pm_file.chmod(stat.S_IREAD)
        scratch_file.chmod(stat.S_IREAD)
        summary_purge = deploy_compiled_files(comp, ws, preserve_existing_memory=False)
        assert ".harness-eval/memory/project_memory.md" in summary_purge["purged_memory_files"]
        assert "docs/scratch_memory.md" in summary_purge["purged_memory_files"]
        assert pm_file.is_file()
        assert scratch_file.is_file()
    finally:
        for p in (pm_file, ver_file, scratch_file, adr_file):
            if p.exists():
                p.chmod(stat.S_IWRITE | stat.S_IREAD)

    # Symlink / directory-symlink & parent-dir symlink escape safety
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_keep = outside_dir / "keep.txt"
    outside_keep.write_text("keep-me", encoding="utf-8")
    outside_target = tmp_path / "outside_target.txt"
    outside_target.write_text("target-intact", encoding="utf-8")

    # Parent-dir escape guard (works on all platforms; uses real symlink when permitted, or simulated resolve escape)
    escape_dir = ws / "escape_dir"
    symlinks_supported = True
    try:
        ext_file_link = ws / ".harness-eval" / "memory" / "ext_link.md"
        os.symlink(outside_target, ext_file_link)
        ext_dir_link = ws / ".harness-eval" / "memory" / "ext_dir_link"
        os.symlink(outside_dir, ext_dir_link, target_is_directory=True)
        os.symlink(outside_dir, escape_dir, target_is_directory=True)

        # Symlink on a preserve_if_exists=True path is NOT preserved; symlink is removed without altering target
        adr_file.unlink(missing_ok=True)
        os.symlink(outside_target, adr_file)
        deploy_compiled_files(comp, ws, preserve_existing_memory=True)
        assert not adr_file.is_symlink()
        assert adr_file.is_file()
        assert outside_target.read_text(encoding="utf-8") == "target-intact"

        # Inject escape_dir/keep.txt into topology_config.json and purge
        topo_cfg_path = ws / ".harness-eval" / "topology_config.json"
        topo_cfg = json.loads(topo_cfg_path.read_text(encoding="utf-8"))
        topo_cfg["all_memory_paths"] = [*topo_cfg.get("all_memory_paths", []), "escape_dir/keep.txt"]
        topo_cfg_path.write_text(json.dumps(topo_cfg), encoding="utf-8")

        summary_sym = deploy_compiled_files(comp, ws, preserve_existing_memory=False)
        assert not ext_file_link.exists() and not ext_file_link.is_symlink()
        assert not ext_dir_link.exists() and not ext_dir_link.is_symlink()
        assert ".harness-eval/memory/ext_link.md" in summary_sym["purged_memory_files"]
        assert ".harness-eval/memory/ext_dir_link" in summary_sym["purged_memory_files"]
        assert "escape_dir/keep.txt" not in summary_sym["purged_memory_files"]
        assert outside_target.read_text(encoding="utf-8") == "target-intact"
        assert outside_keep.read_text(encoding="utf-8") == "keep-me"
    except (OSError, NotImplementedError):
        symlinks_supported = False

    if not symlinks_supported:
        # Exercise parent-dir escape guard & reparse-link cleanup paths deterministically without OS symlink privilege
        escape_dir.mkdir(parents=True, exist_ok=True)
        orig_resolve = Path.resolve

        def _fake_resolve(self: Path, strict: bool = False) -> Path:
            if self == escape_dir:
                return outside_dir
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)
        assert _resolve_safe_workspace_memory_path(ws, "escape_dir/keep.txt") is None
        monkeypatch.undo()
        _cleanup_path(escape_dir)
        assert not escape_dir.exists()
        assert outside_keep.read_text(encoding="utf-8") == "keep-me"


def test_export_api_cli_and_mcp_preserve_existing_memory_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _setup_isolated_env(tmp_path, monkeypatch)
    bp = _build_memory_blueprint()
    save_blueprint(bp)

    # 1. FastAPI POST /api/blueprints/{id}/export
    ws_api = tmp_path / "ws_api"
    with TestClient(fastapi_app) as client:
        r1 = client.post(
            f"/api/blueprints/{bp.metadata.id}/export",
            json={"harness": "claude_code", "target_directory": str(ws_api)},
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["preserve_existing_memory"] is True
        assert b1["preserved_memory_files"] == []
        assert b1["purged_memory_files"] == []
        assert ".harness-eval/memory/project_memory.md" in b1["files_written"]

        pm_api = ws_api / ".harness-eval" / "memory" / "project_memory.md"
        stale_api = ws_api / ".harness-eval" / "memory" / "stale_api.md"
        pm_api.write_text("# API_KEEP_ME\n", encoding="utf-8")
        stale_api.write_text("stale", encoding="utf-8")

        r2 = client.post(
            f"/api/blueprints/{bp.metadata.id}/export",
            json={
                "harness": "claude_code",
                "target_directory": str(ws_api),
                "preserve_existing_memory": True,
            },
        )
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["preserve_existing_memory"] is True
        assert ".harness-eval/memory/project_memory.md" in b2["preserved_memory_files"]
        assert ".harness-eval/memory/project_memory.md" not in b2["files_written"]
        assert b2["purged_memory_files"] == []
        assert "API_KEEP_ME" in pm_api.read_text(encoding="utf-8")
        assert stale_api.exists()

        r3 = client.post(
            f"/api/blueprints/{bp.metadata.id}/export",
            json={
                "harness": "claude_code",
                "target_directory": str(ws_api),
                "preserve_existing_memory": False,
            },
        )
        assert r3.status_code == 200, r3.text
        b3 = r3.json()
        assert b3["preserve_existing_memory"] is False
        assert b3["preserved_memory_files"] == []
        assert ".harness-eval/memory/project_memory.md" in b3["purged_memory_files"]
        assert ".harness-eval/memory/stale_api.md" in b3["purged_memory_files"]
        assert ".harness-eval/memory/project_memory.md" in b3["files_written"]
        assert "API_KEEP_ME" not in pm_api.read_text(encoding="utf-8")
        assert not stale_api.exists()

    # 2. CLI compile --output default vs --no-preserve-existing-memory
    runner = CliRunner()
    ws_cli = tmp_path / "ws_cli"
    cli_res_1 = runner.invoke(
        cli_app,
        ["compile", bp.metadata.id, "--harness", "claude_code", "--output", str(ws_cli)],
    )
    assert cli_res_1.exit_code == 0, cli_res_1.output
    pm_cli = ws_cli / ".harness-eval" / "memory" / "project_memory.md"
    pm_cli.write_text("# CLI_KEEP_ME\n", encoding="utf-8")

    cli_res_2 = runner.invoke(
        cli_app,
        ["compile", bp.metadata.id, "--harness", "claude_code", "--output", str(ws_cli)],
    )
    assert cli_res_2.exit_code == 0, cli_res_2.output
    assert "CLI_KEEP_ME" in pm_cli.read_text(encoding="utf-8")
    assert "Preserved" in cli_res_2.output

    cli_res_3 = runner.invoke(
        cli_app,
        [
            "compile",
            bp.metadata.id,
            "--harness",
            "claude_code",
            "--output",
            str(ws_cli),
            "--no-preserve-existing-memory",
        ],
    )
    assert cli_res_3.exit_code == 0, cli_res_3.output
    assert "CLI_KEEP_ME" not in pm_cli.read_text(encoding="utf-8")
    assert "Purged" in cli_res_3.output

    # 3. MCP compile_and_deploy_system default vs preserve_existing_memory=False
    ws_mcp = tmp_path / "ws_mcp"
    mcp_res_1 = json.loads(
        compile_and_deploy_system(
            blueprint_id=bp.metadata.id,
            harness="claude_code",
            target_workspace_dir=str(ws_mcp),
        )
    )
    assert mcp_res_1["status"] == "success"
    assert mcp_res_1["preserve_existing_memory"] is True
    assert mcp_res_1["files_count"] == len(mcp_res_1["deployed_files"])
    assert mcp_res_1["preserved_memory_files"] == []
    assert mcp_res_1["purged_memory_files"] == []

    pm_mcp = ws_mcp / ".harness-eval" / "memory" / "project_memory.md"
    stale_mcp = ws_mcp / ".harness-eval" / "memory" / "stale_mcp.md"
    pm_mcp.write_text("# MCP_KEEP_ME\n", encoding="utf-8")
    stale_mcp.write_text("stale", encoding="utf-8")

    mcp_res_2 = json.loads(
        compile_and_deploy_system(
            blueprint_id=bp.metadata.id,
            harness="claude_code",
            target_workspace_dir=str(ws_mcp),
        )
    )
    assert mcp_res_2["preserve_existing_memory"] is True
    assert ".harness-eval/memory/project_memory.md" in mcp_res_2["preserved_memory_files"]
    assert ".harness-eval/memory/project_memory.md" not in mcp_res_2["files_written"]
    assert mcp_res_2["purged_memory_files"] == []
    assert "MCP_KEEP_ME" in pm_mcp.read_text(encoding="utf-8")
    assert stale_mcp.exists()

    mcp_res_3 = json.loads(
        compile_and_deploy_system(
            blueprint_id=bp.metadata.id,
            harness="claude_code",
            target_workspace_dir=str(ws_mcp),
            preserve_existing_memory=False,
        )
    )
    assert mcp_res_3["preserve_existing_memory"] is False
    assert mcp_res_3["preserved_memory_files"] == []
    assert ".harness-eval/memory/project_memory.md" in mcp_res_3["purged_memory_files"]
    assert ".harness-eval/memory/stale_mcp.md" in mcp_res_3["purged_memory_files"]
    assert ".harness-eval/memory/project_memory.md" in mcp_res_3["files_written"]
    assert mcp_res_3["files_count"] == len(mcp_res_3["deployed_files"])
    assert "MCP_KEEP_ME" not in pm_mcp.read_text(encoding="utf-8")
    assert not stale_mcp.exists()


# =============================================================================
# 1F. Startup Context Memory Preload Policy, Seed Capping & Round-Trip Tests
# =============================================================================


def test_should_preload_memory_store_policy_and_warnings():
    # Default auto mode (preload_in_context=None)
    md_persist = MemoryStoreSpec(
        id="md_persist",
        backend="file",
        kind="semantic",
        lifetime="persistent",
        format="markdown",
        seed_content="# Short\n",
    )
    assert should_preload_memory_store(md_persist) == (True, None)

    json_persist = MemoryStoreSpec(
        id="json_persist",
        backend="file",
        kind="semantic",
        lifetime="persistent",
        format="json",
        seed_content="{}",
    )
    assert should_preload_memory_store(json_persist) == (False, None)

    working_md = MemoryStoreSpec(
        id="working_md",
        backend="file",
        kind="working",
        lifetime="persistent",
        format="markdown",
    )
    assert should_preload_memory_store(working_md) == (False, None)

    session_md = MemoryStoreSpec(
        id="session_md",
        backend="file",
        kind="episodic",
        lifetime="session",
        format="markdown",
    )
    assert should_preload_memory_store(session_md) == (False, None)

    mcp_store = MemoryStoreSpec(
        id="mcp_store",
        backend="mcp",
        kind="semantic",
        lifetime="persistent",
        mcp_server_id="memory-kg",
    )
    assert should_preload_memory_store(mcp_store) == (False, None)

    native_store = MemoryStoreSpec(
        id="native_store",
        backend="native",
        kind="semantic",
        lifetime="persistent",
        native_scope="project",
        path="CLAUDE.md",
    )
    assert should_preload_memory_store(native_store) == (False, None)

    # Boundary: exactly 64 KiB markdown in auto mode preloads without warning; +1 byte skips with note
    exact_seed = "a" * MEMORY_PRELOAD_MAX_SEED_BYTES
    assert should_preload_memory_store(
        MemoryStoreSpec(id="exact_md", backend="file", kind="semantic", lifetime="persistent", format="markdown", seed_content=exact_seed)
    ) == (True, None)

    oversized_seed = "a" * (MEMORY_PRELOAD_MAX_SEED_BYTES + 1)
    preload_big, note_big = should_preload_memory_store(
        MemoryStoreSpec(id="big_md", backend="file", kind="semantic", lifetime="persistent", format="markdown", seed_content=oversized_seed)
    )
    assert preload_big is False
    assert note_big is not None
    assert "Skipped startup preload" in note_big
    assert "`big_md`" in note_big

    # Explicit overrides
    assert should_preload_memory_store(
        MemoryStoreSpec(
            id="md_disabled",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            format="markdown",
            preload_in_context=False,
        )
    ) == (False, None)

    # Explicit True on markdown <= 64 KiB (even working/session) has no warning
    assert should_preload_memory_store(
        MemoryStoreSpec(
            id="working_forced",
            backend="file",
            kind="working",
            lifetime="session",
            format="markdown",
            preload_in_context=True,
        )
    ) == (True, None)

    # Explicit True on JSON or > 64 KiB seed emits warning
    p_json_true, w_json_true = should_preload_memory_store(
        MemoryStoreSpec(
            id="json_forced",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            format="json",
            preload_in_context=True,
            seed_content='{"k": 1}',
        )
    )
    assert p_json_true is True
    assert w_json_true is not None
    assert "Warning:" in w_json_true
    assert "preload_in_context=True" in w_json_true

    p_big_true, w_big_true = should_preload_memory_store(
        MemoryStoreSpec(
            id="big_forced",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            format="markdown",
            preload_in_context=True,
            seed_content=oversized_seed,
        )
    )
    assert p_big_true is True
    assert w_big_true is not None
    assert "Warning:" in w_big_true
    assert "preload_in_context=True" in w_big_true


def test_compilers_omit_json_and_large_memory_from_startup_instructions_while_keeping_permissions():
    # 1. Existing showcase blueprint: blueprints/to-do-sdlc.yaml
    loaded = get_blueprint("to-do-sdlc")
    assert loaded is not None
    todo_bp, _, _ = loaded

    for oc_harness in ("opencode", "opencode_v2"):
        res = compile_architecture(todo_bp, oc_harness)
        fmap = {f.relative_path: f.content for f in res.files}
        oc_cfg = json.loads(fmap["opencode.json"])
        assert oc_cfg["instructions"] == ["AGENTS.md", ".harness-eval/memory/project_memory.md"]
        assert ".harness-eval/memory/session_notes.json" not in oc_cfg["instructions"]
        assert ".harness-eval/memory/session_notes.json" in fmap
        assert "## 6c. Memory Architecture" in fmap["AGENTS.md"]
        assert "`session_notes`" in fmap["AGENTS.md"]

    cc_todo = compile_architecture(todo_bp, "claude_code")
    cc_todo_map = {f.relative_path: f.content for f in cc_todo.files}
    assert "@.harness-eval/memory/project_memory.md" in cc_todo_map["CLAUDE.md"]
    assert "@.harness-eval/memory/session_notes.json" not in cc_todo_map["CLAUDE.md"]
    assert ".harness-eval/memory/session_notes.json" in cc_todo_map

    # 2. Blueprint with a 60k-line JSON memory store + oversized Markdown store
    huge_json_lines = ["["] + [f'  {{"idx": {i}}},' for i in range(59_998)] + ['  {"idx": 59998}', "]"]
    huge_json_seed = "\n".join(huge_json_lines)
    assert huge_json_seed.count("\n") >= 59_999
    huge_md_seed = "# Giant Docs\n" + ("word " * 14_000)
    assert len(huge_md_seed.encode("utf-8")) > MEMORY_PRELOAD_MAX_SEED_BYTES

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="huge-mem-arch", name="Huge Mem Arch"),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            memory_access=[
                AgentMemoryBinding(memory_id="project_memory", access="read_write"),
                AgentMemoryBinding(memory_id="huge_json_store", access="read_write"),
                AgentMemoryBinding(memory_id="giant_md_store", access="read"),
            ],
            permissions=AgentPermissions(allow_write=False, allow_shell=False),
        ),
        subagents=[
            SubagentSpec(
                id="coder",
                name="Coder",
                system_prompt="Implement.",
                memory_access=[
                    AgentMemoryBinding(memory_id="project_memory", access="read_write"),
                    AgentMemoryBinding(memory_id="huge_json_store", access="read_write"),
                    AgentMemoryBinding(memory_id="giant_md_store", access="read"),
                ],
                permissions=AgentPermissions(allow_write=True, allow_shell=True),
            ),
            SubagentSpec(
                id="reviewer",
                name="Reviewer",
                system_prompt="Review.",
                memory_access=[
                    AgentMemoryBinding(memory_id="huge_json_store", access="read"),
                ],
                permissions=AgentPermissions(allow_write=False, allow_shell=False),
            ),
        ],
        memory_stores=[
            MemoryStoreSpec(
                id="project_memory",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
            ),
            MemoryStoreSpec(
                id="huge_json_store",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path=".harness-eval/memory/huge_data.json",
                format="json",
                seed_content=huge_json_seed,
            ),
            MemoryStoreSpec(
                id="giant_md_store",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path="docs/GIANT_MEM.md",
                format="markdown",
                seed_content=huge_md_seed,
            ),
        ],
    )

    for oc_harness in ("opencode", "opencode_v2"):
        res = compile_architecture(bp, oc_harness)
        fmap = {f.relative_path: f.content for f in res.files}
        oc_cfg = json.loads(fmap["opencode.json"])
        assert oc_cfg["instructions"] == ["AGENTS.md", ".harness-eval/memory/project_memory.md"]
        assert ".harness-eval/memory/huge_data.json" not in oc_cfg["instructions"]
        assert "docs/GIANT_MEM.md" not in oc_cfg["instructions"]
        # Seed files still emitted on disk & Section 6c still lists them
        assert ".harness-eval/memory/huge_data.json" in fmap
        assert "docs/GIANT_MEM.md" in fmap
        assert "`huge_json_store`" in fmap["AGENTS.md"]
        assert "`giant_md_store`" in fmap["AGENTS.md"]
        assert any("Skipped startup preload" in n and "giant_md_store" in n for n in res.notes)

        # Scoped write/edit permissions & plugin tracking still include huge_data.json
        plugin_rel = (
            ".opencode/plugins/harness_eval_telemetry.ts"
            if oc_harness == "opencode_v2"
            else ".opencode/plugin/harness_eval_telemetry.ts"
        )
        plugin_src = fmap[plugin_rel]
        assert ".harness-eval/memory/huge_data.json" in plugin_src
        if oc_harness == "opencode":
            orch_perm = oc_cfg["agent"]["root_orchestrator"]["permission"]
            assert orch_perm["write"][".harness-eval/memory/huge_data.json"] == "allow"
            assert oc_cfg["agent"]["coder"]["permission"]["write"]["docs/GIANT_MEM.md"] == "deny"
        else:
            orch_perms = oc_cfg["agents"]["root_orchestrator"]["permissions"]
            assert {
                "action": "write",
                "resource": ".harness-eval/memory/huge_data.json",
                "effect": "allow",
            } in orch_perms
            assert {
                "action": "write",
                "resource": "docs/GIANT_MEM.md",
                "effect": "deny",
            } in oc_cfg["agents"]["coder"]["permissions"]

    cc_res = compile_architecture(bp, "claude_code")
    cc_map = {f.relative_path: f.content for f in cc_res.files}
    assert "@.harness-eval/memory/project_memory.md" in cc_map["CLAUDE.md"]
    assert "@.harness-eval/memory/huge_data.json" not in cc_map["CLAUDE.md"]
    assert "@docs/GIANT_MEM.md" not in cc_map["CLAUDE.md"]
    assert ".harness-eval/memory/huge_data.json" in cc_map
    assert "docs/GIANT_MEM.md" in cc_map
    assert "`huge_json_store`" in cc_map["CLAUDE.md"]
    assert any("Skipped startup preload" in n and "giant_md_store" in n for n in cc_res.notes)


def test_topology_config_caps_large_seed_content_preserving_hashes_and_seed_files(tmp_path: Path):
    large_shared = "x" * (TOPOLOGY_CONFIG_MAX_SEED_BYTES + 500)
    large_priv = "y" * (TOPOLOGY_CONFIG_MAX_SEED_BYTES + 300)
    small_exact = "z" * TOPOLOGY_CONFIG_MAX_SEED_BYTES

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="seed-cap-arch", name="Seed Cap Arch"),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            private_memory=[
                MemoryStoreSpec(
                    id="orch_big_priv",
                    backend="file",
                    kind="working",
                    lifetime="session",
                    format="markdown",
                    seed_content=large_priv,
                )
            ],
        ),
        subagents=[
            SubagentSpec(id="coder", name="Coder", system_prompt="Code."),
        ],
        memory_stores=[
            MemoryStoreSpec(
                id="big_shared",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                seed_content=large_shared,
            ),
            MemoryStoreSpec(
                id="small_shared",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                seed_content=small_exact,
            ),
        ],
    )

    comp = compile_architecture(bp, "opencode_v2")
    ws = tmp_path / "seed_cap_ws"
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)

    topo_cfg = json.loads((ws / ".harness-eval" / "topology_config.json").read_text(encoding="utf-8"))
    tc_stores = {m["id"]: m for m in topo_cfg["memory_stores"]}
    assert tc_stores["big_shared"]["seed_content"] == ""
    assert tc_stores["small_shared"]["seed_content"] == small_exact

    tc_privs = {
        m["id"]: m
        for m in topo_cfg["agent_memories"]["root_orchestrator"]["private_memory"]
    }
    assert tc_privs["orch_big_priv"]["seed_content"] == ""

    # Seed hashes and deployed seed files remain complete
    assert ".harness-eval/memory/big_shared.md" in topo_cfg["memory_seed_hashes"]
    assert ".harness-eval/memory/root_orchestrator/orch_big_priv.md" in topo_cfg["memory_seed_hashes"]
    assert (ws / ".harness-eval" / "memory" / "big_shared.md").read_text(encoding="utf-8") == large_shared + "\n"
    assert (ws / ".harness-eval" / "memory" / "root_orchestrator" / "orch_big_priv.md").read_text(encoding="utf-8") == large_priv + "\n"
    assert (ws / ".harness-eval" / "memory" / "small_shared.md").read_text(encoding="utf-8") == small_exact + "\n"


def test_preload_in_context_yaml_compat_and_directory_importer_roundtrip(tmp_path: Path):
    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="preload-rt", name="Preload RT"),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            memory_access=[
                AgentMemoryBinding(memory_id="auto_md", access="read_write"),
                AgentMemoryBinding(memory_id="never_md", access="read_write"),
                AgentMemoryBinding(memory_id="always_json", access="read_write"),
            ],
        ),
        subagents=[SubagentSpec(id="coder", name="Coder", system_prompt="Code.")],
        memory_stores=[
            MemoryStoreSpec(
                id="auto_md",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                preload_in_context=None,
            ),
            MemoryStoreSpec(
                id="never_md",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                format="markdown",
                preload_in_context=False,
            ),
            MemoryStoreSpec(
                id="always_json",
                backend="file",
                kind="working",
                lifetime="session",
                format="json",
                preload_in_context=True,
                seed_content="{}\n",
            ),
        ],
    )

    # 1. YAML compaction: None omitted, True/False preserved
    raw_yaml = blueprint_to_yaml(bp)
    assert "preload_in_context: false" in raw_yaml
    assert "preload_in_context: true" in raw_yaml
    assert "preload_in_context: null" not in raw_yaml
    reloaded = yaml_to_blueprint(raw_yaml)
    by_id = {m.id: m for m in reloaded.memory_stores}
    assert by_id["auto_md"].preload_in_context is None
    assert by_id["never_md"].preload_in_context is False
    assert by_id["always_json"].preload_in_context is True

    # 2. Directory importer round-trip via topology_config.json AND Section 6c fallback
    for harness in ("claude_code", "opencode_v2"):
        comp = compile_architecture(bp, harness)
        fmap = {f.relative_path: f.content for f in comp.files}
        contract_file = "CLAUDE.md" if harness == "claude_code" else "AGENTS.md"
        assert "preload_in_context=False" in fmap[contract_file]
        assert "preload_in_context=True" in fmap[contract_file]

        ws_tc = tmp_path / f"ws_tc_{harness}"
        deploy_compiled_files(comp, ws_tc, preserve_existing_memory=False)
        imp_tc = preview_import_directory(str(ws_tc), harness=harness)
        assert imp_tc.diagnostics.used_topology_config is True
        tc_map = {m.id: m for m in imp_tc.blueprint.memory_stores}
        assert tc_map["auto_md"].preload_in_context is None
        assert tc_map["never_md"].preload_in_context is False
        assert tc_map["always_json"].preload_in_context is True

        # Remove topology_config.json -> Section 6c fallback
        (ws_tc / ".harness-eval" / "topology_config.json").unlink()
        imp_fb = preview_import_directory(str(ws_tc), harness=harness)
        assert imp_fb.diagnostics.used_topology_config is False
        fb_map = {m.id: m for m in imp_fb.blueprint.memory_stores}
        assert fb_map["auto_md"].preload_in_context is None
        assert fb_map["never_md"].preload_in_context is False
        assert fb_map["always_json"].preload_in_context is True


def test_mcp_preload_warnings_and_upsert_blueprint_memory_param(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Existing blueprints emit zero memory-preload warnings (and migrated showcase blueprints emit zero warnings overall)
    loaded_todo = get_blueprint("to-do-sdlc")
    assert loaded_todo is not None
    assert not any("preload" in w.lower() for w in _collect_blueprint_warnings(loaded_todo[0]))
    loaded_react_py = get_blueprint("memory-augmented-sdlc-react-python")
    assert loaded_react_py is not None
    assert _collect_blueprint_warnings(loaded_react_py[0]) == []

    _setup_isolated_env(tmp_path, monkeypatch)

    res_build = json.loads(
        describe_and_build_system(
            description="Preload MCP test system",
            system_id="mcp-preload-sys",
            system_name="MCP Preload Sys",
            target_harness="opencode_v2",
            topology_pattern="generator-verifier-loop",
            save=True,
        )
    )
    assert res_build["status"] == "success"

    # Auto-excluded working JSON store returns no warning
    res_auto_json = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-preload-sys",
            memory_id="session_scratch",
            scope="shared",
            backend="file",
            kind="working",
            lifetime="session",
            format="json",
            seed_content='{"entries": []}',
            preload_in_context=None,
        )
    )
    assert res_auto_json["status"] == "success"
    assert res_auto_json["warnings"] == []

    # Explicit False persists cleanly with no warnings
    res_false = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-preload-sys",
            memory_id="decisions_md",
            scope="shared",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            format="markdown",
            preload_in_context=False,
        )
    )
    assert res_false["status"] == "success"
    assert res_false["warnings"] == []
    bp_after_false = get_blueprint("mcp-preload-sys")[0]
    assert next(m for m in bp_after_false.memory_stores if m.id == "decisions_md").preload_in_context is False

    # Explicit True on JSON triggers context-overflow warning in _collect_blueprint_warnings
    res_true_json = json.loads(
        upsert_blueprint_memory(
            blueprint_id="mcp-preload-sys",
            memory_id="session_scratch",
            scope="shared",
            backend="file",
            kind="working",
            lifetime="session",
            format="json",
            seed_content='{"entries": []}',
            preload_in_context=True,
        )
    )
    assert res_true_json["status"] == "success"
    assert any("preload_in_context=True" in w and "session_scratch" in w for w in res_true_json["warnings"])
    bp_after_true = get_blueprint("mcp-preload-sys")[0]
    assert next(m for m in bp_after_true.memory_stores if m.id == "session_scratch").preload_in_context is True
    assert any("preload_in_context=True" in w for w in _collect_blueprint_warnings(bp_after_true))

