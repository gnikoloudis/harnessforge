"""Comprehensive tests for Import Architecture from Directory (Engine, API, MCP, and CLI)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Dict

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import app.config as app_config
import app.db.storage as app_storage
from app.cli import app as cli_app
from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import discover_and_inject_external_docs
from app.db.database import init_db
from app.importers import (
    import_architecture_from_directory,
    preview_import_directory,
    redact_mcp_server_secrets,
)
from app.main import app
from app.mcp.server import import_blueprint_from_directory, mcp_server
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentPermissions,
    BlueprintMetadata,
    CommandSpec,
    ExecutionBudgets,
    HookSpec,
    MCPServerSpec,
    OrchestratorSpec,
    PatternConfig,
    RoleSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
)


@pytest.fixture(autouse=True)
def isolated_blueprints_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate BLUEPRINTS_DIR so repository blueprints/ files are never modified during tests."""
    bp_dir = tmp_path / "isolated_blueprints"
    bp_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(app_config, "BLUEPRINTS_DIR", bp_dir)
    monkeypatch.setattr(app_storage, "BLUEPRINTS_DIR", bp_dir)
    return bp_dir


@pytest.fixture()
def client() -> TestClient:
    init_db()
    with TestClient(app) as c:
        yield c


def _build_rich_blueprint(tmp_path: Path, bp_id: str = "rich-roundtrip-arch") -> AgentArchitecture:
    """Create a rich AgentArchitecture covering roles, multi-file skills, commands, hooks, and dual-scope MCPs."""
    skill_bundle_dir = tmp_path / "src_skills" / "api-checklist"
    (skill_bundle_dir / "references").mkdir(parents=True)
    (skill_bundle_dir / "scripts").mkdir(parents=True)
    (skill_bundle_dir / "SKILL.md").write_text(
        "---\n"
        "name: api-checklist\n"
        'description: "Validate REST schemas and error contracts"\n'
        "---\n\n"
        "# API Checklist\n\n"
        "Verify OpenAPI status codes and pagination fields.\n",
        encoding="utf-8",
    )
    (skill_bundle_dir / "references" / "rules.md").write_text("# Rules\nAlways use 409 on conflict.\n", encoding="utf-8")
    (skill_bundle_dir / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")

    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id=bp_id,
            name="Rich Roundtrip Architecture",
            version="1.2.0",
            description="End-to-end test architecture with canonical pattern, roles, bundles, commands, hooks, and MCP scopes.",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_orchestrator",
            name="Lead Coordinator",
            role="Coordinates gated verification workflow",
            model="default",
            system_prompt="Coordinate builder and gatekeeper strictly in order.",
            tools=["read", "grep", "glob", "subagent"],
            mcp_servers=["github"],
            embedded_mcp_servers=[
                MCPServerSpec(
                    id="orch_notes",
                    description="Private orchestrator SQLite ledger",
                    transport="stdio",
                    command="uvx",
                    args=["mcp-server-sqlite", "--db-path", "orch.db"],
                )
            ],
            permissions=AgentPermissions(
                allow_shell=False,
                allow_write=False,
                allow_network=False,
                blocked_commands=["rm -rf /"],
            ),
            budgets=ExecutionBudgets(max_turns=30, max_cost_usd=1.75, timeout_seconds=450),
        ),
        subagents=[
            SubagentSpec(
                id="builder",
                name="Feature Builder",
                role_id="backend_dev",
                role="Implements features cleanly",
                model="coding",
                system_prompt="Write modular Python code and unit tests.",
                tools=["read", "write", "edit", "grep", "glob", "bash"],
                mcp_servers=["github"],
                embedded_mcp_servers=[
                    MCPServerSpec(
                        id="sqlite",
                        description="Builder private SQLite",
                        transport="stdio",
                        command="uvx",
                        args=["mcp-server-sqlite", "--db-path", "builder.db"],
                        cwd=str(tmp_path / "builder_cwd").replace("\\", "/"),
                    )
                ],
                permissions=AgentPermissions(
                    allow_shell=True,
                    allow_write=True,
                    allow_network=False,
                    allowed_commands=["pytest", "python"],
                    blocked_commands=["rm -rf /"],
                ),
                max_turns=18,
            ),
            SubagentSpec(
                id="gatekeeper",
                name="QA Gatekeeper",
                role_id="qa_critic",
                role="Runs deterministic gate checks",
                model="fast",
                system_prompt="Run pytest and audit git diff. Report VERDICT: PASS or VERDICT: FAIL.",
                tools=["read", "grep", "bash"],
                mcp_servers=[],
                embedded_mcp_servers=[
                    MCPServerSpec(
                        id="sqlite",
                        description="Gatekeeper private SQLite",
                        transport="stdio",
                        command="uvx",
                        args=["mcp-server-sqlite", "--db-path", "gate.db"],
                    )
                ],
                permissions=AgentPermissions(
                    allow_shell=True,
                    allow_write=False,
                    allow_network=False,
                    allowed_commands=["pytest"],
                    blocked_commands=["rm -rf /"],
                ),
                max_turns=10,
            ),
        ],
        roles=[
            RoleSpec(
                id="backend_dev",
                name="Backend Engineer",
                description="Builds clean API endpoints",
                instructions="Follow FastAPI conventions and keep functions small.",
            ),
            RoleSpec(
                id="qa_critic",
                name="QA Critic",
                description="Audits diffs and runs tests",
                instructions="Never edit source files directly.",
            ),
        ],
        skills=[
            SkillSpec(
                id="api-checklist",
                name="API Checklist",
                description="Validate REST schemas and error contracts",
                instructions="Verify OpenAPI status codes and pagination fields.",
                source_dir=str(skill_bundle_dir).replace("\\", "/"),
            ),
            SkillSpec(
                id="tdd-notes",
                name="TDD Notes",
                description="Write failing tests first",
                instructions="Always write tests before implementation.",
            ),
        ],
        commands=[
            CommandSpec(
                id="audit-api",
                description="Run full API audit workflow",
                prompt="Review all REST endpoints against api-checklist.",
                agent="gatekeeper",
            )
        ],
        hooks=[
            HookSpec(
                id="block_lead_writes",
                event="PreToolUse",
                matcher="Write|Edit|MultiEdit",
                target_agent="lead_orchestrator",
                action="block",
                message="Lead orchestrator must delegate writes to builder.",
            )
        ],
        mcp_servers=[
            MCPServerSpec(
                id="github",
                description="Shared GitHub MCP",
                transport="stdio",
                command="npx",
                args=["-y", "@modelcontextprotocol/server-github"],
                env={"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"},
            )
        ],
        topology=TopologySpec(
            pattern="gated-verification",
            enforcement_mode="dual",
            entry_node="lead_orchestrator",
            pattern_config=PatternConfig(
                score_threshold=0.82,
                max_iterations=4,
                escalation_target="human_review",
                deterministic_checks=["lint", "unit_tests"],
                verification_commands=["pytest -v"],
                run_deterministic_gate=True,
            ),
            edges=[
                TopologyEdge(
                    id="e1",
                    source="lead_orchestrator",
                    target="builder",
                    condition="Step 1: Build feature",
                    order=1,
                    required=True,
                    max_loops=1,
                    edge_type="handoff",
                ),
                TopologyEdge(
                    id="e2",
                    source="builder",
                    target="gatekeeper",
                    condition="Step 2: Validate at gate",
                    order=2,
                    required=True,
                    max_loops=1,
                    edge_type="artifact",
                    artifact_schema="CodeDiffV1",
                ),
                TopologyEdge(
                    id="e3",
                    source="gatekeeper",
                    target="builder",
                    condition="Remediate on failure",
                    order=3,
                    required=False,
                    max_loops=4,
                    edge_type="gate_escalate",
                ),
                TopologyEdge(
                    id="se1",
                    source="builder",
                    target="api-checklist",
                    condition="Applies /api-checklist",
                    order=4,
                    required=False,
                    max_loops=1,
                ),
                TopologyEdge(
                    id="se2",
                    source="gatekeeper",
                    target="tdd-notes",
                    condition="Applies /tdd-notes",
                    order=5,
                    required=False,
                    max_loops=1,
                ),
            ],
        ),
    )


def test_error_cases_and_malformed_json_warning(tmp_path: Path):
    """Missing dir -> FileNotFoundError, file -> ValueError, empty dir -> ValueError, invalid slug -> ValueError, corrupt JSON -> non-fatal warning."""
    missing = tmp_path / "does_not_exist"
    with pytest.raises(FileNotFoundError):
        preview_import_directory(str(missing))

    file_target = tmp_path / "not_a_dir.txt"
    file_target.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        preview_import_directory(str(file_target))

    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="No recognized agent architecture"):
        preview_import_directory(str(empty_dir))

    # Corrupt JSON alongside valid CLAUDE.md should warn rather than crash
    corrupt_ws = tmp_path / "corrupt_ws"
    (corrupt_ws / ".claude").mkdir(parents=True)
    (corrupt_ws / "CLAUDE.md").write_text("# Instructions\nHelp with Python.\n", encoding="utf-8")
    (corrupt_ws / ".mcp.json").write_text("{broken json!!!", encoding="utf-8")
    (corrupt_ws / ".claude" / "settings.local.json").write_text("{not valid", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid blueprint id"):
        preview_import_directory(str(corrupt_ws), blueprint_id="../bad-slug")

    prev = preview_import_directory(str(corrupt_ws))
    assert prev.diagnostics.selected_harness == "claude_code"
    assert any("Skipped malformed JSON file" in w and ".mcp.json" in w for w in prev.diagnostics.warnings)
    assert any("Skipped malformed JSON file" in w and "settings.local.json" in w for w in prev.diagnostics.warnings)


@pytest.mark.parametrize("harness", ["claude_code", "antigravity", "opencode", "opencode_v2"])
def test_lossless_roundtrip_compile_and_import_all_harnesses(tmp_path: Path, harness: str):
    """Compile a rich blueprint (canonical pattern, roles, skill bundles, commands, hooks, dual MCP scopes) and import back losslessly."""
    orig = _build_rich_blueprint(tmp_path, bp_id=f"roundtrip-{harness.replace('_', '-')}")
    ws = tmp_path / f"ws_{harness}"
    ext_docs = tmp_path / "external_docs"
    ext_docs.mkdir(exist_ok=True)
    (ext_docs / "spec.md").write_text("# Spec\nRequirements.\n", encoding="utf-8")

    compiled = compile_architecture(orig, harness=harness, run_id="rt-run", workspace_dir=str(ws))  # type: ignore[arg-type]
    discover_and_inject_external_docs(compiled, ext_docs)
    deploy_compiled_files(compiled, ws)

    res = import_architecture_from_directory(str(ws), harness="auto")
    bp = res.blueprint
    diag = res.diagnostics

    assert res.action == "created"
    assert diag.selected_harness == harness
    assert diag.used_topology_config is True
    assert bp.metadata.id == orig.metadata.id
    assert bp.metadata.name == orig.metadata.name
    assert bp.metadata.version == orig.metadata.version

    # Topology & canonical PatternConfig preserved
    assert bp.topology.pattern == "gated-verification"
    assert bp.topology.enforcement_mode == "dual"
    assert bp.topology.entry_node == "lead_orchestrator"
    assert bp.topology.pattern_config.score_threshold == pytest.approx(0.82)
    assert bp.topology.pattern_config.max_iterations == 4
    assert bp.topology.pattern_config.run_deterministic_gate is True
    assert bp.topology.pattern_config.verification_commands == ["pytest -v"]

    # Orchestrator & permissions & Section 7 stripped
    assert bp.orchestrator.id == "lead_orchestrator"
    assert bp.orchestrator.permissions.allow_write is False
    assert bp.orchestrator.permissions.allow_shell is False
    assert "External Reference Documentation Directory" not in bp.orchestrator.system_prompt
    assert "Coordinate builder and gatekeeper" in bp.orchestrator.system_prompt

    # Subagents & Roles
    assert [sa.id for sa in bp.subagents] == ["builder", "gatekeeper"]
    builder = next(sa for sa in bp.subagents if sa.id == "builder")
    gatekeeper = next(sa for sa in bp.subagents if sa.id == "gatekeeper")
    assert builder.role_id == "backend_dev"
    assert gatekeeper.role_id == "qa_critic"
    assert builder.permissions.allow_write is True
    assert gatekeeper.permissions.allow_write is False
    assert "External Reference Documentation Directory" not in builder.system_prompt
    assert {r.id for r in bp.roles} == {"backend_dev", "qa_critic"}

    # Skills & Commands (built-ins skipped, multi-file bundle linked)
    skill_ids = {sk.id for sk in bp.skills}
    assert skill_ids == {"api-checklist", "tdd-notes"}
    assert "verify-setup" not in skill_ids
    assert "evaluate-project" not in skill_ids
    api_sk = next(sk for sk in bp.skills if sk.id == "api-checklist")
    assert api_sk.source_dir is not None
    assert Path(api_sk.source_dir).is_dir()
    tdd_sk = next(sk for sk in bp.skills if sk.id == "tdd-notes")
    assert tdd_sk.source_dir is None

    cmd_ids = {c.id for c in bp.commands}
    assert cmd_ids == {"audit-api"}

    # Skill binding edges preserved alongside workflow edges
    wf_pairs = {(e.source, e.target) for e in bp.workflow_handoff_edges()}
    assert ("lead_orchestrator", "builder") in wf_pairs
    assert ("builder", "gatekeeper") in wf_pairs
    assert ("gatekeeper", "builder") in wf_pairs
    sk_pairs = {(e.source, e.target) for e in bp.skill_binding_edges()}
    assert ("builder", "api-checklist") in sk_pairs
    assert ("gatekeeper", "tdd-notes") in sk_pairs

    # Hooks preserved (telemetry hooks skipped)
    assert any(hk.id == "block_lead_writes" and hk.action == "block" for hk in bp.hooks)
    assert not any("telemetry" in hk.id for hk in bp.hooks)

    # Embedded vs Independent MCP scopes restored cleanly
    assert [m.id for m in bp.mcp_servers] == ["github"]
    assert bp.orchestrator.mcp_servers == ["github"]
    assert builder.mcp_servers == ["github"]
    assert [m.id for m in bp.orchestrator.embedded_mcp_servers] == ["orch_notes"]
    assert [m.id for m in builder.embedded_mcp_servers] == ["sqlite"]
    assert [m.id for m in gatekeeper.embedded_mcp_servers] == ["sqlite"]
    assert builder.embedded_mcp_servers[0].cwd is not None
    assert "builder_cwd" in builder.embedded_mcp_servers[0].cwd

    # Visual layout includes independent MCPs & agents/skills/hooks, NEVER embedded MCPs
    layout_keys = set(bp.visual_layout.nodes.keys())
    assert "lead_orchestrator" in layout_keys
    assert "builder" in layout_keys
    assert "mcp:github" in layout_keys
    assert "orch_notes" not in layout_keys
    assert "mcp:orch_notes" not in layout_keys
    assert "builder__sqlite" not in layout_keys
    assert "mcp:builder__sqlite" not in layout_keys


def test_link_skill_source_dirs_false_keeps_source_dir_none(tmp_path: Path):
    """When link_skill_source_dirs=False, multi-file skills stay inline with source_dir=None."""
    orig = _build_rich_blueprint(tmp_path, bp_id="no-link-skills")
    ws = tmp_path / "ws_nolink"
    compiled = compile_architecture(orig, harness="claude_code", workspace_dir=str(ws))
    deploy_compiled_files(compiled, ws)

    prev = preview_import_directory(str(ws), link_skill_source_dirs=False)
    for sk in prev.blueprint.skills:
        assert sk.source_dir is None


def test_native_claude_code_without_topology_config(tmp_path: Path):
    """Hand-authored native Claude Code directory (no topology_config.json) infers agents, commands, skills, hooks, and workflow."""
    ws = tmp_path / "native-cc"
    (ws / ".claude" / "agents").mkdir(parents=True)
    (ws / ".claude" / "skills" / "tdd").mkdir(parents=True)
    (ws / ".claude" / "commands").mkdir(parents=True)

    (ws / "CLAUDE.md").write_text(
        "# Native Engineering Team\n\n"
        "Coordinate tasks cleanly: first invoke `planner`, then `coder`, then `reviewer`.\n"
        "If `reviewer` fails checks, loop back to `coder` until pass.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "agents" / "planner.md").write_text(
        "---\n"
        "name: planner\n"
        "description: Read-only architect\n"
        "tools: Read, Grep, Glob\n"
        "model: claude-opus-4-20250514\n"
        "---\n\n"
        "Inspect the codebase and write an implementation plan.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "agents" / "coder.md").write_text(
        "---\n"
        "name: coder\n"
        "description: Implements code changes\n"
        "tools: Read, Write, Edit, Bash, mcp__postgres__*\n"
        "model: claude-sonnet-4-20250514\n"
        "---\n\n"
        "Implement changes following the plan.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "agents" / "reviewer.md").write_text(
        "---\n"
        "name: reviewer\n"
        "description: Audits code and runs tests\n"
        "tools: Read, Grep, Bash\n"
        "model: claude-3-5-haiku-latest\n"
        "---\n\n"
        "Run pytest and verify diffs.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "skills" / "tdd" / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Test-driven development checklist\n---\n\nWrite failing tests first.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "commands" / "quick-check.md").write_text(
        "---\ndescription: Run lint and pytest\n---\n\nExecute ruff and pytest -v.\n",
        encoding="utf-8",
    )
    (ws / ".claude" / "settings.local.json").write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Read", "Bash(pytest*)"], "deny": ["Bash(rm -rf /*)"]},
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Write|Edit",
                            "hooks": [{"type": "command", "command": "ruff check ."}],
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    (ws / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "postgres": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/db"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    prev = preview_import_directory(str(ws))
    bp = prev.blueprint
    assert prev.diagnostics.selected_harness == "claude_code"
    assert prev.diagnostics.used_topology_config is False
    assert bp.topology.pattern == "generator-verifier-loop"
    assert "loop" in prev.diagnostics.inferred_pattern_reason.lower() or "retry" in prev.diagnostics.inferred_pattern_reason.lower()
    assert [sa.id for sa in bp.subagents] == ["coder", "planner", "reviewer"]
    coder = next(sa for sa in bp.subagents if sa.id == "coder")
    planner = next(sa for sa in bp.subagents if sa.id == "planner")
    reviewer = next(sa for sa in bp.subagents if sa.id == "reviewer")
    assert planner.model == "reasoning"
    assert planner.permissions.allow_write is False
    assert coder.model == "coding"
    assert coder.permissions.allow_write is True
    assert coder.mcp_servers == ["postgres"]
    assert reviewer.model == "fast"
    assert any(sk.id == "tdd" for sk in bp.skills)
    assert any(c.id == "quick-check" for c in bp.commands)
    assert any(hk.action == "run_command" and hk.command == "ruff check ." for hk in bp.hooks)


def test_native_antigravity_multi_plugin_and_switching(tmp_path: Path):
    """Multi-plugin Antigravity directory detects all plugins, honors GEMINI.md preference, explicit plugin_id, and rejects unknown plugin_id."""
    ws = tmp_path / "agy-multi"
    p1 = ws / ".agents" / "plugins" / "alpha-plugin"
    p2 = ws / ".agents" / "plugins" / "beta-plugin"
    (p1 / "agents").mkdir(parents=True)
    (p1 / "skills" / "alpha-skill").mkdir(parents=True)
    (p2 / "agents").mkdir(parents=True)

    (ws / "GEMINI.md").write_text(
        "# Workspace Instructions\n\n> **Active Antigravity Plugin**: `.agents/plugins/alpha-plugin/`\n\nCoordinate alpha tasks.\n",
        encoding="utf-8",
    )
    (p1 / "plugin.json").write_text(json.dumps({"name": "alpha-plugin", "version": "1.0.0", "description": "Alpha plugin"}), encoding="utf-8")
    (p1 / "agents" / "alpha_worker.md").write_text(
        "---\nname: alpha_worker\ndescription: Alpha Worker\nmodel: gemini-4-argon-high\ntools: read, write\n---\nDo alpha work.\n",
        encoding="utf-8",
    )
    (p1 / "skills" / "alpha-skill" / "SKILL.md").write_text(
        "---\nname: alpha-skill\ndescription: Alpha skill\n---\nAlpha instructions.\n",
        encoding="utf-8",
    )
    (p2 / "plugin.json").write_text(json.dumps({"name": "beta-plugin", "version": "2.1.0", "description": "Beta plugin"}), encoding="utf-8")
    (p2 / "agents" / "beta_analyst.md").write_text(
        "---\nname: beta_analyst\ndescription: Beta Analyst\nmodel: gemini-4-neon-high\ntools: read, grep\n---\nDo beta analysis.\n",
        encoding="utf-8",
    )

    prev_default = preview_import_directory(str(ws))
    assert prev_default.diagnostics.selected_harness == "antigravity"
    assert prev_default.diagnostics.selected_plugin == "alpha-plugin"
    assert [p.id for p in prev_default.diagnostics.available_plugins] == ["alpha-plugin", "beta-plugin"]
    assert any("Other plugins: beta-plugin" in w for w in prev_default.diagnostics.warnings)
    assert [sa.id for sa in prev_default.blueprint.subagents] == ["alpha_worker"]
    assert [sk.id for sk in prev_default.blueprint.skills] == ["alpha-skill"]

    prev_beta = preview_import_directory(str(ws), plugin_id="beta-plugin")
    assert prev_beta.diagnostics.selected_plugin == "beta-plugin"
    assert prev_beta.blueprint.metadata.id == "beta-plugin"
    assert prev_beta.blueprint.metadata.version == "2.1.0"
    assert [sa.id for sa in prev_beta.blueprint.subagents] == ["beta_analyst"]
    assert prev_beta.blueprint.subagents[0].model == "reasoning"

    with pytest.raises(ValueError, match="Available plugins: alpha-plugin, beta-plugin"):
        preview_import_directory(str(ws), plugin_id="nonexistent-plugin")


def test_native_opencode_cwd_unwrap_and_playwright_skip(tmp_path: Path):
    """Native OpenCode directory unwraps both Windows PowerShell and POSIX sh cwd wrappers and skips disabled default playwright stub."""
    ws = tmp_path / "native-oc"
    (ws / ".opencode" / "agent").mkdir(parents=True)
    (ws / ".opencode" / "skills" / "lint-check").mkdir(parents=True)
    (ws / ".opencode" / "command").mkdir(parents=True)

    (ws / "AGENTS.md").write_text(
        "# OpenCode Native Workspace\n\nRoute coding tasks to `@coder` and `@qa`.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "agent" / "lead.md").write_text(
        "---\n"
        "description: Lead Router — Routes tasks\n"
        "mode: primary\n"
        "model: opencode/big-pickle\n"
        "tools:\n"
        "  write: false\n"
        "  bash: false\n"
        "  win_mcp*: true\n"
        "  playwright*: false\n"
        "---\n\n"
        "Delegate tasks cleanly.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "agent" / "coder.md").write_text(
        "---\n"
        "description: Coder — Writes code\n"
        "mode: all\n"
        "model: opencode/big-pickle\n"
        "tools:\n"
        "  read: true\n"
        "  write: true\n"
        "  bash: true\n"
        "  posix_mcp*: true\n"
        "---\n\n"
        "Write clean code.\n",
        encoding="utf-8",
    )
    (ws / ".opencode" / "skills" / "lint-check" / "SKILL.md").write_text(
        "---\nname: lint-check\ndescription: Run ruff lint\n---\nRun ruff check.\n",
        encoding="utf-8",
    )
    # Skill mirror command should be skipped; custom command kept
    (ws / ".opencode" / "command" / "lint-check.md").write_text("Run ruff check.\n", encoding="utf-8")
    (ws / ".opencode" / "command" / "ship-it.md").write_text(
        "---\ndescription: Ship release\nagent: coder\n---\nRun release checks.\n",
        encoding="utf-8",
    )
    (ws / "opencode.json").write_text(
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "model": "opencode/big-pickle",
                "mcp": {
                    "playwright": {
                        "type": "local",
                        "command": ["npx", "@playwright/mcp@latest", "--no-sandbox"],
                        "enabled": False,
                    },
                    "win_mcp": {
                        "type": "local",
                        "command": [
                            "powershell",
                            "-NoLogo",
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            "$ErrorActionPreference = 'Stop'; Set-Location -LiteralPath 'D:/Projects/My App'; & 'python' '-m' 'win_srv'",
                        ],
                        "enabled": True,
                    },
                    "posix_mcp": {
                        "type": "local",
                        "command": [
                            "sh",
                            "-c",
                            'cd -- "$1" && shift && exec "$@"',
                            "--",
                            "/opt/posix-dir",
                            "uvx",
                            "mcp-server-sqlite",
                        ],
                        "enabled": True,
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    prev = preview_import_directory(str(ws))
    bp = prev.blueprint
    assert prev.diagnostics.selected_harness == "opencode"
    assert bp.orchestrator.id == "lead"
    assert [sa.id for sa in bp.subagents] == ["coder"]
    assert {m.id for m in bp.mcp_servers} == {"win_mcp", "posix_mcp"}

    win_mcp = next(m for m in bp.mcp_servers if m.id == "win_mcp")
    assert win_mcp.command == "python"
    assert win_mcp.args == ["-m", "win_srv"]
    assert win_mcp.cwd == "D:/Projects/My App"

    posix_mcp = next(m for m in bp.mcp_servers if m.id == "posix_mcp")
    assert posix_mcp.command == "uvx"
    assert posix_mcp.args == ["mcp-server-sqlite"]
    assert posix_mcp.cwd == "/opt/posix-dir"

    assert [c.id for c in bp.commands] == ["ship-it"]
    assert bp.commands[0].agent == "coder"


def test_generic_and_multi_harness_detection(tmp_path: Path):
    """Generic plain AGENTS.md + mcp.json imports as solo; multi-harness folder detects all harnesses and respects explicit selection."""
    gen_dir = tmp_path / "generic-solo"
    gen_dir.mkdir()
    (gen_dir / "AGENTS.md").write_text("# Solo Assistant\nHelp with code reviews.\n", encoding="utf-8")
    (gen_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {"fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]}}}),
        encoding="utf-8",
    )
    gen_prev = preview_import_directory(str(gen_dir))
    assert gen_prev.diagnostics.selected_harness == "generic"
    assert gen_prev.blueprint.topology.pattern == "solo"
    assert gen_prev.blueprint.subagents == []
    assert [m.id for m in gen_prev.blueprint.mcp_servers] == ["fs"]
    assert gen_prev.blueprint.orchestrator.mcp_servers == ["fs"]

    # Multi-harness directory (Claude Code + OpenCode)
    multi_dir = tmp_path / "multi-harness"
    (multi_dir / ".claude" / "agents").mkdir(parents=True)
    (multi_dir / ".opencode" / "agent").mkdir(parents=True)
    (multi_dir / "CLAUDE.md").write_text("# CC Instructions\n", encoding="utf-8")
    (multi_dir / ".claude" / "agents" / "cc_agent.md").write_text("---\nname: cc_agent\n---\nCC agent.\n", encoding="utf-8")
    (multi_dir / "opencode.json").write_text(json.dumps({"model": "opencode/big-pickle"}), encoding="utf-8")
    (multi_dir / ".opencode" / "agent" / "oc_agent.md").write_text("---\nmode: all\n---\nOC agent.\n", encoding="utf-8")

    auto_prev = preview_import_directory(str(multi_dir))
    assert set(auto_prev.diagnostics.detected_harnesses) == {"claude_code", "opencode"}
    assert any("Multiple harnesses detected" in w for w in auto_prev.diagnostics.warnings)

    oc_prev = preview_import_directory(str(multi_dir), harness="opencode")
    assert oc_prev.diagnostics.selected_harness == "opencode"
    assert [sa.id for sa in oc_prev.blueprint.subagents] == ["oc_agent"]


def test_secret_redaction_env_headers_and_opt_out(tmp_path: Path):
    """redact_mcp_server_secrets redacts literal env/headers, preserves ${...}/{env:...}/<...> templates, and honors redact_secrets=False."""
    ws = tmp_path / "secret-ws"
    (ws / ".claude" / "agents").mkdir(parents=True)
    (ws / "CLAUDE.md").write_text("# Secret Test\n", encoding="utf-8")
    (ws / ".claude" / "agents" / "agent_a.md").write_text(
        "---\nname: agent_a\ntools: Read\n---\nWorker.\n", encoding="utf-8"
    )
    (ws / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "api_srv": {
                        "type": "http",
                        "url": "https://api.example.com/mcp",
                        "headers": {
                            "Authorization": "Bearer sk-live-secret-999",
                            "X-API-Key": "raw-api-key-123",
                            "X-Pre-Templated": "Bearer ${ALREADY_ENV}",
                            "X-OpenCode-Env": "{env:OC_TOKEN}",
                            "X-Placeholder": "<INSERT_TOKEN>",
                            "X-Public-Client": "harnessforge-studio",
                        },
                        "env": {
                            "OPENAI_API_KEY": "sk-proj-xyz",
                            "EXISTING_SECRET": "${PRESERVED_SECRET}",
                            "LOG_LEVEL": "debug",
                        },
                    },
                    "agent_a__private_db": {
                        "command": "uvx",
                        "args": ["mcp-server-sqlite"],
                        "env": {"DB_PASSWORD": "hunter2-password"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    prev_redacted = preview_import_directory(str(ws), redact_secrets=True)
    api_srv = next(m for m in prev_redacted.blueprint.mcp_servers if m.id == "api_srv")
    assert api_srv.headers["Authorization"] == "Bearer ${AUTHORIZATION_TOKEN}"
    assert api_srv.headers["X-API-Key"] == "${X_API_KEY}"
    assert api_srv.headers["X-Pre-Templated"] == "Bearer ${ALREADY_ENV}"
    assert api_srv.headers["X-OpenCode-Env"] == "{env:OC_TOKEN}"
    assert api_srv.headers["X-Placeholder"] == "<INSERT_TOKEN>"
    assert api_srv.headers["X-Public-Client"] == "harnessforge-studio"
    assert api_srv.env["OPENAI_API_KEY"] == "${OPENAI_API_KEY}"
    assert api_srv.env["EXISTING_SECRET"] == "${PRESERVED_SECRET}"
    assert api_srv.env["LOG_LEVEL"] == "debug"

    emb_db = prev_redacted.blueprint.subagents[0].embedded_mcp_servers[0]
    assert emb_db.id == "private_db"
    assert emb_db.env["DB_PASSWORD"] == "${DB_PASSWORD}"

    redacted_keys = {(r.mcp_id, r.field, r.key, r.replacement) for r in prev_redacted.diagnostics.redacted_secrets}
    assert ("api_srv", "headers", "Authorization", "Bearer ${AUTHORIZATION_TOKEN}") in redacted_keys
    assert ("api_srv", "headers", "X-API-Key", "${X_API_KEY}") in redacted_keys
    assert ("api_srv", "env", "OPENAI_API_KEY", "${OPENAI_API_KEY}") in redacted_keys
    assert ("private_db", "env", "DB_PASSWORD", "${DB_PASSWORD}") in redacted_keys
    assert len(prev_redacted.diagnostics.redacted_secrets) == 4

    # Direct helper check on standalone list
    standalone = [
        MCPServerSpec(
            id="s1",
            transport="http",
            url="https://x.test",
            headers={"X-Custom-Auth": "Bearer raw-bearer"},
            env={"GITHUB_TOKEN": "ghp_12345"},
        )
    ]
    direct_entries = redact_mcp_server_secrets(standalone)
    assert standalone[0].headers["X-Custom-Auth"] == "Bearer ${X_CUSTOM_AUTH_TOKEN}"
    assert standalone[0].env["GITHUB_TOKEN"] == "${GITHUB_TOKEN}"
    assert len(direct_entries) == 2

    # Opt-out check
    prev_raw = preview_import_directory(str(ws), redact_secrets=False)
    api_raw = next(m for m in prev_raw.blueprint.mcp_servers if m.id == "api_srv")
    assert api_raw.env["OPENAI_API_KEY"] == "sk-proj-xyz"
    assert api_raw.headers["Authorization"] == "Bearer sk-live-secret-999"
    assert prev_raw.diagnostics.redacted_secrets == []


def test_rest_api_preview_commit_conflicts_and_errors(client: TestClient, tmp_path: Path, isolated_blueprints_dir: Path):
    """REST endpoints return 200, 404, 400, 409, and overwrite=True updates cleanly."""
    ws = tmp_path / "api-ws"
    (ws / ".claude" / "agents").mkdir(parents=True)
    (ws / "CLAUDE.md").write_text("# API Test Team\nCoordinate worker.\n", encoding="utf-8")
    (ws / ".claude" / "agents" / "worker.md").write_text("---\nname: worker\n---\nWork.\n", encoding="utf-8")

    # 404 on missing directory
    r_404 = client.post("/api/blueprints/import-directory/preview", json={"directory_path": str(tmp_path / "missing")})
    assert r_404.status_code == 404

    # 400 on invalid slug
    r_400 = client.post(
        "/api/blueprints/import-directory/preview",
        json={"directory_path": str(ws), "blueprint_id": "bad/slug"},
    )
    assert r_400.status_code == 400

    # 200 preview
    r_prev = client.post(
        "/api/blueprints/import-directory/preview",
        json={"directory_path": str(ws), "blueprint_id": "api-imported-bp", "name": "API Imported BP"},
    )
    assert r_prev.status_code == 200
    prev_json = r_prev.json()
    assert prev_json["already_exists"] is False
    assert prev_json["blueprint"]["metadata"]["id"] == "api-imported-bp"
    assert prev_json["diagnostics"]["selected_harness"] == "claude_code"

    # 200 commit -> created
    r_commit1 = client.post(
        "/api/blueprints/import-directory",
        json={"directory_path": str(ws), "blueprint_id": "api-imported-bp", "name": "API Imported BP"},
    )
    assert r_commit1.status_code == 200
    c1 = r_commit1.json()
    assert c1["action"] == "created"
    assert (isolated_blueprints_dir / "api-imported-bp.yaml").is_file()

    # Second preview now reports already_exists=True
    r_prev2 = client.post(
        "/api/blueprints/import-directory/preview",
        json={"directory_path": str(ws), "blueprint_id": "api-imported-bp"},
    )
    assert r_prev2.status_code == 200
    assert r_prev2.json()["already_exists"] is True

    # 409 conflict without overwrite
    r_409 = client.post(
        "/api/blueprints/import-directory",
        json={"directory_path": str(ws), "blueprint_id": "api-imported-bp", "overwrite": False},
    )
    assert r_409.status_code == 409

    # 200 commit with overwrite=True -> updated
    r_commit2 = client.post(
        "/api/blueprints/import-directory",
        json={
            "directory_path": str(ws),
            "blueprint_id": "api-imported-bp",
            "name": "API Imported Updated",
            "overwrite": True,
        },
    )
    assert r_commit2.status_code == 200
    c2 = r_commit2.json()
    assert c2["action"] == "updated"
    assert c2["blueprint"]["metadata"]["name"] == "API Imported Updated"


def test_mcp_tool_import_and_18_tools_registered(tmp_path: Path, isolated_blueprints_dir: Path):
    """MCP import_blueprint_from_directory works in dry_run and commit modes, and FastMCP exposes all 20 tools."""
    tools = asyncio.run(mcp_server.list_tools())
    tool_names = {t.name for t in tools}
    assert len(tool_names) == 21
    assert "import_blueprint_from_directory" in tool_names
    assert "import_skill_directory" in tool_names
    assert "upsert_blueprint_memory" in tool_names
    assert "remove_blueprint_memory" in tool_names

    ws = tmp_path / "mcp-import-ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("# Solo MCP Target\nAssist user.\n", encoding="utf-8")

    dry = json.loads(
        import_blueprint_from_directory(
            directory_path=str(ws),
            blueprint_id="mcp-imported-solo",
            dry_run=True,
        )
    )
    assert dry["status"] == "success"
    assert dry["saved"] is False
    assert dry["action"] == "preview"
    assert not (isolated_blueprints_dir / "mcp-imported-solo.yaml").exists()

    saved = json.loads(
        import_blueprint_from_directory(
            directory_path=str(ws),
            blueprint_id="mcp-imported-solo",
            name="MCP Imported Solo",
            dry_run=False,
        )
    )
    assert saved["status"] == "success"
    assert saved["saved"] is True
    assert saved["action"] == "created"
    assert saved["blueprint_id"] == "mcp-imported-solo"
    assert (isolated_blueprints_dir / "mcp-imported-solo.yaml").is_file()

    conflict = json.loads(
        import_blueprint_from_directory(
            directory_path=str(ws),
            blueprint_id="mcp-imported-solo",
            overwrite=False,
        )
    )
    assert conflict["status"] == "error"
    assert conflict["error_type"] == "FileExistsError"

    overwritten = json.loads(
        import_blueprint_from_directory(
            directory_path=str(ws),
            blueprint_id="mcp-imported-solo",
            name="MCP Imported Overwritten",
            overwrite=True,
        )
    )
    assert overwritten["status"] == "success"
    assert overwritten["action"] == "updated"


def test_cli_import_dir_command(tmp_path: Path, isolated_blueprints_dir: Path):
    """Typer CLI `harnessforge import-dir` handles dry-run, save, conflict exit code, --overwrite, and missing dirs."""
    runner = CliRunner()
    ws = tmp_path / "cli-ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("# CLI Solo\nHandle tasks.\n", encoding="utf-8")

    # Dry-run
    res_dry = runner.invoke(
        cli_app,
        ["import-dir", str(ws), "--id", "cli-solo-bp", "--dry-run"],
    )
    assert res_dry.exit_code == 0
    assert "cli-solo-bp" in res_dry.output
    assert not (isolated_blueprints_dir / "cli-solo-bp.yaml").exists()

    # Commit
    res_save = runner.invoke(
        cli_app,
        ["import-dir", str(ws), "--id", "cli-solo-bp", "--name", "CLI Solo BP", "--no-redact", "--no-link-skills"],
    )
    assert res_save.exit_code == 0
    assert (isolated_blueprints_dir / "cli-solo-bp.yaml").is_file()

    # Duplicate without --overwrite exits non-zero
    res_dup = runner.invoke(
        cli_app,
        ["import-dir", str(ws), "--id", "cli-solo-bp"],
    )
    assert res_dup.exit_code != 0

    # Duplicate with --overwrite exits 0
    res_ow = runner.invoke(
        cli_app,
        ["import-dir", str(ws), "--id", "cli-solo-bp", "--overwrite"],
    )
    assert res_ow.exit_code == 0

    # Missing dir exits non-zero
    res_missing = runner.invoke(cli_app, ["import-dir", str(tmp_path / "missing_cli_dir")])
    assert res_missing.exit_code != 0


def test_markdown_contract_fallback_without_topology_config_and_canonical_patterns(tmp_path: Path):
    """Deleting .harness-eval/topology_config.json still recovers pattern, pattern_config, edges, and MCP scopes from markdown contract & define_subagent."""
    import shutil
    from app.patterns import build_blueprint_from_pattern

    for pat in ("swarm-p2p", "artifact-only-pipeline", "debate-consensus", "neuro-symbolic"):
        orig = build_blueprint_from_pattern(pat, blueprint_id=f"pat-{pat}", target_harness="antigravity")
        orig.mcp_servers = [
            MCPServerSpec(id="shared_srv", transport="stdio", command="npx", args=["-y", "pkg"])
        ]
        orig.orchestrator.mcp_servers = ["shared_srv"]
        if orig.subagents:
            orig.subagents[0].embedded_mcp_servers = [
                MCPServerSpec(id="priv_db", transport="stdio", command="uvx", args=["mcp-server-sqlite"])
            ]

        ws = tmp_path / f"ws_notc_{pat}"
        compiled = compile_architecture(orig, harness="antigravity", workspace_dir=str(ws))
        deploy_compiled_files(compiled, ws)

        # Delete all .harness-eval directories to force markdown-only recovery
        shutil.rmtree(ws / ".harness-eval", ignore_errors=True)
        shutil.rmtree(ws / ".agents" / "plugins" / orig.metadata.id / ".harness-eval", ignore_errors=True)
        # On swarm-p2p also delete plugin agents/*.md to exercise GEMINI.md define_subagent fallback
        if pat == "swarm-p2p":
            shutil.rmtree(ws / ".agents" / "plugins" / orig.metadata.id / "agents", ignore_errors=True)

        prev = preview_import_directory(str(ws))
        bp = prev.blueprint
        assert prev.diagnostics.used_topology_config is False
        assert bp.topology.pattern == pat
        assert bp.topology.enforcement_mode == orig.topology.enforcement_mode
        assert [sa.id for sa in bp.subagents] == [sa.id for sa in orig.subagents]
        assert [m.id for m in bp.mcp_servers] == ["shared_srv"]
        assert bp.orchestrator.mcp_servers == ["shared_srv"]
        if orig.subagents:
            assert [m.id for m in bp.subagents[0].embedded_mcp_servers] == ["priv_db"]
        assert len(bp.workflow_handoff_edges()) == len(orig.workflow_handoff_edges())


def test_unified_commands_roundtrip_topology_and_heuristic_across_harnesses(tmp_path: Path):
    """Unified built-in overrides, disabled built-ins, assigned_agents, bypass_stop_gates, and custom commands
    roundtrip accurately both with topology_config.json and in markdown-only heuristic fallback across all 3 harnesses."""
    import shutil
    from app.schemas.blueprint import CommandSpec

    orig = _build_rich_blueprint(tmp_path, "cmd-roundtrip")
    orig.commands = [
        CommandSpec(id="verify-setup", enabled=False),
        CommandSpec(
            id="evaluate-project",
            assigned_agents=["builder"],
            bypass_stop_gates=False,
        ),
        CommandSpec(
            id="multi-audit",
            description="Run security and contract checks across {{architecture_name}}",
            prompt="Audit security rules with focus: $ARGUMENTS",
            agent="gatekeeper",
            assigned_agents=["lead_orchestrator", "gatekeeper"],
            bypass_stop_gates=True,
        ),
    ]

    for harness in ("claude_code", "opencode", "opencode_v2", "antigravity"):
        ws = tmp_path / f"ws_cmd_{harness}"
        compiled = compile_architecture(orig, harness=harness, workspace_dir=str(ws))
        deploy_compiled_files(compiled, ws)

        # 1. Lossless fast-path roundtrip via topology_config.json
        prev_tc = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
        assert prev_tc.diagnostics.used_topology_config is True
        tc_cmds = {c.id: c for c in prev_tc.blueprint.commands}
        assert set(tc_cmds.keys()) == {"verify-setup", "evaluate-project", "multi-audit"}
        assert tc_cmds["verify-setup"].enabled is False
        assert tc_cmds["evaluate-project"].assigned_agents == ["builder"]
        assert tc_cmds["evaluate-project"].bypass_stop_gates is False
        assert tc_cmds["multi-audit"].agent == "gatekeeper"
        assert tc_cmds["multi-audit"].assigned_agents == ["lead_orchestrator", "gatekeeper"]
        assert tc_cmds["multi-audit"].bypass_stop_gates is True
        assert "{{architecture_name}}" in tc_cmds["multi-audit"].description

        # 2. Markdown heuristic fallback after removing .harness-eval/
        shutil.rmtree(ws / ".harness-eval", ignore_errors=True)
        shutil.rmtree(ws / ".agents" / "plugins" / orig.metadata.id / ".harness-eval", ignore_errors=True)
        prev_heur = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
        assert prev_heur.diagnostics.used_topology_config is False
        h_cmds = {c.id: c for c in prev_heur.blueprint.commands}

        assert set(h_cmds.keys()) == {"verify-setup", "evaluate-project", "multi-audit"}
        assert h_cmds["verify-setup"].enabled is False
        assert h_cmds["evaluate-project"].enabled is True
        assert h_cmds["evaluate-project"].assigned_agents == ["builder"]
        assert h_cmds["evaluate-project"].bypass_stop_gates is False
        # Sparse built-in override keeps description/prompt empty when rendered defaults match disk
        assert h_cmds["evaluate-project"].description == ""
        assert h_cmds["evaluate-project"].prompt == ""

        assert h_cmds["multi-audit"].agent == "gatekeeper"
        assert h_cmds["multi-audit"].assigned_agents == ["lead_orchestrator", "gatekeeper"]
        assert h_cmds["multi-audit"].bypass_stop_gates is True
        assert "Audit security rules with focus: $ARGUMENTS" in h_cmds["multi-audit"].prompt
        assert "> Primary Agent:" not in h_cmds["multi-audit"].prompt
        assert "> Target Agent:" not in h_cmds["multi-audit"].prompt
        assert "> Assigned Agents:" not in h_cmds["multi-audit"].prompt


def test_shell_command_policies_roundtrip_all_harnesses_with_windows_paths(tmp_path: Path):
    """Shell command policies (including Windows backslash paths and scoped-memory Permissions parenthetical)
    roundtrip cleanly across all 4 harnesses both with and without topology_config.json."""
    import shutil
    from app.schemas.blueprint import MemoryStoreSpec

    verifier_allowed = [
        "pytest",
        "python -m pytest",
        r"backend\.venv\Scripts\python.exe -m pytest",
        r".\backend\.venv\Scripts\python.exe -m pytest",
        "git rev-parse",
    ]
    blocked = ["rm -rf /", "git push --force"]
    orch_allowed = ["git status", r".\backend\.venv\Scripts\python.exe -m pytest"]

    orig = AgentArchitecture(
        metadata=BlueprintMetadata(
            id="shell-policies-win-roundtrip",
            name="Shell Policies Windows Roundtrip",
            version="1.0.0",
            description="Verify shell allowed_commands and blocked_commands with Windows paths.",
        ),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            name="Lead Orchestrator",
            role="Coordinates verification",
            model="default",
            system_prompt="Delegate verification tasks to verifier.",
            tools=["read", "grep", "glob", "bash", "subagent"],
            permissions=AgentPermissions(
                allow_write=False,
                allow_shell=True,
                allow_network=False,
                allowed_commands=list(orch_allowed),
                blocked_commands=list(blocked),
            ),
        ),
        subagents=[
            SubagentSpec(
                id="verifier",
                name="QA Verifier",
                role="Independent tester executing pytest",
                model="fast",
                system_prompt="Run pytest and report VERDICT: PASS or VERDICT: FAIL.",
                tools=["read", "grep", "bash"],
                private_memory=[
                    MemoryStoreSpec(
                        id="verifier_history",
                        name="Verifier History",
                        description="Private test run log",
                        backend="file",
                        kind="episodic",
                        lifetime="persistent",
                        path=".harness-eval/memory/verifier/verifier_history.md",
                        format="markdown",
                        flush_on_stop=True,
                    )
                ],
                permissions=AgentPermissions(
                    allow_write=False,
                    allow_shell=True,
                    allow_network=False,
                    allowed_commands=list(verifier_allowed),
                    blocked_commands=list(blocked),
                ),
                max_turns=12,
            )
        ],
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            enforcement_mode="dual",
            entry_node="root_orchestrator",
            edges=[
                TopologyEdge(
                    id="e1",
                    source="root_orchestrator",
                    target="verifier",
                    condition="Run verification",
                    order=1,
                    required=True,
                    max_loops=2,
                    edge_type="handoff",
                )
            ],
        ),
    )

    for harness in ("antigravity", "claude_code", "opencode", "opencode_v2"):
        ws = tmp_path / f"ws_shell_{harness}"
        compiled = compile_architecture(orig, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]
        deploy_compiled_files(compiled, ws)

        # 1. With topology_config.json
        prev_tc = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
        assert prev_tc.diagnostics.used_topology_config is True
        tc_ver = next(sa for sa in prev_tc.blueprint.subagents if sa.id == "verifier")
        for parsed_perms, expected_perms in (
            (prev_tc.blueprint.orchestrator.permissions, orig.orchestrator.permissions),
            (tc_ver.permissions, orig.subagents[0].permissions),
        ):
            assert parsed_perms.allow_write is expected_perms.allow_write
            assert parsed_perms.allow_shell is expected_perms.allow_shell
            assert parsed_perms.allowed_commands == expected_perms.allowed_commands
            assert parsed_perms.blocked_commands == expected_perms.blocked_commands

        # 2. Without topology_config.json (removing .harness-eval)
        shutil.rmtree(ws / ".harness-eval", ignore_errors=True)
        shutil.rmtree(ws / ".agents" / "plugins" / orig.metadata.id / ".harness-eval", ignore_errors=True)
        prev_heur = preview_import_directory(str(ws), harness=harness)  # type: ignore[arg-type]
        assert prev_heur.diagnostics.used_topology_config is False
        h_ver = next(sa for sa in prev_heur.blueprint.subagents if sa.id == "verifier")
        for parsed_perms, expected_perms in (
            (prev_heur.blueprint.orchestrator.permissions, orig.orchestrator.permissions),
            (h_ver.permissions, orig.subagents[0].permissions),
        ):
            assert parsed_perms.allow_write is expected_perms.allow_write
            assert parsed_perms.allow_shell is expected_perms.allow_shell
            assert parsed_perms.allowed_commands == expected_perms.allowed_commands
            assert parsed_perms.blocked_commands == expected_perms.blocked_commands

        # 3. Verify scoped-memory parenthetical in - **Permissions**: parses directly and via define_subagent fallback
        if harness == "antigravity":
            from app.importers.directory_importer import _extract_subagent_body_sections

            ver_md = ws / ".agents" / "plugins" / orig.metadata.id / "agents" / "verifier.md"
            body_info = _extract_subagent_body_sections(ver_md.read_text(encoding="utf-8"), "verifier")
            assert body_info["allow_write"] is False
            assert body_info["allow_shell"] is True
            assert body_info["allow_network"] is False
            assert body_info["allowed_commands"] == verifier_allowed
            assert body_info["blocked_commands"] == blocked

            shutil.rmtree(ws / ".agents" / "plugins" / orig.metadata.id / "agents", ignore_errors=True)
            prev_def = preview_import_directory(str(ws), harness="antigravity")
            assert prev_def.diagnostics.used_topology_config is False
            def_ver = next(sa for sa in prev_def.blueprint.subagents if sa.id == "verifier")
            assert def_ver.permissions.allow_write is False
            assert def_ver.permissions.allow_shell is True
            assert def_ver.permissions.allowed_commands == verifier_allowed
            assert def_ver.permissions.blocked_commands == blocked




