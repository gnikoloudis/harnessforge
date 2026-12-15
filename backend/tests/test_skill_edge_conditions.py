"""Tests for Conditional Skill Routing via Topology Edge Conditions & Progressive-Disclosure Metadata."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import (
    is_custom_skill_edge_condition,
    is_generic_skill_description,
)
from app.config import BLUEPRINTS_DIR
from app.db.storage import yaml_to_blueprint
from app.importers.directory_importer import preview_import_directory
from app.mcp.server import _collect_blueprint_warnings
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentPermissions,
    BlueprintMetadata,
    ExecutionBudgets,
    HarnessType,
    OrchestratorSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
)

ALL_HARNESSES: tuple[HarnessType, ...] = ("antigravity", "claude_code", "opencode", "opencode_v2")


def _build_skill_routing_blueprint(bp_id: str = "skill-routing-test") -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(
            id=bp_id,
            name="Skill Routing Test",
            version="1.0.0",
            description="Test blueprint for conditional skill routing and round-trip import.",
        ),
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            name="Lead Orchestrator",
            role="Coordinates specialists cleanly.",
            model="default",
            system_prompt="Delegate work to coder and review results.",
            tools=["read", "grep", "glob", "subagent"],
            permissions=AgentPermissions(allow_write=False, allow_shell=False),
            budgets=ExecutionBudgets(max_turns=20, max_cost_usd=1.5, timeout_seconds=300),
        ),
        subagents=[
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements backend and frontend changes.",
                model="coding",
                system_prompt="Write clean modular code and tests.",
                tools=["read", "write", "edit", "grep", "glob", "bash"],
                permissions=AgentPermissions(allow_write=True, allow_shell=True),
                max_turns=15,
            )
        ],
        skills=[
            SkillSpec(
                id="orch-skill",
                name="Orch Skill",
                description="Audit workspace security posture and architecture invariants.",
                instructions="# Orch Skill\n\nCheck security boundaries and architecture invariants.",
            ),
            SkillSpec(
                id="custom-skill",
                name="Custom Skill",
                description="Implement FastAPI routers, Pydantic V2 schemas, and endpoint tests.",
                instructions="# Custom Skill\n\nFollow FastAPI and Pydantic V2 conventions.",
            ),
            SkillSpec(
                id="default-skill",
                name="Default Skill",
                description="Apply shared formatting and repository commit hygiene rules.",
                instructions="# Default Skill\n\nKeep diffs tidy and focused.",
            ),
        ],
        auto_generate_memory_skills=False,
        topology=TopologySpec(
            pattern="generator-verifier-loop",
            enforcement_mode="prompt",
            entry_node="lead_orch",
            edges=[
                TopologyEdge(
                    id="e_wf_1",
                    source="lead_orch",
                    target="coder",
                    condition="Step 1: Delegate implementation",
                    order=1,
                    required=True,
                    max_loops=1,
                ),
                TopologyEdge(
                    id="e_sk_orch",
                    source="lead_orch",
                    target="orch-skill",
                    condition="When auditing repository security posture",
                    order=2,
                    required=False,
                    max_loops=1,
                ),
                TopologyEdge(
                    id="e_sk_custom",
                    source="coder",
                    target="custom-skill",
                    condition="When editing FastAPI endpoints or Pydantic schemas",
                    order=3,
                    required=False,
                    max_loops=1,
                ),
                TopologyEdge(
                    id="e_sk_default",
                    source="coder",
                    target="default-skill",
                    condition="Applies /default-skill",
                    order=4,
                    required=False,
                    max_loops=1,
                ),
            ],
        ),
    )


def _contract_and_subagent_paths(harness: HarnessType, arch_id: str) -> tuple[str, str]:
    if harness == "antigravity":
        return "GEMINI.md", f".agents/plugins/{arch_id}/agents/coder.md"
    if harness == "claude_code":
        return "CLAUDE.md", ".claude/agents/coder.md"
    if harness == "opencode":
        return "AGENTS.md", ".opencode/agent/coder.md"
    return "AGENTS.md", ".opencode/agents/coder.md"


def test_skill_description_and_condition_helpers():
    """Verify generic skill description detection and custom skill edge condition filtering."""
    # Generic / empty descriptions -> True
    assert is_generic_skill_description(None) is True
    assert is_generic_skill_description("") is True
    assert is_generic_skill_description("   \n\t  ") is True
    assert is_generic_skill_description("Reusable domain skill, workflow, or document template for subagents") is True
    assert is_generic_skill_description("  reusable domain skill, workflow, or document template for subagents ") is True
    assert (
        is_generic_skill_description(
            "Use when <specify the domain, files, or workflow that should trigger this skill>."
        )
        is True
    )
    assert is_generic_skill_description("use when <something>") is True

    # Specific descriptions -> False
    assert (
        is_generic_skill_description(
            "Build, refactor, or review FastAPI backends—covering async APIRouter endpoints."
        )
        is False
    )
    assert is_generic_skill_description("Use when refactoring FastAPI routers or Pydantic V2 schemas.") is False

    # Generic / default edge conditions -> False
    assert is_custom_skill_edge_condition(None, "fastapi-expert") is False
    assert is_custom_skill_edge_condition("", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("   ", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("Always", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("always", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("Step 1 handoff", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("step 12 handoff", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("Applies /fastapi-expert", "fastapi-expert") is False
    assert is_custom_skill_edge_condition("applies /FASTAPI-EXPERT", "/fastapi-expert") is False
    assert is_custom_skill_edge_condition("Applies fastapi-expert", "fastapi-expert") is False

    # Meaningful custom conditions -> True
    assert (
        is_custom_skill_edge_condition(
            "When implementing or modifying FastAPI routers",
            "fastapi-expert",
        )
        is True
    )
    assert is_custom_skill_edge_condition("When auditing API schemas", "api-design-principles") is True


@pytest.mark.parametrize("harness", ALL_HARNESSES)
def test_skill_edge_conditions_render_across_all_harnesses(harness: HarnessType):
    """Custom skill triggers emit in subagent Assigned Skills & Section 5 while default Applies /<slug> does not."""
    bp = _build_skill_routing_blueprint()
    res = compile_architecture(bp, harness=harness)
    fmap = {f.relative_path: f.content for f in res.files}

    contract_path, subagent_path = _contract_and_subagent_paths(harness, bp.metadata.id)
    contract_md = fmap[contract_path]
    subagent_md = fmap[subagent_path]

    # Subagent ## Assigned Skills checks
    assert "Consult and apply an assigned skill ONLY when the task matches its trigger condition or description:" in subagent_md
    assert "Apply the following skills when executing your tasks:" not in subagent_md
    assert (
        "- **`/custom-skill`** (`Custom Skill`): "
        "Implement FastAPI routers, Pydantic V2 schemas, and endpoint tests. "
        "| *Trigger*: When editing FastAPI endpoints or Pydantic schemas"
    ) in subagent_md
    default_line = "- **`/default-skill`** (`Default Skill`): Apply shared formatting and repository commit hygiene rules."
    assert default_line in subagent_md
    assert f"{default_line} | *Trigger*:" not in subagent_md

    # Routing contract Section 1 & Section 3 stay clean (only `/<slug>` badges, no Trigger text)
    sec1_block = contract_md.split("## 2.")[0]
    assert "| **Assigned Skills**: `/orch-skill` |" in sec1_block
    assert "When auditing repository security posture" not in sec1_block

    sec3_block = contract_md.split("## 3. Deployed Subagent Roster")[1].split("## 4.")[0]
    assert "`/custom-skill`, `/default-skill`" in sec3_block
    assert "*Trigger" not in sec3_block

    # Routing contract Section 5 checks
    sec5_block = contract_md.split("## 5. Available Skills & Workflows")[1]
    if "## " in sec5_block:
        sec5_block = sec5_block.split("\n## ", 1)[0]

    assert "Consult and apply a skill ONLY when the task matches its description or trigger condition:" in sec5_block
    assert (
        "- **`custom-skill`** (`/custom-skill`): "
        "Implement FastAPI routers, Pydantic V2 schemas, and endpoint tests. "
        "| **Assigned to**: `coder`"
    ) in sec5_block
    assert "  - *Trigger (`coder`)*: When editing FastAPI endpoints or Pydantic schemas" in sec5_block

    assert (
        "- **`orch-skill`** (`/orch-skill`): "
        "Audit workspace security posture and architecture invariants. "
        "| **Assigned to**: `lead_orch`"
    ) in sec5_block
    assert "  - *Trigger (`lead_orch`)*: When auditing repository security posture" in sec5_block

    assert (
        "- **`default-skill`** (`/default-skill`): "
        "Apply shared formatting and repository commit hygiene rules. "
        "| **Assigned to**: `coder`"
    ) in sec5_block
    assert "Trigger (`coder`)*: Applies" not in sec5_block
    assert "*Trigger (`coder`)*" in sec5_block
    # Only custom-skill has a trigger line for coder; default-skill does not
    assert sec5_block.count("*Trigger (`coder`)*") == 1


@pytest.mark.parametrize("harness", ALL_HARNESSES)
@pytest.mark.parametrize("delete_topology_config", [False, True])
def test_skill_edge_conditions_roundtrip_import_all_harnesses(
    tmp_path: Path,
    harness: HarnessType,
    delete_topology_config: bool,
):
    """Lossless round-trip import restores custom skill edge conditions and clean SkillSpec descriptions."""
    bp = _build_skill_routing_blueprint(bp_id=f"rt-{harness}-{int(delete_topology_config)}")
    comp = compile_architecture(bp, harness=harness)
    ws = tmp_path / f"ws_{harness}_{delete_topology_config}"
    ws.mkdir(parents=True, exist_ok=True)
    deploy_compiled_files(comp, ws, preserve_existing_memory=False)

    if delete_topology_config:
        for tc_file in list(ws.rglob("topology_config.json")):
            tc_file.unlink()

    preview = preview_import_directory(str(ws), harness=harness)
    imp_bp = preview.blueprint

    # Clean SkillSpec descriptions without | *Trigger*: leakage
    sk_by_id = {sk.id: sk for sk in imp_bp.skills}
    assert sk_by_id["orch-skill"].description == "Audit workspace security posture and architecture invariants."
    assert sk_by_id["custom-skill"].description == "Implement FastAPI routers, Pydantic V2 schemas, and endpoint tests."
    assert sk_by_id["default-skill"].description == "Apply shared formatting and repository commit hygiene rules."
    for sk in imp_bp.skills:
        assert "*Trigger*" not in sk.description

    # Verify orchestrator and subagent skill edge conditions
    edge_conds = {(e.source, e.target): e.condition for e in imp_bp.skill_binding_edges()}
    assert edge_conds[("lead_orch", "orch-skill")] == "When auditing repository security posture"
    assert edge_conds[("coder", "custom-skill")] == "When editing FastAPI endpoints or Pydantic schemas"
    assert edge_conds[("coder", "default-skill")] == "Applies /default-skill"


def test_antigravity_define_subagent_and_generic_directory_fallbacks(tmp_path: Path):
    """Verify Antigravity define_subagent fallback (without agent .md files) and generic AGENTS.md fallback."""
    # 1. Antigravity without .agents/plugins/<id>/agents/*.md and without topology_config.json
    bp = _build_skill_routing_blueprint(bp_id="agy-fallback-test")
    comp = compile_architecture(bp, harness="antigravity")
    ws_agy = tmp_path / "ws_agy_fallback"
    ws_agy.mkdir(parents=True, exist_ok=True)
    deploy_compiled_files(comp, ws_agy, preserve_existing_memory=False)
    for tc_file in list(ws_agy.rglob("topology_config.json")):
        tc_file.unlink()
    for ag_md in list((ws_agy / ".agents" / "plugins" / bp.metadata.id / "agents").glob("*.md")):
        ag_md.unlink()

    imp_agy = preview_import_directory(str(ws_agy), harness="antigravity").blueprint
    agy_conds = {(e.source, e.target): e.condition for e in imp_agy.skill_binding_edges()}
    assert agy_conds[("lead_orch", "orch-skill")] == "When auditing repository security posture"
    assert agy_conds[("coder", "custom-skill")] == "When editing FastAPI endpoints or Pydantic schemas"
    assert agy_conds[("coder", "default-skill")] == "Applies /default-skill"

    # 2. Generic directory fallback (only AGENTS.md + skills/)
    ws_gen = tmp_path / "ws_generic"
    (ws_gen / "skills" / "orch-skill").mkdir(parents=True)
    (ws_gen / "skills" / "orch-skill" / "SKILL.md").write_text(
        "---\nname: orch-skill\ndescription: Audit repository security.\n---\n# Orch Skill\nAudit safely.\n",
        encoding="utf-8",
    )
    (ws_gen / "AGENTS.md").write_text(
        "# Architecture Blueprint: Generic Repo (`generic-repo` v1.0.0)\n\n"
        "## 1. Root Orchestrator Role & System Instructions\n"
        "- **Orchestrator**: Lead (`lead_orch`) — Coordinates workspace\n"
        "- **Target Harness**: `opencode` | **Orchestrator Model**: `opencode/big-pickle` (Tier: `default`)\n"
        "- **Tools**: `read` | **Assigned Skills**: `/orch-skill` | **MCP Servers**: None\n\n"
        "Follow workspace rules.\n\n"
        "## 5. Available Skills & Workflows\n"
        "Consult and apply a skill ONLY when the task matches its description or trigger condition:\n"
        "- **`orch-skill`** (`/orch-skill`): Audit repository security. | **Assigned to**: `lead_orch`\n"
        "  - *Trigger (`lead_orch`)*: When auditing repository security posture\n",
        encoding="utf-8",
    )
    imp_gen = preview_import_directory(str(ws_gen)).blueprint
    gen_conds = {(e.source, e.target): e.condition for e in imp_gen.skill_binding_edges()}
    assert gen_conds[("lead_orch", "orch-skill")] == "When auditing repository security posture"


def test_collect_blueprint_warnings_flags_generic_skill_descriptions():
    """_collect_blueprint_warnings warns on legacy boilerplate, 'Use when <...', and empty descriptions."""
    bp = _build_skill_routing_blueprint(bp_id="warn-check")
    assert _collect_blueprint_warnings(bp) == []

    bp_bad = _build_skill_routing_blueprint(bp_id="warn-bad")
    bp_bad.skills = [
        SkillSpec(
            id="legacy-sk",
            name="Legacy Skill",
            description="Reusable domain skill, workflow, or document template for subagents",
            instructions="Do something.",
        ),
        SkillSpec(
            id="placeholder-sk",
            name="Placeholder Skill",
            description="Use when <specify the domain, files, or workflow that should trigger this skill>.",
            instructions="Do something.",
        ),
        SkillSpec(
            id="empty-sk",
            name="Empty Skill",
            description="   ",
            instructions="Do something.",
        ),
        SkillSpec(
            id="specific-sk",
            name="Specific Skill",
            description="Validate SQLite migration scripts for idempotency and backward compatibility.",
            instructions="Check migrations.",
        ),
    ]
    bp_bad.topology.edges = [
        TopologyEdge(id="e1", source="lead_orch", target="coder", condition="Step 1: Go", order=1, required=True)
    ]

    warnings = _collect_blueprint_warnings(bp_bad)
    for bad_id in ("legacy-sk", "placeholder-sk", "empty-sk"):
        assert any(
            bad_id in w and "generic placeholder or empty description" in w for w in warnings
        ), f"Expected warning for {bad_id}, got: {warnings}"
    assert not any("specific-sk" in w for w in warnings)


def test_starter_sdlc_blueprints_compile_clean_with_custom_skill_triggers():
    """Both starter memory-augmented-sdlc blueprints have zero warnings, single H1s, untouched prompts, and custom triggers."""
    expected_prompts = {
        "root_orchestrator": (
            "You are the Lead Orchestrator managing a memory-augmented SDLC pipeline. Recall prior "
            "architecture decisions from `project_memory` at session start before delegating: 1. Delegate "
            "codebase analysis and planning to `planner`. 2. Delegate implementation to `coder`. 3. Delegate "
            "independent verification to `verifier`. 4. Loop back to `coder` on `VERDICT: FAIL` (max 3 loops); "
            "stop only on `VERDICT: PASS`. Do NOT edit source code files directly; only write durable learnings "
            "to authorized `read_write` memory stores."
        ),
        "planner": (
            "You are the Architecture Planner in strictly read-only source mode. First recall `project_memory` "
            "and `kg_memory` to avoid redundant file reads, store working hypotheses in `planner_scratchpad`, "
            "update `session_notes` with the active plan, and produce a concise numbered blueprint."
        ),
        "coder": (
            "You are the Implementation Engineer (`coder`). Read `session_notes` and `project_memory` before "
            "editing. Implement clean code and tests, record recurring implementation patterns in `coder_notes`, "
            "and flush durable bug root causes to `project_memory`."
        ),
        "verifier": (
            "You are the independent QA & Verification Critic (`verifier`). Never modify project source files "
            "or shared memory. Before running `git diff` or `git status`, verify `git rev-parse --is-inside-work-tree` "
            "(if not a git repository, report an explicit environment precondition `WARN`, or `VERDICT: FAIL` if "
            "diff verification is required). Run `pytest -v` (and support `python -m pytest --collect-only` for "
            "test readiness); treat pytest exit code `5` (\"no tests collected\") as a reportable `WARN` / precondition "
            "gap rather than silently returning `VERDICT: PASS`. Record test regression trends in private "
            "`verifier_history` and conclude with `VERDICT: PASS` or `VERDICT: FAIL`."
        ),
    }
    forbidden_prompt_skill_names = (
        "api-design-principles",
        "fastapi-expert",
        "react-expert",
        "tdd-skill",
        "evaluate-project",
    )

    for bp_filename in ("memory-augmented-sdlc.yaml", "memory-augmented-sdlc-react-python.yaml"):
        bp = yaml_to_blueprint((BLUEPRINTS_DIR / bp_filename).read_text(encoding="utf-8"))

        # Zero blueprint warnings
        assert _collect_blueprint_warnings(bp) == [], f"Unexpected warnings for {bp_filename}"

        # No generic skill descriptions or duplicate top H1s
        for sk in bp.skills:
            assert not is_generic_skill_description(sk.description), f"{bp_filename}:{sk.id} still generic"
            non_empty_lines = [ln.strip() for ln in (sk.instructions or "").splitlines() if ln.strip()]
            if sk.id in ("api-design-principles", "fastapi-expert", "react-expert"):
                assert non_empty_lines[0].startswith("# ")
                assert not non_empty_lines[1].startswith("# "), (
                    f"{bp_filename}:{sk.id} still has duplicate top H1: {non_empty_lines[:2]}"
                )
                assert non_empty_lines.count(non_empty_lines[0]) == 1

        # System prompts untouched and free of hardcoded domain skill names
        actual_prompts = {
            bp.orchestrator.id: " ".join(bp.orchestrator.system_prompt.split()),
            **{sa.id: " ".join(sa.system_prompt.split()) for sa in bp.subagents},
        }
        for aid, expected_txt in expected_prompts.items():
            assert actual_prompts[aid] == expected_txt, f"{bp_filename}:{aid} system_prompt changed"
            for sk_name in forbidden_prompt_skill_names:
                assert sk_name not in actual_prompts[aid]

        # All explicit skill edges carry custom conditions
        skill_edges = bp.skill_binding_edges()
        assert skill_edges
        for edge in skill_edges:
            assert is_custom_skill_edge_condition(edge.condition, edge.target), (
                f"{bp_filename} edge {edge.id} has non-custom condition: {edge.condition!r}"
            )

        # Compile across all 4 harnesses and verify triggers appear in Section 5 & subagents
        for harness in ALL_HARNESSES:
            comp = compile_architecture(bp, harness=harness)
            fmap = {f.relative_path: f.content for f in comp.files}
            contract_path, coder_path = _contract_and_subagent_paths(harness, bp.metadata.id)
            planner_path = coder_path.replace("coder.md", "planner.md")

            contract_md = fmap[contract_path]
            coder_md = fmap[coder_path]
            planner_md = fmap[planner_path]

            if bp.metadata.id == "memory-augmented-sdlc" and harness in ("opencode", "opencode_v2"):
                for forbidden in ("GEMINI.md", ".agents/plugins/", "antigravity", "/tdd-skill"):
                    assert forbidden not in contract_md

            for edge in skill_edges:
                assert f"  - *Trigger (`{edge.source}`)*: {edge.condition}" in contract_md
                if edge.source == "coder":
                    assert f"| *Trigger*: {edge.condition}" in coder_md
                elif edge.source == "planner":
                    assert f"| *Trigger*: {edge.condition}" in planner_md
