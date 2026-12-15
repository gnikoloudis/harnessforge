"""Comprehensive verification tests for OpenCode V1 fixes (Items 1-6) and OpenCode V2 (`opencode_v2`, Item 8)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from app.cli import app as cli_app
from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import (
    CompiledFile,
    detect_memory_grant_contradictions,
    find_missing_skill_references,
    reconcile_memory_binding_instructions,
)
from app.db.database import delete_run, init_db
from app.db.storage import delete_blueprint, get_blueprint
from app.importers.directory_importer import import_architecture_from_directory, preview_import_directory
from app.main import app
from app.mcp.server import (
    _collect_blueprint_warnings,
    compile_and_deploy_system,
    describe_and_build_system,
)
from app.runner.transcript_parsers import parse_stream_json_line
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    AgentPermissions,
    BlueprintMetadata,
    CommandSpec,
    ExecutionBudgets,
    MCPServerSpec,
    MemoryStoreSpec,
    OrchestratorSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
)


def _build_v1_v2_test_blueprint(
    *,
    with_mcps: bool = True,
    with_remote_workspace_mcp: bool = False,
) -> AgentArchitecture:
    mcps: List[MCPServerSpec] = []
    if with_mcps:
        mcps.append(
            MCPServerSpec(
                id="code-graph",
                description="Graph code search",
                transport="stdio",
                command="cgc",
                args=["mcp", "start"],
            )
        )
    if with_remote_workspace_mcp:
        mcps.append(
            MCPServerSpec(
                id="remote-docs",
                description="Remote docs server",
                transport="sse",
                url="http://127.0.0.1:9900/sse?ws=${WORKSPACE}",
                headers={"X-Workspace": "${WORKSPACE}/docs", "Authorization": "Bearer ${API_TOKEN}"},
            )
        )

    orch_mcps = [m.id for m in mcps]
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id="oc-parity-arch",
            name="OpenCode Parity Architecture",
            version="1.0.0",
            description="Test blueprint for OpenCode V1 & V2 parity",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            name="Lead Orchestrator",
            role="Coordinates workflow steps",
            model="default",
            system_prompt="Coordinate planner and coder cleanly.",
            tools=["read", "grep", "subagent"],
            mcp_servers=orch_mcps,
            permissions=AgentPermissions(allow_write=False, allow_shell=False, allow_network=False),
            budgets=ExecutionBudgets(max_turns=37, max_cost_usd=2.5, timeout_seconds=400),
        ),
        subagents=[
            SubagentSpec(
                id="planner",
                name="Planner",
                role="Read-only architecture planner",
                model="reasoning",
                system_prompt="Read codebase and draft plan.",
                tools=["read", "grep", "glob"],
                mcp_servers=orch_mcps,
                permissions=AgentPermissions(allow_write=False, allow_shell=False, allow_network=False),
                max_turns=14,
            ),
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implementation engineer",
                model="coding",
                system_prompt="Write code and run scoped tests.",
                tools=["read", "write", "edit", "grep", "glob", "bash"],
                mcp_servers=[],
                permissions=AgentPermissions(
                    allow_write=True,
                    allow_shell=True,
                    allow_network=False,
                    allowed_commands=["pytest", "python -m pytest"],
                    blocked_commands=["rm -rf /", "git push --force"],
                ),
                max_turns=22,
            ),
        ],
        skills=[
            SkillSpec(
                id="clean-skill",
                name="Clean Skill",
                description="Clean skill with no dangling references",
                instructions="Follow clean engineering conventions.",
            )
        ],
        commands=[
            CommandSpec(
                id="audit-plan",
                description="Audit plan against codebase",
                prompt="Audit the plan for $ARGUMENTS",
                agent="planner",
                assigned_agents=["lead_orch", "planner"],
            )
        ],
        mcp_servers=mcps,
        topology=TopologySpec(
            pattern="sequential-pipeline",
            enforcement_mode="dual",
            entry_node="lead_orch",
            edges=[
                TopologyEdge(id="e1", source="lead_orch", target="planner", order=1, required=True),
                TopologyEdge(id="e2", source="lead_orch", target="coder", order=2, required=True),
                TopologyEdge(id="e3", source="coder", target="planner", order=3, required=False, edge_type="loopback", max_loops=2),
            ],
        ),
    )


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_opencode_v1_v2_steps_modes_tools_and_mcps(tmp_path: Path, harness: str):
    """Items 1, 2, 3, 8: Verify `steps`, `mode: subagent`, tool parity/lockdown, conditional playwright, and remote MCP ${WORKSPACE}."""
    bp = _build_v1_v2_test_blueprint(with_mcps=True, with_remote_workspace_mcp=True)
    ws = tmp_path / f"ws_{harness}"
    res = compile_architecture(bp, harness=harness, run_id="parity-run", workspace_dir=str(ws))  # type: ignore[arg-type]
    assert res.harness == harness
    fmap = {f.relative_path: f.content for f in res.files}
    oc_json = json.loads(fmap["opencode.json"])

    is_v2 = harness == "opencode_v2"
    agents_dir = ".opencode/agents" if is_v2 else ".opencode/agent"
    cmds_dir = ".opencode/commands" if is_v2 else ".opencode/command"
    plugin_path = ".opencode/plugins/harness_eval_telemetry.ts" if is_v2 else ".opencode/plugin/harness_eval_telemetry.ts"

    assert plugin_path in fmap
    assert f"{cmds_dir}/audit-plan.md" in fmap

    # Item 1 & 3: JSON agent registry structure & turn budgets (`steps`, never `max_turns` / `maxSteps`)
    if is_v2:
        assert oc_json["default_agent"] == "lead_orch"
        agents_cfg = oc_json["agents"]
        assert "agent" not in oc_json
        assert isinstance(oc_json["permissions"], list)
        assert any(r.get("action") == "shell" for r in oc_json["permissions"])
        assert not any(r.get("action") == "bash" for r in oc_json["permissions"])
        mcp_cfg = oc_json["mcp"]["servers"]
    else:
        agents_cfg = oc_json["agent"]
        assert "agents" not in oc_json
        assert isinstance(oc_json["permission"], dict)
        mcp_cfg = oc_json["mcp"]

    assert agents_cfg["lead_orch"]["mode"] == "primary"
    assert agents_cfg["lead_orch"]["steps"] == 37
    assert "max_turns" not in agents_cfg["lead_orch"]
    assert "maxSteps" not in agents_cfg["lead_orch"]

    for sa_id, exp_steps in (("planner", 14), ("coder", 22)):
        assert agents_cfg[sa_id]["mode"] == "subagent"
        assert agents_cfg[sa_id]["steps"] == exp_steps
        assert "max_turns" not in agents_cfg[sa_id]
        assert "maxSteps" not in agents_cfg[sa_id]

        sa_md = fmap[f"{agents_dir}/{sa_id}.md"]
        assert f"steps: {exp_steps}" in sa_md
        assert "mode: subagent" in sa_md
        assert "mode: all" not in sa_md
        assert "max_turns:" not in sa_md

    orch_md = fmap[f"{agents_dir}/lead_orch.md"]
    assert "steps: 37" in orch_md
    assert "mode: primary" in orch_md
    assert "max_turns:" not in orch_md

    # Item 2: Orchestrator read/grep/glob/webfetch parity + lockdown (`execute` denied on restricted agents)
    if not is_v2:
        orch_json_tools = agents_cfg["lead_orch"]["tools"]
        assert orch_json_tools["read"] is True
        assert orch_json_tools["grep"] is True
        assert orch_json_tools["glob"] is False  # lead_orch.tools only had ["read", "grep", "subagent"]
        assert orch_json_tools["webfetch"] is False
        assert orch_json_tools["execute"] is False
        assert agents_cfg["lead_orch"]["permission"]["execute"] == "deny"
        assert agents_cfg["lead_orch"]["permission"]["bash"] == "deny"
        assert agents_cfg["lead_orch"]["permission"]["write"] == "deny"

        coder_cfg = agents_cfg["coder"]
        assert coder_cfg["tools"]["execute"] is False  # allow_network=False & unassigned MCPs make coder restricted
        assert coder_cfg["tools"]["code-graph*"] is False
        assert coder_cfg["permission"]["code-graph_*"] == "deny"
        assert coder_cfg["permission"]["write"] == "allow"
        assert coder_cfg["permission"]["bash"] == "allow"
    else:
        assert "tools" not in agents_cfg["lead_orch"]
        orch_rules = {(r["action"], r["resource"]): r["effect"] for r in agents_cfg["lead_orch"]["permissions"]}
        assert orch_rules[("read", "*")] == "allow"
        assert orch_rules[("grep", "*")] == "allow"
        assert orch_rules[("glob", "*")] == "deny"
        assert orch_rules[("shell", "*")] == "deny"
        assert orch_rules[("webfetch", "*")] == "deny"
        assert orch_rules[("execute", "*")] == "deny"
        assert orch_rules[("subagent", "*")] == "allow"
        assert orch_rules[("code-graph_*", "*")] == "allow"

        coder_rules = agents_cfg["coder"]["permissions"]
        assert any(r == {"action": "write", "resource": "*", "effect": "allow"} for r in coder_rules)
        assert any(r == {"action": "shell", "resource": "pytest", "effect": "allow"} for r in coder_rules)
        assert any(r == {"action": "shell", "resource": "pytest *", "effect": "allow"} for r in coder_rules)
        assert not any(r == {"action": "shell", "resource": "pytest*", "effect": "allow"} for r in coder_rules)
        assert any(r == {"action": "shell", "resource": "*&&*", "effect": "deny"} for r in coder_rules)
        assert any(r == {"action": "shell", "resource": "rm -rf /*", "effect": "deny"} for r in coder_rules)
        assert any(r == {"action": "execute", "resource": "*", "effect": "deny"} for r in coder_rules)
        assert any(r == {"action": "code-graph_*", "resource": "*", "effect": "deny"} for r in coder_rules)
        assert "tools:" not in fmap[f"{agents_dir}/coder.md"]
        assert "permissions:" in fmap[f"{agents_dir}/coder.md"]

    # Item 2: Playwright must NOT appear when real MCPs exist, and remote MCP url/headers resolve ${WORKSPACE}
    assert "playwright" not in mcp_cfg
    assert "playwright*" not in orch_md
    expected_ws = str(ws.resolve()).replace("\\", "/")
    assert expected_ws in mcp_cfg["remote-docs"]["url"]
    assert "${WORKSPACE}" not in mcp_cfg["remote-docs"]["url"]
    assert mcp_cfg["remote-docs"]["headers"]["X-Workspace"] == f"{expected_ws}/docs"
    assert mcp_cfg["remote-docs"]["headers"]["Authorization"] == "Bearer ${API_TOKEN}"


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_opencode_disabled_playwright_only_when_no_mcps(harness: str):
    """Item 2: Playwright stub only emitted when zero MCP servers exist in blueprint."""
    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    res = compile_architecture(bp, harness=harness)  # type: ignore[arg-type]
    fmap = {f.relative_path: f.content for f in res.files}
    oc_json = json.loads(fmap["opencode.json"])
    mcp_cfg = oc_json["mcp"]["servers"] if harness == "opencode_v2" else oc_json["mcp"]
    assert "playwright" in mcp_cfg
    assert mcp_cfg["playwright"]["enabled"] is False
    if harness == "opencode":
        assert oc_json["agent"]["planner"]["tools"]["playwright*"] is False
    else:
        assert any(
            r == {"action": "playwright_*", "resource": "*", "effect": "deny"}
            for r in oc_json["agents"]["planner"]["permissions"]
        )


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_dynamic_builtin_skill_rerendering_and_reference_safeguard(harness: str):
    """Items 4 & 5: Starter blueprints render clean OpenCode docs without Antigravity leftovers or missing references."""
    for bp_id in ("memory-augmented-sdlc", "memory-augmented-sdlc-react-python"):
        loaded = get_blueprint(bp_id)
        assert loaded is not None
        bp = loaded[0]
        res = compile_architecture(bp, harness=harness)  # type: ignore[arg-type]
        fmap = {f.relative_path: f.content for f in res.files}

        # Item 5: starter blueprints emit zero missing reference warnings
        assert not any("references/" in n for n in res.notes), f"Unexpected missing ref note: {res.notes}"

        # Item 4: AGENTS.md & rendered evaluate-project files never contain Antigravity stale text
        agents_md = fmap["AGENTS.md"]
        cmd_dir = ".opencode/commands" if harness == "opencode_v2" else ".opencode/command"
        eval_cmd = fmap[f"{cmd_dir}/evaluate-project.md"]
        targets = [("AGENTS.md", agents_md), (f"{cmd_dir}/evaluate-project.md", eval_cmd)]
        if bp_id == "memory-augmented-sdlc":
            assert ".opencode/skills/evaluate-project/SKILL.md" in fmap
            targets.append(("evaluate-project/SKILL.md", fmap[".opencode/skills/evaluate-project/SKILL.md"]))

        forbidden_tokens = ["GEMINI.md", ".agents/plugins/", "antigravity"]
        if bp_id == "memory-augmented-sdlc":
            forbidden_tokens.append("/tdd-skill")
        for label, txt in targets:
            for forbidden in forbidden_tokens:
                assert forbidden not in txt, f"Found stale '{forbidden}' in {label} ({harness})"

        if harness == "opencode_v2":
            assert ".opencode/agents/" in eval_cmd
            assert ".opencode/commands/" in eval_cmd
        else:
            assert ".opencode/agent/" in eval_cmd
            assert ".opencode/command/" in eval_cmd

    # Missing reference safeguard test (Item 5)
    bp_broken = _build_v1_v2_test_blueprint(with_mcps=True)
    bp_broken.skills.append(
        SkillSpec(
            id="broken-ref-skill",
            name="Broken Ref Skill",
            description="References non-existent file",
            instructions="Consult `references/nonexistent-guide.md` before coding.",
        )
    )
    comp_broken = compile_architecture(bp_broken, harness=harness)  # type: ignore[arg-type]
    assert any("broken-ref-skill" in n and "references/nonexistent-guide.md" in n for n in comp_broken.notes)

    # Direct helper check
    missing = find_missing_skill_references(
        [CompiledFile(relative_path=".opencode/skills/x/references/ok.md", content="ok", description="ok")],
        "See `references/ok.md` and `references/missing.md`.",
    )
    assert missing == ["references/missing.md"]


def test_hook_runner_v2_shell_subagent_and_path_payloads(tmp_path: Path):
    """Item 6 & 8: Verify deployed `.harness-eval/hook_runner.py` natively handles V2 `shell`, `subagent`, and `path` fields."""
    bp = _build_v1_v2_test_blueprint(with_mcps=True)
    ws = tmp_path / "hook_v2_ws"
    res = compile_architecture(bp, harness="opencode_v2", run_id="hook-v2-test", workspace_dir=str(ws))
    deploy_compiled_files(res, ws)

    hook_py = ws / ".harness-eval" / "hook_runner.py"
    state_file = ws / ".harness-eval" / "state.json"

    def _run_hook(event: str, payload: Dict[str, Any]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(hook_py), event],
            input=json.dumps(payload),
            cwd=str(ws),
            text=True,
            capture_output=True,
            check=False,
        )

    # 1. Orchestrator (`lead_orch`) delegating via V2 `subagent` tool -> `planner` (allowed, step 1)
    r1 = _run_hook("PreToolUse", {"tool_name": "subagent", "tool_input": {"agent": "@planner"}})
    assert r1.returncode == 0
    st1 = json.loads(state_file.read_text(encoding="utf-8"))
    assert st1["active_agent"] == "planner"

    # 2. Read-only active agent (`planner`) attempting write via V2 `path` key -> blocked (exit 2)
    r_write_block = _run_hook("PreToolUse", {"tool_name": "write", "tool_input": {"path": "src/main.py"}})
    assert r_write_block.returncode == 2
    assert "planner" in r_write_block.stderr

    # 3. Read-only active agent (`planner`) attempting V2 `shell` tool -> blocked (exit 2)
    r_shell_block = _run_hook("PreToolUse", {"tool_name": "shell", "tool_input": {"command": "echo hi"}})
    assert r_shell_block.returncode == 2

    # 4. Complete `subagent` PostToolUse -> restores active_agent to `lead_orch`
    r2 = _run_hook("PostToolUse", {"tool_name": "subagent", "tool_input": {"agent": "planner"}})
    assert r2.returncode == 0
    st2 = json.loads(state_file.read_text(encoding="utf-8"))
    assert st2["active_agent"] == "lead_orch"

    # 5. Delegate to `coder` and check V2 `shell` `allowed_commands` & `blocked_commands`
    assert _run_hook("PreToolUse", {"tool_name": "subagent", "tool_input": {"agent": "coder"}}).returncode == 0
    assert _run_hook("PreToolUse", {"tool_name": "shell", "tool_input": {"command": "pytest -v"}}).returncode == 0
    assert _run_hook("PreToolUse", {"tool_name": "shell", "tool_input": {"command": "rm -rf /"}}).returncode == 2
    assert _run_hook("PreToolUse", {"tool_name": "shell", "tool_input": {"command": "curl http://example.com"}}).returncode == 2
    assert _run_hook("PostToolUse", {"tool_name": "subagent", "tool_input": {"agent": "coder"}}).returncode == 0

    # 6. PreCompact emits JSON with additionalContext and systemMessage
    r_cmp = _run_hook("PreCompact", {})
    assert r_cmp.returncode == 0
    cmp_json = json.loads(r_cmp.stdout)
    assert "additionalContext" in cmp_json and "systemMessage" in cmp_json


def test_cross_deploy_v1_v2_stale_cleanup(tmp_path: Path):
    """Deploying V1 -> V2 and V2 -> V1 sweeps stale singular/plural .opencode subdirectories."""
    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    ws = tmp_path / "cross_ws"

    res_v1 = compile_architecture(bp, harness="opencode", workspace_dir=str(ws))
    deploy_compiled_files(res_v1, ws)
    assert (ws / ".opencode" / "agent" / "planner.md").is_file()
    assert (ws / ".opencode" / "plugin" / "harness_eval_telemetry.ts").is_file()

    # Cross-deploy V2 over V1
    res_v2 = compile_architecture(bp, harness="opencode_v2", workspace_dir=str(ws))
    deploy_compiled_files(res_v2, ws)
    assert not (ws / ".opencode" / "agent").exists()
    assert not (ws / ".opencode" / "command").exists()
    assert not (ws / ".opencode" / "plugin").exists()
    assert (ws / ".opencode" / "agents" / "planner.md").is_file()
    assert (ws / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file()

    # Cross-deploy V1 back over V2
    res_v1_again = compile_architecture(bp, harness="opencode", workspace_dir=str(ws))
    deploy_compiled_files(res_v1_again, ws)
    assert not (ws / ".opencode" / "agents").exists()
    assert not (ws / ".opencode" / "commands").exists()
    assert not (ws / ".opencode" / "plugins").exists()
    assert (ws / ".opencode" / "agent" / "planner.md").is_file()
    assert (ws / ".opencode" / "plugin" / "harness_eval_telemetry.ts").is_file()


def test_directory_importer_native_v2_heuristics_and_skip_builtin_mirrors(tmp_path: Path):
    """Native OpenCode V2 directory (without .harness-eval/ or AGENTS.md contract) imports as opencode_v2 accurately."""
    init_db()
    ws = tmp_path / "native_oc_v2"
    (ws / ".opencode" / "agents").mkdir(parents=True)
    (ws / ".opencode" / "commands").mkdir(parents=True)
    (ws / ".opencode" / "plugins").mkdir(parents=True)
    (ws / ".opencode" / "skills" / "evaluate-project").mkdir(parents=True)
    (ws / ".opencode" / "skills" / "verify-setup").mkdir(parents=True)
    (ws / ".opencode" / "skills" / "custom-skill").mkdir(parents=True)

    (ws / "opencode.json").write_text(
        json.dumps(
            {
                "default_agent": "orch",
                "agents": {
                    "orch": {
                        "mode": "primary",
                        "steps": 42,
                        "model": "opencode/qwen3.6-plus-free",
                        "permissions": [
                            {"action": "read", "resource": "*", "effect": "allow"},
                            {"action": "subagent", "resource": "*", "effect": "allow"},
                            {"action": "write", "resource": "*", "effect": "deny"},
                            {"action": "shell", "resource": "*", "effect": "deny"},
                            {"action": "execute", "resource": "*", "effect": "deny"},
                        ],
                    },
                    "worker": {
                        "mode": "subagent",
                        "steps": 18,
                        "model": "opencode/big-pickle",
                        "permissions": [
                            {"action": "read", "resource": "*", "effect": "allow"},
                            {"action": "write", "resource": "*", "effect": "allow"},
                            {"action": "shell", "resource": "*", "effect": "deny"},
                            {"action": "shell", "resource": "pytest*", "effect": "allow"},
                            {"action": "shell", "resource": "rm -rf /*", "effect": "deny"},
                            {"action": "sqlite_*", "resource": "*", "effect": "allow"},
                        ],
                    },
                },
                "permissions": [
                    {"action": "read", "resource": "*", "effect": "allow"},
                    {"action": "shell", "resource": "*", "effect": "allow"},
                ],
                "mcp": {
                    "servers": {
                        "sqlite": {
                            "type": "local",
                            "command": ["npx", "-y", "@modelcontextprotocol/server-sqlite", "db.sqlite"],
                            "enabled": True,
                        }
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (ws / ".opencode" / "agents" / "orch.md").write_text(
        "---\ndescription: \"Orch — Root coordinator\"\nmode: primary\nsteps: 42\n---\nCoordinate worker.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "agents" / "worker.md").write_text(
        "---\ndescription: \"Worker — Code writer\"\nmode: subagent\nsteps: 18\n---\nWrite clean code.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "commands" / "evaluate-project.md").write_text(
        "---\ndescription: Evaluate workspace\n---\nRun evaluation.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "skills" / "evaluate-project" / "SKILL.md").write_text(
        "---\nname: evaluate-project\ndescription: Evaluate workspace\n---\nEvaluate command mirror.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "skills" / "verify-setup" / "SKILL.md").write_text(
        "---\nname: verify-setup\ndescription: Verify setup\n---\nVerify command mirror.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "skills" / "custom-skill" / "SKILL.md").write_text(
        "---\nname: custom-skill\ndescription: Custom checklist\n---\n# Custom Skill\nFollow checklist.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "plugins" / "custom_plugin.ts").write_text("export default { id: 'custom', async setup() {} };\n", encoding="utf-8")

    prev = preview_import_directory(str(ws), harness="auto")
    assert prev.diagnostics.selected_harness == "opencode_v2"
    bp = prev.blueprint

    assert bp.orchestrator.id == "orch"
    assert bp.orchestrator.budgets.max_turns == 42
    assert bp.orchestrator.permissions.allow_write is False
    assert bp.orchestrator.permissions.allow_shell is False

    worker = next(sa for sa in bp.subagents if sa.id == "worker")
    assert worker.max_turns == 18
    assert worker.permissions.allow_write is True
    assert worker.permissions.allow_shell is True
    assert "pytest" in worker.permissions.allowed_commands
    assert "rm -rf /" in worker.permissions.blocked_commands

    assert {m.id for m in bp.mcp_servers} == {"sqlite"}
    skill_ids = {s.id for s in bp.skills}
    assert "custom-skill" in skill_ids
    assert "evaluate-project" not in skill_ids
    assert "verify-setup" not in skill_ids

    imported = import_architecture_from_directory(str(ws), harness="auto")
    try:
        assert imported.diagnostics.selected_harness == "opencode_v2"
    finally:
        delete_blueprint(imported.blueprint.metadata.id)


def test_api_cli_mcp_and_transcript_opencode_v2(tmp_path: Path):
    """REST API, Typer CLI, MCP tools, and transcript parser all support `opencode_v2` cleanly."""
    init_db()
    client = TestClient(app)

    health = client.get("/api/health").json()
    assert "opencode_v2" in health["supported_harnesses"]

    status_map = client.get("/api/runs/harnesses/status").json()
    assert "opencode_v2" in status_map

    comp_resp = client.get("/api/blueprints/planner-coder-verifier/compile/opencode_v2")
    assert comp_resp.status_code == 200
    comp_json = comp_resp.json()
    assert comp_json["harness"] == "opencode_v2"
    paths = {f["relative_path"] for f in comp_json["files"]}
    assert ".opencode/plugins/harness_eval_telemetry.ts" in paths
    assert ".opencode/agents/planner.md" in paths

    exp_ws = tmp_path / "api_export_v2"
    exp_resp = client.post(
        "/api/blueprints/planner-coder-verifier/export",
        json={"harness": "opencode_v2", "target_directory": str(exp_ws)},
    )
    assert exp_resp.status_code == 200
    exp_run_id = exp_resp.json().get("run_id")
    try:
        assert (exp_ws / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file()
        assert (exp_ws / "opencode.json").is_file()
    finally:
        if exp_run_id:
            delete_run(exp_run_id)

    # CLI compile --harness opencode_v2
    cli_ws = tmp_path / "cli_v2"
    cli_res = CliRunner().invoke(
        cli_app,
        ["compile", "planner-coder-verifier", "--harness", "opencode_v2", "--output", str(cli_ws)],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert (cli_ws / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file()
    assert (cli_ws / ".opencode" / "agents" / "coder.md").is_file()

    # MCP build + compile_and_deploy_system with opencode_v2
    bp_id = "mcp-v2-test"
    build_out = json.loads(
        describe_and_build_system(
            description="Minimal API team for OpenCode V2 validation",
            target_harness="opencode_v2",
            system_id=bp_id,
        )
    )
    assert build_out["status"] == "success"
    mcp_ws = tmp_path / "mcp_v2"
    try:
        dep_out = json.loads(
            compile_and_deploy_system(
                blueprint_id=bp_id,
                harness="opencode_v2",
                target_workspace_dir=str(mcp_ws),
            )
        )
        assert dep_out["status"] == "success"
        assert (mcp_ws / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file()
    finally:
        delete_blueprint(bp_id)

    # Transcript parser handles `opencode_v2` and nested `part` token/cost/text
    ev_step = parse_stream_json_line(
        "run-v2",
        "opencode_v2",
        json.dumps(
            {
                "type": "step_finish",
                "part": {
                    "cost": 0.0042,
                    "tokens": {"input": 320, "output": 110, "cache": {"read": 80}},
                },
            }
        ),
    )
    assert ev_step is not None
    assert ev_step.input_tokens == 320
    assert ev_step.output_tokens == 110
    assert ev_step.cache_read_tokens == 80
    assert ev_step.cost_usd == pytest.approx(0.0042)

    ev_text = parse_stream_json_line(
        "run-v2",
        "opencode_v2",
        json.dumps({"type": "text", "part": {"text": "Implemented V2 changes cleanly."}}),
    )
    assert ev_text is not None
    assert ev_text.message == "Implemented V2 changes cleanly."


def test_f1_memory_grant_reconciliation_and_precedence_note():
    """F1: Reconcile stale read-only guidance on read_write grants without false-positiving on write hygiene."""
    bp = _build_v1_v2_test_blueprint(with_mcps=True)
    bp.memory_stores = [
        MemoryStoreSpec(
            id="project_memory",
            name="Project Memory",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            path=".harness-eval/memory/project_memory.md",
        ),
        MemoryStoreSpec(
            id="kg_memory",
            name="KG Memory",
            backend="mcp",
            kind="episodic",
            lifetime="persistent",
            mcp_server=MCPServerSpec(
                id="memory-kg",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-memory"],
            ),
        ),
        MemoryStoreSpec(
            id="hygiene_notes",
            name="Hygiene Notes",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            path=".harness-eval/memory/hygiene.md",
        ),
    ]
    # Planner has read_write grant on shared `project_memory` & `kg_memory` with contradictory read-only text
    planner = next(s for s in bp.subagents if s.id == "planner")
    planner.role = "Read-only codebase researcher with read-only shared memory access"
    planner.system_prompt = "Never modify source code. Never modify shared memory."
    planner.memory_access = [
        AgentMemoryBinding(
            memory_id="project_memory",
            access="read_write",
            instructions="Consult prior decisions without modifying project rules.",
        ),
        AgentMemoryBinding(
            memory_id="kg_memory",
            access="read_write",
            instructions="Read graph context only.",
        ),
        AgentMemoryBinding(
            memory_id="hygiene_notes",
            access="read_write",
            instructions="Never write secrets or raw API keys.",
        ),
    ]

    contradictions = detect_memory_grant_contradictions(bp)
    assert any("project_memory" in w for w in contradictions)
    assert any("kg_memory" in w for w in contradictions)
    assert any("role or system_prompt" in w for w in contradictions)
    # Legitimate hygiene instruction ("Never write secrets...") must NOT trigger false positive on the binding
    assert not any("Memory binding 'hygiene_notes'" in w for w in contradictions)

    mcp_warnings = _collect_blueprint_warnings(bp)
    assert len(mcp_warnings) >= len(contradictions)

    for harness in ("opencode", "opencode_v2"):
        res = compile_architecture(bp, harness=harness)  # type: ignore[arg-type]
        assert any("project_memory" in n for n in res.notes)
        fmap = {f.relative_path: f.content for f in res.files}
        ag_dir = ".opencode/agents" if harness == "opencode_v2" else ".opencode/agent"
        planner_md = fmap[f"{ag_dir}/planner.md"]
        assert "Consult prior decisions without modifying" not in planner_md
        assert "Read graph context only." not in planner_md
        assert "Never write secrets or raw API keys." in planner_md
        assert "persist only verified, concise, deduplicated" in planner_md
        assert "Query existing graph/MCP context and record only verified, concise, deduplicated entries." in planner_md
        assert "**Shared Memory Write Precedence**" in planner_md

        topo_cfg = json.loads(fmap[".harness-eval/topology_config.json"])
        planner_mem_access = {b["memory_id"]: b["instructions"] for b in topo_cfg["agent_memories"]["planner"]["memory_access"]}
        assert "without modifying" not in planner_mem_access["project_memory"]
        assert "Read graph context only" not in planner_mem_access["kg_memory"]
        assert planner_mem_access["hygiene_notes"] == "Never write secrets or raw API keys."


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_f2_scoped_file_memory_write_edit_permissions_and_importer(tmp_path: Path, harness: str):
    """F2: Read-only agents allow writes to authorized memory paths only; writable agents deny readonly memory paths."""
    bp = _build_v1_v2_test_blueprint(with_mcps=True)
    bp.memory_stores = [
        MemoryStoreSpec(
            id="project_memory",
            name="Project Memory",
            backend="file",
            kind="semantic",
            lifetime="persistent",
            path=".harness-eval/memory/project_memory.md",
        ),
        MemoryStoreSpec(
            id="session_notes",
            name="Session Notes",
            backend="file",
            kind="working",
            lifetime="session",
            path=".harness-eval/memory/session_notes.json",
        ),
    ]
    bp.orchestrator.permissions.allow_write = False
    bp.orchestrator.memory_access = [
        AgentMemoryBinding(memory_id="session_notes", access="read_write"),
        AgentMemoryBinding(memory_id="project_memory", access="read"),
    ]
    planner = next(s for s in bp.subagents if s.id == "planner")
    planner.permissions.allow_write = False
    planner.memory_access = [
        AgentMemoryBinding(memory_id="project_memory", access="read"),
    ]
    planner.private_memory = [
        MemoryStoreSpec(
            id="planner_scratch",
            name="Planner Scratch",
            backend="file",
            kind="working",
            lifetime="session",
            path=".harness-eval/memory/planner/scratch.md",
        )
    ]
    coder = next(s for s in bp.subagents if s.id == "coder")
    coder.permissions.allow_write = True
    coder.memory_access = [
        AgentMemoryBinding(memory_id="project_memory", access="read"),
        AgentMemoryBinding(memory_id="session_notes", access="read_write"),
    ]

    ws = tmp_path / f"f2_ws_{harness}"
    res = compile_architecture(bp, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
    deploy_compiled_files(res, ws)
    fmap = {f.relative_path: f.content for f in res.files}
    oc_json = json.loads(fmap["opencode.json"])

    if harness == "opencode_v2":
        planner_rules = oc_json["agents"]["planner"]["permissions"]
        assert {"action": "write", "resource": "*", "effect": "deny"} in planner_rules
        assert {"action": "write", "resource": ".harness-eval/memory/planner/scratch.md", "effect": "allow"} in planner_rules
        assert {"action": "edit", "resource": ".harness-eval/memory/planner/scratch.md", "effect": "allow"} in planner_rules
        assert {"action": "write", "resource": ".harness-eval/memory/project_memory.md", "effect": "allow"} not in planner_rules

        coder_rules = oc_json["agents"]["coder"]["permissions"]
        assert {"action": "write", "resource": "*", "effect": "allow"} in coder_rules
        assert {"action": "write", "resource": ".harness-eval/memory/project_memory.md", "effect": "deny"} in coder_rules
        assert {"action": "edit", "resource": ".harness-eval/memory/project_memory.md", "effect": "deny"} in coder_rules

        top_rules = oc_json["permissions"]
        assert {"action": "write", "resource": "*", "effect": "deny"} in top_rules
        assert {"action": "write", "resource": ".harness-eval/memory/session_notes.json", "effect": "allow"} in top_rules
    else:
        planner_cfg = oc_json["agent"]["planner"]
        assert planner_cfg["tools"]["write"] is True
        assert planner_cfg["tools"]["edit"] is True
        assert planner_cfg["tools"]["execute"] is False
        assert planner_cfg["permission"]["execute"] == "deny"
        assert planner_cfg["permission"]["write"] == {
            "*": "deny",
            ".harness-eval/memory/planner/scratch.md": "allow",
        }
        assert planner_cfg["permission"]["edit"] == {
            "*": "deny",
            ".harness-eval/memory/planner/scratch.md": "allow",
        }

        coder_cfg = oc_json["agent"]["coder"]
        assert coder_cfg["permission"]["write"] == {
            "*": "allow",
            ".harness-eval/memory/project_memory.md": "deny",
        }
        assert oc_json["permission"]["write"] == {
            "*": "deny",
            ".harness-eval/memory/session_notes.json": "allow",
        }
        assert oc_json["permission"]["edit"] == {
            "*": "deny",
            ".harness-eval/memory/session_notes.json": "allow",
        }

    # Verify hook_runner.py runtime alignment for active planner
    hook_py = ws / ".harness-eval" / "hook_runner.py"
    subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "subagent", "tool_input": {"agent": "planner"}}),
        cwd=str(ws),
        text=True,
        check=True,
    )
    # Planner allowed to write its private scratchpad, blocked on source code & readonly project_memory
    r_mem_ok = subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "write", "tool_input": {"path": ".harness-eval/memory/planner/scratch.md"}}),
        cwd=str(ws),
        text=True,
        capture_output=True,
        check=False,
    )
    assert r_mem_ok.returncode == 0
    r_src_block = subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "write", "tool_input": {"path": "src/app.py"}}),
        cwd=str(ws),
        text=True,
        capture_output=True,
        check=False,
    )
    assert r_src_block.returncode == 2
    r_ro_mem_block = subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "write", "tool_input": {"path": ".harness-eval/memory/project_memory.md"}}),
        cwd=str(ws),
        text=True,
        capture_output=True,
        check=False,
    )
    assert r_ro_mem_block.returncode == 2

    # Native importer heuristic fallback without AGENTS.md or .harness-eval/ must preserve allow_write=False!
    import shutil

    (ws / "AGENTS.md").unlink()
    shutil.rmtree(ws / ".harness-eval")
    prev = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
    imp_orch = prev.blueprint.orchestrator
    imp_planner = next(s for s in prev.blueprint.subagents if s.id == "planner")
    imp_coder = next(s for s in prev.blueprint.subagents if s.id == "coder")
    assert imp_orch.permissions.allow_write is False
    assert imp_planner.permissions.allow_write is False
    assert imp_coder.permissions.allow_write is True


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_f3_orphan_mcp_json_sweep_and_verify_setup_guidance(tmp_path: Path, harness: str):
    """F3: Deploying OpenCode sweeps orphan root `mcp.json`, and `/verify-setup` flags orphan `mcp.json`."""
    bp = _build_v1_v2_test_blueprint(with_mcps=True)
    ws = tmp_path / f"f3_ws_{harness}"
    ws.mkdir(parents=True)
    orphan_mcp = ws / "mcp.json"
    orphan_mcp.write_text(json.dumps({"mcpServers": {"stale": {"command": "echo"}}}), encoding="utf-8")

    res = compile_architecture(bp, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
    deploy_compiled_files(res, ws)

    assert not orphan_mcp.exists()
    assert (ws / "opencode.json").is_file()

    cmd_rel = ".opencode/commands/verify-setup.md" if harness == "opencode_v2" else ".opencode/command/verify-setup.md"
    verify_md = (ws / cmd_rel).read_text(encoding="utf-8")
    assert "opencode.json" in verify_md
    assert "mcp.json" in verify_md
    assert "authoritative MCP configuration" in verify_md


def test_remediation_f1_verifier_preconditions_and_verify_setup_separation(tmp_path: Path):
    """F1 Remediation: Built-in verifier handles non-git/empty-pytest preconditions and /verify-setup separates config vs workspace."""
    from app.db.storage import get_blueprint

    for bp_id in ("memory-augmented-sdlc", "memory-augmented-sdlc-react-python"):
        found = get_blueprint(bp_id)
        assert found is not None
        bp, _, _ = found
        verifier = next(s for s in bp.subagents if s.id == "verifier")
        assert "git rev-parse" in verifier.permissions.allowed_commands
        assert "git rev-parse --is-inside-work-tree" in verifier.system_prompt
        assert "--collect-only" in verifier.system_prompt
        assert "5" in verifier.system_prompt

    bp_main, _, _ = get_blueprint("memory-augmented-sdlc")  # type: ignore[misc]
    for harness in ("opencode", "opencode_v2"):
        ws = tmp_path / f"f1_rem_{harness}"
        res = compile_architecture(bp_main, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
        deploy_compiled_files(res, ws)
        cmd_rel = ".opencode/commands/verify-setup.md" if harness == "opencode_v2" else ".opencode/command/verify-setup.md"
        verify_md = (ws / cmd_rel).read_text(encoding="utf-8")
        assert "### Configuration Integrity" in verify_md
        assert "### Workspace Environment Preconditions" in verify_md
        assert "git rev-parse --is-inside-work-tree" in verify_md
        assert "pytest --collect-only" in verify_md

    # Verify deployed hook_runner.py permits verifier to run git rev-parse and pytest --collect-only
    ws_check = tmp_path / "f1_rem_opencode_v2"
    hook_py = ws_check / ".harness-eval" / "hook_runner.py"
    for prior_ag in ("planner", "coder"):
        for ev in ("PreToolUse", "PostToolUse"):
            subprocess.run(
                [sys.executable, str(hook_py), ev],
                input=json.dumps({"tool_name": "subagent", "tool_input": {"agent": prior_ag}}),
                cwd=str(ws_check),
                text=True,
                check=True,
            )
    subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "subagent", "tool_input": {"agent": "verifier"}}),
        cwd=str(ws_check),
        text=True,
        check=True,
    )
    for ok_cmd in ("git rev-parse --is-inside-work-tree", "python -m pytest --collect-only"):
        r_ok = subprocess.run(
            [sys.executable, str(hook_py), "PreToolUse"],
            input=json.dumps({"tool_name": "shell", "tool_input": {"command": ok_cmd}}),
            cwd=str(ws_check),
            text=True,
            capture_output=True,
            check=False,
        )
        assert r_ok.returncode == 0
    r_bad = subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "shell", "tool_input": {"command": "git push origin main"}}),
        cwd=str(ws_check),
        text=True,
        capture_output=True,
        check=False,
    )
    assert r_bad.returncode == 2


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_remediation_w1_narrow_readonly_mcp_memory_tools_and_importer(tmp_path: Path, harness: str):
    """W1 Remediation: Read-only MCP memory agents get narrow read tool allowlists (or generic write denies) and import back cleanly."""
    import shutil

    bp = _build_v1_v2_test_blueprint(with_mcps=True)
    bp.memory_stores = [
        MemoryStoreSpec(
            id="kg_memory",
            name="KG Memory",
            backend="mcp",
            kind="episodic",
            lifetime="persistent",
            mcp_server=MCPServerSpec(
                id="memory-kg",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-memory"],
            ),
        ),
        MemoryStoreSpec(
            id="custom_vault",
            name="Custom Vault",
            backend="mcp",
            kind="semantic",
            lifetime="persistent",
            mcp_server=MCPServerSpec(
                id="custom-vault",
                transport="stdio",
                command="uvx",
                args=["custom-vault-mcp"],
            ),
        ),
    ]
    planner = next(s for s in bp.subagents if s.id == "planner")
    planner.memory_access = [
        AgentMemoryBinding(memory_id="kg_memory", access="read"),
        AgentMemoryBinding(memory_id="custom_vault", access="read"),
    ]
    coder = next(s for s in bp.subagents if s.id == "coder")
    coder.memory_access = [
        AgentMemoryBinding(memory_id="kg_memory", access="read_write"),
    ]

    ws = tmp_path / f"w1_ws_{harness}"
    res = compile_architecture(bp, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
    deploy_compiled_files(res, ws)
    oc_json = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))

    if harness == "opencode_v2":
        planner_rules = oc_json["agents"]["planner"]["permissions"]
        assert {"action": "memory-kg_*", "resource": "*", "effect": "deny"} in planner_rules
        for ro_tool in ("read_graph", "search_nodes", "open_nodes"):
            assert {"action": f"memory-kg_{ro_tool}", "resource": "*", "effect": "allow"} in planner_rules
        assert {"action": "custom-vault_*", "resource": "*", "effect": "allow"} in planner_rules
        assert {"action": "custom-vault_create_*", "resource": "*", "effect": "deny"} in planner_rules
        assert {"action": "custom-vault_delete_*", "resource": "*", "effect": "deny"} in planner_rules

        coder_rules = oc_json["agents"]["coder"]["permissions"]
        assert {"action": "memory-kg_*", "resource": "*", "effect": "allow"} in coder_rules
        assert {"action": "memory-kg_read_graph", "resource": "*", "effect": "allow"} not in coder_rules
    else:
        planner_cfg = oc_json["agent"]["planner"]
        assert planner_cfg["tools"]["memory-kg*"] is True
        assert planner_cfg["permission"]["memory-kg_*"] == "deny"
        assert planner_cfg["permission"]["memory-kg_read_graph"] == "allow"
        assert planner_cfg["permission"]["memory-kg_search_nodes"] == "allow"
        assert planner_cfg["permission"]["memory-kg_open_nodes"] == "allow"
        assert planner_cfg["permission"]["custom-vault_*"] == "allow"
        assert planner_cfg["permission"]["custom-vault_create_*"] == "deny"
        assert planner_cfg["permission"]["custom-vault_delete_*"] == "deny"

        coder_cfg = oc_json["agent"]["coder"]
        assert coder_cfg["permission"]["memory-kg_*"] == "allow"
        assert "memory-kg_read_graph" not in coder_cfg["permission"]

    # Heuristic fallback import without AGENTS.md / .harness-eval must still detect memory-kg & custom-vault on planner
    (ws / "AGENTS.md").unlink()
    shutil.rmtree(ws / ".harness-eval")
    prev = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
    imp_planner = next(s for s in prev.blueprint.subagents if s.id == "planner")
    assert "memory-kg" in imp_planner.mcp_servers
    assert "custom-vault" in imp_planner.mcp_servers


def test_remediation_w2_allow_write_false_memory_prose_and_skill_mirror_note():
    """W2 Remediation: allow_write=False clarifies read_write memory path exceptions, and AGENTS.md notes OpenCode skill command mirrors."""
    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    bp.memory_stores = [
        MemoryStoreSpec(
            id="planner_notes",
            name="Planner Notes",
            backend="file",
            kind="working",
            lifetime="session",
            path=".harness-eval/memory/planner_notes.md",
        )
    ]
    planner = next(s for s in bp.subagents if s.id == "planner")
    planner.permissions.allow_write = False
    planner.memory_access = [AgentMemoryBinding(memory_id="planner_notes", access="read_write")]

    bp.subagents.append(
        SubagentSpec(
            id="strict_ro",
            name="Strict RO",
            role="Zero-write reviewer",
            model="fast",
            system_prompt="Review only.",
            tools=["read"],
            permissions=AgentPermissions(allow_write=False, allow_shell=False, allow_network=False),
            max_turns=8,
        )
    )

    for harness, expected_cmd_dir in (("opencode", ".opencode/command/"), ("opencode_v2", ".opencode/commands/")):
        res = compile_architecture(bp, harness=harness)  # type: ignore[arg-type]
        fmap = {f.relative_path: f.content for f in res.files}
        ag_dir = ".opencode/agents" if harness == "opencode_v2" else ".opencode/agent"
        planner_md = fmap[f"{ag_dir}/planner.md"]
        strict_md = fmap[f"{ag_dir}/strict_ro.md"]
        assert "source/workspace files read-only; writes permitted ONLY to declared `read_write` memory paths: `.harness-eval/memory/planner_notes.md`" in planner_md
        assert "source/workspace files read-only" not in strict_md
        assert "`allow_write=False`, `allow_shell=False`" in strict_md
        assert f"mirrored as `/<slug>` slash commands under `{expected_cmd_dir}`" in fmap["AGENTS.md"]


def test_remediation_w3_portable_mcp_workspace_root_cwd(tmp_path: Path):
    """W3 Remediation: Drop unnecessary cd/shell wrapper when stdio MCP cwd points to workspace root; retain for subdirs."""
    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    bp.mcp_servers = [
        MCPServerSpec(id="mcp_ws_root", transport="stdio", command="npx", args=["-y", "srv-root"], cwd="${WORKSPACE}"),
        MCPServerSpec(id="mcp_dot", transport="stdio", command="uvx", args=["srv-dot"], cwd="."),
        MCPServerSpec(id="mcp_subdir", transport="stdio", command="python", args=["-m", "app.mcp"], cwd="${WORKSPACE}/backend"),
    ]
    bp.orchestrator.mcp_servers = ["mcp_ws_root", "mcp_dot", "mcp_subdir"]

    ws = tmp_path / "w3_ws"
    for harness in ("opencode", "opencode_v2"):
        res = compile_architecture(bp, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
        oc_json = json.loads(next(f.content for f in res.files if f.relative_path == "opencode.json"))
        mcp_map = oc_json["mcp"]["servers"] if harness == "opencode_v2" else oc_json["mcp"]

        assert mcp_map["mcp_ws_root"]["command"] == ["npx", "-y", "srv-root"]
        assert mcp_map["mcp_dot"]["command"] == ["uvx", "srv-dot"]
        assert len(mcp_map["mcp_subdir"]["command"]) > 1
        subdir_cmd_str = " ".join(mcp_map["mcp_subdir"]["command"])
        assert "backend" in subdir_cmd_str
        assert any("mcp_subdir" in note and "shell-wrapped command emulation" in note for note in res.notes)
        assert not any("mcp_ws_root" in note for note in res.notes)
        assert not any("mcp_dot" in note for note in res.notes)


def test_remediation_w4_shell_allowlist_chaining_hardening(tmp_path: Path):
    """W4 Remediation: Shell allowlists emit exact + space-arg rules with metacharacter denies, enforced in hook_runner & importer."""
    import shutil

    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    coder = next(s for s in bp.subagents if s.id == "coder")
    coder.permissions.allowed_commands = ["pytest", "git status"]
    coder.permissions.blocked_commands = ["rm -rf /"]

    ws = tmp_path / "w4_ws"
    res = compile_architecture(bp, harness="opencode_v2", workspace_dir=str(ws))
    deploy_compiled_files(res, ws)
    oc_json = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    coder_rules = oc_json["agents"]["coder"]["permissions"]

    assert {"action": "shell", "resource": "pytest", "effect": "allow"} in coder_rules
    assert {"action": "shell", "resource": "pytest *", "effect": "allow"} in coder_rules
    assert {"action": "shell", "resource": "git status", "effect": "allow"} in coder_rules
    assert {"action": "shell", "resource": "git status *", "effect": "allow"} in coder_rules
    assert {"action": "shell", "resource": "pytest*", "effect": "allow"} not in coder_rules
    for bad_res in ("*&&*", "*||*", "*;*", "*|*", "*`*", "*$(*"):
        assert {"action": "shell", "resource": bad_res, "effect": "deny"} in coder_rules

    hook_py = ws / ".harness-eval" / "hook_runner.py"
    for ev in ("PreToolUse", "PostToolUse"):
        subprocess.run(
            [sys.executable, str(hook_py), ev],
            input=json.dumps({"tool_name": "subagent", "tool_input": {"agent": "planner"}}),
            cwd=str(ws),
            text=True,
            check=True,
        )
    subprocess.run(
        [sys.executable, str(hook_py), "PreToolUse"],
        input=json.dumps({"tool_name": "subagent", "tool_input": {"agent": "coder"}}),
        cwd=str(ws),
        text=True,
        check=True,
    )
    for ok_cmd in ("pytest", "pytest -v", "git status -s"):
        r_ok = subprocess.run(
            [sys.executable, str(hook_py), "PreToolUse"],
            input=json.dumps({"tool_name": "shell", "tool_input": {"command": ok_cmd}}),
            cwd=str(ws),
            text=True,
            capture_output=True,
            check=False,
        )
        assert r_ok.returncode == 0, f"Expected allow for {ok_cmd!r}, got stderr={r_ok.stderr}"

    for bad_cmd in (
        "pytest_evil",
        "pytest && echo pwned",
        "pytest || echo pwned",
        "pytest; ls",
        "pytest | cat",
        "pytest `id`",
        "pytest $(id)",
        "pytest\necho pwned",
    ):
        r_bad = subprocess.run(
            [sys.executable, str(hook_py), "PreToolUse"],
            input=json.dumps({"tool_name": "shell", "tool_input": {"command": bad_cmd}}),
            cwd=str(ws),
            text=True,
            capture_output=True,
            check=False,
        )
        assert r_bad.returncode == 2, f"Expected block (2) for {bad_cmd!r}, got {r_bad.returncode}"

    # Native V2 import strips synthetic metacharacter denies and deduplicates exact + space-arg rules
    (ws / "AGENTS.md").unlink()
    shutil.rmtree(ws / ".harness-eval")
    prev = preview_import_directory(str(ws), harness="opencode_v2")
    imp_coder = next(s for s in prev.blueprint.subagents if s.id == "coder")
    assert imp_coder.permissions.allowed_commands == ["pytest", "git status"]
    assert imp_coder.permissions.blocked_commands == ["rm -rf /"]


def test_remediation_optional_hygiene_commands_extdir_and_skill_spaces():
    """Optional Hygiene: topology_config.commands reflects enabled effective commands, external_directory is ask, and skill filenames normalize trailing spaces."""
    from app.schemas.blueprint import SkillFileSpec

    sf_trailing = SkillFileSpec(path="references/guide .md", content="# Guide\n")
    assert sf_trailing.path == "references/guide.md"

    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    bp.commands = [
        CommandSpec(id="verify-setup", enabled=False),
        CommandSpec(id="custom-check", description="Custom", prompt="Run check"),
    ]
    bp.skills = [
        SkillSpec(
            id="spaced-skill",
            name="Spaced Skill",
            description="Skill with space in reference filename",
            instructions="Read `references/my guide.md`.",
            files=[SkillFileSpec(path="references/my guide.md", content="# My Guide\n")],
        )
    ]

    for harness in ("opencode", "opencode_v2"):
        res = compile_architecture(bp, harness=harness)  # type: ignore[arg-type]
        fmap = {f.relative_path: f.content for f in res.files}
        oc_json = json.loads(fmap["opencode.json"])
        if harness == "opencode_v2":
            assert {"action": "external_directory", "resource": "*", "effect": "ask"} in oc_json["permissions"]
        else:
            assert oc_json["permission"]["external_directory"] == "ask"

        topo_cfg = json.loads(fmap[".harness-eval/topology_config.json"])
        cmd_ids = [c["id"] for c in topo_cfg["commands"]]
        assert cmd_ids == ["evaluate-project", "custom-check"]
        assert "verify-setup" not in cmd_ids
        assert any("contains spaces in its filename" in note for note in res.notes)


@pytest.mark.parametrize("harness", ["opencode", "opencode_v2"])
def test_opencode_windows_console_suppression_and_startup_idle_guard(tmp_path: Path, harness: str):
    """Verify Windows console-suppression flags, backend/.venv discovery, startup session.idle guard, and MCP cwd round-trip."""
    import os
    import shutil

    bp = _build_v1_v2_test_blueprint(with_mcps=False)
    bp.mcp_servers = [
        MCPServerSpec(
            id="win-backend-srv",
            description="Windows cwd MCP server",
            transport="stdio",
            command="python",
            args=["-m", "my_srv"],
            cwd="D:\\Work\\My Repo\\backend",
        )
    ]
    bp.orchestrator.mcp_servers = ["win-backend-srv"]
    bp.topology.edges = []

    ws = tmp_path / f"win_hide_{harness}"
    res = compile_architecture(bp, harness=harness, run_id=f"win-hide-{harness}", workspace_dir=str(ws))  # type: ignore[arg-type]
    deploy_compiled_files(res, ws)

    is_v2 = harness == "opencode_v2"
    plugin_rel = ".opencode/plugins/harness_eval_telemetry.ts" if is_v2 else ".opencode/plugin/harness_eval_telemetry.ts"
    ts_code = (ws / plugin_rel).read_text(encoding="utf-8")

    # 1. TS plugin Windows console suppression + backend/.venv candidates + startup idle guard
    assert 'path.join(workDir, "backend", ".venv", "Scripts", "python.exe")' in ts_code
    assert 'path.join(workDir, "backend", ".venv", "bin", "python")' in ts_code
    assert 'process.platform === "win32" ? ["python", "python3"] : ["python3", "python"]' in ts_code
    assert ts_code.count("windowsHide: true") >= 2
    assert "let lastHandledStopSeq = 0;" in ts_code
    assert "let lastHandledStopSeq = -1;" not in ts_code

    # 2. hook_runner.py deterministic gate includes CREATE_NO_WINDOW
    hook_py_code = (ws / ".harness-eval" / "hook_runner.py").read_text(encoding="utf-8")
    assert 'getattr(subprocess, "CREATE_NO_WINDOW", 0)' in hook_py_code

    # 3. opencode.json Windows cwd MCP wrapper includes -WindowStyle Hidden and round-trips via preview_import_directory
    oc_json = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    mcp_cfg = oc_json["mcp"]["servers"] if is_v2 else oc_json["mcp"]
    win_cmd = mcp_cfg["win-backend-srv"]["command"]
    assert win_cmd[:7] == [
        "powershell",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-Command",
    ]
    assert "Set-Location -LiteralPath 'D:\\Work\\My Repo\\backend'" in win_cmd[7]

    prev = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
    imp_srv = next(m for m in prev.blueprint.mcp_servers if m.id == "win-backend-srv")
    assert imp_srv.command == "python"
    assert imp_srv.args == ["-m", "my_srv"]
    assert imp_srv.cwd == "D:\\Work\\My Repo\\backend"

    # 4. Execute the generated TS plugin under Node (when --experimental-strip-types is available)
    #    to verify startup session.idle is guarded while prompt/tool turns invoke Stop cleanly.
    node_bin = shutil.which("node")
    if node_bin:
        probe = subprocess.run(
            [node_bin, "--experimental-strip-types", "-e", "const x: number = 1;"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            (ws / "package.json").write_text('{"type": "module"}', encoding="utf-8")
            telemetry_log = ws / ".harness-eval" / "telemetry.jsonl"
            if telemetry_log.exists():
                telemetry_log.unlink()

            plugin_url = (ws / plugin_rel).resolve().as_uri()
            telemetry_log_js = json.dumps(str(telemetry_log))
            count_helper_js = f"""
import fs from "node:fs";
const countStopEvents = () => {{
  if (!fs.existsSync({telemetry_log_js})) return 0;
  return fs
    .readFileSync({telemetry_log_js}, "utf-8")
    .split(/\\r?\\n/)
    .filter((l) => l.trim())
    .map((l) => JSON.parse(l))
    .filter((ev) => ev.event_type === "SessionStop").length;
}};
"""
            if is_v2:
                driver_js = f"""
import assert from "node:assert/strict";
import plugin from {json.dumps(plugin_url)};
{count_helper_js}

let execBeforeCb = null;
let stoppingCb = null;
let busCb = null;

await plugin.setup({{
  location: {{ directory: {json.dumps(str(ws))} }},
  tool: {{
    hook: async (name, cb) => {{
      if (name === "execute.before") execBeforeCb = cb;
    }},
  }},
  session: {{
    hook: async (name, cb) => {{
      if (name === "experimental.stopping") stoppingCb = cb;
    }},
  }},
  bus: {{
    subscribe: async (cb) => {{
      busCb = cb;
    }},
  }},
}});

// Startup session.idle & empty experimental.stopping must NOT trigger Stop
await busCb({{ type: "session.idle", properties: {{}} }});
await stoppingCb({{}});
assert.equal(countStopEvents(), 0);

// Turn 1: Pure-text turn (prompt event with zero tool calls) -> Stop fires once
await busCb({{ type: "message.updated", properties: {{ prompt: "Hello V2" }} }});
await busCb({{ type: "session.idle", properties: {{}} }});
await busCb({{ type: "session.idle", properties: {{}} }});
assert.equal(countStopEvents(), 1);

// Turn 2: Tool turn (execute.before -> experimental.stopping -> session.idle) -> Stop fires once
await execBeforeCb({{ tool: "read", input: {{ path: "README.md" }} }});
await stoppingCb({{}});
await busCb({{ type: "session.idle", properties: {{}} }});
assert.equal(countStopEvents(), 2);

// Turn 3: Pure-text turn via experimental.stopping prompt -> session.idle -> Stop fires once
await stoppingCb({{ prompt: "Follow-up question" }});
await busCb({{ type: "session.idle", properties: {{}} }});
assert.equal(countStopEvents(), 3);
"""
            else:
                driver_js = f"""
import assert from "node:assert/strict";
import {{ HarnessForgeEvalPlugin }} from {json.dumps(plugin_url)};
{count_helper_js}

const hooks = await HarnessForgeEvalPlugin({{ directory: {json.dumps(str(ws))} }});

// Startup session.idle (turnSeq === 0) must NOT trigger Stop
await hooks.event({{ event: {{ type: "session.idle", properties: {{}} }} }});
assert.equal(countStopEvents(), 0);

// Turn 1: Pure-text turn (user prompt with zero tool calls) -> Stop fires once
await hooks.event({{ event: {{ type: "message.updated", properties: {{ role: "user", text: "Hello V1" }} }} }});
await hooks.event({{ event: {{ type: "session.idle", properties: {{}} }} }});
await hooks.event({{ event: {{ type: "session.idle", properties: {{}} }} }});
assert.equal(countStopEvents(), 1);

// Turn 2: Tool turn -> Stop fires once
await hooks["tool.execute.before"]({{ tool: "read", args: {{ path: "README.md" }} }}, {{}});
await hooks.event({{ event: {{ type: "session.idle", properties: {{}} }} }});
assert.equal(countStopEvents(), 2);

// Turn 3: Repeated identical user prompt with zero tool calls -> Stop still fires once
await hooks.event({{ event: {{ type: "message.updated", properties: {{ role: "user", text: "Hello V1" }} }} }});
await hooks.event({{ event: {{ type: "session.idle", properties: {{}} }} }});
assert.equal(countStopEvents(), 3);
"""

            driver_path = ws / "_test_plugin_driver.mjs"
            driver_path.write_text(driver_js, encoding="utf-8")
            env = os.environ.copy()
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
            run_res = subprocess.run(
                [node_bin, "--experimental-strip-types", str(driver_path)],
                cwd=str(ws),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert run_res.returncode == 0, f"Node driver failed: stdout={run_res.stdout}\nstderr={run_res.stderr}"

            assert telemetry_log.is_file()
            stop_events = [
                json.loads(line)
                for line in telemetry_log.read_text(encoding="utf-8").splitlines()
                if line.strip() and json.loads(line).get("event_type") == "SessionStop"
            ]
            assert len(stop_events) == 3

