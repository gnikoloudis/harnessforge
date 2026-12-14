"""Tests for unified built-in & custom slash commands, templating, compilation, runtime bypass, API, and MCP."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient

from app.commands import (
    BUILTIN_COMMAND_IDS,
    BUILTIN_COMMANDS,
    TEMPLATE_VARIABLES,
    is_command_assigned_to_agent,
    is_command_override_default,
    render_command_template,
    resolve_bypass_stop_gate_commands,
    resolve_commands_for_agent,
    resolve_effective_commands,
    resolve_primary_entry_agent,
)
from app.compilers import compile_architecture, deploy_compiled_files
from app.db.storage import blueprint_to_yaml, get_blueprint, yaml_to_blueprint
from app.main import app
from app.mcp.server import _collect_blueprint_warnings
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentPermissions,
    BlueprintMetadata,
    CommandSpec,
    OrchestratorSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
)


def _sample_blueprint(*, commands=None, skills=None) -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id="cmd-demo",
            name="Command Demo Harness",
            version="1.0.0",
            description="Sample multi-agent blueprint for command testing",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            name="Lead Orchestrator",
            role="Coordinates planner and coder",
            model="fast",
            system_prompt="Coordinate tasks cleanly.",
            tools=["read", "grep", "glob", "subagent"],
        ),
        subagents=[
            SubagentSpec(
                id="planner",
                name="Planner",
                role="Plans architecture",
                model="reasoning",
                system_prompt="Draft plans.",
                tools=["read", "grep"],
                permissions=AgentPermissions(allow_write=False, allow_shell=False),
            ),
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements changes",
                model="coding",
                system_prompt="Write code.",
                tools=["read", "write", "edit", "bash"],
                permissions=AgentPermissions(allow_write=True, allow_shell=True),
            ),
        ],
        skills=list(skills or []),
        commands=list(commands or []),
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            enforcement_mode="dual",
            entry_node="lead_orch",
            edges=[
                TopologyEdge(id="e1", source="lead_orch", target="planner"),
                TopologyEdge(id="e2", source="planner", target="coder"),
            ],
        ),
    )


def test_builtin_catalog_and_sparse_override_resolution():
    assert [c.id for c in BUILTIN_COMMANDS] == ["verify-setup", "evaluate-project"]
    assert BUILTIN_COMMAND_IDS == frozenset({"verify-setup", "evaluate-project"})
    for b in BUILTIN_COMMANDS:
        assert b.default_bypass_stop_gates is True
        assert b.default_agent is None
        assert b.default_assigned_agents == []

    bp_default = _sample_blueprint()
    eff_default = resolve_effective_commands(bp_default)
    assert [c.id for c in eff_default] == ["verify-setup", "evaluate-project"]
    assert all(c.is_builtin and not c.is_customized and c.bypass_stop_gates for c in eff_default)
    assert resolve_bypass_stop_gate_commands(bp_default) == ["verify-setup", "evaluate-project"]

    # Sparse overrides: disable verify-setup, restrict evaluate-project to planner & disable bypass, add custom cmd
    bp_custom = _sample_blueprint(
        commands=[
            CommandSpec(id="verify-setup", enabled=False),
            CommandSpec(
                id="evaluate-project",
                assigned_agents=["planner"],
                bypass_stop_gates=False,
            ),
            CommandSpec(
                id="/ship-check",
                description="Quick read-only ship check for {{architecture_name}}",
                prompt="Inspect status and report $ARGUMENTS",
                assigned_agents=["lead_orch", "coder"],
                bypass_stop_gates=True,
            ),
        ]
    )
    enabled_only = resolve_effective_commands(bp_custom, include_disabled=False)
    assert [c.id for c in enabled_only] == ["evaluate-project", "ship-check"]
    eval_cmd, ship_cmd = enabled_only
    assert eval_cmd.is_builtin is True
    assert eval_cmd.is_customized is True
    assert "Diagnostic evaluation" in eval_cmd.description or "{{architecture_name}}" in eval_cmd.description
    assert eval_cmd.assigned_agents == ["planner"]
    assert eval_cmd.bypass_stop_gates is False
    assert ship_cmd.is_builtin is False
    assert ship_cmd.source == "custom"
    assert ship_cmd.bypass_stop_gates is True

    all_incl_disabled = resolve_effective_commands(bp_custom, include_disabled=True)
    assert [c.id for c in all_incl_disabled] == ["verify-setup", "evaluate-project", "ship-check"]
    assert all_incl_disabled[0].enabled is False
    assert all_incl_disabled[0].is_customized is True

    # Agent scoping & primary resolution
    assert resolve_bypass_stop_gate_commands(bp_custom) == ["ship-check"]
    assert [c.id for c in resolve_commands_for_agent(bp_custom, "planner")] == ["evaluate-project"]
    assert [c.id for c in resolve_commands_for_agent(bp_custom, "lead_orch")] == ["ship-check"]
    assert resolve_primary_entry_agent(eval_cmd) == "planner"  # len(assigned_agents) == 1
    assert resolve_primary_entry_agent(ship_cmd) is None  # multiple assigned & no explicit agent

    explicit_primary = CommandSpec(
        id="multi",
        description="Multi",
        prompt="Run",
        agent="coder",
        assigned_agents=["planner", "coder"],
    )
    assert resolve_primary_entry_agent(explicit_primary) == "coder"
    assert is_command_assigned_to_agent(explicit_primary, "planner") is True
    assert is_command_assigned_to_agent(explicit_primary, "unknown") is False

    # Default override detection
    assert is_command_override_default(CommandSpec(id="verify-setup")) is True
    assert is_command_override_default(CommandSpec(id="verify-setup", enabled=False)) is False
    assert is_command_override_default(CommandSpec(id="ship-check", prompt="x")) is False


def test_render_command_template_single_pass_and_passthrough():
    bp = _sample_blueprint(
        skills=[SkillSpec(id="api-style", name="API Style", description="REST conventions", instructions="Check REST")]
    )
    bp.orchestrator.name = "Orch {{subagents}} Name"
    token_names = {v.name for v in TEMPLATE_VARIABLES}
    assert {
        "architecture_name",
        "architecture_id",
        "orchestrator",
        "subagents",
        "skills",
        "commands",
        "config_file",
        "plugin_prefix",
        "plugin_manifest_note",
        "harness",
        "ARGUMENTS",
    }.issubset(token_names)

    template = (
        "Arch={{architecture_name}}|ID={{architecture_id}}|Harness={{harness}}|"
        "Cfg={{config_file}}|Prefix={{plugin_prefix}}|Note={{plugin_manifest_note}}|"
        "Orch={{orchestrator}}|Subs={{subagents}}|Skills={{skills}}|Cmds={{commands}}|"
        "Unknown={{unknown_token}}|Env=${WORKSPACE}|Brace={env:KEY}|JSON={\"a\": 1}|Args=$ARGUMENTS"
    )

    rendered_cc = render_command_template(template, bp, "claude_code")
    assert "Cfg=CLAUDE.md" in rendered_cc
    assert "Prefix=.claude" in rendered_cc
    assert "Note=|" in rendered_cc
    assert "Orch=`lead_orch`" in rendered_cc
    assert "Subs=`planner`, `coder`" in rendered_cc
    assert "Skills=`/api-style`" in rendered_cc
    assert "Cmds=`/verify-setup`, `/evaluate-project`" in rendered_cc
    assert "Unknown={{unknown_token}}" in rendered_cc
    assert "Env=${WORKSPACE}" in rendered_cc
    assert "Brace={env:KEY}" in rendered_cc
    assert 'JSON={"a": 1}' in rendered_cc
    assert "Args=$ARGUMENTS" in rendered_cc

    rendered_oc = render_command_template(template, bp, "opencode")
    assert "Cfg=AGENTS.md" in rendered_oc
    assert "Prefix=.opencode" in rendered_oc
    assert "Orch=`@lead_orch`" in rendered_oc
    assert "Subs=`@planner`, `@coder`" in rendered_oc

    rendered_oc2 = render_command_template(
        "{{config_file}}|{{agents_dir}}|{{commands_dir}}|{{plugins_dir}}|{{orchestrator}}",
        bp,
        "opencode_v2",
    )
    assert rendered_oc2 == "AGENTS.md|.opencode/agents/|.opencode/commands/|.opencode/plugins/|`@lead_orch`"
    rendered_oc1_dirs = render_command_template(
        "{{config_file}}|{{agents_dir}}|{{commands_dir}}|{{plugins_dir}}|{{orchestrator}}",
        bp,
        "opencode",
    )
    assert rendered_oc1_dirs == "AGENTS.md|.opencode/agent/|.opencode/command/|.opencode/plugin/|`@lead_orch`"

    rendered_agy = render_command_template(template, bp, "antigravity")
    assert "Cfg=GEMINI.md" in rendered_agy
    assert "Prefix=.agents/plugins/cmd-demo" in rendered_agy
    assert "plugin.json" in rendered_agy


def test_command_schema_dedup_and_yaml_compaction():
    bp = _sample_blueprint(
        commands=[
            CommandSpec(
                id="  /verify-setup  ",
                description=None,  # type: ignore[arg-type]
                prompt=None,  # type: ignore[arg-type]
                agent="   ",
                assigned_agents=[" planner ", "coder", "planner", ""],
                enabled=None,  # type: ignore[arg-type]
                bypass_stop_gates=None,
            ),
            CommandSpec(
                id="verify-setup",
                description="duplicate ignored cleanly",
            ),
            CommandSpec(
                id="custom-audit",
                description="Audit codebase",
                prompt="Run audit",
            ),
        ]
    )
    assert len(bp.commands) == 2
    assert bp.commands[0].id == "verify-setup"
    assert bp.commands[0].agent is None
    assert bp.commands[0].assigned_agents == ["planner", "coder"]
    assert bp.commands[0].enabled is True

    yaml_text = blueprint_to_yaml(bp)
    assert "bypass_stop_gates" not in yaml_text
    assert "enabled:" not in yaml_text
    assert "description:" not in yaml_text.split("id: verify-setup")[1].split("id: custom-audit")[0]

    reloaded = yaml_to_blueprint(yaml_text)
    assert [c.id for c in reloaded.commands] == ["verify-setup", "custom-audit"]
    assert reloaded.commands[0].assigned_agents == ["planner", "coder"]
    assert reloaded.commands[0].bypass_stop_gates is None


def test_tba_curated_blueprints_include_generate_tba_pack():
    for bp_id in ("technical-business-analyst", "technical-business-analyst-v1_1_0"):
        loaded = get_blueprint(bp_id)
        assert loaded is not None
        bp = loaded[0]
        cmd_map = {c.id: c for c in bp.commands}
        assert "generate-tba-pack" in cmd_map
        tba_cmd = cmd_map["generate-tba-pack"]
        assert tba_cmd.agent == "root_orchestrator"
        assert tba_cmd.assigned_agents == ["root_orchestrator"]
        assert tba_cmd.enabled is True
        assert tba_cmd.bypass_stop_gates is False
        assert "{{config_file}}" in tba_cmd.prompt

        for harness in ("claude_code", "opencode", "opencode_v2", "antigravity"):
            comp = compile_architecture(bp, harness=harness)
            paths = {f.relative_path for f in comp.files}
            if harness == "claude_code":
                assert ".claude/commands/generate-tba-pack.md" in paths
            elif harness == "opencode":
                assert ".opencode/command/generate-tba-pack.md" in paths
            elif harness == "opencode_v2":
                assert ".opencode/commands/generate-tba-pack.md" in paths
            else:
                assert f".agents/plugins/{bp.metadata.id}/skills/generate-tba-pack/SKILL.md" in paths


def test_cross_harness_compilation_skill_override_and_scoping():
    bp = _sample_blueprint(
        skills=[
            SkillSpec(
                id="colliding-cmd",
                name="Colliding Skill",
                description="Skill description",
                instructions="Skill body text",
            )
        ],
        commands=[
            CommandSpec(id="verify-setup", enabled=False),
            CommandSpec(
                id="evaluate-project",
                assigned_agents=["lead_orch", "planner"],
            ),
            CommandSpec(
                id="colliding-cmd",
                description="Explicit command wins description",
                prompt="Explicit command body wins",
                agent="coder",
                assigned_agents=["coder"],
                bypass_stop_gates=False,
            ),
        ],
    )

    for harness, root_doc, cmd_prefix, planner_path in (
        ("claude_code", "CLAUDE.md", ".claude/commands", ".claude/agents/planner.md"),
        ("opencode", "AGENTS.md", ".opencode/command", ".opencode/agent/planner.md"),
        ("opencode_v2", "AGENTS.md", ".opencode/commands", ".opencode/agents/planner.md"),
        (
            "antigravity",
            "GEMINI.md",
            f".agents/plugins/{bp.metadata.id}/skills",
            f".agents/plugins/{bp.metadata.id}/agents/planner.md",
        ),
    ):
        comp = compile_architecture(bp, harness=harness)
        rel_paths = [f.relative_path for f in comp.files]
        # Zero duplicate relative_path entries even when explicit command overrides skill mirror
        assert len(rel_paths) == len(set(rel_paths))
        files_map = {f.relative_path: f.content for f in comp.files}

        # Disabled verify-setup must NOT be emitted
        assert not any("verify-setup" in p for p in files_map)

        # Colliding command overrides skill mirror cleanly
        cmd_path = (
            f"{cmd_prefix}/colliding-cmd/SKILL.md"
            if harness == "antigravity"
            else f"{cmd_prefix}/colliding-cmd.md"
        )
        assert cmd_path in files_map
        assert "Explicit command body wins" in files_map[cmd_path]
        assert "Skill body text" not in files_map[cmd_path]

        # Built-in evaluate-project is rendered & has no raw {{vars}}
        eval_path = (
            f"{cmd_prefix}/evaluate-project/SKILL.md"
            if harness == "antigravity"
            else f"{cmd_prefix}/evaluate-project.md"
        )
        assert eval_path in files_map
        assert "{{" not in files_map[eval_path]
        assert "$ARGUMENTS" in files_map[eval_path]

        # Root doc preserves Section 1 tools line & emits Assigned Commands + Section 5b
        root_md = files_map[root_doc]
        assert "- **Tools**:" in root_md and "| **Assigned Skills**:" in root_md and "| **MCP Servers**:" in root_md
        assert "- **Assigned Commands**: `/evaluate-project`" in root_md
        assert "## 5b. Executable Slash Commands" in root_md
        assert "**`/evaluate-project`** *([Built-in] | Stop-gate bypass)*" in root_md
        assert "| **Assigned to**: `lead_orch`, `planner`" in root_md
        assert "**`/colliding-cmd`** *([Custom] | Primary: `coder`)*" in root_md

        # Planner gets ## Assigned Commands; Coder gets colliding-cmd
        planner_md = files_map[planner_path]
        assert "## Assigned Commands" in planner_md
        assert "`/evaluate-project`" in planner_md
        assert "`/colliding-cmd`" not in planner_md

        if harness in ("opencode", "opencode_v2"):
            assert "agent: coder\n" in files_map[cmd_path]
            assert "> Assigned Agents: `lead_orch`, `planner`" in files_map[eval_path]


def _run_stop_hook(ws: Path, user_input: str) -> str:
    hook_py = ws / ".harness-eval" / "hook_runner.py"
    state_path = ws / ".harness-eval" / "state.json"
    if state_path.is_file():
        st = json.loads(state_path.read_text(encoding="utf-8"))
        st["stop_warned"] = False
        state_path.write_text(json.dumps(st), encoding="utf-8")
    payload = json.dumps({"lastUserInput": user_input})
    proc = subprocess.run(
        [sys.executable, "-W", "error", str(hook_py), "Stop"],
        input=payload,
        text=True,
        capture_output=True,
        cwd=str(ws),
        check=False,
    )
    if proc.returncode == 0:
        out = proc.stdout.strip()
        if not out:
            return "allow"
        data = json.loads(out)
        return str(data.get("decision") or "allow")
    assert proc.returncode == 2, f"Unexpected exit code {proc.returncode}: {proc.stderr}"
    return "block"


def test_dynamic_stop_gate_bypass_hook_runner(tmp_path: Path):
    # Case 1: verify-setup disabled, evaluate-project keeps bypass, custom quick-diag enables bypass
    bp = _sample_blueprint(
        commands=[
            CommandSpec(id="verify-setup", enabled=False),
            CommandSpec(
                id="quick-diag",
                description="Fast diagnostic",
                prompt="Run quick diag",
                bypass_stop_gates=True,
            ),
            CommandSpec(
                id="full-build",
                description="Full build",
                prompt="Run full build",
                bypass_stop_gates=False,
            ),
        ]
    )
    ws = tmp_path / "stop_hook_ws"
    compiled = compile_architecture(bp, harness="claude_code", workspace_dir=str(ws))
    deploy_compiled_files(compiled, ws)

    topo_cfg = json.loads((ws / ".harness-eval" / "topology_config.json").read_text(encoding="utf-8"))
    assert topo_cfg["bypass_stop_gate_commands"] == ["evaluate-project", "quick-diag"]
    assert {c["id"] for c in topo_cfg["commands"]} == {"evaluate-project", "quick-diag", "full-build"}

    # Disabled verify-setup no longer bypasses Stop gate
    assert _run_stop_hook(ws, "please run /verify-setup") == "block"

    # evaluate-project still bypasses; boundary prevents false match on /evaluate-project-v2 or /api/evaluate-project
    assert _run_stop_hook(ws, "/evaluate-project") == "allow"
    assert _run_stop_hook(ws, "Please run evaluate project on src/") == "allow"
    assert _run_stop_hook(ws, "Please run /evaluate-project-v2") == "block"
    assert _run_stop_hook(ws, "GET /api/evaluate-project") == "block"

    # Custom bypass command works via slash, bare slug, and spaced form
    assert _run_stop_hook(ws, "run /quick-diag") == "allow"
    assert _run_stop_hook(ws, "run quick diag now") == "allow"

    # Non-bypass custom command enforces topology gate
    assert _run_stop_hook(ws, "/full-build") == "block"


def test_api_builtin_commands_export_and_mcp_warnings(monkeypatch, tmp_path: Path):
    client = TestClient(app)
    resp = client.get("/api/blueprints/builtin-commands")
    assert resp.status_code == 200
    data = resp.json()
    assert [c["id"] for c in data["commands"]] == ["verify-setup", "evaluate-project"]
    assert any(v["token"] == "{{architecture_name}}" for v in data["template_variables"])
    assert any(v["token"] == "$ARGUMENTS" for v in data["template_variables"])

    # Export receipt installed_commands reflects effective commands (omits disabled built-in, includes custom)
    bp = _sample_blueprint(
        skills=[SkillSpec(id="colliding", name="Colliding", description="d", instructions="i")],
        commands=[
            CommandSpec(id="verify-setup", enabled=False),
            CommandSpec(id="colliding", description="Cmd desc", prompt="Cmd body"),
            CommandSpec(id="custom-only", description="Custom", prompt="Run custom"),
        ],
    )
    export_dir = tmp_path / "api_export_ws"
    import app.api.blueprints as api_bp_mod

    monkeypatch.setattr(api_bp_mod, "get_blueprint", lambda arch_id: (bp, "", Path("fake.yaml")))
    exp_resp = client.post(
        "/api/blueprints/cmd-demo/export",
        json={"target_directory": str(export_dir), "harness": "claude_code"},
    )
    assert exp_resp.status_code == 200
    installed = exp_resp.json()["installed_commands"]
    assert "/verify-setup" not in installed
    assert installed.count("/colliding") == 1
    assert "/evaluate-project" in installed
    assert "/custom-only" in installed

    # MCP warnings check both cmd.agent and cmd.assigned_agents
    bp_bad = _sample_blueprint(
        commands=[
            CommandSpec(
                id="bad-targets",
                description="Test bad agents",
                prompt="Run",
                agent="ghost_primary",
                assigned_agents=["planner", "ghost_assignee"],
            )
        ]
    )
    warnings = _collect_blueprint_warnings(bp_bad)
    assert any("ghost_primary" in w for w in warnings)
    assert any("ghost_assignee" in w for w in warnings)
