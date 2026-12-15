"""Comprehensive pytest suite for HarnessForge backend (Schemas, Storage, Multi-Harness Compilers, Sandbox, Runner, Evaluator, Advisor, API)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.compilers import compile_architecture
from app.db.database import init_db
from app.db.storage import get_blueprint, list_blueprints, list_tasks
from app.main import app


@pytest.fixture(scope="module")
def client():
    init_db()
    with TestClient(app) as c:
        yield c


def test_starter_blueprints_and_tasks_loaded():
    bps = list_blueprints()
    bp_ids = {b.metadata.id for b in bps}
    assert "solo-generalist" in bp_ids
    assert "planner-coder-verifier" in bp_ids
    assert "parallel-specialist-swarm" in bp_ids

    tasks = list_tasks()
    task_ids = {t.id for t in tasks}
    assert "bugfix-auth-token" in task_ids
    assert "feature-rate-limiter" in task_ids
    assert "refactor-order-pricing" in task_ids


@pytest.mark.parametrize("harness", ["claude_code", "antigravity", "opencode"])
def test_multi_harness_dual_mode_compiler(harness: str):
    found = get_blueprint("planner-coder-verifier")
    assert found is not None
    bp, _, _ = found

    compiled = compile_architecture(bp, harness=harness, run_id="test-compile-run")  # type: ignore[arg-type]
    paths = {f.relative_path for f in compiled.files}

    # Universal runtime topology state-machine & telemetry scripts must always be generated
    assert ".harness-eval/hook_runner.py" in paths
    assert ".harness-eval/topology_config.json" in paths
    assert ".harness-eval/state.json" in paths

    if harness == "claude_code":
        assert "CLAUDE.md" in paths
        assert ".claude/agents/planner.md" in paths
        assert ".claude/agents/coder.md" in paths
        assert ".claude/agents/verifier.md" in paths
        assert ".claude/settings.local.json" in paths
    elif harness == "antigravity":
        assert "GEMINI.md" in paths
        plugin_p = f".agents/plugins/{bp.metadata.id}"
        assert f"{plugin_p}/plugin.json" in paths
        assert f"{plugin_p}/rules/AGENTS.md" in paths
        assert f"{plugin_p}/agents/planner.md" in paths
        assert f"{plugin_p}/agents/coder.md" in paths
        assert f"{plugin_p}/hooks.json" in paths
        assert f"{plugin_p}/.harness-eval/hook_runner.py" in paths
    elif harness == "opencode":
        assert "AGENTS.md" in paths
        assert "opencode.json" in paths
        assert ".opencode/agent/planner.md" in paths
        assert ".opencode/plugin/harness_eval_telemetry.ts" in paths


def test_hook_runner_enforces_topology_and_permissions(tmp_path: Path):
    """Verify that .harness-eval/hook_runner.py blocks out-of-order subagent calls and unauthorized root writes."""
    found = get_blueprint("planner-coder-verifier")
    assert found is not None
    bp, _, _ = found
    bp.topology.enforcement_mode = "dual"
    bp.orchestrator.permissions.allow_write = False
    compiled = compile_architecture(bp, harness="claude_code", run_id="preview-run")

    for cf in compiled.files:
        dest = tmp_path / cf.relative_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(cf.content, encoding="utf-8")

    hook_script = tmp_path / ".harness-eval" / "hook_runner.py"

    # 1. Root orchestrator attempts direct Write (should be blocked with exit code 2 because allow_write=False)
    proc_write = subprocess.run(
        [sys.executable, str(hook_script), "PreToolUse"],
        cwd=str(tmp_path),
        input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": "foo.py"}}),
        capture_output=True,
        text=True,
    )
    assert proc_write.returncode == 2
    assert "allow_write: false" in proc_write.stderr

    # 2. Root orchestrator attempts to call `coder` (Step 2) BEFORE required `planner` (Step 1) -> blocked with exit code 2
    proc_order = subprocess.run(
        [sys.executable, str(hook_script), "PreToolUse"],
        cwd=str(tmp_path),
        input=json.dumps({"tool_name": "Task", "tool_input": {"subagent_type": "coder"}}),
        capture_output=True,
        text=True,
    )
    assert proc_order.returncode == 2
    assert "Out-of-order subagent call blocked" in proc_order.stderr

    # 3. Calling `planner` (Step 1) succeeds with exit code 0
    proc_plan = subprocess.run(
        [sys.executable, str(hook_script), "PreToolUse"],
        cwd=str(tmp_path),
        input=json.dumps({"tool_name": "Task", "tool_input": {"subagent_type": "planner"}}),
        capture_output=True,
        text=True,
    )
    assert proc_plan.returncode == 0


def test_end_to_end_api_run_evaluation_ab_compare_and_advisor(client: TestClient):
    # 1. Run `solo-generalist` on `bugfix-auth-token`
    resp1 = client.post(
        "/api/runs",
        json={
            "architecture_id": "solo-generalist",
            "task_id": "bugfix-auth-token",
            "harness": "claude_code",
            "mode": "simulated_benchmark",
            "auto_evaluate": True,
        },
    )
    assert resp1.status_code == 200
    run1_id = resp1.json()["id"]

    # Trigger explicit evaluation to ensure report is ready synchronously
    ev1_resp = client.post(f"/api/evaluations/runs/{run1_id}/evaluate")
    assert ev1_resp.status_code == 200
    ev1 = ev1_resp.json()
    assert ev1["deterministic_score"] == 100.0
    assert ev1["all_required_verifiers_passed"] is True

    # 2. Run `planner-coder-verifier` on `bugfix-auth-token` with `antigravity`
    resp2 = client.post(
        "/api/runs",
        json={
            "architecture_id": "planner-coder-verifier",
            "task_id": "bugfix-auth-token",
            "harness": "antigravity",
            "mode": "simulated_benchmark",
            "auto_evaluate": True,
        },
    )
    assert resp2.status_code == 200
    run2_id = resp2.json()["id"]
    ev2_resp = client.post(f"/api/evaluations/runs/{run2_id}/evaluate")
    assert ev2_resp.status_code == 200
    ev2 = ev2_resp.json()
    assert ev2["deterministic_score"] == 100.0
    assert ev2["topology_adherence_pct"] == 100.0
    bp2 = get_blueprint("planner-coder-verifier")[0]
    assert len(ev2["trajectory"]["per_node_breakdown"]) == 1 + len(bp2.subagents)

    # 3. Side-by-Side A/B Comparison
    cmp_resp = client.post("/api/evaluations/compare", json={"run_ids": [run1_id, run2_id]})
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["winner_run_id"] in (run1_id, run2_id)
    assert len(cmp_data["key_takeaways"]) >= 1

    # 4. AI Architecture Advisor generates actionable v2 YAML patch for solo-generalist
    adv_resp = client.get(f"/api/evaluations/runs/{run1_id}/advisor")
    assert adv_resp.status_code == 200
    adv_data = adv_resp.json()
    assert adv_data["proposed_version"] == "1.1.0"
    assert len(adv_data["diagnoses"]) >= 1
    assert "verifier" in adv_data["unified_yaml_diff"]

    # 5. Formatted Plain-Text Execution Log endpoint & Single Run Deletion
    log_resp = client.get(f"/api/runs/{run1_id}/log")
    assert log_resp.status_code == 200
    assert "HARNESSFORGE EXECUTION LOG" in log_resp.json()["log"]

    del_resp = client.delete(f"/api/runs/{run1_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    del2_resp = client.delete(f"/api/runs/{run2_id}")
    assert del2_resp.status_code == 200
    assert del2_resp.json()["deleted"] is True


def test_deploy_and_evaluate_specific_project_directory(client: TestClient, tmp_path: Path):
    """Verify deploying an architecture to a project folder, evaluating that folder, and generating project-specific Advisor improvements."""
    # 1. Export `technical-business-analyst` for `opencode` into a specific project directory
    exp_resp = client.post(
        "/api/blueprints/technical-business-analyst/export",
        json={
            "harness": "opencode",
            "target_directory": str(tmp_path),
            "task_id": "tba-focusflow-todo-app",
        },
    )
    assert exp_resp.status_code == 200
    exp_data = exp_resp.json()
    assert exp_data["exported"] is True
    assert (tmp_path / ".opencode" / "command" / "evaluate-project.md").exists()

    # 2. Evaluate the deployed project directory before deliverables are created -> Advisor diagnoses missing project deliverables & skipped subagents
    eval_dir_resp = client.post(
        "/api/runs/evaluate-directory",
        json={
            "project_directory": str(tmp_path),
            "task_id": "tba-focusflow-todo-app",
            "architecture_id": "technical-business-analyst",
            "harness": "opencode",
        },
    )
    assert eval_dir_resp.status_code == 200
    run_data = eval_dir_resp.json()
    run_id = run_data["id"]
    assert run_data["evaluation"] is not None

    adv_resp = client.get(f"/api/evaluations/runs/{run_id}/advisor?regenerate=true")
    assert adv_resp.status_code == 200
    adv_data = adv_resp.json()
    assert len(adv_data["diagnoses"]) >= 2
    assert any("verifier:" in d["target_component"] for d in adv_data["diagnoses"])


def test_rename_and_delete_architecture_blueprint(client: TestClient):
    """Verify cloning, renaming, and deleting an architecture blueprint via the REST API."""
    orig = client.get("/api/blueprints/solo-generalist").json()["blueprint"]
    orig["metadata"]["id"] = "temp-custom-blueprint"
    orig["metadata"]["name"] = "Temp Custom Blueprint v1"

    create_resp = client.post("/api/blueprints", json={"blueprint": orig})
    assert create_resp.status_code == 200
    assert create_resp.json()["blueprint"]["metadata"]["name"] == "Temp Custom Blueprint v1"

    # Rename the blueprint
    orig["metadata"]["name"] = "Renamed Enterprise Blueprint"
    rename_resp = client.post("/api/blueprints", json={"blueprint": orig})
    assert rename_resp.status_code == 200
    assert rename_resp.json()["blueprint"]["metadata"]["name"] == "Renamed Enterprise Blueprint"

    # Delete the blueprint
    del_resp = client.delete("/api/blueprints/temp-custom-blueprint")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert client.get("/api/blueprints/temp-custom-blueprint").status_code == 404


def test_enterprise_openai_compatible_provider_opencode(client: TestClient):
    """Verify Enterprise OpenAI-compatible provider config registers models and compiles into opencode.json."""
    orig_cfg = client.get("/api/runs/harnesses/models").json()
    try:
        test_provider = {
            "id": "acme-gateway",
            "name": "Acme Enterprise LLM",
            "protocol": "openai_compatible",
            "base_url": "https://llm.acme.internal/v1",
            "api_key_env": "ACME_LLM_API_KEY",
            "headers": {"X-Tenant-Id": "eng-platform"},
            "models": [{"id": "gpt-4o-enterprise", "name": "GPT-4o Enterprise", "tier": "coding"}],
            "enabled": True,
        }
        put_resp = client.put(
            "/api/runs/harnesses/models",
            json={"custom_providers": [*orig_cfg.get("custom_providers", []), test_provider]},
        )
        assert put_resp.status_code == 200
        updated = put_resp.json()
        assert any(m["id"] == "acme-gateway/gpt-4o-enterprise" for m in updated["native_models"]["opencode"])

        comp_resp = client.get("/api/blueprints/planner-coder-verifier/compile/opencode")
        assert comp_resp.status_code == 200
        oc_file = next(f for f in comp_resp.json()["files"] if f["relative_path"] == "opencode.json")
        oc_json = json.loads(oc_file["content"])
        assert "provider" in oc_json
        assert "acme-gateway" in oc_json["provider"]
        prov_out = oc_json["provider"]["acme-gateway"]
        assert prov_out["npm"] == "@ai-sdk/openai-compatible"
        assert prov_out["options"]["baseURL"] == "https://llm.acme.internal/v1"
        assert prov_out["options"]["apiKey"] == "{env:ACME_LLM_API_KEY}"
        assert prov_out["options"]["headers"]["X-Tenant-Id"] == "eng-platform"
        assert "gpt-4o-enterprise" in prov_out["models"]
    finally:
        client.put(
            "/api/runs/harnesses/models",
            json={
                "tier_map": orig_cfg["tier_map"],
                "native_models": orig_cfg["native_models"],
                "custom_providers": orig_cfg.get("custom_providers", []),
            },
        )


def test_folder_backed_skill_bundles_references_and_scripts(client: TestClient, tmp_path: Path):
    """Verify folder-backed skills (`source_dir`) inspect frontmatter and bundle references/scripts/assets across all 3 harnesses."""
    skill_dir = tmp_path / "react-expert"
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "assets").mkdir(parents=True)

    (skill_dir / "SKILL.md").write_text(
        "---\nname: react-expert\ndescription: React 19 specialist skill\n---\n\n# React Expert\nUse references/server-components.md.\n",
        encoding="utf-8",
    )
    (skill_dir / "references" / "server-components.md").write_text("# RSC Guide\n", encoding="utf-8")
    (skill_dir / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")
    (skill_dir / "assets" / "logo.svg").write_text("<svg></svg>\n", encoding="utf-8")

    # 1. Inspect endpoint parses frontmatter & counts
    insp = client.post("/api/blueprints/inspect-skill-dir", json={"source_dir": str(skill_dir)})
    assert insp.status_code == 200
    info = insp.json()
    assert info["id"] == "react-expert"
    assert info["description"] == "React 19 specialist skill"
    assert info["counts"]["references"] == 1
    assert info["counts"]["scripts"] == 1
    assert info["counts"]["assets"] == 1

    # 2. Compiling across all 3 harnesses preserves SKILL.md + references/ + scripts/ + assets/
    from app.schemas.blueprint import SkillSpec

    found = get_blueprint("solo-generalist")
    assert found is not None
    bp = found[0].model_copy(deep=True)
    bp.skills.append(
        SkillSpec(
            id="react-expert",
            name="React Expert",
            description="React 19 specialist skill",
            source_dir=str(skill_dir),
        )
    )

    for harness, prefix in (
        ("claude_code", ".claude/skills/react-expert"),
        ("antigravity", f".agents/plugins/{bp.metadata.id}/skills/react-expert"),
        ("opencode", ".opencode/skills/react-expert"),
    ):
        comp = compile_architecture(bp, harness=harness, run_id="skill-bundle-test")  # type: ignore[arg-type]
        paths = {f.relative_path for f in comp.files}
        assert f"{prefix}/SKILL.md" in paths
        assert f"{prefix}/references/server-components.md" in paths
        assert f"{prefix}/scripts/check.py" in paths
        assert f"{prefix}/assets/logo.svg" in paths

    # 3. Placeholder ID (e.g. `ba-template-2`) with source_dir pointing to `react-expert` must compile to `react-expert`, NOT `ba-template-2`
    bp_placeholder = found[0].model_copy(deep=True)
    bp_placeholder.skills.append(
        SkillSpec(
            id="ba-template-2",
            name="Custom BA Template 2",
            description="Placeholder",
            source_dir=str(skill_dir),
        )
    )
    inline_resp = client.post(
        "/api/blueprints/compile-preview",
        json={"blueprint": bp_placeholder.model_dump(mode="json"), "harness": "antigravity"},
    )
    assert inline_resp.status_code == 200
    inline_paths = {f["relative_path"] for f in inline_resp.json()["files"]}
    plugin_p = f".agents/plugins/{bp_placeholder.metadata.id}"
    assert f"{plugin_p}/skills/react-expert/SKILL.md" in inline_paths
    assert f"{plugin_p}/skills/react-expert/references/server-components.md" in inline_paths
    assert f"{plugin_p}/skills/ba-template-2/SKILL.md" not in inline_paths


def test_custom_user_commands_compile_across_all_harnesses():
    """Verify blueprint.commands compile to native slash commands/skills in OpenCode, Claude Code, and Antigravity."""
    from app.schemas.blueprint import CommandSpec

    found = get_blueprint("planner-coder-verifier")
    assert found is not None
    bp = found[0].model_copy(deep=True)
    bp.commands.append(
        CommandSpec(
            id="build-ui-epic",
            description="Build the next UI epic from external specs",
            prompt="Read external UI specs and implement EPIC-UI-01 via planner -> coder -> verifier.",
            agent="root_orchestrator",
        )
    )

    oc = compile_architecture(bp, harness="opencode", run_id="cmd-test")
    cc = compile_architecture(bp, harness="claude_code", run_id="cmd-test")
    ag = compile_architecture(bp, harness="antigravity", run_id="cmd-test")

    assert ".opencode/command/build-ui-epic.md" in {f.relative_path for f in oc.files}
    assert ".claude/commands/build-ui-epic.md" in {f.relative_path for f in cc.files}
    assert f".agents/plugins/{bp.metadata.id}/skills/build-ui-epic/SKILL.md" in {f.relative_path for f in ag.files}


def test_issue_1_orphan_guardrail_removal_and_issue_2_agent_id_rename(tmp_path: Path):
    """Verify Issue #1 (orphan guardrail hook removal) and Issue #2 (custom orchestrator/subagent ID rename & runtime enforcement)."""
    found = get_blueprint("planner-coder-verifier")
    assert found is not None
    bp = found[0].model_copy(deep=True)

    # Issue #2: Rename Root Orchestrator ID to `pm_meeting_orchestrator` and subagent `planner` -> `meeting_analyst`
    old_orch = bp.orchestrator.id
    bp.orchestrator.id = "pm_meeting_orchestrator"
    bp.orchestrator.permissions.allow_write = False
    bp.topology.enforcement_mode = "dual"
    bp.topology.entry_node = "pm_meeting_orchestrator"
    for sa in bp.subagents:
        if sa.id == "planner":
            sa.id = "meeting_analyst"
    for edge in bp.topology.edges:
        if edge.source == old_orch:
            edge.source = "pm_meeting_orchestrator"
        if edge.target == "planner":
            edge.target = "meeting_analyst"
        if edge.source == "planner":
            edge.source = "meeting_analyst"

    # Issue #1: Remove all guardrail hooks (simulating deleting an orphan hook after edges were deleted)
    bp.hooks = []

    # Compile across all 3 harnesses and verify renamed orchestrator & subagent IDs propagate cleanly
    oc = compile_architecture(bp, harness="opencode", run_id="rename-test")
    cc = compile_architecture(bp, harness="claude_code", run_id="rename-test")
    ag = compile_architecture(bp, harness="antigravity", run_id="rename-test")

    assert ".opencode/agent/pm_meeting_orchestrator.md" in {f.relative_path for f in oc.files}
    assert ".opencode/agent/meeting_analyst.md" in {f.relative_path for f in oc.files}
    assert ".claude/agents/meeting_analyst.md" in {f.relative_path for f in cc.files}
    assert f".agents/plugins/{bp.metadata.id}/agents/meeting_analyst.md" in {f.relative_path for f in ag.files}

    # Verify hook_runner.py enforces allow_write=False under the renamed orchestrator ID `pm_meeting_orchestrator`
    for cf in cc.files:
        dest = tmp_path / cf.relative_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(cf.content, encoding="utf-8")

    hook_script = tmp_path / ".harness-eval" / "hook_runner.py"
    proc_write = subprocess.run(
        [sys.executable, str(hook_script), "PreToolUse"],
        cwd=str(tmp_path),
        input=json.dumps({"tool_name": "Write", "tool_input": {"file_path": "notes.md"}}),
        capture_output=True,
        text=True,
    )
    assert proc_write.returncode == 2
    assert "pm_meeting_orchestrator" in proc_write.stderr
    assert "allow_write: false" in proc_write.stderr


def test_issue_3_create_deploy_evaluate_and_delete_custom_benchmark_task(client: TestClient, tmp_path: Path):
    """Verify Issue #3: creating custom evaluation benchmark tasks for diverse agentic designs (e.g. product-management / frontend-ui) and evaluating a project against them."""
    task_id = "test-pm-meeting-eval"
    custom_task = {
        "id": task_id,
        "name": "PM Meeting Notes Synthesis Evaluation",
        "category": "product-management",
        "difficulty": "medium",
        "description": "Verifies PM meeting synthesis deliverables.",
        "prompt": "Synthesize meeting notes into MEETING_SUMMARY.md.",
        "workspace_source": str(tmp_path),
        "expected_subagents": ["meeting_analyst"],
        "verifiers": [
            {
                "id": "summary_exists",
                "name": "MEETING_SUMMARY.md exists",
                "type": "file_exists",
                "target_path": "MEETING_SUMMARY.md",
                "weight": 1.0,
                "required": True,
                "timeout_seconds": 10,
            },
            {
                "id": "pm_sections",
                "name": "Required PM Sections Present",
                "type": "markdown_sections_present",
                "target_path": "MEETING_SUMMARY.md",
                "pattern": "Executive Summary,Decisions,Action Items",
                "weight": 2.0,
                "required": True,
                "timeout_seconds": 15,
            },
        ],
        "tags": ["product-management", "no-code"],
    }
    try:
        # 1. Create custom benchmark task via API
        create_resp = client.post("/api/tasks", json={"task": custom_task})
        assert create_resp.status_code == 200
        assert create_resp.json()["task"]["id"] == task_id
        assert create_resp.json()["task"]["category"] == "product-management"

        # 2. Write deliverable in tmp_path and evaluate project folder using the new custom benchmark task
        (tmp_path / "MEETING_SUMMARY.md").write_text(
            "# Meeting Summary\n\n## Executive Summary\nAligned on Q4 launch.\n\n## Decisions\nApproved React 19 UI.\n\n## Action Items\n- Ship MVP.\n",
            encoding="utf-8",
        )
        eval_resp = client.post(
            "/api/runs/evaluate-directory",
            json={
                "project_directory": str(tmp_path),
                "task_id": task_id,
                "architecture_id": "solo-generalist",
                "harness": "antigravity",
            },
        )
        assert eval_resp.status_code == 200
        ev = eval_resp.json()["evaluation"]
        assert ev["deterministic_score"] == 100.0
        assert ev["all_required_verifiers_passed"] is True
    finally:
        del_resp = client.delete(f"/api/tasks/{task_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True


def test_issue_4_mcp_server_assignments_and_three_harness_examples():
    """Verify Issue #4: per-agent MCP server assignments & all 3 example blueprints (Antigravity, Claude Code, OpenCode)."""
    # 1. Antigravity example
    agy_tuple = get_blueprint("mcp-antigravity-fullstack-studio")
    assert agy_tuple is not None
    agy_comp = compile_architecture(agy_tuple[0], harness="antigravity", run_id="mcp-agy-test")
    agy_files = {f.relative_path: f.content for f in agy_comp.files}
    mcp_path = ".agents/plugins/mcp-antigravity-fullstack-studio/mcp_config.json"
    assert mcp_path in agy_files
    agy_mcp = json.loads(agy_files[mcp_path])["mcpServers"]
    assert "code-graph" in agy_mcp and agy_mcp["code-graph"]["command"] == "npx"
    assert "stitch" in agy_mcp
    assert "enable_mcp_tools: true" in agy_files[".agents/plugins/mcp-antigravity-fullstack-studio/agents/codebase_architect.md"]
    assert "enable_mcp_tools: false" in agy_files[".agents/plugins/mcp-antigravity-fullstack-studio/agents/qa_verifier.md"]

    # 2. Claude Code example
    cc_tuple = get_blueprint("mcp-claude-code-security-ops")
    assert cc_tuple is not None
    cc_comp = compile_architecture(cc_tuple[0], harness="claude_code", run_id="mcp-cc-test")
    cc_files = {f.relative_path: f.content for f in cc_comp.files}
    assert ".mcp.json" in cc_files
    cc_mcp = json.loads(cc_files[".mcp.json"])["mcpServers"]
    assert "github" in cc_mcp and cc_mcp["sentry"]["type"] == "sse"
    assert "mcp__sentry__*" in cc_files[".claude/agents/sentry_triager.md"]
    assert "mcp__filesystem__*" not in cc_files[".claude/agents/sentry_triager.md"]
    assert "mcp__github__*" in cc_files[".claude/agents/security_reviewer.md"]

    # 3. OpenCode example
    oc_tuple = get_blueprint("mcp-opencode-data-platform")
    assert oc_tuple is not None
    oc_comp = compile_architecture(oc_tuple[0], harness="opencode", run_id="mcp-oc-test")
    oc_files = {f.relative_path: f.content for f in oc_comp.files}
    oc_json = json.loads(oc_files["opencode.json"])
    assert oc_json["mcp"]["context7"]["type"] == "remote"
    assert oc_json["mcp"]["postgres"]["type"] == "local"
    assert oc_json["agent"]["e2e_qa_tester"]["tools"]["playwright*"] is True
    assert oc_json["agent"]["e2e_qa_tester"]["tools"]["postgres*"] is False
    assert oc_json["agent"]["data_engineer"]["tools"]["postgres*"] is True
    assert oc_json["agent"]["data_engineer"]["tools"]["playwright*"] is False


def test_issue_5_blocking_run_preflight_and_stale_cleanup(client: TestClient):
    """Verify Issue #5: preliminary pre-flight checks, single-flight blocking concurrency guard, and stale evaluation cleanup."""
    from app.db.database import save_run, utc_now_iso
    from app.runner import executor
    from app.schemas.evaluation import RunRecordSchema

    # 1. Pre-flight check passes for valid blueprint & task
    pf_ok = client.post(
        "/api/runs/preflight",
        json={
            "architecture_id": "solo-generalist",
            "task_id": "bugfix-auth-token",
            "harness": "claude_code",
            "mode": "simulated_benchmark",
        },
    )
    assert pf_ok.status_code == 200
    pf_ok_data = pf_ok.json()
    assert pf_ok_data["ready"] is True
    assert pf_ok_data["active_run_id"] is None
    assert all(c["status"] != "fail" for c in pf_ok_data["checks"])

    # 2. Pre-flight check fails for missing blueprint or missing task
    pf_bad = client.post(
        "/api/runs/preflight",
        json={
            "architecture_id": "nonexistent-arch-xyz",
            "task_id": "nonexistent-task-xyz",
            "harness": "claude_code",
            "mode": "simulated_benchmark",
        },
    )
    assert pf_bad.status_code == 200
    pf_bad_data = pf_bad.json()
    assert pf_bad_data["ready"] is False
    failed_ids = {c["id"] for c in pf_bad_data["checks"] if c["status"] == "fail"}
    assert "blueprint_valid" in failed_ids
    assert "task_workspace" in failed_ids

    # 3. Single-flight blocking concurrency lock returns 409 Conflict while another run is active
    fake_active_id = "run-active-lock-test"
    with executor._run_registry_lock:
        executor._starting_run_ids.add(fake_active_id)
    try:
        active_resp = client.get("/api/runs/active")
        assert active_resp.status_code == 200
        assert active_resp.json()["has_active_run"] is True
        assert active_resp.json()["active_run"]["id"] == fake_active_id

        pf_blocked = client.post(
            "/api/runs/preflight",
            json={
                "architecture_id": "solo-generalist",
                "task_id": "bugfix-auth-token",
                "harness": "claude_code",
                "mode": "simulated_benchmark",
            },
        )
        assert pf_blocked.status_code == 200
        assert pf_blocked.json()["ready"] is False
        assert pf_blocked.json()["active_run_id"] == fake_active_id

        conflict_resp = client.post(
            "/api/runs",
            json={
                "architecture_id": "solo-generalist",
                "task_id": "bugfix-auth-token",
                "harness": "claude_code",
                "mode": "simulated_benchmark",
                "auto_evaluate": False,
            },
        )
        assert conflict_resp.status_code == 409
        assert fake_active_id in conflict_resp.json()["detail"]

        del_active_resp = client.delete(f"/api/runs/{fake_active_id}")
        assert del_active_resp.status_code == 409
    finally:
        with executor._run_registry_lock:
            executor._starting_run_ids.discard(fake_active_id)

    assert client.get("/api/runs/active").json()["has_active_run"] is False

    # 4. Stale evaluation detection & cleanup (orphaned 'running' + 'cancelled' without evaluation)
    stale_running = RunRecordSchema(
        id="deploy-stale-running-1",
        architecture_id="solo-generalist",
        architecture_name="Solo Generalist",
        architecture_version="1.0.0",
        task_id="bugfix-auth-token",
        task_name="Stale Running Task",
        harness="claude_code",
        mode="simulated_benchmark",
        status="running",
        sandbox_path="",
        cli_command="claude",
        started_at=utc_now_iso(),
    )
    stale_cancelled = RunRecordSchema(
        id="deploy-stale-cancelled-2",
        architecture_id="solo-generalist",
        architecture_name="Solo Generalist",
        architecture_version="1.0.0",
        task_id="bugfix-auth-token",
        task_name="Stale Cancelled Task",
        harness="claude_code",
        mode="simulated_benchmark",
        status="cancelled",
        sandbox_path="",
        cli_command="claude",
        started_at=utc_now_iso(),
    )
    save_run(stale_running)
    save_run(stale_cancelled)

    clear_resp = client.delete("/api/runs/stale")
    assert clear_resp.status_code == 200
    clear_data = clear_resp.json()
    assert "deploy-stale-running-1" in clear_data["cleared_run_ids"]
    assert "deploy-stale-cancelled-2" in clear_data["cleared_run_ids"]
    assert clear_data["cleared_count"] >= 2

    # 5. Idempotent DELETE on already-missing stale run ID returns 200 (no 404 trap)
    ghost_del = client.delete("/api/runs/deploy-4c3e26a8")
    assert ghost_del.status_code == 200
    assert ghost_del.json()["deleted"] is False
    assert ghost_del.json()["already_missing"] is True


def test_issue_6_workflow_handoff_edges_normalization_and_compilation():
    """Verify Issue #6: reversed skill->agent edges are normalized, workflow handoffs are separated from skill assignments,
    and compiled markdown/subagents/topology_config reflect the true workflow design."""
    from app.schemas.blueprint import AgentArchitecture, TopologyEdge

    bp_tuple = get_blueprint("planner-coder-verifier")
    assert bp_tuple is not None
    bp = bp_tuple[0].model_copy(deep=True)

    # Inject a reversed Skill -> Agent edge (required=True, generic 'Step 7 handoff'), a duplicate, and a dangling edge
    bp.topology.edges.extend(
        [
            TopologyEdge(
                id="e_reversed_skill",
                source="diff-audit",
                target="coder",
                condition="Step 7 handoff",
                order=99,
                required=True,
                max_loops=3,
            ),
            TopologyEdge(
                id="e_dangling",
                source="ghost_agent",
                target="coder",
                condition="Broken",
                order=100,
                required=True,
                max_loops=1,
            ),
        ]
    )
    normalized = AgentArchitecture.model_validate(bp.model_dump())

    # 1. Agent-to-agent workflow handoffs are strictly numbered 1..N with zero skill or dangling edges
    wf_edges = normalized.workflow_handoff_edges()
    assert [e.order for e in wf_edges] == list(range(1, len(wf_edges) + 1))
    assert all(e.source != "diff-audit" and e.target != "diff-audit" for e in wf_edges)
    assert all(e.source != "ghost_agent" for e in wf_edges)

    # 2. Reversed skill->agent edge was flipped to coder -> diff-audit with required=False and clean condition
    sk_edges = normalized.skill_binding_edges()
    coder_skill_edge = next((e for e in sk_edges if e.source == "coder" and e.target == "diff-audit"), None)
    assert coder_skill_edge is not None
    assert coder_skill_edge.required is False
    assert coder_skill_edge.max_loops == 1
    assert coder_skill_edge.condition == "Applies /diff-audit"

    # 3. Compilation across all 3 harnesses keeps skills out of Mandatory Workflow Topology & topology_config.json,
    #    prints Assigned to in Section 5, and injects Assigned Skills into compiled subagent files
    for harness, root_doc, subagent_path in (
        ("antigravity", "GEMINI.md", f".agents/plugins/{normalized.metadata.id}/agents/coder.md"),
        ("claude_code", "CLAUDE.md", ".claude/agents/coder.md"),
        ("opencode", "AGENTS.md", ".opencode/agent/coder.md"),
    ):
        comp = compile_architecture(normalized, harness=harness, run_id="issue6-test")
        files_map = {f.relative_path: f.content for f in comp.files}
        root_md = files_map[root_doc]
        topo_section = root_md.split("## 4. Mandatory Workflow Topology")[1].split("## 5. Available Skills")[0]
        assert "diff-audit" not in topo_section
        skills_section = root_md.split("## 5. Available Skills")[1].split("## 6.")[0]
        assert "`coder`" in skills_section and "`diff-audit`" in skills_section

        assert "## Assigned Skills" in files_map[subagent_path]
        assert "`/diff-audit`" in files_map[subagent_path]

        topo_cfg = json.loads(files_map[".harness-eval/topology_config.json"])
        assert all(e["source"] != "diff-audit" and e["target"] != "diff-audit" for e in topo_cfg["edges"])

    # 4. SDLC (Custom) blueprint loads and compiles with zero skill-as-handoff corruption & sorted skill assignments
    sdlc_tuple = get_blueprint("planner-coder-verifier-custom")
    if sdlc_tuple is not None:
        sdlc_bp = sdlc_tuple[0]
        sdlc_wf = sdlc_bp.workflow_handoff_edges()
        sdlc_skill_ids = {s.id for s in sdlc_bp.skills}
        assert all(e.source not in sdlc_skill_ids and e.target not in sdlc_skill_ids for e in sdlc_wf)
        assert [e.order for e in sdlc_wf] == list(range(1, len(sdlc_wf) + 1))
        sdlc_sk = sdlc_bp.skill_binding_edges()
        sk_keys = [(e.source.lower(), e.target.lower()) for e in sdlc_sk]
        assert sk_keys == sorted(sk_keys)


def test_generated_agent_files_match_canvas_details_and_omit_tba_for_non_tba():
    """Verify Generated Agent & Configuration Files include complete canvas agent details across all 3 harnesses
    and do NOT emit TBA-only commands for non-TBA blueprints."""
    sdlc_tuple = get_blueprint("planner-coder-verifier")
    assert sdlc_tuple is not None
    sdlc_bp = sdlc_tuple[0].model_copy(deep=True)
    sdlc_bp.orchestrator.id = "sdlc_lead"
    sdlc_bp.orchestrator.permissions.allowed_commands = ["git status"]

    for harness, root_doc, verifier_path in (
        ("antigravity", "GEMINI.md", f".agents/plugins/{sdlc_bp.metadata.id}/agents/verifier.md"),
        ("claude_code", "CLAUDE.md", ".claude/agents/verifier.md"),
        ("opencode", "AGENTS.md", ".opencode/agent/verifier.md"),
        ("opencode_v2", "AGENTS.md", ".opencode/agents/verifier.md"),
    ):
        comp = compile_architecture(sdlc_bp, harness=harness, run_id="canvas-align-test")
        files_map = {f.relative_path: f.content for f in comp.files}

        # 1. Non-TBA blueprint must NOT emit generate-tba-pack or mention nonexistent TBA subagents
        assert not any("generate-tba-pack" in p for p in files_map)
        for path, content in files_map.items():
            if "verify-setup" in path or "evaluate-project" in path:
                assert "requirements_elicitor" not in content
                assert "WORKFLOWS_AND_DELIVERY_DOCS.md" not in content
                assert "sdlc_lead" in content

        # 2. Root doc includes orchestrator ID, role, tools, allowed_commands, and subagent max_turns & tools
        root_md = files_map[root_doc]
        assert "`sdlc_lead`" in root_md
        assert "`git status`" in root_md
        assert "Max Turns" in root_md

        # 3. Verifier subagent file includes turn limit, tools, allowed_commands (`pytest`), and assigned skills
        ver_md = files_map[verifier_path]
        if harness in ("opencode", "opencode_v2"):
            assert "steps: 12" in ver_md
            assert "max_turns:" not in ver_md
            assert "mode: subagent" in ver_md
        else:
            assert "max_turns: 12" in ver_md
        assert "`pytest`" in ver_md
        assert "`/diff-audit`" in ver_md

        if harness == "claude_code":
            settings_json = json.loads(files_map[".claude/settings.local.json"])
            assert "Bash(pytest*)" in settings_json["permissions"]["allow"]
            assert "Bash(git status*)" in settings_json["permissions"]["allow"]
            assert "Bash(rm -rf /*)" in settings_json["permissions"]["deny"]
        elif harness == "opencode":
            oc_json = json.loads(files_map["opencode.json"])
            assert oc_json["agent"]["verifier"]["steps"] == 12
            assert "max_turns" not in oc_json["agent"]["verifier"]
            assert oc_json["agent"]["verifier"]["mode"] == "subagent"
            assert oc_json["agent"]["verifier"]["tools"]["read"] is True
            assert "export const HarnessForgeEvalPlugin" in files_map[".opencode/plugin/harness_eval_telemetry.ts"]
        elif harness == "opencode_v2":
            oc_json = json.loads(files_map["opencode.json"])
            assert oc_json["default_agent"] == "sdlc_lead"
            assert oc_json["agents"]["verifier"]["steps"] == 12
            assert "max_turns" not in oc_json["agents"]["verifier"]
            assert oc_json["agents"]["verifier"]["mode"] == "subagent"
            assert "tools" not in oc_json["agents"]["verifier"]
            assert isinstance(oc_json["agents"]["verifier"]["permissions"], list)
            assert "experimental.idle" not in files_map[".opencode/plugins/harness_eval_telemetry.ts"]
        elif harness == "antigravity":
            assert "allow_shell: true" in ver_md
            assert "`/diff-audit`" in root_md  # Included inside GEMINI.md define_subagent SystemPrompt too

    # 4. TBA blueprint DOES still emit generate-tba-pack for Antigravity and OpenCode
    tba_tuple = get_blueprint("technical-business-analyst")
    assert tba_tuple is not None
    tba_agy = compile_architecture(tba_tuple[0], harness="antigravity", run_id="tba-check")
    assert any("generate-tba-pack" in f.relative_path for f in tba_agy.files)
    tba_oc = compile_architecture(tba_tuple[0], harness="opencode", run_id="tba-check")
    assert any("generate-tba-pack" in f.relative_path for f in tba_oc.files)


def test_mcp_workspace_path_resolution_and_clean_json_output(tmp_path: Path):
    """Verify standard mcpServers config (e.g. codegraph with ${WORKSPACE} arg & empty env) compiles cleanly across all 3 harnesses."""
    from app.schemas.blueprint import MCPServerSpec

    bp_tuple = get_blueprint("solo-generalist")
    assert bp_tuple is not None
    bp = bp_tuple[0].model_copy(deep=True)
    bp.mcp_servers = [
        MCPServerSpec(
            id="codegraph",
            description="CodeGraph AST indexer",
            transport="stdio",
            command="npx",
            args=["-y", "@cartographai/mcp-server-codegraph", "${WORKSPACE}"],
            env={},
        )
    ]
    bp.orchestrator.mcp_servers = ["codegraph"]

    target_dir = tmp_path / "My Project Folder"
    target_dir.mkdir(parents=True, exist_ok=True)
    expected_posix = str(target_dir.resolve()).replace("\\", "/")

    # 1. Preview mode (workspace_dir=None) preserves ${WORKSPACE} placeholder and omits empty env
    cc_preview = compile_architecture(bp, harness="claude_code", run_id="mcp-preview")
    cc_preview_mcp = json.loads(
        next(f.content for f in cc_preview.files if f.relative_path == ".mcp.json")
    )["mcpServers"]["codegraph"]
    assert cc_preview_mcp == {
        "command": "npx",
        "args": ["-y", "@cartographai/mcp-server-codegraph", "${WORKSPACE}"],
    }

    # 2. Deploy mode (workspace_dir=target_dir) resolves ${WORKSPACE} with forward slashes across all 3 harnesses
    cc_dep = compile_architecture(bp, harness="claude_code", run_id="mcp-dep", workspace_dir=str(target_dir))
    cc_dep_mcp = json.loads(
        next(f.content for f in cc_dep.files if f.relative_path == ".mcp.json")
    )["mcpServers"]["codegraph"]
    assert cc_dep_mcp == {
        "command": "npx",
        "args": ["-y", "@cartographai/mcp-server-codegraph", expected_posix],
    }

    agy_dep = compile_architecture(bp, harness="antigravity", run_id="mcp-dep", workspace_dir=str(target_dir))
    agy_mcp_path = f".agents/plugins/{bp.metadata.id}/mcp_config.json"
    agy_dep_mcp = json.loads(
        next(f.content for f in agy_dep.files if f.relative_path == agy_mcp_path)
    )["mcpServers"]["codegraph"]
    assert agy_dep_mcp == {
        "command": "npx",
        "args": ["-y", "@cartographai/mcp-server-codegraph", expected_posix],
    }

    oc_dep = compile_architecture(bp, harness="opencode", run_id="mcp-dep", workspace_dir=str(target_dir))
    oc_dep_mcp = json.loads(
        next(f.content for f in oc_dep.files if f.relative_path == "opencode.json")
    )["mcp"]["codegraph"]
    assert oc_dep_mcp == {
        "type": "local",
        "command": ["npx", "-y", "@cartographai/mcp-server-codegraph", expected_posix],
        "enabled": True,
    }


def test_auto_project_verifiers_and_local_venv_detection(client: TestClient, tmp_path: Path):
    """Verify evaluating ANY deployed project auto-synthesizes project verifiers instead of misfiring bugfix-auth-token,
    and detects local project .venv when present."""
    from app.evaluator.deterministic import find_project_python, synthesize_project_verifiers

    # 1. Create a mini Python app + tests without token_validator.py
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'mini-app'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app" / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (tmp_path / "tests" / "test_calc.py").write_text(
        "from app.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    # Synthesized verifiers include pytest + python syntax check + pyproject.toml, NOT token_validator.py
    verifiers = synthesize_project_verifiers(tmp_path)
    v_ids = {v.id for v in verifiers}
    assert "auto_pytest_suite" in v_ids
    assert "auto_py_compile_app" in v_ids
    assert not any("token_validator" in (v.command or "") or "token_validator" in (v.pattern or "") for v in verifiers)

    # 2. Local .venv detection finds .venv/Scripts/python.exe (Windows) or .venv/bin/python (POSIX)
    fake_venv_py = tmp_path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / (
        "python.exe" if sys.platform == "win32" else "python"
    )
    fake_venv_py.parent.mkdir(parents=True, exist_ok=True)
    fake_venv_py.write_text("", encoding="utf-8")
    assert find_project_python(tmp_path) == fake_venv_py.resolve()
    fake_venv_py.unlink()  # Remove empty stub so real pytest runs via fallback python

    # 3. POST /api/runs/evaluate-directory with default bugfix-auth-token auto-switches to auto-detected-project-eval
    resp = client.post(
        "/api/runs/evaluate-directory",
        json={
            "project_directory": str(tmp_path),
            "task_id": "bugfix-auth-token",
            "architecture_id": "solo-generalist",
            "harness": "antigravity",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_id"] == "auto-detected-project-eval"
    ev = data["evaluation"]
    assert ev is not None
    assert ev["deterministic_score"] == 100.0
    assert ev["all_required_verifiers_passed"] is True

    # 4. Most recently completed evaluation sorts first in list_runs() even if its original started_at was older
    from app.db.database import list_runs, save_run
    from app.schemas.evaluation import RunRecordSchema

    older_started_recently_completed = RunRecordSchema(
        id="deploy-recent-eval-order-test",
        architecture_id="solo-generalist",
        architecture_name="Solo Generalist",
        architecture_version="1.0.0",
        task_id="auto-detected-project-eval",
        task_name="Recently Completed Eval",
        harness="antigravity",
        mode="interactive",
        status="completed",
        sandbox_path=str(tmp_path),
        cli_command="agy",
        started_at="2020-01-01T00:00:00+00:00",
        completed_at="2099-12-31T23:59:59+00:00",
    )
    save_run(older_started_recently_completed)
    try:
        ordered = list_runs(limit=10)
        assert ordered[0].id == "deploy-recent-eval-order-test"
    finally:
        client.delete("/api/runs/deploy-recent-eval-order-test")


def test_app_config_harness_lock_and_per_provider_token_pricing(client: TestClient):
    """Verify /api/config persists target_harness, harness_locked, and per-provider/tier & per-model token pricing."""
    from app.runner.transcript_parsers import estimate_cost_usd

    orig_cfg = client.get("/api/config").json()
    try:
        updated = json.loads(json.dumps(orig_cfg))
        updated["target_harness"] = "antigravity"
        updated["harness_locked"] = True
        updated["token_pricing"]["providers"]["google"]["reasoning"] = {
            "input_per_1m": 20.0,
            "output_per_1m": 80.0,
            "cache_read_per_1m": 2.0,
        }
        updated["token_pricing"]["model_overrides"]["enterprise-llm/my-model"] = {
            "input_per_1m": 1.0,
            "output_per_1m": 4.0,
            "cache_read_per_1m": 0.1,
        }

        put_resp = client.put("/api/config", json=updated)
        assert put_resp.status_code == 200
        saved = put_resp.json()
        assert saved["target_harness"] == "antigravity"
        assert saved["harness_locked"] is True

        # Verify estimate_cost_usd uses the custom Google reasoning rate (20 / 80 / 2 per 1M)
        google_cost = estimate_cost_usd(500_000, 250_000, 100_000, model="gemini-4-neon-high")
        assert google_cost == round(0.5 * 20.0 + 0.25 * 80.0 + 0.1 * 2.0, 6)

        # Verify exact model override takes precedence
        override_cost = estimate_cost_usd(1_000_000, 500_000, 0, model="enterprise-llm/my-model")
        assert override_cost == round(1.0 * 1.0 + 0.5 * 4.0, 6)

        # Reset pricing preserves harness lock while restoring default rates
        reset_resp = client.post("/api/config/reset-pricing")
        assert reset_resp.status_code == 200
        assert reset_resp.json()["harness_locked"] is True
        assert reset_resp.json()["token_pricing"]["model_overrides"] == {}
    finally:
        client.put("/api/config", json=orig_cfg)


def test_mcp_cwd_windows_roundtrip_compile_and_export(client: TestClient, tmp_path: Path):
    """Verify Windows-path stdio MCP servers (ted-cpv, ted-executor) with cwd round-trip API, YAML, compile-preview, and export."""
    bp_id = "test-ted-mcp-cwd-roundtrip"
    created_run_ids: list[str] = []

    orig = client.get("/api/blueprints/solo-generalist").json()["blueprint"]
    orig["metadata"]["id"] = bp_id
    orig["metadata"]["name"] = "TED MCP CWD Roundtrip Test"
    orig["mcp_servers"] = [
        {
            "id": "ted-cpv",
            "description": "TED CPV Python MCP",
            "transport": "stdio",
            "command": "python",
            "args": [
                "D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\cpv_mcp_server.py"
            ],
            "cwd": "D:\\Python_Projects\\TED Business Intelligence",
            "env": {"PYTHONUNBUFFERED": "1"},
        },
        {
            "id": "ted-executor",
            "description": "TED Executor Python MCP",
            "transport": "stdio",
            "command": "python",
            "args": [
                "D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\ted_executor_mcp_server.py"
            ],
            "cwd": "D:\\Python_Projects\\TED Business Intelligence",
            "env": {},
        },
    ]
    orig["orchestrator"]["mcp_servers"] = ["ted-cpv", "ted-executor"]

    try:
        # 1. Save via POST /api/blueprints & retrieve via GET /api/blueprints/{id}
        save_resp = client.post("/api/blueprints", json={"blueprint": orig})
        assert save_resp.status_code == 200
        saved_data = save_resp.json()
        assert "D:\\\\Python_Projects\\\\TED Business Intelligence" in saved_data["raw_yaml"] or (
            "D:\\Python_Projects\\TED Business Intelligence" in saved_data["raw_yaml"]
        )

        get_resp = client.get(f"/api/blueprints/{bp_id}")
        assert get_resp.status_code == 200
        fetched_bp = get_resp.json()["blueprint"]
        assert len(fetched_bp["mcp_servers"]) == 2
        assert fetched_bp["mcp_servers"][0]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
        assert fetched_bp["mcp_servers"][0]["args"] == [
            "D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\cpv_mcp_server.py"
        ]
        assert fetched_bp["mcp_servers"][1]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"

        # 2. Verify YAML round-trip preserves literal Windows backslashes and cwd
        from app.db.storage import yaml_to_blueprint

        reloaded = yaml_to_blueprint(get_resp.json()["raw_yaml"])
        assert reloaded.mcp_servers[0].cwd == "D:\\Python_Projects\\TED Business Intelligence"
        assert reloaded.mcp_servers[0].args == [
            "D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\cpv_mcp_server.py"
        ]

        # 3. Compile preview across all 3 harnesses
        for harness in ("claude_code", "antigravity", "opencode"):
            prev_resp = client.post(
                "/api/blueprints/compile-preview",
                json={"blueprint": fetched_bp, "harness": harness},
            )
            assert prev_resp.status_code == 200
            prev_json = prev_resp.json()
            files_map = {f["relative_path"]: f["content"] for f in prev_json["files"]}

            if harness == "claude_code":
                mcp_json = json.loads(files_map[".mcp.json"])["mcpServers"]
                assert mcp_json["ted-cpv"]["command"] == "python"
                assert mcp_json["ted-cpv"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
                assert mcp_json["ted-cpv"]["args"] == [
                    "D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\cpv_mcp_server.py"
                ]
                assert mcp_json["ted-executor"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "antigravity":
                agy_cfg_path = f".agents/plugins/{bp_id}/mcp_config.json"
                mcp_json = json.loads(files_map[agy_cfg_path])["mcpServers"]
                assert mcp_json["ted-cpv"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
                assert mcp_json["ted-executor"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "opencode":
                oc_json = json.loads(files_map["opencode.json"])
                oc_cpv = oc_json["mcp"]["ted-cpv"]
                assert "cwd" not in oc_cpv
                assert oc_cpv["type"] == "local"
                assert oc_cpv["environment"] == {"PYTHONUNBUFFERED": "1"}
                assert oc_cpv["command"][:7] == [
                    "powershell",
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                ]
                assert "Set-Location -LiteralPath 'D:\\Python_Projects\\TED Business Intelligence'" in oc_cpv["command"][7]
                assert (
                    "& 'python' 'D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\cpv_mcp_server.py'"
                    in oc_cpv["command"][7]
                )
                assert any("ted-cpv" in note and "cwd=" in note for note in prev_json["notes"])
                assert "(cwd: `D:\\Python_Projects\\TED Business Intelligence`)" in files_map["AGENTS.md"]

        # 4. Export across all 3 harnesses to workspace directories
        for harness in ("claude_code", "antigravity", "opencode"):
            target_dir = tmp_path / harness
            target_dir.mkdir(parents=True, exist_ok=True)
            exp_resp = client.post(
                f"/api/blueprints/{bp_id}/export",
                json={"harness": harness, "target_directory": str(target_dir)},
            )
            assert exp_resp.status_code == 200
            exp_data = exp_resp.json()
            if exp_data.get("run_id"):
                created_run_ids.append(exp_data["run_id"])

            if harness == "claude_code":
                exported = json.loads((target_dir / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
                assert exported["ted-cpv"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "antigravity":
                exported = json.loads(
                    (target_dir / ".agents" / "plugins" / bp_id / "mcp_config.json").read_text(encoding="utf-8")
                )["mcpServers"]
                assert exported["ted-cpv"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "opencode":
                oc_exported = json.loads((target_dir / "opencode.json").read_text(encoding="utf-8"))["mcp"]
                assert "cwd" not in oc_exported["ted-cpv"]
                assert "Set-Location -LiteralPath 'D:\\Python_Projects\\TED Business Intelligence'" in oc_exported["ted-cpv"]["command"][7]
    finally:
        for rid in created_run_ids:
            client.delete(f"/api/runs/{rid}")
        client.delete(f"/api/blueprints/{bp_id}")


def test_opencode_cwd_shell_emulation_windows_posix_and_notes():
    """Verify build_opencode_local_command handles Windows (including single quotes) and POSIX paths, and AGENTS.md omits cwd when unset."""
    from app.compilers.base import build_opencode_local_command
    from app.schemas.blueprint import MCPServerSpec

    # 1. No cwd -> unchanged command array
    assert build_opencode_local_command("python", ["-m", "srv"], None) == ["python", "-m", "srv"]

    # 2. Windows path with spaces and single quote -> PowerShell single-quote escaping
    win_cmd = build_opencode_local_command(
        "python",
        ["D:\\Bob's Repo\\srv.py", "--flag"],
        "D:\\Bob's Repo",
    )
    assert win_cmd[:7] == ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command"]
    assert "Set-Location -LiteralPath 'D:\\Bob''s Repo'" in win_cmd[7]
    assert "& 'python' 'D:\\Bob''s Repo\\srv.py' '--flag'" in win_cmd[7]

    # 3. POSIX path -> sh -c wrapper with positional args
    posix_cmd = build_opencode_local_command("python3", ["-m", "my_mcp"], "/opt/my app")
    assert posix_cmd == [
        "sh",
        "-c",
        'cd -- "$1" && shift && exec "$@"',
        "--",
        "/opt/my app",
        "python3",
        "-m",
        "my_mcp",
    ]

    # 4. Compile OpenCode with POSIX cwd and verify AGENTS.md + no "cwd" key + notes
    bp_tuple = get_blueprint("solo-generalist")
    assert bp_tuple is not None
    bp_with_cwd = bp_tuple[0].model_copy(deep=True)
    bp_with_cwd.mcp_servers = [
        MCPServerSpec(
            id="posix-srv",
            description="POSIX service",
            transport="stdio",
            command="python3",
            args=["-m", "my_mcp"],
            cwd="/opt/my app",
        )
    ]
    res_with_cwd = compile_architecture(bp_with_cwd, harness="opencode", run_id="oc-posix-cwd")
    files_with_cwd = {f.relative_path: f.content for f in res_with_cwd.files}
    oc_json = json.loads(files_with_cwd["opencode.json"])
    assert "cwd" not in oc_json["mcp"]["posix-srv"]
    assert oc_json["mcp"]["posix-srv"]["command"] == posix_cmd
    assert "(cwd: `/opt/my app`)" in files_with_cwd["AGENTS.md"]
    assert any("posix-srv" in n and "cwd=/opt/my app" in n for n in res_with_cwd.notes)

    # 5. Unset cwd preserves AGENTS.md without "(cwd:" and leaves opencode notes clean
    bp_no_cwd = bp_tuple[0].model_copy(deep=True)
    bp_no_cwd.mcp_servers = [
        MCPServerSpec(
            id="plain-srv",
            description="Plain service",
            transport="stdio",
            command="python3",
            args=["-m", "my_mcp"],
        )
    ]
    res_no_cwd = compile_architecture(bp_no_cwd, harness="opencode", run_id="oc-no-cwd")
    agents_no_cwd = next(f.content for f in res_no_cwd.files if f.relative_path == "AGENTS.md")
    assert "(cwd:" not in agents_no_cwd
    assert not any("shell-wrapped command emulation" in n for n in res_no_cwd.notes)


def test_mcp_cwd_workspace_placeholder_and_remote_headers(tmp_path: Path):
    """Verify cwd='${WORKSPACE}' preserves placeholder in preview and resolves on export, and remote headers round-trip."""
    from app.db.storage import blueprint_to_yaml, yaml_to_blueprint
    from app.schemas.blueprint import MCPServerSpec

    bp_tuple = get_blueprint("solo-generalist")
    assert bp_tuple is not None
    bp = bp_tuple[0].model_copy(deep=True)
    bp.mcp_servers = [
        MCPServerSpec(
            id="ws-mcp",
            description="Workspace-scoped MCP",
            transport="stdio",
            command="python",
            args=["server.py"],
            cwd="${WORKSPACE}",
        ),
        MCPServerSpec(
            id="ws-sub-mcp",
            description="Subdir workspace-scoped MCP",
            transport="stdio",
            command="python",
            args=["sub_server.py"],
            cwd="${WORKSPACE}/backend",
        ),
        MCPServerSpec(
            id="remote-api",
            description="Authenticated remote MCP",
            transport="sse",
            url="https://mcp.example.com/sse",
            headers={"Authorization": "Bearer ${MCP_TOKEN}", "X-Tenant": "acme"},
            env={"MCP_TOKEN": "secret"},
        ),
    ]

    # YAML round-trip preserves cwd placeholder and headers
    reloaded = yaml_to_blueprint(blueprint_to_yaml(bp))
    assert reloaded.mcp_servers[0].cwd == "${WORKSPACE}"
    assert reloaded.mcp_servers[1].cwd == "${WORKSPACE}/backend"
    assert reloaded.mcp_servers[2].headers == {"Authorization": "Bearer ${MCP_TOKEN}", "X-Tenant": "acme"}

    target_dir = tmp_path / "Workspace Target"
    target_dir.mkdir(parents=True, exist_ok=True)
    expected_posix = str(target_dir.resolve()).replace("\\", "/")

    # Preview without workspace_dir keeps ${WORKSPACE}
    cc_prev = compile_architecture(reloaded, harness="claude_code", run_id="prev-ph")
    cc_prev_mcp = json.loads(next(f.content for f in cc_prev.files if f.relative_path == ".mcp.json"))["mcpServers"]
    assert cc_prev_mcp["ws-mcp"]["cwd"] == "${WORKSPACE}"
    assert cc_prev_mcp["remote-api"] == {
        "type": "sse",
        "url": "https://mcp.example.com/sse",
        "headers": {"Authorization": "Bearer ${MCP_TOKEN}", "X-Tenant": "acme"},
        "env": {"MCP_TOKEN": "secret"},
    }

    # Export with workspace_dir resolves ${WORKSPACE} across Claude Code, Antigravity, and OpenCode
    cc_exp = compile_architecture(reloaded, harness="claude_code", run_id="exp-ph", workspace_dir=str(target_dir))
    cc_exp_mcp = json.loads(next(f.content for f in cc_exp.files if f.relative_path == ".mcp.json"))["mcpServers"]
    assert cc_exp_mcp["ws-mcp"]["cwd"] == expected_posix

    agy_exp = compile_architecture(reloaded, harness="antigravity", run_id="exp-ph", workspace_dir=str(target_dir))
    agy_path = f".agents/plugins/{reloaded.metadata.id}/mcp_config.json"
    agy_exp_mcp = json.loads(next(f.content for f in agy_exp.files if f.relative_path == agy_path))["mcpServers"]
    assert agy_exp_mcp["ws-mcp"]["cwd"] == expected_posix
    assert agy_exp_mcp["remote-api"] == {
        "url": "https://mcp.example.com/sse",
        "headers": {"Authorization": "Bearer ${MCP_TOKEN}", "X-Tenant": "acme"},
        "env": {"MCP_TOKEN": "secret"},
    }

    oc_exp = compile_architecture(reloaded, harness="opencode", run_id="exp-ph", workspace_dir=str(target_dir))
    oc_exp_mcp = json.loads(next(f.content for f in oc_exp.files if f.relative_path == "opencode.json"))["mcp"]
    assert "cwd" not in oc_exp_mcp["ws-mcp"]
    assert oc_exp_mcp["ws-mcp"]["command"] == ["python", "server.py"]
    assert "cwd" not in oc_exp_mcp["ws-sub-mcp"]
    assert f"{expected_posix}/backend" in " ".join(oc_exp_mcp["ws-sub-mcp"]["command"])
    assert oc_exp_mcp["remote-api"] == {
        "type": "remote",
        "url": "https://mcp.example.com/sse",
        "enabled": True,
        "headers": {"Authorization": "Bearer ${MCP_TOKEN}", "X-Tenant": "acme"},
    }


def test_mcp_command_and_env_workspace_placeholder_resolution(
    client: TestClient, tmp_path: Path
):
    """Verify ${WORKSPACE} placeholders resolve in MCP command, args, cwd, and env across preview, export, embedded/memory MCPs, and CLI compile."""
    from typer.testing import CliRunner

    from app.cli import app as cli_app
    from app.compilers.base import (
        build_standard_mcp_servers_map,
        resolve_mcp_command,
        resolve_mcp_env,
        resolve_mcp_placeholder,
    )
    from app.schemas.blueprint import (
        AgentArchitecture,
        AgentMemoryBinding,
        BlueprintMetadata,
        MCPServerSpec,
        MemoryStoreSpec,
        OrchestratorSpec,
        SubagentSpec,
    )

    # Part A: Exact user reproduction (preview vs deploy with spaces in target path)
    bp_tuple = get_blueprint("solo-generalist")
    assert bp_tuple is not None
    bp = bp_tuple[0].model_copy(deep=True)
    bp.mcp_servers = [
        MCPServerSpec(
            id="harnessforge",
            description="Harnessforge MCP service",
            transport="stdio",
            command="${WORKSPACE}/.venv/Scripts/python.exe",
            args=["-m", "app.mcp.server"],
            cwd="${WORKSPACE}/backend",
            env={
                "PYTHONPATH": "${WORKSPACE}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
                "PREFIX_GUARD": "$WORKSPACE_EXTRA",
            },
        ),
        MCPServerSpec(
            id="harnessforge_nocwd",
            description="Harnessforge MCP without cwd",
            transport="stdio",
            command="${WORKSPACE}/.venv/Scripts/python.exe",
            args=["-m", "app.mcp.server"],
            cwd=None,
            env={
                "PYTHONPATH": "${WORKSPACE}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
                "PREFIX_GUARD": "$WORKSPACE_EXTRA",
            },
        ),
        MCPServerSpec(
            id="remote-ws-env",
            description="Remote MCP with workspace env",
            transport="sse",
            url="https://mcp.example.com/sse",
            headers={"Authorization": "Bearer ${GITHUB_TOKEN}"},
            env={
                "WORKSPACE_ROOT": "${WORKSPACE}",
                "API_TOKEN": "${GITHUB_TOKEN}",
                "PREFIX_GUARD": "$WORKSPACE_EXTRA",
            },
        ),
    ]
    bp.orchestrator.mcp_servers = ["harnessforge", "harnessforge_nocwd", "remote-ws-env"]

    target_dir = tmp_path / "My Repo"
    target_dir.mkdir(parents=True, exist_ok=True)
    expected_posix = str(target_dir.resolve()).replace("\\", "/")
    expected_cmd = f"{expected_posix}/.venv/Scripts/python.exe"
    expected_cwd = f"{expected_posix}/backend"

    # 1. Preview mode (workspace_dir=None) preserves ${WORKSPACE} everywhere
    for harness in ("antigravity", "claude_code", "opencode"):
        prev = compile_architecture(bp, harness=harness, run_id="cmd-prev")  # type: ignore[arg-type]
        files_map = {f.relative_path: f.content for f in prev.files}
        if harness == "antigravity":
            cfg = json.loads(files_map[f".agents/plugins/{bp.metadata.id}/mcp_config.json"])["mcpServers"]
            assert cfg["harnessforge"] == {
                "command": "${WORKSPACE}/.venv/Scripts/python.exe",
                "args": ["-m", "app.mcp.server"],
                "cwd": "${WORKSPACE}/backend",
                "env": {
                    "PYTHONPATH": "${WORKSPACE}/backend",
                    "API_TOKEN": "${GITHUB_TOKEN}",
                    "PREFIX_GUARD": "$WORKSPACE_EXTRA",
                },
            }
            assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in files_map["GEMINI.md"]
        elif harness == "claude_code":
            cfg = json.loads(files_map[".mcp.json"])["mcpServers"]
            assert cfg["harnessforge"]["command"] == "${WORKSPACE}/.venv/Scripts/python.exe"
            assert cfg["harnessforge"]["cwd"] == "${WORKSPACE}/backend"
            assert cfg["harnessforge"]["env"]["PYTHONPATH"] == "${WORKSPACE}/backend"
            assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in files_map["CLAUDE.md"]
        elif harness == "opencode":
            oc_mcp = json.loads(files_map["opencode.json"])["mcp"]
            assert "${WORKSPACE}/.venv/Scripts/python.exe" in " ".join(oc_mcp["harnessforge"]["command"])
            assert "${WORKSPACE}/backend" in " ".join(oc_mcp["harnessforge"]["command"])
            assert oc_mcp["harnessforge_nocwd"]["command"] == [
                "${WORKSPACE}/.venv/Scripts/python.exe",
                "-m",
                "app.mcp.server",
            ]
            assert oc_mcp["harnessforge"]["environment"] == {
                "PYTHONPATH": "${WORKSPACE}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
                "PREFIX_GUARD": "$WORKSPACE_EXTRA",
            }
            assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in files_map["AGENTS.md"]

    # 2. Deploy mode (workspace_dir=target_dir) resolves POSIX paths across all 3 harnesses while Section 6b stays portable
    agy_dep = compile_architecture(bp, harness="antigravity", run_id="cmd-dep", workspace_dir=str(target_dir))
    agy_files = {f.relative_path: f.content for f in agy_dep.files}
    agy_mcp = json.loads(agy_files[f".agents/plugins/{bp.metadata.id}/mcp_config.json"])["mcpServers"]
    assert agy_mcp["harnessforge"] == {
        "command": expected_cmd,
        "args": ["-m", "app.mcp.server"],
        "cwd": expected_cwd,
        "env": {
            "PYTHONPATH": expected_cwd,
            "API_TOKEN": "${GITHUB_TOKEN}",
            "PREFIX_GUARD": "$WORKSPACE_EXTRA",
        },
    }
    assert agy_mcp["remote-ws-env"] == {
        "url": "https://mcp.example.com/sse",
        "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"},
        "env": {
            "WORKSPACE_ROOT": expected_posix,
            "API_TOKEN": "${GITHUB_TOKEN}",
            "PREFIX_GUARD": "$WORKSPACE_EXTRA",
        },
    }
    assert expected_posix not in agy_files["GEMINI.md"]
    assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in agy_files["GEMINI.md"]

    cc_dep = compile_architecture(bp, harness="claude_code", run_id="cmd-dep", workspace_dir=str(target_dir))
    cc_files = {f.relative_path: f.content for f in cc_dep.files}
    cc_mcp = json.loads(cc_files[".mcp.json"])["mcpServers"]
    assert cc_mcp["harnessforge"] == agy_mcp["harnessforge"]
    assert cc_mcp["remote-ws-env"] == {
        "type": "sse",
        "url": "https://mcp.example.com/sse",
        "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"},
        "env": {
            "WORKSPACE_ROOT": expected_posix,
            "API_TOKEN": "${GITHUB_TOKEN}",
            "PREFIX_GUARD": "$WORKSPACE_EXTRA",
        },
    }
    assert expected_posix not in cc_files["CLAUDE.md"]
    assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in cc_files["CLAUDE.md"]

    oc_dep = compile_architecture(bp, harness="opencode", run_id="cmd-dep", workspace_dir=str(target_dir))
    oc_files = {f.relative_path: f.content for f in oc_dep.files}
    oc_mcp = json.loads(oc_files["opencode.json"])["mcp"]
    assert "cwd" not in oc_mcp["harnessforge"]
    assert expected_cmd in " ".join(oc_mcp["harnessforge"]["command"])
    assert expected_cwd in " ".join(oc_mcp["harnessforge"]["command"])
    assert oc_mcp["harnessforge"]["environment"] == {
        "PYTHONPATH": expected_cwd,
        "API_TOKEN": "${GITHUB_TOKEN}",
        "PREFIX_GUARD": "$WORKSPACE_EXTRA",
    }
    assert oc_mcp["harnessforge_nocwd"]["command"] == [expected_cmd, "-m", "app.mcp.server"]
    assert oc_mcp["harnessforge_nocwd"]["environment"] == {
        "PYTHONPATH": expected_cwd,
        "API_TOKEN": "${GITHUB_TOKEN}",
        "PREFIX_GUARD": "$WORKSPACE_EXTRA",
    }
    assert expected_posix not in oc_files["AGENTS.md"]
    assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in oc_files["AGENTS.md"]

    # Part B: All 4 placeholders in command, prefix guard, whitespace default -> "npx", and literal Windows paths
    assert resolve_mcp_command("${WORKSPACE}/.venv/bin/python", str(target_dir)) == f"{expected_posix}/.venv/bin/python"
    assert resolve_mcp_command("  ${WORKSPACE}/bin/py  ", str(target_dir)) == f"{expected_posix}/bin/py"
    assert resolve_mcp_command("${workspaceFolder}/bin/tool", str(target_dir)) == f"{expected_posix}/bin/tool"
    assert resolve_mcp_command("${PROJECT_DIR}/scripts/mcp.sh", str(target_dir)) == f"{expected_posix}/scripts/mcp.sh"
    assert resolve_mcp_command("$WORKSPACE/tools/srv", str(target_dir)) == f"{expected_posix}/tools/srv"
    assert resolve_mcp_command("$WORKSPACE_EXTRA/tools/srv", str(target_dir)) == "$WORKSPACE_EXTRA/tools/srv"
    assert resolve_mcp_placeholder("$WORKSPACE_2:${WORKSPACE}", str(target_dir)) == f"$WORKSPACE_2:{expected_posix}"
    assert resolve_mcp_command("   ", str(target_dir)) == "npx"
    assert resolve_mcp_command(None, str(target_dir)) == "npx"
    assert resolve_mcp_command("D:\\Tools\\my-mcp.exe", str(target_dir)) == "D:\\Tools\\my-mcp.exe"
    assert resolve_mcp_env(None, str(target_dir)) == {}

    std_map = build_standard_mcp_servers_map(
        [
            MCPServerSpec(id="ph1", command="${WORKSPACE}/a", args=[]),
            MCPServerSpec(id="ph2", command="${workspaceFolder}/b", args=[]),
            MCPServerSpec(id="ph3", command="${PROJECT_DIR}/c", args=[]),
            MCPServerSpec(id="ph4", command="$WORKSPACE/d", args=[]),
            MCPServerSpec(id="blank", command="   ", args=[]),
        ],
        workspace_dir=str(target_dir),
    )
    assert std_map["ph1"]["command"] == f"{expected_posix}/a"
    assert std_map["ph2"]["command"] == f"{expected_posix}/b"
    assert std_map["ph3"]["command"] == f"{expected_posix}/c"
    assert std_map["ph4"]["command"] == f"{expected_posix}/d"
    assert std_map["blank"]["command"] == "npx"

    # Part C: Embedded (embedded_mcp_servers) and memory-inline (MemoryStoreSpec.mcp_server) MCPs
    bp_scopes = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-mcp-cmd-scopes", name="MCP Command Scopes"),
        orchestrator=OrchestratorSpec(
            id="lead",
            memory_access=[AgentMemoryBinding(memory_id="mem_store", access="read_write")],
        ),
        subagents=[
            SubagentSpec(
                id="worker",
                name="Worker",
                role="Executes tasks",
                system_prompt="Work.",
                embedded_mcp_servers=[
                    MCPServerSpec(
                        id="emb-py",
                        command="${WORKSPACE}/.venv/Scripts/python.exe",
                        args=["${PROJECT_DIR}/emb.py"],
                        cwd="${WORKSPACE}/sub",
                        env={"DATA_DIR": "${WORKSPACE}/data", "KEY": "${SECRET_KEY}"},
                    )
                ],
            )
        ],
        memory_stores=[
            MemoryStoreSpec(
                id="mem_store",
                name="Mem Store",
                backend="mcp",
                kind="episodic",
                lifetime="persistent",
                mcp_server=MCPServerSpec(
                    id="mem-mcp",
                    command="${workspaceFolder}/bin/mem-srv",
                    args=["--db", "${WORKSPACE}/mem.db"],
                    env={"MEM_ROOT": "${PROJECT_DIR}/mem", "GUARD": "$WORKSPACE_2"},
                ),
            )
        ],
    )
    for harness in ("antigravity", "claude_code", "opencode"):
        comp = compile_architecture(bp_scopes, harness=harness, run_id="scopes-dep", workspace_dir=str(target_dir))  # type: ignore[arg-type]
        files_map = {f.relative_path: f.content for f in comp.files}
        if harness == "antigravity":
            cfg = json.loads(files_map[".agents/plugins/test-mcp-cmd-scopes/mcp_config.json"])["mcpServers"]
            assert cfg["emb-py"]["command"] == expected_cmd
            assert cfg["emb-py"]["args"] == [f"{expected_posix}/emb.py"]
            assert cfg["emb-py"]["cwd"] == f"{expected_posix}/sub"
            assert cfg["emb-py"]["env"] == {"DATA_DIR": f"{expected_posix}/data", "KEY": "${SECRET_KEY}"}
            assert cfg["mem-mcp"]["command"] == f"{expected_posix}/bin/mem-srv"
            assert cfg["mem-mcp"]["args"] == ["--db", f"{expected_posix}/mem.db"]
            assert cfg["mem-mcp"]["env"] == {"MEM_ROOT": f"{expected_posix}/mem", "GUARD": "$WORKSPACE_2"}
        elif harness == "claude_code":
            cfg = json.loads(files_map[".mcp.json"])["mcpServers"]
            assert cfg["emb-py"]["command"] == expected_cmd
            assert cfg["emb-py"]["env"] == {"DATA_DIR": f"{expected_posix}/data", "KEY": "${SECRET_KEY}"}
            assert cfg["mem-mcp"]["command"] == f"{expected_posix}/bin/mem-srv"
            assert cfg["mem-mcp"]["env"] == {"MEM_ROOT": f"{expected_posix}/mem", "GUARD": "$WORKSPACE_2"}
        elif harness == "opencode":
            oc_mcp = json.loads(files_map["opencode.json"])["mcp"]
            assert expected_cmd in " ".join(oc_mcp["emb-py"]["command"])
            assert f"{expected_posix}/sub" in " ".join(oc_mcp["emb-py"]["command"])
            assert oc_mcp["emb-py"]["environment"] == {"DATA_DIR": f"{expected_posix}/data", "KEY": "${SECRET_KEY}"}
            assert oc_mcp["mem-mcp"]["command"] == [
                f"{expected_posix}/bin/mem-srv",
                "--db",
                f"{expected_posix}/mem.db",
            ]
            assert oc_mcp["mem-mcp"]["environment"] == {"MEM_ROOT": f"{expected_posix}/mem", "GUARD": "$WORKSPACE_2"}

    # Part D: End-to-end POST /api/blueprints/{id}/export and Typer CLI compile --output
    bp_id = "test-mcp-cmd-e2e"
    created_run_ids: list[str] = []
    bp_payload = client.get("/api/blueprints/solo-generalist").json()["blueprint"]
    bp_payload["metadata"]["id"] = bp_id
    bp_payload["metadata"]["name"] = "MCP Command Workspace E2E"
    bp_payload["mcp_servers"] = [
        {
            "id": "custom-py-mcp",
            "description": "Workspace venv python MCP",
            "transport": "stdio",
            "command": "${WORKSPACE}/.venv/Scripts/python.exe",
            "args": ["-m", "app.mcp.server"],
            "cwd": "${WORKSPACE}/backend",
            "env": {
                "PYTHONPATH": "${WORKSPACE}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
            },
        }
    ]
    bp_payload["orchestrator"]["mcp_servers"] = ["custom-py-mcp"]

    try:
        save_resp = client.post("/api/blueprints", json={"blueprint": bp_payload})
        assert save_resp.status_code == 200

        export_dir = tmp_path / "api export dir"
        export_dir.mkdir(parents=True, exist_ok=True)
        export_posix = str(export_dir.resolve()).replace("\\", "/")
        exp_resp = client.post(
            f"/api/blueprints/{bp_id}/export",
            json={"harness": "antigravity", "target_directory": str(export_dir)},
        )
        assert exp_resp.status_code == 200
        exp_data = exp_resp.json()
        if exp_data.get("run_id"):
            created_run_ids.append(exp_data["run_id"])
        exp_mcp_file = export_dir / ".agents" / "plugins" / bp_id / "mcp_config.json"
        exp_mcp = json.loads(exp_mcp_file.read_text(encoding="utf-8"))["mcpServers"]["custom-py-mcp"]
        assert exp_mcp == {
            "command": f"{export_posix}/.venv/Scripts/python.exe",
            "args": ["-m", "app.mcp.server"],
            "cwd": f"{export_posix}/backend",
            "env": {
                "PYTHONPATH": f"{export_posix}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
            },
        }

        cli_dir = tmp_path / "cli deploy dir"
        cli_posix = str(cli_dir.resolve()).replace("\\", "/")
        runner = CliRunner()
        cli_res = runner.invoke(
            cli_app,
            ["compile", bp_id, "--harness", "antigravity", "--output", str(cli_dir)],
        )
        assert cli_res.exit_code == 0, cli_res.output
        cli_mcp_file = cli_dir / ".agents" / "plugins" / bp_id / "mcp_config.json"
        cli_mcp = json.loads(cli_mcp_file.read_text(encoding="utf-8"))["mcpServers"]["custom-py-mcp"]
        assert cli_mcp == {
            "command": f"{cli_posix}/.venv/Scripts/python.exe",
            "args": ["-m", "app.mcp.server"],
            "cwd": f"{cli_posix}/backend",
            "env": {
                "PYTHONPATH": f"{cli_posix}/backend",
                "API_TOKEN": "${GITHUB_TOKEN}",
            },
        }
        gemini_on_disk = (cli_dir / "GEMINI.md").read_text(encoding="utf-8")
        assert cli_posix not in gemini_on_disk
        assert "(`stdio`: `${WORKSPACE}/.venv/Scripts/python.exe -m app.mcp.server`) (cwd: `${WORKSPACE}/backend`)" in gemini_on_disk

        # CLI compile without --output still succeeds in preview mode
        cli_preview_res = runner.invoke(
            cli_app,
            ["compile", bp_id, "--harness", "antigravity"],
        )
        assert cli_preview_res.exit_code == 0, cli_preview_res.output
    finally:
        for rid in created_run_ids:
            client.delete(f"/api/runs/{rid}")
        client.delete(f"/api/blueprints/{bp_id}")


def test_mcp_catalog_detection_and_override_preserve_cwd_headers_and_opencode(tmp_path: Path):
    """Verify detect_host_mcp_servers, resolve_mcp_spec, and list_mcp_catalog preserve cwd, headers, transport, and opencode entries."""
    from app.mcp.catalog import detect_host_mcp_servers, resolve_mcp_spec
    from app.mcp.server import list_mcp_catalog

    (tmp_path / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "win-stdio": {
                        "type": "stdio",
                        "command": "python",
                        "args": ["app/server.py"],
                        "cwd": "D:\\Python_Projects\\TED Business Intelligence",
                        "env": {"FOO": "bar"},
                    },
                    "sse-remote": {
                        "type": "sse",
                        "url": "https://mcp.internal/sse",
                        "headers": {"X-Api-Key": "abc"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "opencode.json").write_text(
        json.dumps(
            {
                "mcp": {
                    "oc-local": {
                        "type": "local",
                        "command": ["uv", "run", "mcp-srv"],
                        "environment": {"OC_ENV": "1"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    detected = {s.id: s for s in detect_host_mcp_servers(tmp_path)}
    assert detected["win-stdio"].cwd == "D:\\Python_Projects\\TED Business Intelligence"
    assert detected["win-stdio"].transport == "stdio"
    assert detected["sse-remote"].transport == "sse"
    assert detected["sse-remote"].headers == {"X-Api-Key": "abc"}
    assert detected["oc-local"].transport == "stdio"
    assert detected["oc-local"].command == "uv"
    assert detected["oc-local"].args == ["run", "mcp-srv"]
    assert detected["oc-local"].env == {"OC_ENV": "1"}

    override_spec = resolve_mcp_spec(
        "custom-override",
        custom_override={
            "transport": "http",
            "url": "https://api.example.com/mcp",
            "headers": {"Authorization": "Bearer tok"},
            "cwd": "  /srv/work  ",
        },
    )
    assert override_spec.cwd == "/srv/work"
    assert override_spec.headers == {"Authorization": "Bearer tok"}
    assert override_spec.transport == "http"

    catalog_data = json.loads(list_mcp_catalog(str(tmp_path)))
    catalog_by_id = {entry["id"]: entry for entry in catalog_data["mcp_servers"]}
    assert catalog_by_id["win-stdio"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
    assert catalog_by_id["sse-remote"]["url"] == "https://mcp.internal/sse"


def test_sandbox_worktree_cleanup_on_delete_and_stale_clear(client: TestClient, tmp_path: Path):
    """Verify remove_isolated_sandbox, DELETE /api/runs/{run_id}, and clear_stale_runs cleanly detach and prune git worktrees."""
    import uuid
    from app.db.database import save_run, utc_now_iso
    from app.runner.sandbox import create_isolated_sandbox, remove_isolated_sandbox
    from app.schemas.evaluation import RunRecordSchema

    # 1. Create a temporary git repository (never touching ROOT_DIR worktrees)
    repo = tmp_path / "temp_git_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@harnessforge.local"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "HarnessForge Test"], cwd=str(repo), check=True, capture_output=True)
    (repo / "README.md").write_text("# Temp Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=str(repo), check=True, capture_output=True)

    bp_tuple = get_blueprint("solo-generalist")
    assert bp_tuple is not None
    compiled = compile_architecture(bp_tuple[0], harness="claude_code", run_id="wt-test-compile")

    def _worktree_paths(repo_dir: Path) -> list[str]:
        res = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
            text=True,
        )
        return [line[len("worktree "):].strip() for line in res.stdout.splitlines() if line.startswith("worktree ")]

    created_run_ids: list[str] = []
    created_sandboxes: list[Path] = []
    try:
        # 2. Direct create_isolated_sandbox -> remove_isolated_sandbox (including read-only file)
        direct_id = f"run-test-direct-{uuid.uuid4().hex[:8]}"
        sandbox_direct = create_isolated_sandbox(direct_id, str(repo), compiled)
        created_sandboxes.append(sandbox_direct)
        assert sandbox_direct.exists()
        assert (repo / ".git" / "worktrees" / sandbox_direct.name).exists()
        assert len(_worktree_paths(repo)) == 2

        ro_file = sandbox_direct / "readonly_test.txt"
        ro_file.write_text("locked content", encoding="utf-8")
        ro_file.chmod(0o444)

        remove_isolated_sandbox(sandbox_direct)
        assert not sandbox_direct.exists()
        assert not (repo / ".git" / "worktrees" / sandbox_direct.name).exists()
        remaining_paths = _worktree_paths(repo)
        assert len(remaining_paths) == 1
        assert Path(remaining_paths[0]).resolve() == repo.resolve()

        # 3. DELETE /api/runs/{run_id} detaches & prunes worktree on the temp git repo
        del_id = f"run-test-del-{uuid.uuid4().hex[:8]}"
        created_run_ids.append(del_id)
        sandbox_del = create_isolated_sandbox(del_id, str(repo), compiled)
        created_sandboxes.append(sandbox_del)
        assert (repo / ".git" / "worktrees" / sandbox_del.name).exists()
        save_run(
            RunRecordSchema(
                id=del_id,
                architecture_id="solo-generalist",
                architecture_name="Solo Generalist",
                architecture_version="1.0.0",
                task_id="bugfix-auth-token",
                task_name="Worktree Delete Test",
                harness="claude_code",
                mode="simulated_benchmark",
                status="completed",
                sandbox_path=str(sandbox_del),
                cli_command="claude",
                started_at=utc_now_iso(),
            )
        )
        del_resp = client.delete(f"/api/runs/{del_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        assert not sandbox_del.exists()
        assert not (repo / ".git" / "worktrees" / sandbox_del.name).exists()
        assert len(_worktree_paths(repo)) == 1

        # 4. clear_stale_runs() (DELETE /api/runs/stale) detaches & prunes worktree on the temp git repo
        stale_id = f"run-test-stale-{uuid.uuid4().hex[:8]}"
        created_run_ids.append(stale_id)
        sandbox_stale = create_isolated_sandbox(stale_id, str(repo), compiled)
        created_sandboxes.append(sandbox_stale)
        assert (repo / ".git" / "worktrees" / sandbox_stale.name).exists()
        save_run(
            RunRecordSchema(
                id=stale_id,
                architecture_id="solo-generalist",
                architecture_name="Solo Generalist",
                architecture_version="1.0.0",
                task_id="bugfix-auth-token",
                task_name="Worktree Stale Clear Test",
                harness="claude_code",
                mode="simulated_benchmark",
                status="cancelled",
                sandbox_path=str(sandbox_stale),
                cli_command="claude",
                started_at=utc_now_iso(),
            )
        )
        clear_resp = client.delete("/api/runs/stale")
        assert clear_resp.status_code == 200
        assert stale_id in clear_resp.json()["cleared_run_ids"]
        assert not sandbox_stale.exists()
        assert not (repo / ".git" / "worktrees" / sandbox_stale.name).exists()
        assert len(_worktree_paths(repo)) == 1
    finally:
        for rid in created_run_ids:
            client.delete(f"/api/runs/{rid}")
        for sb in created_sandboxes:
            if sb.exists():
                remove_isolated_sandbox(sb)


def test_api_blueprints_mcp_catalog_not_shadowed(client: TestClient, tmp_path: Path):
    """Verify GET /api/blueprints/mcp-catalog returns presets & host-detected MCPs and is not shadowed by /{architecture_id}."""
    (tmp_path / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "host-custom-mcp": {
                        "command": "python",
                        "args": ["host_srv.py"],
                        "cwd": "D:\\Projects\\HostApp",
                    },
                    "sqlite": {
                        "command": "uvx",
                        "args": ["mcp-server-sqlite", "--db-path", "local.db"],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    resp = client.get("/api/blueprints/mcp-catalog", params={"workspace_dir": str(tmp_path)})
    assert resp.status_code == 200
    data = resp.json()
    assert data["presets_count"] >= 4
    assert data["host_detected_count"] >= 2
    by_id = {m["id"]: m for m in data["mcp_servers"]}
    assert by_id["host-custom-mcp"]["source"] == "host"
    assert by_id["host-custom-mcp"]["cwd"] == "D:\\Projects\\HostApp"
    # Host overrides preset on matching ID
    assert by_id["sqlite"]["source"] == "host"
    assert by_id["code-graph"]["source"] == "preset"


def test_inline_agent_mcp_dicts_normalized_and_hoisted():
    """Verify inline MCP dicts on orchestrator/subagent mcp_servers hoist into top-level mcp_servers without clobbering."""
    from app.schemas.blueprint import AgentArchitecture

    raw_payload = {
        "metadata": {
            "id": "inline-mcp-norm-test",
            "name": "Inline MCP Normalization Test",
        },
        "mcp_servers": [
            {
                "id": "existing-top-mcp",
                "description": "Pre-existing top-level description",
                "transport": "stdio",
                "command": "python",
                "args": ["existing.py"],
            }
        ],
        "orchestrator": {
            "id": "root_orchestrator",
            "mcp_servers": [
                "existing-top-mcp",
                "existing-top-mcp",
                {
                    "id": "existing-top-mcp",
                    "command": "npx",
                    "args": ["should-not-clobber"],
                },
                {
                    "id": "orch-inline-mcp",
                    "command": "python",
                    "args": ["orch_mcp.py"],
                    "cwd": "D:\\Projects\\Orch",
                },
            ],
        },
        "subagents": [
            {
                "id": "worker_agent",
                "name": "Worker Agent",
                "role": "Executes specialized tasks",
                "system_prompt": "Execute tasks using assigned MCP tools.",
                "mcp_servers": [
                    {
                        "mcpServers": {
                            "wrapped-mcp": {
                                "command": "uv",
                                "args": ["run", "srv.py"],
                                "cwd": "D:\\Projects\\Wrapped",
                            }
                        }
                    },
                    {
                        "remote-keyed-mcp": {
                            "url": "https://mcp.internal/sse",
                            "headers": {"Authorization": "Bearer tok"},
                        }
                    },
                    "wrapped-mcp",
                ],
            }
        ],
    }

    bp = AgentArchitecture.model_validate(raw_payload)
    assert bp.orchestrator.mcp_servers == ["existing-top-mcp", "orch-inline-mcp"]
    assert bp.subagents[0].mcp_servers == ["wrapped-mcp", "remote-keyed-mcp"]

    top_by_id = {m.id: m for m in bp.mcp_servers}
    assert set(top_by_id.keys()) == {
        "existing-top-mcp",
        "orch-inline-mcp",
        "wrapped-mcp",
        "remote-keyed-mcp",
    }
    # Existing top-level MCP must NOT be clobbered
    assert top_by_id["existing-top-mcp"].command == "python"
    assert top_by_id["existing-top-mcp"].args == ["existing.py"]
    assert top_by_id["orch-inline-mcp"].cwd == "D:\\Projects\\Orch"
    assert top_by_id["wrapped-mcp"].cwd == "D:\\Projects\\Wrapped"
    assert top_by_id["remote-keyed-mcp"].transport == "sse"
    assert top_by_id["remote-keyed-mcp"].headers == {"Authorization": "Bearer tok"}


def test_same_id_subagent_and_mcp_server_roundtrip_and_compile(client: TestClient):
    """Verify a subagent and MCP server sharing ID 'ted-executor' validate, persist YAML, and compile across all 3 harnesses."""
    from app.db.storage import yaml_to_blueprint

    bp_id = "test-same-id-subagent-mcp"
    orig = client.get("/api/blueprints/solo-generalist").json()["blueprint"]
    orig["metadata"]["id"] = bp_id
    orig["metadata"]["name"] = "Same-ID Subagent + MCP Test"
    orig["subagents"] = [
        {
            "id": "ted-executor",
            "name": "TED Executor Agent",
            "role": "Executes TED queries using ted-executor MCP",
            "model": "coding",
            "harness_models": {},
            "system_prompt": "Use ted-executor MCP tools.",
            "tools": ["read", "write", "edit", "bash"],
            "mcp_servers": ["ted-executor"],
            "permissions": {
                "allow_shell": True,
                "allow_write": True,
                "allow_network": False,
                "allowed_commands": [],
                "blocked_commands": ["rm -rf /"],
            },
            "max_turns": 15,
        }
    ]
    orig["mcp_servers"] = [
        {
            "id": "ted-executor",
            "description": "TED Executor Python MCP",
            "transport": "stdio",
            "command": "python",
            "args": ["D:\\Python_Projects\\TED Business Intelligence\\app\\mcp\\ted_executor_mcp_server.py"],
            "cwd": "D:\\Python_Projects\\TED Business Intelligence",
            "headers": {},
            "env": {},
        }
    ]
    orig["topology"]["edges"] = [
        {
            "id": "e_ted_exec",
            "source": orig["orchestrator"]["id"],
            "target": "ted-executor",
            "condition": "Step 1: Delegate to ted-executor",
            "order": 1,
            "required": True,
            "max_loops": 1,
        }
    ]
    orig["visual_layout"] = {
        "nodes": {
            "subagent:ted-executor": {"x": 200, "y": 260},
            "mcp:ted-executor": {"x": 510, "y": 340},
        }
    }

    try:
        save_resp = client.post("/api/blueprints", json={"blueprint": orig})
        assert save_resp.status_code == 200
        raw_yaml = save_resp.json()["raw_yaml"]

        reloaded = yaml_to_blueprint(raw_yaml)
        assert reloaded.subagents[0].id == "ted-executor"
        assert reloaded.subagents[0].mcp_servers == ["ted-executor"]
        assert reloaded.mcp_servers[0].id == "ted-executor"
        assert reloaded.mcp_servers[0].cwd == "D:\\Python_Projects\\TED Business Intelligence"
        assert "subagent:ted-executor" in reloaded.visual_layout.nodes
        assert "mcp:ted-executor" in reloaded.visual_layout.nodes

        for harness in ("claude_code", "antigravity", "opencode"):
            compiled = compile_architecture(reloaded, harness=harness, run_id="same-id-compile")  # type: ignore[arg-type]
            files_map = {f.relative_path: f.content for f in compiled.files}
            if harness == "claude_code":
                assert ".claude/agents/ted-executor.md" in files_map
                assert "mcp__ted-executor__*" in files_map[".claude/agents/ted-executor.md"]
                mcp_json = json.loads(files_map[".mcp.json"])["mcpServers"]
                assert mcp_json["ted-executor"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "antigravity":
                assert f".agents/plugins/{bp_id}/agents/ted-executor.md" in files_map
                mcp_json = json.loads(files_map[f".agents/plugins/{bp_id}/mcp_config.json"])["mcpServers"]
                assert mcp_json["ted-executor"]["cwd"] == "D:\\Python_Projects\\TED Business Intelligence"
            elif harness == "opencode":
                assert ".opencode/agent/ted-executor.md" in files_map
                oc_json = json.loads(files_map["opencode.json"])
                assert "ted-executor" in oc_json["agent"]
                assert "ted-executor" in oc_json["mcp"]
    finally:
        client.delete(f"/api/blueprints/{bp_id}")


def test_role_spec_schema_yaml_roundtrip_and_validation(client: TestClient):
    """Verify RoleSpec schema, YAML round-trip, API save/get, unique role_id validation, and non-blocking dangling fallback."""
    from pydantic import ValidationError
    from app.db.storage import blueprint_to_yaml, yaml_to_blueprint
    from app.schemas.blueprint import AgentArchitecture

    bp_id = "test-role-spec-roundtrip"
    yaml_payload = f"""api_version: harnessforge/v1
kind: AgentArchitecture
metadata:
  id: {bp_id}
  name: Role Spec Roundtrip Test
  version: 1.0.0
  description: Testing reusable RoleSpec YAML roundtrip and validation.
orchestrator:
  id: root_orchestrator
  name: Lead Orchestrator
  role: Root router
roles:
  - id: "  architect-role  "
    name: Software Architect
    description: Designs system interfaces and modular boundaries.
    instructions: Always produce a file-by-file blueprint before coding.
    default_model: reasoning
    default_tools: [read, grep, glob]
    default_permissions:
      allow_shell: false
      allow_write: false
      allow_network: false
      allowed_commands: []
      blocked_commands: ["rm -rf /"]
  - id: empty-fields-role
    name: Minimal Role
    description: null
    instructions: null
subagents:
  - id: linked_architect
    name: Linked Architect
    role_id: "  architect-role  "
    role: null
    system_prompt: Inspect the codebase.
  - id: omitted_role_subagent
    name: Omitted Role Subagent
    role_id: "   "
    system_prompt: Handle custom work.
  - id: dangling_subagent
    name: Dangling Role Subagent
    role_id: missing-role-slug
    role: Fallback subagent routing text
    system_prompt: Run fallback steps.
"""
    bp = yaml_to_blueprint(yaml_payload)
    assert [r.id for r in bp.roles] == ["architect-role", "empty-fields-role"]
    assert bp.roles[1].description == ""
    assert bp.roles[1].instructions == ""
    assert bp.roles[0].default_model == "reasoning"
    assert bp.roles[0].default_tools == ["read", "grep", "glob"]
    assert bp.roles[0].default_permissions is not None
    assert bp.roles[0].default_permissions.allow_write is False

    linked_sa, omitted_sa, dangling_sa = bp.subagents
    assert linked_sa.role_id == "architect-role"
    assert linked_sa.role == ""
    assert bp.role_for_subagent(linked_sa) is not None
    assert bp.effective_role_description(linked_sa) == "Designs system interfaces and modular boundaries."

    assert omitted_sa.role_id is None
    assert omitted_sa.role == ""
    assert bp.role_for_subagent(omitted_sa) is None
    assert bp.effective_role_description(omitted_sa) == ""

    # Dangling role_id must remain non-blocking and fall back to sa.role
    assert dangling_sa.role_id == "missing-role-slug"
    assert bp.role_for_subagent(dangling_sa) is None
    assert bp.effective_role_description(dangling_sa) == "Fallback subagent routing text"

    # roles: null in YAML/dict normalizes cleanly to []
    bp_null_roles = AgentArchitecture.model_validate(
        {
            "metadata": {"id": "null-roles-test", "name": "Null Roles"},
            "roles": None,
        }
    )
    assert bp_null_roles.roles == []

    # Round-trip through YAML and API save/get
    dumped_yaml = blueprint_to_yaml(bp)
    reloaded = yaml_to_blueprint(dumped_yaml)
    assert reloaded.roles[0].id == "architect-role"
    assert reloaded.subagents[0].role_id == "architect-role"
    assert reloaded.subagents[2].role_id == "missing-role-slug"

    try:
        save_resp = client.post("/api/blueprints", json={"blueprint": bp.model_dump(mode="json")})
        assert save_resp.status_code == 200
        get_resp = client.get(f"/api/blueprints/{bp_id}")
        assert get_resp.status_code == 200
        fetched = get_resp.json()["blueprint"]
        assert len(fetched["roles"]) == 2
        assert fetched["roles"][0]["id"] == "architect-role"
        assert fetched["subagents"][0]["role_id"] == "architect-role"
    finally:
        client.delete(f"/api/blueprints/{bp_id}")

    # Empty and duplicate role.id rejection (model validation + HTTP 400 on /api/blueprints and /api/blueprints/convert-yaml)
    empty_dict = bp.model_dump(mode="json")
    empty_dict["roles"].append({"id": "   ", "name": "Blank ID Role"})
    with pytest.raises(ValidationError, match="non-empty"):
        AgentArchitecture.model_validate(empty_dict)

    dup_dict = bp.model_dump(mode="json")
    dup_dict["roles"].append({"id": "architect-role", "name": "Duplicate Architect"})
    with pytest.raises(ValidationError, match="Duplicate role id"):
        AgentArchitecture.model_validate(dup_dict)

    dup_yaml = yaml_payload.replace("id: empty-fields-role", "id: architect-role")
    save_dup_resp = client.post("/api/blueprints", json={"raw_yaml": dup_yaml})
    assert save_dup_resp.status_code == 400
    convert_dup_resp = client.post("/api/blueprints/convert-yaml", json={"raw_yaml": dup_yaml})
    assert convert_dup_resp.status_code == 400


def test_roles_compile_across_all_harnesses_and_fallback():
    """Verify effective_role_description and ## Role Definition compile cleanly across all 3 harnesses with fallback."""
    from app.schemas.blueprint import AgentArchitecture, BlueprintMetadata, RoleSpec, SubagentSpec

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-roles-compile", name="Roles Compile Test"),
        roles=[
            RoleSpec(
                id="sec-auditor",
                name="Security Auditor",
                description="Audits auth | permissions\nand OWASP gaps.",
                instructions="Inspect token verification and privilege boundaries carefully.",
            )
        ],
        subagents=[
            SubagentSpec(
                id="linked_agent",
                name="Linked Agent",
                role_id="sec-auditor",
                role="Stale inline text that should not appear when linked",
                system_prompt="Audit the repository.",
            ),
            SubagentSpec(
                id="dangling_agent",
                name="Dangling Agent",
                role_id="nonexistent-role",
                role="Fallback role for dangling link",
                system_prompt="Verify fallback behavior.",
            ),
            SubagentSpec(
                id="unlinked_agent",
                name="Unlinked Agent",
                role_id=None,
                role="Custom unlinked specialist",
                system_prompt="Execute custom tasks.",
            ),
        ],
    )

    expected_normalized_linked = "Audits auth \\| permissions and OWASP gaps."
    expected_single_line_linked = "Audits auth | permissions and OWASP gaps."

    for harness in ("claude_code", "antigravity", "opencode"):
        compiled = compile_architecture(bp, harness=harness, run_id="roles-compile-test")  # type: ignore[arg-type]
        files_map = {f.relative_path: f.content for f in compiled.files}

        if harness == "claude_code":
            root_md = files_map["CLAUDE.md"]
            linked_doc = files_map[".claude/agents/linked_agent.md"]
            dangling_doc = files_map[".claude/agents/dangling_agent.md"]
            unlinked_doc = files_map[".claude/agents/unlinked_agent.md"]
            assert f"description: {expected_single_line_linked}\n" in linked_doc
            assert "description: Fallback role for dangling link\n" in dangling_doc
            assert "description: Custom unlinked specialist\n" in unlinked_doc
        elif harness == "antigravity":
            root_md = files_map["GEMINI.md"]
            plugin_p = f".agents/plugins/{bp.metadata.id}"
            linked_doc = files_map[f"{plugin_p}/agents/linked_agent.md"]
            dangling_doc = files_map[f"{plugin_p}/agents/dangling_agent.md"]
            unlinked_doc = files_map[f"{plugin_p}/agents/unlinked_agent.md"]
            # define_subagent parameters in GEMINI.md
            assert f'- `Description`: {json.dumps("Audits auth | permissions\nand OWASP gaps.")}' in root_md
            assert f'- `Description`: {json.dumps("Fallback role for dangling link")}' in root_md
            assert "## Role Definition" in root_md
            assert "Inspect token verification and privilege boundaries carefully." in root_md
            assert json.dumps("Linked Agent — Audits auth | permissions\nand OWASP gaps.") in linked_doc
            assert json.dumps("Dangling Agent — Fallback role for dangling link") in dangling_doc
        else:
            root_md = files_map["AGENTS.md"]
            linked_doc = files_map[".opencode/agent/linked_agent.md"]
            dangling_doc = files_map[".opencode/agent/dangling_agent.md"]
            unlinked_doc = files_map[".opencode/agent/unlinked_agent.md"]
            oc_json = json.loads(files_map["opencode.json"])
            assert oc_json["agent"]["linked_agent"]["description"] == "Linked Agent — Audits auth | permissions\nand OWASP gaps."
            assert oc_json["agent"]["dangling_agent"]["description"] == "Dangling Agent — Fallback role for dangling link"
            assert oc_json["agent"]["unlinked_agent"]["description"] == "Unlinked Agent — Custom unlinked specialist"
            assert "## Role Definition" in oc_json["agent"]["linked_agent"]["prompt"]
            assert "## Role Definition" not in oc_json["agent"]["dangling_agent"]["prompt"]
            assert "## Role Definition" not in oc_json["agent"]["unlinked_agent"]["prompt"]

        # Routing contract table uses normalized single-line effective_role_description with escaped pipes
        assert expected_normalized_linked in root_md
        assert "Fallback role for dangling link" in root_md
        assert "Custom unlinked specialist" in root_md
        assert "Stale inline text that should not appear when linked" not in root_md

        # Linked subagent gets ## Role Definition + linked role in runtime constraints; others do not
        assert "## Role Definition" in linked_doc
        assert "- **Role**: Security Auditor (`sec-auditor`)" in linked_doc
        assert "Inspect token verification and privilege boundaries carefully." in linked_doc
        assert "**Role**: Audits auth | permissions" in linked_doc
        assert "Stale inline text" not in linked_doc

        assert "## Role Definition" not in dangling_doc
        assert "**Role**: Fallback role for dangling link" in dangling_doc

        assert "## Role Definition" not in unlinked_doc
        assert "**Role**: Custom unlinked specialist" in unlinked_doc


def test_trajectory_node_role_uses_effective_role_description():
    """Verify trajectory NodeMetricsBreakdown.node_role uses linked RoleSpec.description and falls back for dangling role_id."""
    from app.evaluator.trajectory import analyze_trajectory_and_topology
    from app.schemas.blueprint import AgentArchitecture, BlueprintMetadata, RoleSpec, SubagentSpec

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-traj-roles", name="Trajectory Role Test"),
        roles=[
            RoleSpec(
                id="qa-role",
                name="QA Verifier",
                description="Runs pytest and inspects git diff for regressions.",
                instructions="Always report VERDICT: PASS or VERDICT: FAIL.",
            )
        ],
        subagents=[
            SubagentSpec(
                id="verifier_linked",
                name="Linked Verifier",
                role_id="qa-role",
                role="Old stale role text",
                system_prompt="Verify changes.",
            ),
            SubagentSpec(
                id="coder_dangling",
                name="Dangling Coder",
                role_id="missing-coder-role",
                role="Implements changes with unit tests.",
                system_prompt="Write code.",
            ),
        ],
    )

    metrics = analyze_trajectory_and_topology(bp, events=[])
    by_id = {n.node_id: n for n in metrics.per_node_breakdown}
    assert by_id["verifier_linked"].node_role == "Runs pytest and inspects git diff for regressions."
    assert by_id["coder_dangling"].node_role == "Implements changes with unit tests."


def test_embedded_vs_independent_mcp_schema_and_yaml_roundtrip(client: TestClient):
    """Verify embedded_mcp_servers schema validation, None coercion, inline shorthands without hoisting,
    per-agent deduplication, cross-agent/independent same-ID allowance, and YAML/API round-trip."""
    from pydantic import ValidationError
    from app.db.storage import blueprint_to_yaml, yaml_to_blueprint
    from app.schemas.blueprint import (
        AgentArchitecture,
        BlueprintMetadata,
        MCPServerSpec,
        OrchestratorSpec,
        SubagentSpec,
    )

    # 1. None coercion on OrchestratorSpec & SubagentSpec directly and via AgentArchitecture
    orch_none = OrchestratorSpec(mcp_servers=None, embedded_mcp_servers=None)  # type: ignore[arg-type]
    sa_none = SubagentSpec(
        id="sa_none",
        name="None SA",
        system_prompt="Work.",
        mcp_servers=None,  # type: ignore[arg-type]
        embedded_mcp_servers=None,  # type: ignore[arg-type]
    )
    assert orch_none.mcp_servers == []
    assert orch_none.embedded_mcp_servers == []
    assert sa_none.mcp_servers == []
    assert sa_none.embedded_mcp_servers == []

    # 2. Inline dict shorthands inside embedded_mcp_servers stay private (NEVER hoisted to bp.mcp_servers),
    #    deduplicate per-agent (first wins), strip IDs, allow cross-agent & independent same IDs,
    #    while legacy inline dicts in agent.mcp_servers STILL hoist to top-level bp.mcp_servers.
    bp_id = "test-embedded-mcp-roundtrip"
    raw_payload = {
        "metadata": {
            "id": bp_id,
            "name": "Embedded vs Independent MCP Schema Test",
        },
        "mcp_servers": [
            {
                "id": "sqlite",
                "description": "Shared top-level SQLite",
                "transport": "stdio",
                "command": "uvx",
                "args": ["mcp-server-sqlite", "--db-path", "shared.db"],
            }
        ],
        "orchestrator": {
            "id": "root_orchestrator",
            "mcp_servers": [
                "sqlite",
                {
                    "id": "hoisted-orch-mcp",
                    "command": "python",
                    "args": ["hoisted.py"],
                },
            ],
            "embedded_mcp_servers": [
                {
                    "id": "  sqlite  ",
                    "description": "Orchestrator private SQLite (first wins)",
                    "command": "python",
                    "args": ["orch_sqlite.py"],
                    "cwd": "D:\\Projects\\OrchPrivate",
                },
                {
                    "mcpServers": {
                        "sqlite": {
                            "command": "npx",
                            "args": ["duplicate-should-be-dropped"],
                        },
                        "orch-private-sse": {
                            "url": "https://orch.internal/sse",
                            "headers": {"X-Scope": "orch"},
                        },
                    }
                },
            ],
        },
        "subagents": [
            {
                "id": "planner",
                "name": "Planner",
                "role": "Plans architecture",
                "system_prompt": "Plan.",
                "mcp_servers": None,
                "embedded_mcp_servers": [
                    {
                        "sqlite": {
                            "command": "python",
                            "args": ["planner_sqlite.py"],
                        }
                    }
                ],
            },
            {
                "id": "coder",
                "name": "Coder",
                "role": "Writes code",
                "system_prompt": "Code.",
                "mcp_servers": ["sqlite"],
                "embedded_mcp_servers": [
                    {
                        "id": "sqlite",
                        "transport": "stdio",
                        "command": None,
                        "args": [],
                    }
                ],
            },
            {
                "id": "null_emb",
                "name": "Null Embedded",
                "role": "Has explicit null embedded list",
                "system_prompt": "Null check.",
                "embedded_mcp_servers": None,
            },
        ],
    }

    bp = AgentArchitecture.model_validate(raw_payload)

    # Legacy inline hoist still worked for orchestrator.mcp_servers without hoisting embedded MCPs
    top_by_id = {m.id: m for m in bp.mcp_servers}
    assert set(top_by_id.keys()) == {"sqlite", "hoisted-orch-mcp"}
    assert "orch-private-sse" not in top_by_id
    assert top_by_id["sqlite"].args == ["mcp-server-sqlite", "--db-path", "shared.db"]

    assert bp.orchestrator.mcp_servers == ["sqlite", "hoisted-orch-mcp"]
    assert [m.id for m in bp.orchestrator.embedded_mcp_servers] == ["sqlite", "orch-private-sse"]
    assert bp.orchestrator.embedded_mcp_servers[0].args == ["orch_sqlite.py"]
    assert bp.orchestrator.embedded_mcp_servers[0].cwd == "D:\\Projects\\OrchPrivate"
    assert bp.orchestrator.embedded_mcp_servers[1].transport == "sse"
    assert bp.orchestrator.embedded_mcp_servers[1].headers == {"X-Scope": "orch"}

    assert bp.subagents[0].mcp_servers == []
    assert [m.id for m in bp.subagents[0].embedded_mcp_servers] == ["sqlite"]
    assert bp.subagents[0].embedded_mcp_servers[0].args == ["planner_sqlite.py"]
    assert [m.id for m in bp.subagents[1].embedded_mcp_servers] == ["sqlite"]
    assert bp.subagents[1].embedded_mcp_servers[0].command is None
    assert bp.subagents[2].embedded_mcp_servers == []

    # 3. Direct per-agent validator strips IDs, deduplicates first-wins, and rejects blank IDs
    sa_dedup = SubagentSpec(
        id="dedup_sa",
        name="Dedup SA",
        system_prompt="Test.",
        embedded_mcp_servers=[
            MCPServerSpec(id="  priv-a  ", command="python", args=["first.py"]),
            MCPServerSpec(id="priv-a", command="python", args=["second.py"]),
        ],
    )
    assert [m.id for m in sa_dedup.embedded_mcp_servers] == ["priv-a"]
    assert sa_dedup.embedded_mcp_servers[0].args == ["first.py"]

    with pytest.raises(ValidationError, match="non-empty"):
        OrchestratorSpec(embedded_mcp_servers=[MCPServerSpec(id="   ", command="python")])

    with pytest.raises(ValidationError, match="non-empty"):
        AgentArchitecture.model_validate(
            {
                "metadata": {"id": "bad-emb-id", "name": "Bad"},
                "subagents": [
                    {
                        "id": "worker",
                        "name": "Worker",
                        "system_prompt": "Do work.",
                        "embedded_mcp_servers": [{"id": "   ", "command": "python"}],
                    }
                ],
            }
        )

    # 4. YAML & API round-trip preserves embedded_mcp_servers and command=None
    yaml_str = blueprint_to_yaml(bp)
    reloaded = yaml_to_blueprint(yaml_str)
    assert [m.id for m in reloaded.orchestrator.embedded_mcp_servers] == ["sqlite", "orch-private-sse"]
    assert reloaded.orchestrator.embedded_mcp_servers[0].cwd == "D:\\Projects\\OrchPrivate"
    assert reloaded.subagents[1].embedded_mcp_servers[0].command is None

    try:
        save_resp = client.post("/api/blueprints", json={"blueprint": bp.model_dump(mode="json")})
        assert save_resp.status_code == 200
        get_resp = client.get(f"/api/blueprints/{bp_id}")
        assert get_resp.status_code == 200
        fetched = get_resp.json()["blueprint"]
        assert [m["id"] for m in fetched["orchestrator"]["embedded_mcp_servers"]] == [
            "sqlite",
            "orch-private-sse",
        ]
        assert [m["id"] for m in fetched["subagents"][0]["embedded_mcp_servers"]] == ["sqlite"]
    finally:
        client.delete(f"/api/blueprints/{bp_id}")


def test_embedded_and_independent_mcp_compilation_and_collision_namespacing():
    """Verify CompiledMcpRegistry clean IDs, double & triple collision namespacing, Antigravity/Claude/OpenCode
    compilation, OpenCode strict scoping for zero-MCP agents, unresolved shared ID parity, and Markdown rendering."""
    from app.compilers.base import resolve_compiled_mcp_registry
    from app.schemas.blueprint import (
        AgentArchitecture,
        BlueprintMetadata,
        MCPServerSpec,
        OrchestratorSpec,
        SubagentSpec,
    )

    # Part A: Clean single embedded MCP + assigned independent MCP + unassigned independent MCP + zero-MCP subagent
    bp_clean = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-clean-emb-compile", name="Clean Embedded Compile"),
        mcp_servers=[
            MCPServerSpec(
                id="shared-docs",
                description="Shared docs server",
                transport="stdio",
                command="npx",
                args=["-y", "shared-docs-mcp"],
            ),
            MCPServerSpec(
                id="public-wiki",
                description="Unassigned workspace-wide wiki server",
                transport="http",
                url="https://wiki.internal/mcp",
            ),
        ],
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            mcp_servers=["shared-docs"],
        ),
        subagents=[
            SubagentSpec(
                id="planner",
                name="Planner",
                role="Plans safely",
                system_prompt="Plan with private sqlite.",
                mcp_servers=[],
                embedded_mcp_servers=[
                    MCPServerSpec(
                        id="private-sqlite",
                        description="Planner private SQLite",
                        transport="stdio",
                        command="uvx",
                        args=["mcp-server-sqlite", "--db-path", "planner.db"],
                    )
                ],
            ),
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Implements features",
                system_prompt="Code with shared docs.",
                mcp_servers=["shared-docs"],
            ),
            SubagentSpec(
                id="zero_mcp_agent",
                name="Zero MCP Agent",
                role="Pure local reviewer",
                system_prompt="Review local files only.",
                mcp_servers=[],
                embedded_mcp_servers=[],
            ),
        ],
    )

    reg_clean = resolve_compiled_mcp_registry(bp_clean)
    by_compiled = {e.compiled_id: e for e in reg_clean.entries}
    assert set(by_compiled.keys()) == {"shared-docs", "public-wiki", "private-sqlite"}
    assert by_compiled["private-sqlite"].scope == "embedded"
    assert by_compiled["private-sqlite"].owner_agent_id == "planner"
    assert by_compiled["private-sqlite"].was_namespaced is False
    assert reg_clean.agent_compiled_ids("planner") == ["private-sqlite"]
    assert reg_clean.agent_compiled_ids("coder") == ["shared-docs"]
    assert reg_clean.agent_compiled_ids("zero_mcp_agent") == []

    for harness in ("antigravity", "claude_code", "opencode"):
        comp = compile_architecture(bp_clean, harness=harness, run_id="clean-emb")  # type: ignore[arg-type]
        files_map = {f.relative_path: f.content for f in comp.files}

        if harness == "antigravity":
            root_md = files_map["GEMINI.md"]
            plugin_p = f".agents/plugins/{bp_clean.metadata.id}"
            assert root_md == files_map[f"{plugin_p}/rules/AGENTS.md"] or "## 6b. Connected MCP Servers" in files_map[f"{plugin_p}/rules/AGENTS.md"]
            mcp_cfg = json.loads(files_map[f"{plugin_p}/mcp_config.json"])["mcpServers"]
            assert set(mcp_cfg.keys()) == {"shared-docs", "public-wiki", "private-sqlite"}
            assert "enable_mcp_tools: true" in files_map[f"{plugin_p}/agents/planner.md"]
            assert "enable_mcp_tools: true" in files_map[f"{plugin_p}/agents/coder.md"]
            assert "enable_mcp_tools: false" in files_map[f"{plugin_p}/agents/zero_mcp_agent.md"]
            assert "`private-sqlite` (embedded)" in files_map[f"{plugin_p}/agents/planner.md"]
            # Check GEMINI.md define_subagent EnableMCPTools
            planner_block = root_md.split("### Subagent `planner`")[1].split("### Subagent `coder`")[0]
            zero_block = root_md.split("### Subagent `zero_mcp_agent`")[1]
            assert "`EnableMCPTools`: `true`" in planner_block
            assert "`private-sqlite`" in planner_block
            assert "`EnableMCPTools`: `false`" in zero_block

        elif harness == "claude_code":
            root_md = files_map["CLAUDE.md"]
            mcp_json = json.loads(files_map[".mcp.json"])["mcpServers"]
            assert set(mcp_json.keys()) == {"shared-docs", "public-wiki", "private-sqlite"}
            settings_json = json.loads(files_map[".claude/settings.local.json"])
            allow = settings_json["permissions"]["allow"]
            assert "mcp__shared-docs__*" in allow
            assert "mcp__public-wiki__*" in allow
            assert "mcp__private-sqlite__*" in allow
            planner_md = files_map[".claude/agents/planner.md"]
            coder_md = files_map[".claude/agents/coder.md"]
            zero_md = files_map[".claude/agents/zero_mcp_agent.md"]
            assert "mcp__private-sqlite__*" in planner_md.splitlines()[3]
            assert "mcp__shared-docs__*" not in planner_md.splitlines()[3]
            assert "mcp__shared-docs__*" in coder_md.splitlines()[3]
            assert "mcp__private-sqlite__*" not in coder_md.splitlines()[3]
            assert "mcp__" not in zero_md.splitlines()[3]

        elif harness == "opencode":
            root_md = files_map["AGENTS.md"]
            oc_json = json.loads(files_map["opencode.json"])
            assert set(oc_json["mcp"].keys()) == {"shared-docs", "public-wiki", "private-sqlite"}
            # planner: embedded private-sqlite=True, assigned shared-docs=False, unassigned workspace-wide public-wiki=True
            assert oc_json["agent"]["planner"]["tools"]["private-sqlite*"] is True
            assert oc_json["agent"]["planner"]["tools"]["shared-docs*"] is False
            assert oc_json["agent"]["planner"]["tools"]["public-wiki*"] is True
            # coder: shared-docs=True, private-sqlite=False, public-wiki=False
            assert oc_json["agent"]["coder"]["tools"]["shared-docs*"] is True
            assert oc_json["agent"]["coder"]["tools"]["private-sqlite*"] is False
            assert oc_json["agent"]["coder"]["tools"]["public-wiki*"] is False
            # zero_mcp_agent: NEVER receives planner's embedded private-sqlite or assigned shared-docs,
            # while unassigned workspace-wide public-wiki remains True
            assert oc_json["agent"]["zero_mcp_agent"]["tools"]["private-sqlite*"] is False
            assert oc_json["agent"]["zero_mcp_agent"]["tools"]["shared-docs*"] is False
            assert oc_json["agent"]["zero_mcp_agent"]["tools"]["public-wiki*"] is True

        # Markdown contract assertions across all 3 harnesses
        assert "`shared-docs` (shared)" in root_md
        assert "`private-sqlite` (embedded)" in root_md
        assert "## 6b. Connected MCP Servers & Agent Assignments" in root_md
        assert "embedded on `planner`" in root_md

    # Part B: Double & Triple Collision Auto-Namespacing + Unresolved shared ID parity
    bp_collisions = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-collision-compile", name="Collision Namespacing"),
        mcp_servers=[
            MCPServerSpec(id="sqlite", command="uvx", args=["mcp-server-sqlite", "shared.db"]),
            MCPServerSpec(id="coder__sqlite", command="python", args=["existing_namespaced.py"]),
        ],
        orchestrator=OrchestratorSpec(
            id="lead_orch",
            mcp_servers=["sqlite", "unresolved-legacy-mcp"],
            embedded_mcp_servers=[
                MCPServerSpec(id="sqlite", command="python", args=["orch_priv.py"]),
                MCPServerSpec(id="dup_only", command="python", args=["orch_dup.py"]),
            ],
        ),
        subagents=[
            SubagentSpec(
                id="planner",
                name="Planner",
                role="Plans",
                system_prompt="Plan.",
                mcp_servers=[],
                embedded_mcp_servers=[
                    MCPServerSpec(id="sqlite", command="python", args=["planner_priv.py"]),
                    MCPServerSpec(id="dup_only", command="python", args=["planner_dup.py"]),
                ],
            ),
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Codes",
                system_prompt="Code.",
                mcp_servers=["sqlite"],
                embedded_mcp_servers=[
                    MCPServerSpec(id="sqlite", command="python", args=["coder_priv.py"]),
                ],
            ),
        ],
    )

    reg_col = resolve_compiled_mcp_registry(bp_collisions)
    compiled_ids = [e.compiled_id for e in reg_col.entries]
    assert compiled_ids == [
        "sqlite",
        "coder__sqlite",
        "lead_orch__sqlite",
        "lead_orch__dup_only",
        "planner__sqlite",
        "planner__dup_only",
        "coder__sqlite_2",
    ]
    col_by_id = {e.compiled_id: e for e in reg_col.entries}
    assert col_by_id["sqlite"].was_namespaced is False
    assert col_by_id["coder__sqlite"].was_namespaced is False
    assert col_by_id["lead_orch__sqlite"].was_namespaced is True
    assert col_by_id["lead_orch__sqlite"].raw_id == "sqlite"
    assert col_by_id["coder__sqlite_2"].was_namespaced is True
    assert col_by_id["coder__sqlite_2"].raw_id == "sqlite"
    assert col_by_id["planner__dup_only"].was_namespaced is True

    # Unresolved string ID on orchestrator.mcp_servers is preserved by agent_compiled_ids for contract parity
    assert reg_col.agent_compiled_ids("lead_orch") == [
        "sqlite",
        "unresolved-legacy-mcp",
        "lead_orch__sqlite",
        "lead_orch__dup_only",
    ]
    assert reg_col.agent_compiled_ids("coder") == ["sqlite", "coder__sqlite_2"]

    # Part C: Embedded-only blueprint (bp.mcp_servers == []) still compiles MCP config files and ## 6b
    bp_emb_only = AgentArchitecture(
        metadata=BlueprintMetadata(id="test-emb-only", name="Embedded Only"),
        mcp_servers=[],
        subagents=[
            SubagentSpec(
                id="solo_worker",
                name="Solo Worker",
                role="Works with embedded MCP",
                system_prompt="Use embedded.",
                embedded_mcp_servers=[
                    MCPServerSpec(id="solo-mcp", command="python", args=["solo.py"]),
                ],
            ),
            SubagentSpec(
                id="bystander",
                name="Bystander",
                role="Has no MCP",
                system_prompt="No MCP.",
            ),
        ],
    )
    for harness in ("antigravity", "claude_code", "opencode"):
        comp = compile_architecture(bp_emb_only, harness=harness, run_id="emb-only")  # type: ignore[arg-type]
        files_map = {f.relative_path: f.content for f in comp.files}
        if harness == "antigravity":
            assert "## 6b. Connected MCP Servers & Agent Assignments" in files_map["GEMINI.md"]
            agy_mcp = json.loads(files_map[".agents/plugins/test-emb-only/mcp_config.json"])["mcpServers"]
            assert "solo-mcp" in agy_mcp
        elif harness == "claude_code":
            assert "## 6b. Connected MCP Servers & Agent Assignments" in files_map["CLAUDE.md"]
            cc_mcp = json.loads(files_map[".mcp.json"])["mcpServers"]
            assert "solo-mcp" in cc_mcp
        elif harness == "opencode":
            assert "## 6b. Connected MCP Servers & Agent Assignments" in files_map["AGENTS.md"]
            oc_json = json.loads(files_map["opencode.json"])
            assert "solo-mcp" in oc_json["mcp"]
            assert oc_json["agent"]["solo_worker"]["tools"]["solo-mcp*"] is True
            assert oc_json["agent"]["bystander"]["tools"]["solo-mcp*"] is False
            assert oc_json["agent"]["lead_orchestrator" if "lead_orchestrator" in oc_json["agent"] else "root_orchestrator"]["tools"]["solo-mcp*"] is False

    # Also verify collision-compiled Markdown notes raw ID when was_namespaced is True
    cc_col = compile_architecture(bp_collisions, harness="claude_code", run_id="col-md")
    cc_col_files = {f.relative_path: f.content for f in cc_col.files}
    assert "`coder__sqlite_2` (embedded, raw ID: `sqlite`)" in cc_col_files["CLAUDE.md"]
    assert "`coder__sqlite_2` (embedded, raw ID: `sqlite`)" in cc_col_files[".claude/agents/coder.md"]
    assert "raw ID: `sqlite`" in cc_col_files["CLAUDE.md"]









