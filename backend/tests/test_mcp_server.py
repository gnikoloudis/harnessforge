"""Comprehensive tests for the HarnessForge FastMCP Server and Catalog."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
import pytest
from typer.testing import CliRunner

from app.cli import app as cli_app

from app.db.storage import (
    delete_blueprint as _storage_delete_blueprint,
    delete_task as _storage_delete_task,
    get_blueprint as _storage_get_blueprint,
    get_task as _storage_get_task,
    save_blueprint as _storage_save_blueprint,
    save_task as _storage_save_task,
    yaml_to_blueprint,
)
from app.mcp.catalog import (
    detect_host_mcp_servers,
    get_all_available_mcp_servers,
    get_mcp_presets,
    resolve_mcp_spec,
)
from app.mcp.server import (
    compile_and_deploy_system,
    convert_blueprint_mcp_scope,
    create_benchmark_task,
    delete_blueprint,
    describe_and_build_system,
    evaluate_workspace_deliverables,
    get_advisor_recommendations,
    inspect_blueprint,
    list_blueprints_and_tasks,
    list_mcp_catalog,
    mcp_server,
    remove_blueprint_mcp_server,
    run_benchmark_task,
    save_blueprint,
    update_blueprint,
    upsert_blueprint_mcp_server,
    validate_and_save_blueprint,
)


def test_mcp_catalog_presets_and_detection(tmp_path: Path):
    """Test standard presets and host detection from a mock mcp.json."""
    presets = get_mcp_presets()
    preset_ids = {p.id for p in presets}
    assert "sqlite" in preset_ids
    assert "yahoofinance" in preset_ids
    assert "code-graph" in preset_ids
    assert "stitch" in preset_ids

    # Create mock host mcp.json
    mock_mcp = {
        "mcpServers": {
            "custom-test-mcp": {
                "command": "python",
                "args": ["-m", "test_server"],
                "env": {"TEST_VAR": "123"},
            }
        }
    }
    (tmp_path / "mcp.json").write_text(json.dumps(mock_mcp), encoding="utf-8")

    detected = detect_host_mcp_servers(tmp_path)
    assert any(s.id == "custom-test-mcp" for s in detected)

    all_servers = get_all_available_mcp_servers(tmp_path)
    all_ids = {s.id for s in all_servers}
    assert "custom-test-mcp" in all_ids
    assert "sqlite" in all_ids


def test_tool_list_mcp_catalog():
    """Test tool list_mcp_catalog returns JSON with expected servers."""
    res_raw = list_mcp_catalog()
    res = json.loads(res_raw)
    assert res["count"] > 0
    server_ids = [s["id"] for s in res["mcp_servers"]]
    assert "sqlite" in server_ids
    assert "yahoofinance" in server_ids
    assert "code-graph" in server_ids


def test_describe_and_build_system_financial():
    """Test describe_and_build_system with financial description and sqlite + yahoofinance MCPs."""
    bp_id = "test-financial-analyst"
    try:
        res_raw = describe_and_build_system(
            description="Financial analysis team that ingests market data, analyzes price changes, and correlates with historical news using sqlite and yahoofinance.",
            target_harness="antigravity",
            topology_pattern="generator-verifier-loop",
            mcp_servers="sqlite, yahoofinance",
            system_id=bp_id,
            system_name="Test Financial Analyst Team",
        )
        res = json.loads(res_raw)
        assert res["status"] == "success"
        assert res["saved"] is True
        assert res["blueprint_id"] == bp_id
        assert "sqlite" in res["mcp_servers"]
        assert "yahoofinance" in res["mcp_servers"]
        assert len(res["subagents"]) >= 3
        assert "market_data_collector" in res["subagents"]
        assert "yaml" in res
        assert "kind: AgentArchitecture" in res["yaml"]

        insp = json.loads(inspect_blueprint(bp_id))
        assert insp["status"] == "success"
        assert insp["id"] == bp_id
        # Verify opencode tier models use valid opencode/ prefixes (matching DEFAULT_MODEL_TIER_MAP)
        assert insp["blueprint"]["orchestrator"]["model"] in ("default", "reasoning", "coding", "fast") or str(
            insp["blueprint"]["orchestrator"]["model"]
        ).startswith("opencode/")
        oc_hm = insp["blueprint"]["orchestrator"].get("harness_models", {})
        if "opencode" in oc_hm:
            assert oc_hm["opencode"].startswith("opencode/")

        bp = yaml_to_blueprint(res["yaml"])
        assert bp.hooks == []
        assert bp.topology.enforcement_mode == "dual"
        assert bp.topology.entry_node == bp.orchestrator.id
        assert bp.orchestrator.id in bp.visual_layout.nodes
        for sa in bp.subagents:
            assert sa.id in bp.visual_layout.nodes
        for srv in bp.mcp_servers:
            assert srv.id in bp.visual_layout.nodes or f"mcp:{srv.id}" in bp.visual_layout.nodes
    finally:
        _storage_delete_blueprint(bp_id)


def test_describe_and_build_system_tdd():
    """Test describe_and_build_system with TDD workflow."""
    bp_id = "test-tdd-pipeline"
    try:
        res_raw = describe_and_build_system(
            description="Complete TDD system that reads user stories, drafts failing tests first, develops implementation, and runs pytest verification.",
            target_harness="claude_code",
            topology_pattern="generator-verifier-loop",
            system_id=bp_id,
            system_name="Test TDD Pipeline",
        )
        res = json.loads(res_raw)
        assert res["status"] == "success"
        assert res["saved"] is True
        assert "test_suite_author" in res["subagents"]
        assert "feature_developer" in res["subagents"]
        assert "refactor_and_verifier" in res["subagents"]

        insp = json.loads(inspect_blueprint(bp_id))
        assert insp["status"] == "success"
        assert insp["id"] == bp_id
        # Verify opencode tier models use valid opencode/ prefixes (matching DEFAULT_MODEL_TIER_MAP)
        assert insp["blueprint"]["orchestrator"]["model"] in ("default", "reasoning", "coding", "fast") or str(
            insp["blueprint"]["orchestrator"]["model"]
        ).startswith("opencode/")
        oc_hm = insp["blueprint"]["orchestrator"].get("harness_models", {})
        if "opencode" in oc_hm:
            assert oc_hm["opencode"].startswith("opencode/")
    finally:
        _storage_delete_blueprint(bp_id)


def test_describe_and_build_system_security():
    """Test describe_and_build_system with security/bugfix triage and code-graph MCP."""
    bp_id = "test-security-triage"
    try:
        res_raw = describe_and_build_system(
            description="Security bugfix triage team using code-graph MCP to inspect AST nodes, identify vulnerable code paths, and patch issues.",
            target_harness="opencode",
            topology_pattern="generator-verifier-loop",
            mcp_servers="code-graph",
            system_id=bp_id,
            system_name="Test Security Triage Team",
        )
        res = json.loads(res_raw)
        assert res["status"] == "success"
        assert res["saved"] is True
        assert "code-graph" in res["mcp_servers"]
        assert "code_graph_architect" in res["subagents"]

        insp = json.loads(inspect_blueprint(bp_id))
        assert insp["status"] == "success"
        assert insp["id"] == bp_id
        # Verify opencode tier models use valid opencode/ prefixes (matching DEFAULT_MODEL_TIER_MAP)
        assert insp["blueprint"]["orchestrator"]["model"] in ("default", "reasoning", "coding", "fast") or str(
            insp["blueprint"]["orchestrator"]["model"]
        ).startswith("opencode/")
        oc_hm = insp["blueprint"]["orchestrator"].get("harness_models", {})
        if "opencode" in oc_hm:
            assert oc_hm["opencode"].startswith("opencode/")
    finally:
        _storage_delete_blueprint(bp_id)


def test_validate_save_inspect_and_compile(tmp_path: Path):
    """Test the full lifecycle: describe -> validate & save -> inspect -> compile & deploy."""
    bp_id = "lifecycle-test-system"
    try:
        # 1. Build
        build_raw = describe_and_build_system(
            description="Lifecycle test system for verification.",
            target_harness="antigravity",
            topology_pattern="generator-verifier-loop",
            mcp_servers="sqlite",
            system_id=bp_id,
        )
        build_res = json.loads(build_raw)
        yaml_content = build_res["yaml"]

        # 2. Validate and save
        save_raw = validate_and_save_blueprint(yaml_content)
        save_res = json.loads(save_raw)
        assert save_res["status"] == "success"
        assert save_res["blueprint_id"] == bp_id

        # 3. Inspect
        inspect_raw = inspect_blueprint(bp_id)
        inspect_res = json.loads(inspect_raw)
        assert inspect_res["status"] == "success"
        assert inspect_res["id"] == bp_id
        assert "yaml" in inspect_res

        # 4. List blueprints and tasks
        list_raw = list_blueprints_and_tasks()
        list_res = json.loads(list_raw)
        bp_ids = [b["id"] for b in list_res["blueprints"]]
        assert bp_id in bp_ids

        # 5. Compile and deploy to tmp_path
        deploy_raw = compile_and_deploy_system(
            blueprint_id=bp_id,
            harness="antigravity",
            target_workspace_dir=str(tmp_path),
        )
        deploy_res = json.loads(deploy_raw)
        assert deploy_res["status"] == "success"
        assert deploy_res["files_count"] > 0

        # Verify deployed files on disk
        assert (tmp_path / "GEMINI.md").exists()
        assert not (tmp_path / ".agent").exists()
        plugin_dir = tmp_path / ".agents" / "plugins" / bp_id
        assert (plugin_dir / "plugin.json").exists()
        assert (plugin_dir / "mcp_config.json").exists()
        mcp_json_content = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
        assert "mcpServers" in mcp_json_content
        assert "sqlite" in mcp_json_content["mcpServers"]

        # 5b. Compile and deploy OpenCode V2 to isolated target dir
        oc2_dir = tmp_path / "oc2_deploy"
        oc2_deploy_raw = compile_and_deploy_system(
            blueprint_id=bp_id,
            harness="opencode_v2",
            target_workspace_dir=str(oc2_dir),
        )
        oc2_deploy_res = json.loads(oc2_deploy_raw)
        assert oc2_deploy_res["status"] == "success"
        assert (oc2_dir / "opencode.json").exists()
        assert (oc2_dir / ".opencode" / "plugins" / "harness_eval_telemetry.ts").exists()
    finally:
        # 6. Cleanup test blueprint
        _storage_delete_blueprint(bp_id)


def test_create_benchmark_task(tmp_path: Path):
    """Test creating a benchmark task with verifiers and rubrics."""
    task_id = "mcp-test-task"
    verifiers = [
        {
            "id": "test_output_exists",
            "name": "Deliverables Output File Exists",
            "type": "file_exists",
            "target_path": "report.json",
            "weight": 2.0,
            "required": True,
        },
        {
            "id": "pytest_pass",
            "name": "Unit Tests Pass",
            "type": "pytest_pass",
            "command": "pytest -v",
            "weight": 3.0,
            "required": True,
        },
    ]
    rubrics = [
        {
            "id": "accuracy",
            "name": "Factual Accuracy",
            "description": "Output is grounded in factual data without hallucination.",
            "weight": 1.5,
        }
    ]

    try:
        task_raw = create_benchmark_task(
            task_id=task_id,
            name="MCP Test Task",
            description="Benchmark task created via MCP server.",
            prompt="Analyze the dataset and generate report.json.",
            verifiers_json=json.dumps(verifiers),
            rubric_dimensions_json=json.dumps(rubrics),
        )
        task_res = json.loads(task_raw)
        assert task_res["status"] == "success"
        assert task_res["task_id"] == task_id
        assert task_res["verifiers_count"] == 2
        assert task_res["rubrics_count"] == 1
    finally:
        _storage_delete_task(task_id)


def test_evaluate_workspace_deliverables_nonexistent():
    """Test evaluating a non-existent directory returns error cleanly."""
    res_raw = evaluate_workspace_deliverables("D:/non_existent_folder_xyz_123")
    res = json.loads(res_raw)
    assert res["status"] == "error"
    assert "does not exist" in res["message"]


def test_describe_and_build_system_with_embedded_and_independent_mcps():
    """Verify describe_and_build_system populates embedded_mcp_servers (dict & list forms), keeps them out of visual_layout,
    respects independent assigned_agents, persists cleanly, and surfaces unified MCP summaries."""
    bp_dict_id = "test-mcp-emb-dict"
    bp_list_id = "test-mcp-emb-list"
    try:
        # 1. Dict form with 'orchestrator' alias + independent_mcp_servers_json with assigned_agents
        emb_dict = {
            "orchestrator": [
                {"id": "orch-priv", "command": "python", "args": ["orch_priv.py"]},
                {"id": "orch-priv", "command": "python", "args": ["dup_ignored.py"]},
            ],
            "code_graph_architect": [
                {"mcpServers": {"sqlite": {"command": "uvx", "args": ["mcp-server-sqlite", "--db-path", "arch.db"]}}}
            ],
        }
        indep_payload = {
            "mcpServers": {
                "shared-custom": {
                    "command": "python",
                    "args": ["shared.py"],
                    "assigned_agents": ["security_patch_engineer"],
                }
            }
        }
        res_raw = describe_and_build_system(
            description="Security bugfix triage team using code-graph MCP to inspect AST nodes and patch issues.",
            target_harness="antigravity",
            topology_pattern="generator-verifier-loop",
            mcp_servers="code-graph",
            system_id=bp_dict_id,
            embedded_mcp_servers_json=json.dumps(emb_dict),
            independent_mcp_servers_json=json.dumps(indep_payload),
        )
        res = json.loads(res_raw)
        assert res["status"] == "success"
        assert res["saved"] is True
        assert set(res["independent_mcp_servers"]) == {"code-graph", "shared-custom"}
        assert res["mcp_servers"] == res["independent_mcp_servers"]
        assert res["embedded_mcp_servers"][res["orchestrator_id"]] == ["orch-priv"]
        assert res["embedded_mcp_servers"]["code_graph_architect"] == ["sqlite"]
        assert "shared-custom" in res["agent_mcp_bindings"]["security_patch_engineer"]["shared"]
        assert "shared-custom" not in res["agent_mcp_bindings"]["code_graph_architect"]["shared"]

        insp_dict = json.loads(inspect_blueprint(bp_dict_id))
        assert insp_dict["status"] == "success"
        assert insp_dict["id"] == bp_dict_id

        bp = yaml_to_blueprint(res["yaml"])
        assert [m.id for m in bp.orchestrator.embedded_mcp_servers] == ["orch-priv"]
        assert bp.orchestrator.embedded_mcp_servers[0].args == ["orch_priv.py"]
        # Embedded MCPs must NEVER appear as visual_layout nodes; independent MCPs DO appear
        assert "orch-priv" not in bp.visual_layout.nodes
        assert "mcp:orch-priv" not in bp.visual_layout.nodes
        assert "sqlite" not in bp.visual_layout.nodes
        assert "mcp:sqlite" not in bp.visual_layout.nodes
        assert "code-graph" in bp.visual_layout.nodes or "mcp:code-graph" in bp.visual_layout.nodes
        assert "shared-custom" in bp.visual_layout.nodes or "mcp:shared-custom" in bp.visual_layout.nodes

        # 2. List form [{"agent_id": ..., ...}]
        emb_list = [
            {"agent_id": "orchestrator", "id": "list-orch-mcp", "url": "https://orch.mcp/sse"},
            {"agent_id": "specialist_investigator", "id": "sqlite"},
        ]
        res_list = json.loads(
            describe_and_build_system(
                description="General domain workflow team.",
                system_id=bp_list_id,
                embedded_mcp_servers_json=json.dumps(emb_list),
            )
        )
        assert res_list["status"] == "success"
        assert res_list["saved"] is True
        assert res_list["embedded_mcp_servers"][res_list["orchestrator_id"]] == ["list-orch-mcp"]
        assert res_list["embedded_mcp_servers"]["specialist_investigator"] == ["sqlite"]
        assert json.loads(inspect_blueprint(bp_list_id))["status"] == "success"
    finally:
        _storage_delete_blueprint(bp_dict_id)
        _storage_delete_blueprint(bp_list_id)


def test_mcp_tools_inspection_validation_and_compilation_summaries(tmp_path: Path):
    """Verify validate_and_save_blueprint, inspect_blueprint, list_blueprints_and_tasks, and
    compile_and_deploy_system surface independent, embedded, and compiled MCP mappings."""
    from app.db.storage import delete_blueprint

    bp_id = "test-mcp-summary-lifecycle"
    yaml_input = f"""api_version: harnessforge/v1
kind: AgentArchitecture
metadata:
  id: {bp_id}
  name: MCP Summary Lifecycle Test
  version: 1.0.0
orchestrator:
  id: root_orchestrator
  mcp_servers: [shared-tool]
  embedded_mcp_servers:
    - id: sqlite
      command: python
      args: [orch_db.py]
subagents:
  - id: worker
    name: Worker
    role: Executes work
    system_prompt: Use sqlite and shared-tool.
    mcp_servers: [shared-tool]
    embedded_mcp_servers:
      - id: sqlite
        command: python
        args: [worker_db.py]
mcp_servers:
  - id: shared-tool
    command: npx
    args: [-y, shared-tool-mcp]
"""
    try:
        save_res = json.loads(validate_and_save_blueprint(yaml_input))
        assert save_res["status"] == "success"
        assert save_res["mcp_servers"] == ["shared-tool"]
        assert save_res["independent_mcp_servers"] == ["shared-tool"]
        assert save_res["embedded_mcp_servers"] == {
            "root_orchestrator": ["sqlite"],
            "worker": ["sqlite"],
        }
        assert save_res["agent_mcp_bindings"]["worker"]["compiled_ids"] == [
            "shared-tool",
            "worker__sqlite",
        ]
        compiled_ids = {m["compiled_id"]: m for m in save_res["compiled_mcp_mappings"]}
        assert compiled_ids["root_orchestrator__sqlite"]["was_namespaced"] is True
        assert compiled_ids["worker__sqlite"]["was_namespaced"] is True
        assert compiled_ids["shared-tool"]["scope"] == "independent"

        insp_res = json.loads(inspect_blueprint(bp_id))
        assert insp_res["independent_mcp_servers"] == ["shared-tool"]
        assert insp_res["embedded_mcp_servers"]["worker"] == ["sqlite"]
        assert len(insp_res["compiled_mcp_mappings"]) == 3

        list_res = json.loads(list_blueprints_and_tasks())
        entry = next(b for b in list_res["blueprints"] if b["id"] == bp_id)
        assert entry["independent_mcp_servers"] == ["shared-tool"]
        assert entry["embedded_mcp_servers"]["root_orchestrator"] == ["sqlite"]

        deploy_res = json.loads(
            compile_and_deploy_system(
                blueprint_id=bp_id,
                harness="antigravity",
                target_workspace_dir=str(tmp_path),
            )
        )
        assert deploy_res["status"] == "success"
        assert deploy_res["independent_mcp_servers"] == ["shared-tool"]
        assert deploy_res["embedded_mcp_servers"]["worker"] == ["sqlite"]
        mcp_cfg = json.loads(
            (tmp_path / ".agents" / "plugins" / bp_id / "mcp_config.json").read_text(encoding="utf-8")
        )["mcpServers"]
        assert set(mcp_cfg.keys()) == {"shared-tool", "root_orchestrator__sqlite", "worker__sqlite"}
    finally:
        delete_blueprint(bp_id)


def test_upsert_convert_and_remove_blueprint_mcp_server_tools():
    """Verify upsert_blueprint_mcp_server, convert_blueprint_mcp_scope, and remove_blueprint_mcp_server
    cover independent/embedded CRUD, collision disambiguation, layout updates, multi-agent rejection,
    keep_shared_copy clone, and auto-scope disambiguation."""
    from app.db.storage import delete_blueprint, yaml_to_blueprint

    bp_id = "test-mcp-scope-tools"
    base_yaml = f"""api_version: harnessforge/v1
kind: AgentArchitecture
metadata:
  id: {bp_id}
  name: MCP Scope Tools Test
orchestrator:
  id: lead_orch
subagents:
  - id: planner
    name: Planner
    role: Plans
    system_prompt: Plan.
  - id: coder
    name: Coder
    role: Codes
    system_prompt: Code.
visual_layout:
  nodes:
    "subagent:planner":
      x: 120.0
      y: 240.0
    "subagent:coder":
      x: 420.0
      y: 240.0
"""
    try:
        assert json.loads(validate_and_save_blueprint(base_yaml))["status"] == "success"

        # 1. Upsert independent MCP with assigned_agents_json, then update assignments preserving config
        up_indep = json.loads(
            upsert_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                scope="independent",
                assigned_agents_json='["planner", "coder"]',
                config_json='{"command": "python", "args": ["shared_api.py"]}',
            )
        )
        assert up_indep["status"] == "success"
        assert up_indep["action"] == "created"
        assert up_indep["independent_mcp_servers"] == ["shared-api"]
        assert "shared-api" in up_indep["agent_mcp_bindings"]["planner"]["shared"]
        assert "shared-api" in up_indep["agent_mcp_bindings"]["coder"]["shared"]

        # Empty config_json on existing server preserves command/args while updating bindings
        up_indep_rebind = json.loads(
            upsert_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                scope="independent",
                assigned_agents_json='["planner", "coder"]',
                config_json="{}",
            )
        )
        assert up_indep_rebind["action"] == "updated"
        assert yaml_to_blueprint(up_indep_rebind["yaml"]).mcp_servers[0].args == ["shared_api.py"]

        # 2. Upsert embedded MCP on orchestrator via 'orchestrator' alias & on planner
        up_emb_err = json.loads(
            upsert_blueprint_mcp_server(blueprint_id=bp_id, mcp_id="priv", scope="embedded")
        )
        assert up_emb_err["status"] == "error"

        up_emb_orch = json.loads(
            upsert_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="orch-priv",
                scope="embedded",
                owner_agent_id="orchestrator",
                config_json='{"mcpServers": {"orch-priv": {"url": "https://orch.mcp/sse"}}}',
            )
        )
        assert up_emb_orch["status"] == "success"
        assert up_emb_orch["owner_agent_id"] == "lead_orch"
        assert up_emb_orch["embedded_mcp_servers"]["lead_orch"] == ["orch-priv"]

        up_emb_planner = json.loads(
            upsert_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                scope="embedded",
                owner_agent_id="planner",
                config_json='{"command": "python", "args": ["planner_private_api.py"]}',
            )
        )
        assert up_emb_planner["status"] == "success"
        assert up_emb_planner["embedded_mcp_servers"]["planner"] == ["shared-api"]

        # 3. Convert independent -> embedded on 2+ agents MUST fail when keep_shared_copy=False
        conv_reject = json.loads(
            convert_blueprint_mcp_scope(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                target_scope="embedded",
                agent_id="coder",
                keep_shared_copy=False,
            )
        )
        assert conv_reject["status"] == "error"
        assert "keep_shared_copy=False" in conv_reject["message"]

        # 4. Convert independent -> embedded with keep_shared_copy=True detaches & clones onto coder
        conv_clone = json.loads(
            convert_blueprint_mcp_scope(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                target_scope="embedded",
                agent_id="coder",
                keep_shared_copy=True,
            )
        )
        assert conv_clone["status"] == "success"
        assert conv_clone["kept_shared_copy"] is True
        assert "shared-api" in conv_clone["independent_mcp_servers"]
        assert "shared-api" not in conv_clone["agent_mcp_bindings"]["coder"]["shared"]
        assert "shared-api" in conv_clone["agent_mcp_bindings"]["coder"]["embedded"]
        assert "shared-api" in conv_clone["agent_mcp_bindings"]["planner"]["shared"]

        # 5. Convert embedded -> independent WITH collision disambiguates and places layout node near planner
        conv_promote_col = json.loads(
            convert_blueprint_mcp_scope(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                target_scope="independent",
                agent_id="planner",
            )
        )
        assert conv_promote_col["status"] == "success"
        assert conv_promote_col["promoted_id"] == "planner__shared-api"
        assert conv_promote_col["was_disambiguated"] is True
        assert "planner__shared-api" in conv_promote_col["independent_mcp_servers"]
        assert "planner__shared-api" in conv_promote_col["agent_mcp_bindings"]["planner"]["shared"]
        bp_after_promote = yaml_to_blueprint(conv_promote_col["yaml"])
        assert "mcp:planner__shared-api" in bp_after_promote.visual_layout.nodes
        pos = bp_after_promote.visual_layout.nodes["mcp:planner__shared-api"]
        assert pos.x == 120.0 + 260.0 and pos.y == 240.0 + 80.0

        # 6. Convert embedded -> independent WITHOUT collision keeps clean ID
        conv_promote_clean = json.loads(
            convert_blueprint_mcp_scope(
                blueprint_id=bp_id,
                mcp_id="orch-priv",
                target_scope="independent",
            )
        )
        assert conv_promote_clean["status"] == "success"
        assert conv_promote_clean["promoted_id"] == "orch-priv"
        assert conv_promote_clean["was_disambiguated"] is False

        # 7. Convert independent -> embedded with <=1 bound agent (keep_shared_copy=False) moves cleanly
        conv_move = json.loads(
            convert_blueprint_mcp_scope(
                blueprint_id=bp_id,
                mcp_id="orch-priv",
                target_scope="embedded",
                keep_shared_copy=False,
            )
        )
        assert conv_move["status"] == "success"
        assert conv_move["agent_id"] == "lead_orch"
        assert "orch-priv" not in conv_move["independent_mcp_servers"]
        assert "orch-priv" in conv_move["embedded_mcp_servers"]["lead_orch"]
        bp_after_move = yaml_to_blueprint(conv_move["yaml"])
        assert "mcp:orch-priv" not in bp_after_move.visual_layout.nodes

        # 8. remove_blueprint_mcp_server: auto ambiguity, detach_only rejection for embedded, detach_only for independent, and full delete
        # Add shared-api back onto coder's shared bindings so coder has BOTH independent & embedded 'shared-api'
        upsert_blueprint_mcp_server(
            blueprint_id=bp_id,
            mcp_id="shared-api",
            scope="independent",
            assigned_agents_json='["planner", "coder"]',
            config_json="{}",
        )
        rem_ambig = json.loads(
            remove_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                scope="auto",
                agent_id="coder",
            )
        )
        assert rem_ambig["status"] == "error"

        rem_emb_detach_err = json.loads(
            remove_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="orch-priv",
                scope="embedded",
                detach_only=True,
            )
        )
        assert rem_emb_detach_err["status"] == "error"

        rem_detach = json.loads(
            remove_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="shared-api",
                scope="auto",
                agent_id="coder",
                detach_only=True,
            )
        )
        assert rem_detach["status"] == "success"
        assert rem_detach["detached_only"] is True
        assert "shared-api" in rem_detach["independent_mcp_servers"]
        assert "shared-api" not in rem_detach["agent_mcp_bindings"]["coder"]["shared"]
        assert "shared-api" in rem_detach["agent_mcp_bindings"]["coder"]["embedded"]

        rem_emb_auto = json.loads(
            remove_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="orch-priv",
                scope="auto",
            )
        )
        assert rem_emb_auto["status"] == "success"
        assert rem_emb_auto["scope"] == "embedded"
        assert "lead_orch" not in rem_emb_auto["embedded_mcp_servers"]

        rem_indep_full = json.loads(
            remove_blueprint_mcp_server(
                blueprint_id=bp_id,
                mcp_id="planner__shared-api",
                scope="independent",
                detach_only=False,
            )
        )
        assert rem_indep_full["status"] == "success"
        assert "planner__shared-api" not in rem_indep_full["independent_mcp_servers"]
        assert "mcp:planner__shared-api" not in yaml_to_blueprint(rem_indep_full["yaml"]).visual_layout.nodes
    finally:
        delete_blueprint(bp_id)


def test_save_blueprint_yaml_and_json_spec_upsert_and_validation():
    """Verify save_blueprint (YAML & dict/JSON), overwrite=False, preserve_layout, previous_id rename,
    auto_layout excluding embedded MCPs, structured Pydantic errors, non-blocking warnings, and delete_blueprint."""
    bp_id = "test-save-bp-spec"
    renamed_id = "test-save-bp-renamed"
    try:
        # 1. Mutual exclusivity and empty errors
        both_err = json.loads(save_blueprint(blueprint_yaml="a: 1", blueprint_spec={"metadata": {"id": "x", "name": "X"}}))
        assert both_err["status"] == "error"
        empty_err = json.loads(save_blueprint())
        assert empty_err["status"] == "error"

        # 2. Structured Pydantic errors (duplicate subagent ID, subagent == orchestrator ID, duplicate MCP ID)
        dup_sa_err = json.loads(
            save_blueprint(
                blueprint_spec={
                    "metadata": {"id": bp_id, "name": "Invalid Dup"},
                    "orchestrator": {"id": "lead_orch"},
                    "subagents": [
                        {"id": "worker", "name": "W1", "system_prompt": "One"},
                        {"id": "worker", "name": "W2", "system_prompt": "Two"},
                    ],
                }
            )
        )
        assert dup_sa_err["status"] == "error"
        assert isinstance(dup_sa_err["errors"], list) and len(dup_sa_err["errors"]) >= 1

        orch_col_err = json.loads(
            save_blueprint(
                blueprint_spec={
                    "metadata": {"id": bp_id, "name": "Orch Collision"},
                    "orchestrator": {"id": "lead_orch"},
                    "subagents": [{"id": "lead_orch", "name": "Bad", "system_prompt": "Bad"}],
                }
            )
        )
        assert orch_col_err["status"] == "error"

        dup_mcp_err = json.loads(
            save_blueprint(
                blueprint_spec={
                    "metadata": {"id": bp_id, "name": "Dup MCP"},
                    "mcp_servers": [
                        {"id": "sqlite", "command": "uvx"},
                        {"id": "sqlite", "command": "python"},
                    ],
                }
            )
        )
        assert dup_mcp_err["status"] == "error"

        # 3. Create via blueprint_spec (dict) with embedded MCPs + non-blocking warnings
        spec = {
            "metadata": {"id": bp_id, "name": "Save Spec Blueprint", "version": "1.0.0"},
            "orchestrator": {
                "id": "lead_orch",
                "mcp_servers": ["shared-mcp", "missing-mcp"],
                "embedded_mcp_servers": [{"id": "priv-orch", "command": "python", "args": ["priv.py"]}],
            },
            "subagents": [
                {
                    "id": "analyst",
                    "name": "Analyst",
                    "role_id": "missing-role",
                    "role": "Analyzes inputs",
                    "system_prompt": "Analyze.",
                    "embedded_mcp_servers": [{"id": "priv-sa", "command": "python", "args": ["sa.py"]}],
                }
            ],
            "commands": [{"id": "run-check", "description": "Run", "prompt": "Check", "agent": "ghost_agent"}],
            "hooks": [{"id": "guard", "event": "Stop", "target_agent": "ghost_hook_agent", "action": "block"}],
            "mcp_servers": [{"id": "shared-mcp", "command": "npx", "args": ["-y", "shared"]}],
            "topology": {
                "entry_node": "missing_entry",
                "edges": [
                    {"id": "e_valid", "source": "lead_orch", "target": "analyst", "order": 1},
                    {"id": "e_dangling", "source": "ghost_src", "target": "analyst", "order": 2},
                ],
            },
        }
        create_res = json.loads(save_blueprint(blueprint_spec=spec))
        assert create_res["status"] == "success"
        assert create_res["action"] == "created"
        assert create_res["blueprint_id"] == bp_id
        assert len(create_res["warnings"]) >= 5
        created_bp = yaml_to_blueprint(create_res["yaml"])
        assert "lead_orch" in created_bp.visual_layout.nodes
        assert "analyst" in created_bp.visual_layout.nodes
        assert "shared-mcp" in created_bp.visual_layout.nodes or "mcp:shared-mcp" in created_bp.visual_layout.nodes
        assert "priv-orch" not in created_bp.visual_layout.nodes
        assert "mcp:priv-orch" not in created_bp.visual_layout.nodes
        assert "priv-sa" not in created_bp.visual_layout.nodes
        assert "mcp:priv-sa" not in created_bp.visual_layout.nodes

        # 4. overwrite=False blocks overwrite
        no_overwrite = json.loads(save_blueprint(blueprint_yaml=create_res["yaml"], overwrite=False))
        assert no_overwrite["status"] == "error"
        assert no_overwrite["code"] == "already_exists"

        # 5. Update via YAML with custom layout, then update again omitting visual_layout -> preserve_layout=True keeps coords
        created_bp.visual_layout.nodes["analyst"].x = 777.0
        created_bp.visual_layout.nodes["analyst"].y = 333.0
        _storage_save_blueprint(created_bp)

        yaml_no_layout = create_res["yaml"].split("visual_layout:")[0]
        upd_res = json.loads(save_blueprint(blueprint_yaml=yaml_no_layout, overwrite=True, preserve_layout=True))
        assert upd_res["status"] == "success"
        assert upd_res["action"] == "updated"
        upd_bp = yaml_to_blueprint(upd_res["yaml"])
        assert upd_bp.visual_layout.nodes["analyst"].x == 777.0
        assert upd_bp.visual_layout.nodes["analyst"].y == 333.0

        # 6. Rename via previous_id deletes old file
        renamed_yaml = upd_res["yaml"].replace(f"id: {bp_id}", f"id: {renamed_id}", 1)
        ren_res = json.loads(save_blueprint(blueprint_yaml=renamed_yaml, previous_id=bp_id))
        assert ren_res["status"] == "success"
        assert ren_res["blueprint_id"] == renamed_id
        assert _storage_get_blueprint(bp_id) is None
        assert _storage_get_blueprint(renamed_id) is not None

        # 7. delete_blueprint tool deletes renamed blueprint and errors when missing
        del_res = json.loads(delete_blueprint(renamed_id))
        assert del_res["status"] == "success"
        assert del_res["deleted"] is True
        del_missing = json.loads(delete_blueprint(renamed_id))
        assert del_missing["status"] == "error"
        assert del_missing["deleted"] is False
    finally:
        _storage_delete_blueprint(bp_id)
        _storage_delete_blueprint(renamed_id)


def test_update_blueprint_partial_patch_and_merge_lists_by_id():
    """Verify update_blueprint with patch_spec, patch_yaml, merge_lists_by_id=True/False, and stale layout pruning."""
    bp_id = "test-update-patch-bp"
    try:
        base_spec = {
            "metadata": {"id": bp_id, "name": "Patch Target", "description": "Initial desc"},
            "orchestrator": {
                "id": "root_orchestrator",
                "permissions": {"allow_shell": False, "allow_write": False, "allow_network": False},
                "budgets": {"max_turns": 30, "max_cost_usd": 2.0, "timeout_seconds": 600},
            },
            "subagents": [
                {"id": "planner", "name": "Planner", "role": "Plans", "system_prompt": "Plan.", "max_turns": 10},
                {"id": "coder", "name": "Coder", "role": "Codes", "system_prompt": "Code.", "max_turns": 20},
            ],
            "visual_layout": {
                "nodes": {
                    "root_orchestrator": {"x": 380.0, "y": 40.0},
                    "planner": {"x": 100.0, "y": 260.0},
                    "coder": {"x": 390.0, "y": 260.0},
                }
            },
        }
        assert json.loads(save_blueprint(blueprint_spec=base_spec))["status"] == "success"

        # 1. patch_spec deep-merges orchestrator permissions/budgets and metadata
        patch_1 = json.loads(
            update_blueprint(
                blueprint_id=bp_id,
                patch_spec={
                    "metadata": {"description": "Patched desc"},
                    "orchestrator": {
                        "permissions": {"allow_network": True},
                        "budgets": {"max_turns": 50},
                    },
                },
            )
        )
        assert patch_1["status"] == "success"
        assert patch_1["action"] == "updated"
        bp_1 = yaml_to_blueprint(patch_1["yaml"])
        assert bp_1.metadata.description == "Patched desc"
        assert bp_1.orchestrator.permissions.allow_network is True
        assert bp_1.orchestrator.permissions.allow_shell is False
        assert bp_1.orchestrator.budgets.max_turns == 50
        assert bp_1.orchestrator.budgets.max_cost_usd == 2.0

        # 2. patch_yaml with merge_lists_by_id=True updates coder & appends verifier while keeping planner
        patch_yaml_str = """
subagents:
  - id: coder
    max_turns: 35
  - id: verifier
    name: Verifier
    role: Verifies
    system_prompt: Verify.
"""
        patch_2 = json.loads(
            update_blueprint(
                blueprint_id=bp_id,
                patch_yaml=patch_yaml_str,
                merge_lists_by_id=True,
                auto_layout=True,
            )
        )
        assert patch_2["status"] == "success"
        assert patch_2["subagents"] == ["planner", "coder", "verifier"]
        bp_2 = yaml_to_blueprint(patch_2["yaml"])
        coder_sa = next(sa for sa in bp_2.subagents if sa.id == "coder")
        assert coder_sa.max_turns == 35
        assert coder_sa.system_prompt == "Code."
        assert "verifier" in bp_2.visual_layout.nodes

        # 3. Replace list (merge_lists_by_id=False) removes planner & verifier -> auto_layout prunes stale nodes
        patch_3 = json.loads(
            update_blueprint(
                blueprint_id=bp_id,
                patch_spec={
                    "subagents": [
                        {"id": "coder", "name": "Coder", "role": "Codes", "system_prompt": "Code only."}
                    ]
                },
                merge_lists_by_id=False,
                auto_layout=True,
            )
        )
        assert patch_3["status"] == "success"
        assert patch_3["subagents"] == ["coder"]
        bp_3 = yaml_to_blueprint(patch_3["yaml"])
        assert "planner" not in bp_3.visual_layout.nodes
        assert "verifier" not in bp_3.visual_layout.nodes
        assert "coder" in bp_3.visual_layout.nodes

        # 4. Error handling: missing blueprint & mutually exclusive patches
        assert json.loads(update_blueprint("does-not-exist-xyz", patch_spec={"metadata": {"name": "X"}}))["status"] == "error"
        assert json.loads(update_blueprint(bp_id, patch_spec={"a": 1}, patch_yaml="a: 1"))["status"] == "error"
    finally:
        _storage_delete_blueprint(bp_id)


def test_blueprint_and_task_path_traversal_blocked():
    """Verify path traversal and unsafe slug IDs are blocked across storage.py and all MCP tools."""
    from app.schemas.blueprint import AgentArchitecture, BlueprintMetadata
    from app.schemas.task import TaskSpec

    unsafe_ids = ["../escape", "..\\escape", "foo/bar", "foo\\bar", "C:evil", "bad.", "bad\x00id", "", "   "]
    non_empty_unsafe_ids = [uid for uid in unsafe_ids if uid != ""]

    for bad_id in unsafe_ids:
        assert _storage_get_blueprint(bad_id) is None
        assert _storage_delete_blueprint(bad_id) is False
        assert _storage_get_task(bad_id) is None
        assert _storage_delete_task(bad_id) is False

        with pytest.raises(ValueError):
            BlueprintMetadata(id=bad_id, name="Unsafe")
        with pytest.raises(ValueError):
            _storage_save_task(TaskSpec(id=bad_id, name="Unsafe Task", prompt="Do work."))

        assert json.loads(save_blueprint(blueprint_spec={"metadata": {"id": bad_id, "name": "Bad"}}))["status"] == "error"
        assert json.loads(update_blueprint(blueprint_id=bad_id, patch_spec={"metadata": {"name": "X"}}))["status"] == "error"
        assert json.loads(delete_blueprint(blueprint_id=bad_id))["status"] == "error"
        assert json.loads(inspect_blueprint(blueprint_id=bad_id))["status"] == "error"
        assert json.loads(upsert_blueprint_mcp_server(blueprint_id=bad_id, mcp_id="sqlite"))["status"] == "error"
        assert json.loads(convert_blueprint_mcp_scope(blueprint_id=bad_id, mcp_id="sqlite", target_scope="embedded"))["status"] == "error"
        assert json.loads(remove_blueprint_mcp_server(blueprint_id=bad_id, mcp_id="sqlite"))["status"] == "error"
        assert json.loads(compile_and_deploy_system(blueprint_id=bad_id))["status"] == "error"
        assert json.loads(create_benchmark_task(task_id=bad_id, name="Bad", description="Bad", prompt="Bad"))["status"] == "error"
        assert json.loads(run_benchmark_task(blueprint_id=bad_id, task_id="bugfix-auth-token"))["status"] == "error"
        assert json.loads(run_benchmark_task(blueprint_id="solo-generalist", task_id=bad_id))["status"] == "error"

    for non_empty_bad in non_empty_unsafe_ids:
        assert json.loads(save_blueprint(blueprint_spec={"metadata": {"id": "ok-id", "name": "Ok"}}, blueprint_id=non_empty_bad))["status"] == "error"
        assert json.loads(describe_and_build_system(description="Test", system_id=non_empty_bad))["status"] == "error"
        assert json.loads(
            validate_and_save_blueprint(
                blueprint_yaml="api_version: harnessforge/v1\nkind: AgentArchitecture\nmetadata:\n  id: ok\n  name: Ok\n",
                blueprint_id=non_empty_bad,
            )
        )["status"] == "error"


def test_describe_and_build_system_custom_scandal_investigation_persisted(tmp_path: Path):
    """Verify full custom multi-agent architecture authoring via describe_and_build_system (5 subagents,
    custom orchestrator/roles/commands/hooks, overlapping embedded MCPs, independent harnessforge MCP,
    persisted -> inspected -> compiled with deterministic MCP namespacing)."""
    bp_id = "test-scandal-investigation-mcp"
    try:
        orchestrator_cfg = {
            "id": "root_orchestrator",
            "name": "Lead Investigator",
            "role": "Root coordinator decomposing hypotheses and enforcing provenance.",
            "model": "default",
            "harness_models": {"antigravity": "gemini-4-argon-medium"},
            "system_prompt": "Coordinate the 5 investigation subagents with strict provenance.",
            "tools": ["read", "write", "edit", "grep", "glob", "bash", "subagent"],
            "mcp_servers": ["harnessforge"],
            "permissions": {"allow_shell": True, "allow_write": True, "allow_network": True},
            "budgets": {"max_turns": 50, "max_cost_usd": 3.5, "timeout_seconds": 600},
        }
        subagents_cfg = [
            {
                "id": "records_registry_agent",
                "name": "Public Records & Registry Specialist",
                "role_id": "registry-researcher",
                "role": "Queries corporate registries and procurement filings.",
                "model": "default",
                "system_prompt": "Retrieve corporate registry filings with exact IDs and quotes.",
                "tools": ["read", "write", "edit", "grep", "glob"],
                "permissions": {"allow_shell": False, "allow_write": True, "allow_network": True},
                "max_turns": 20,
            },
            {
                "id": "document_foia_agent",
                "name": "Document & FOIA Analyst",
                "role_id": "document-analyst",
                "role": "Extracts facts from local PDFs and court dockets.",
                "model": "default",
                "system_prompt": "Extract dates, amounts, and verbatim quotes from local FOIA docs.",
                "tools": ["read", "write", "edit", "grep", "glob", "bash"],
                "permissions": {"allow_shell": True, "allow_write": True, "allow_network": False},
                "max_turns": 20,
            },
            {
                "id": "web_osint_agent",
                "name": "Web & News OSINT Investigator",
                "role_id": "osint-investigator",
                "role": "Builds public timelines from news archives.",
                "model": "default",
                "system_prompt": "Trace press releases and news archives with URLs and timestamps.",
                "tools": ["read", "write", "edit", "grep", "glob"],
                "permissions": {"allow_shell": False, "allow_write": True, "allow_network": True},
                "max_turns": 20,
            },
            {
                "id": "entity_graph_agent",
                "name": "Entity Resolution & Network Analyst",
                "role_id": "entity-graph-analyst",
                "role": "Normalizes names, shell companies, and relationships.",
                "model": "reasoning",
                "system_prompt": "Normalize entities across evidence and label unverified leads.",
                "tools": ["read", "write", "edit", "grep", "glob", "bash"],
                "permissions": {"allow_shell": True, "allow_write": True, "allow_network": False},
                "max_turns": 20,
            },
            {
                "id": "fact_checker_critic",
                "name": "Adversarial Fact-Checker",
                "role_id": "fact-checking-critic",
                "role": "Audits claims against primary sources.",
                "model": "reasoning",
                "system_prompt": "Block uncited claims and output a PASS/FAIL audit report.",
                "tools": ["read", "grep", "glob"],
                "permissions": {"allow_shell": False, "allow_write": False, "allow_network": False},
                "max_turns": 15,
            },
        ]
        roles_cfg = [
            {"id": "registry-researcher", "name": "Registry Researcher", "description": "Queries corporate registries."},
            {"id": "document-analyst", "name": "Document Analyst", "description": "Analyzes FOIA PDFs and dockets."},
            {"id": "osint-investigator", "name": "OSINT Investigator", "description": "Reconstructs public timelines."},
            {"id": "entity-graph-analyst", "name": "Entity Graph Analyst", "description": "Normalizes entities and aliases."},
            {"id": "fact-checking-critic", "name": "Fact-Checking Critic", "description": "Audits provenance strictly read-only."},
        ]
        commands_cfg = [
            {"id": "intake-tip", "description": "Decompose tip", "prompt": "Decompose allegation.", "agent": "root_orchestrator"},
            {"id": "trace-entity", "description": "Trace entity", "prompt": "Trace entity.", "agent": "root_orchestrator"},
            {"id": "audit-claims", "description": "Audit claims", "prompt": "Audit draft claims.", "agent": "fact_checker_critic"},
            {"id": "export-dossier", "description": "Export dossier", "prompt": "Compile HITL dossier.", "agent": "root_orchestrator"},
        ]
        hooks_cfg = [
            {
                "id": "require_fact_checker_before_report",
                "event": "Stop",
                "matcher": ".*",
                "target_agent": "root_orchestrator",
                "action": "block",
                "message": "Require fact_checker_critic PASS before reporting.",
            }
        ]
        edges_cfg = [
            {"id": "e1", "source": "root_orchestrator", "target": "records_registry_agent", "order": 1, "required": False, "max_loops": 2},
            {"id": "e2", "source": "root_orchestrator", "target": "document_foia_agent", "order": 2, "required": False, "max_loops": 2},
            {"id": "e3", "source": "root_orchestrator", "target": "web_osint_agent", "order": 3, "required": False, "max_loops": 2},
            {"id": "e4", "source": "root_orchestrator", "target": "entity_graph_agent", "order": 4, "required": True, "max_loops": 2},
            {"id": "e5", "source": "root_orchestrator", "target": "fact_checker_critic", "order": 5, "required": True, "max_loops": 3},
            {"id": "e6", "source": "fact_checker_critic", "target": "root_orchestrator", "order": 6, "required": False, "max_loops": 3},
        ]
        indep_mcps = {
            "harnessforge": {
                "command": "python",
                "args": ["-m", "app.mcp.server"],
                "assigned_agents": ["root_orchestrator"],
            }
        }
        emb_mcps = {
            "records_registry_agent": {
                "playwright": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-playwright"]},
                "sqlite": {"command": "uvx", "args": ["mcp-server-sqlite", "--db-path", "database.db"]},
            },
            "document_foia_agent": {
                "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]},
            },
            "web_osint_agent": {
                "playwright": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-playwright"]},
            },
            "entity_graph_agent": {
                "sqlite": {"command": "uvx", "args": ["mcp-server-sqlite", "--db-path", "database.db"]},
                "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]},
            },
        }

        res = json.loads(
            describe_and_build_system(
                description="OSINT & public-records scandal investigation architecture.",
                target_harness="antigravity",
                topology_pattern="generator-verifier-loop",
                system_id=bp_id,
                system_name="Test Scandal Investigation",
                orchestrator_json=orchestrator_cfg,
                subagents_json=subagents_cfg,
                roles_json=roles_cfg,
                commands_json=commands_cfg,
                hooks_json=hooks_cfg,
                edges_json=edges_cfg,
                independent_mcp_servers_json=indep_mcps,
                embedded_mcp_servers_json=emb_mcps,
            )
        )
        assert res["status"] == "success"
        assert res["saved"] is True
        assert res["orchestrator_id"] == "root_orchestrator"
        assert res["subagents"] == [
            "records_registry_agent",
            "document_foia_agent",
            "web_osint_agent",
            "entity_graph_agent",
            "fact_checker_critic",
        ]
        assert len(res["roles"]) == 5
        assert res["commands"] == ["intake-tip", "trace-entity", "audit-claims", "export-dossier"]
        assert res["hooks"] == ["require_fact_checker_before_report"]
        assert res["independent_mcp_servers"] == ["harnessforge"]
        assert res["embedded_mcp_servers"] == {
            "records_registry_agent": ["playwright", "sqlite"],
            "document_foia_agent": ["filesystem"],
            "web_osint_agent": ["playwright"],
            "entity_graph_agent": ["sqlite", "filesystem"],
        }

        # Verify persisted via inspect_blueprint
        insp = json.loads(inspect_blueprint(bp_id))
        assert insp["status"] == "success"
        assert insp["blueprint"]["orchestrator"]["budgets"]["max_turns"] == 50
        assert insp["blueprint"]["orchestrator"]["permissions"]["allow_shell"] is True

        # Compile & deploy to tmp_path and verify namespaced MCPs + commands/hooks/roles in GEMINI.md
        deploy_res = json.loads(
            compile_and_deploy_system(
                blueprint_id=bp_id,
                harness="antigravity",
                target_workspace_dir=str(tmp_path),
            )
        )
        assert deploy_res["status"] == "success"
        mcp_cfg = json.loads(
            (tmp_path / ".agents" / "plugins" / bp_id / "mcp_config.json").read_text(encoding="utf-8")
        )["mcpServers"]
        assert set(mcp_cfg.keys()) == {
            "harnessforge",
            "records_registry_agent__playwright",
            "records_registry_agent__sqlite",
            "document_foia_agent__filesystem",
            "web_osint_agent__playwright",
            "entity_graph_agent__sqlite",
            "entity_graph_agent__filesystem",
        }
        gemini_md = (tmp_path / "GEMINI.md").read_text(encoding="utf-8")
        assert "/intake-tip" in gemini_md
        assert "require_fact_checker_before_report" in gemini_md
        assert "registry-researcher" in gemini_md
    finally:
        _storage_delete_blueprint(bp_id)


def test_describe_and_build_system_rejects_unmatched_mcp_agent_ids_and_supports_dry_run():
    """Verify unmatched agent IDs in embedded/independent MCP bindings return error instead of silent drops,
    save=False performs dry-run without writing to disk, and topology_pattern='solo' succeeds cleanly."""
    dry_id = "test-dry-run-solo"
    try:
        # 1. Unmatched agent ID in embedded_mcp_servers_json
        emb_err = json.loads(
            describe_and_build_system(
                description="General team.",
                system_id="test-unmatched-emb",
                embedded_mcp_servers_json={"ghost_agent": [{"id": "sqlite"}]},
            )
        )
        assert emb_err["status"] == "error"
        assert emb_err["unmatched_agent_ids"] == ["ghost_agent"]
        assert "available_agent_ids" in emb_err
        assert _storage_get_blueprint("test-unmatched-emb") is None

        # 2. Unmatched agent ID in independent_mcp_servers_json assigned_agents
        indep_err = json.loads(
            describe_and_build_system(
                description="General team.",
                system_id="test-unmatched-indep",
                independent_mcp_servers_json={
                    "sqlite": {"command": "uvx", "assigned_agents": ["nonexistent_subagent"]}
                },
            )
        )
        assert indep_err["status"] == "error"
        assert indep_err["unmatched_agent_ids"] == ["nonexistent_subagent"]
        assert "available_agent_ids" in indep_err
        assert _storage_get_blueprint("test-unmatched-indep") is None

        # 3. save=False dry-run with topology_pattern='solo' writes nothing to disk
        solo_res = json.loads(
            describe_and_build_system(
                description="Solo assistant system.",
                topology_pattern="solo",
                system_id=dry_id,
                save=False,
            )
        )
        assert solo_res["status"] == "success"
        assert solo_res["saved"] is False
        assert solo_res["action"] == "dry_run"
        assert solo_res["file_path"] is None
        assert solo_res["subagents"] == []
        assert _storage_get_blueprint(dry_id) is None
        solo_bp = yaml_to_blueprint(solo_res["yaml"])
        assert solo_bp.topology.edges == []
    finally:
        _storage_delete_blueprint("test-unmatched-emb")
        _storage_delete_blueprint("test-unmatched-indep")
        _storage_delete_blueprint(dry_id)


def test_compile_and_deploy_inline_and_external_docs_dir(tmp_path: Path):
    """Verify compile_and_deploy_system works with inline blueprint_yaml / blueprint_spec, injects
    external_docs_dir Section 7 into GEMINI.md / plugin rules / agents, and rejects invalid external_docs_dir."""
    docs_dir = tmp_path / "external_docs"
    (docs_dir / "nested").mkdir(parents=True)
    (docs_dir / ".harness-eval").mkdir(parents=True)
    (docs_dir / ".opencode").mkdir(parents=True)
    (docs_dir / "overview.md").write_text("# Overview\n", encoding="utf-8")
    (docs_dir / "nested" / "requirements.yaml").write_text("req: 1\n", encoding="utf-8")
    (docs_dir / ".harness-eval" / "ignored.json").write_text("{}", encoding="utf-8")
    (docs_dir / ".opencode" / "ignored.md").write_text("# Ignored\n", encoding="utf-8")
    (docs_dir / "binary.png").write_bytes(b"\x89PNG")

    inline_spec = {
        "metadata": {"id": "inline-deploy-test", "name": "Inline Deploy Test"},
        "orchestrator": {"id": "root_orchestrator", "name": "Lead"},
        "subagents": [
            {"id": "worker", "name": "Worker", "role": "Executes", "system_prompt": "Work on tasks."}
        ],
    }

    # 1. Inline blueprint_spec + valid external_docs_dir
    ws_spec = tmp_path / "ws_spec"
    res_spec = json.loads(
        compile_and_deploy_system(
            harness="antigravity",
            target_workspace_dir=str(ws_spec),
            external_docs_dir=str(docs_dir),
            blueprint_spec=inline_spec,
        )
    )
    assert res_spec["status"] == "success"
    assert res_spec["blueprint_id"] == "inline-deploy-test"
    assert res_spec["discovered_docs"] == ["nested/requirements.yaml", "overview.md"]

    gemini_text = (ws_spec / "GEMINI.md").read_text(encoding="utf-8")
    rules_text = (ws_spec / ".agents" / "plugins" / "inline-deploy-test" / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    worker_text = (ws_spec / ".agents" / "plugins" / "inline-deploy-test" / "agents" / "worker.md").read_text(encoding="utf-8")
    for doc_text in (gemini_text, rules_text, worker_text):
        assert "## 7. External Reference Documentation Directory" in doc_text
        assert "overview.md" in doc_text
        assert "nested/requirements.yaml" in doc_text
        assert "ignored" not in doc_text

    # 2. Inline blueprint_yaml without blueprint_id
    inline_yaml = """api_version: harnessforge/v1
kind: AgentArchitecture
metadata:
  id: inline-yaml-deploy
  name: Inline YAML Deploy
orchestrator:
  id: root_orchestrator
subagents:
  - id: reviewer
    name: Reviewer
    role: Reviews
    system_prompt: Review.
"""
    ws_yaml = tmp_path / "ws_yaml"
    res_yaml = json.loads(
        compile_and_deploy_system(
            harness="claude_code",
            target_workspace_dir=str(ws_yaml),
            blueprint_yaml=inline_yaml,
        )
    )
    assert res_yaml["status"] == "success"
    assert res_yaml["blueprint_id"] == "inline-yaml-deploy"
    assert (ws_yaml / "CLAUDE.md").exists()
    assert (ws_yaml / ".claude" / "agents" / "reviewer.md").exists()

    # 3. Invalid external_docs_dir returns error cleanly
    bad_docs_res = json.loads(
        compile_and_deploy_system(
            harness="antigravity",
            target_workspace_dir=str(tmp_path / "ws_bad"),
            external_docs_dir=str(tmp_path / "nonexistent_docs_dir_123"),
            blueprint_spec=inline_spec,
        )
    )
    assert bad_docs_res["status"] == "error"
    assert "external_docs_dir" in bad_docs_res["message"]


def test_mcp_server_v2_registration_and_tool_dispatch(monkeypatch: pytest.MonkeyPatch):
    """Verify mcp>=2.0.0 MCPServer instance, 20 registered tools, CallToolResult dispatch, and CLI start options."""
    # a. Server instance is mcp>=2.0.0 MCPServer
    assert isinstance(mcp_server, MCPServer)

    # b. All 21 tools are registered with valid schema metadata
    tools = asyncio.run(mcp_server.list_tools())
    assert len(tools) == 21
    assert any(t.name == "import_skill_directory" for t in tools)
    for tool in tools:
        assert isinstance(tool.name, str) and tool.name.strip()
        assert isinstance(tool.description, str) and tool.description.strip()
        assert isinstance(tool.input_schema, dict)
        assert tool.input_schema.get("type") == "object"

    # c. Calling list_mcp_catalog via MCPServer.call_tool returns CallToolResult with JSON text & structured_content
    result = asyncio.run(mcp_server.call_tool("list_mcp_catalog", {}))
    assert isinstance(result, CallToolResult)
    assert result.is_error is False
    text_blocks = [block for block in result.content if isinstance(block, TextContent) and block.text]
    assert len(text_blocks) >= 1
    payload = json.loads(text_blocks[0].text)
    assert isinstance(payload["count"], int) and payload["count"] > 0
    assert isinstance(payload["mcp_servers"], list) and len(payload["mcp_servers"]) == payload["count"]
    assert result.structured_content is not None
    assert "result" in result.structured_content
    assert json.loads(result.structured_content["result"]) == payload

    # d. CLI `mcp start` dispatches stdio (without port) and sse (with port)
    calls: list[tuple[tuple, dict]] = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(mcp_server, "run", fake_run)
    runner = CliRunner()

    stdio_res = runner.invoke(cli_app, ["mcp", "start"])
    assert stdio_res.exit_code == 0, stdio_res.output
    assert calls[0] == ((), {"transport": "stdio"})
    assert "port" not in calls[0][1]

    sse_res = runner.invoke(cli_app, ["mcp", "start", "--transport", "sse", "--port", "8766"])
    assert sse_res.exit_code == 0, sse_res.output
    assert calls[1] == ((), {"transport": "sse", "port": 8766})
    assert len(calls) == 2


