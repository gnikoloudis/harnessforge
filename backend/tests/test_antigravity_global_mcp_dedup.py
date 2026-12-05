"""Tests for Antigravity global MCP detection, preset updates, deduplication, and stale file cleanup."""

from __future__ import annotations

import json
from pathlib import Path
from fastapi.testclient import TestClient
import pytest

import app.mcp.catalog as mcp_catalog
from app.compilers import compile_architecture, deploy_compiled_files
from app.db.database import init_db
from app.db.storage import get_blueprint
from app.main import app
from app.mcp.catalog import (
    MCP_PRESETS,
    detect_antigravity_global_mcp_servers_with_sources,
    detect_host_mcp_servers,
    get_antigravity_global_mcp_sources,
)
from app.mcp.server import compile_and_deploy_system
from app.schemas.blueprint import (
    AgentArchitecture,
    BlueprintMetadata,
    MCPServerSpec,
    OrchestratorSpec,
    SubagentSpec,
)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def test_mcp_presets_and_memory_augmented_blueprint_updated():
    """Verify updated code-graph and playwright presets and memory-augmented-sdlc-react-python.yaml."""
    cg = MCP_PRESETS["code-graph"]
    assert cg.command == "npx"
    assert cg.args == ["-y", "@sdsrs/code-graph@latest", "serve"]
    assert cg.env == {
        "MCP_MODE": "stdio",
        "LOG_LEVEL": "error",
        "DISABLE_CONSOLE_OUTPUT": "true",
    }

    pw = MCP_PRESETS["playwright"]
    assert pw.command == "npx"
    assert pw.args == ["-y", "@playwright/mcp@latest", "--headless"]
    assert pw.env == {}

    found = get_blueprint("memory-augmented-sdlc-react-python")
    assert found is not None
    bp, _, _ = found
    bp_cg = next(srv for srv in bp.mcp_servers if srv.id == "code-graph")
    assert bp_cg.command == "npx"
    assert bp_cg.args == ["-y", "@sdsrs/code-graph@latest", "serve"]
    assert bp_cg.env == {
        "MCP_MODE": "stdio",
        "LOG_LEVEL": "error",
        "DISABLE_CONSOLE_OUTPUT": "true",
    }


def test_detect_antigravity_global_mcp_servers_and_plugins_precedence(tmp_path: Path):
    """Verify ~/.gemini/config/mcp_config.json + enabled/disabled plugins and precedence."""
    gemini_dir = tmp_path / "gemini-config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {
                    "command": "npx",
                    "args": ["-y", "@sdsrs/code-graph@latest", "serve"],
                    "env": {"MCP_MODE": "stdio"},
                },
                "stitch": {
                    "command": "stitch-mcp",
                    "args": [],
                },
            }
        },
    )

    # Enabled by default (no disabled flag); includes duplicate code-graph which global must override
    _write_json(
        gemini_dir / "plugins" / "enabled-default" / "plugin.json",
        {"name": "enabled-default"},
    )
    _write_json(
        gemini_dir / "plugins" / "enabled-default" / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {"command": "plugin-should-lose"},
                "plugin_tool": {"command": "uvx", "args": ["plugin-tool"]},
            }
        },
    )

    # Disabled in plugin.json
    _write_json(
        gemini_dir / "plugins" / "disabled-manifest" / "plugin.json",
        {"name": "disabled-manifest", "disabled": True},
    )
    _write_json(
        gemini_dir / "plugins" / "disabled-manifest" / "mcp_config.json",
        {"mcpServers": {"hidden_by_manifest": {"command": "npx"}}},
    )

    # Enabled in plugin.json, overridden to false in config.json
    _write_json(
        gemini_dir / "plugins" / "overridden-off" / "plugin.json",
        {"name": "overridden-off", "disabled": False},
    )
    _write_json(
        gemini_dir / "plugins" / "overridden-off" / ".mcp.json",
        {"mcpServers": {"turned_off_in_config": {"command": "npx"}}},
    )

    # Disabled in plugin.json, overridden to true in config.json, uses .mcp.json fallback
    _write_json(
        gemini_dir / "plugins" / "overridden-on" / "plugin.json",
        {"name": "overridden-on", "disabled": True},
    )
    _write_json(
        gemini_dir / "plugins" / "overridden-on" / ".mcp.json",
        {"mcpServers": {"turned_on_in_config": {"command": "npx", "args": ["fallback"]}}},
    )

    _write_json(
        gemini_dir / "config.json",
        {
            "plugins": {
                "overridden-off": {"enabled": False},
                "overridden-on": {"enabled": True},
            }
        },
    )

    entries = detect_antigravity_global_mcp_servers_with_sources(gemini_dir)
    by_id = {spec.id: (spec, src) for spec, src in entries}

    assert set(by_id.keys()) == {"code-graph", "stitch", "plugin_tool", "turned_on_in_config"}
    assert by_id["code-graph"][0].command == "npx"
    assert by_id["code-graph"][1] == "~/.gemini/config/mcp_config.json"
    assert by_id["stitch"][1] == "~/.gemini/config/mcp_config.json"
    assert by_id["plugin_tool"][1] == "~/.gemini/config/plugins/enabled-default/mcp_config.json"
    assert by_id["turned_on_in_config"][1] == "~/.gemini/config/plugins/overridden-on/.mcp.json"

    sources_map = get_antigravity_global_mcp_sources(gemini_dir)
    assert sources_map == {
        "code-graph": "~/.gemini/config/mcp_config.json",
        "stitch": "~/.gemini/config/mcp_config.json",
        "plugin_tool": "~/.gemini/config/plugins/enabled-default/mcp_config.json",
        "turned_on_in_config": "~/.gemini/config/plugins/overridden-on/.mcp.json",
    }


def test_detect_host_mcp_servers_workspace_precedence_and_no_other_global_scans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Workspace MCP configs override global Antigravity config; VS Code/Claude/OpenCode globals are ignored."""
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    gemini_dir = fake_home / ".gemini" / "config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {"command": "global-cmd", "args": ["global"]},
                "global_only": {"command": "global-only-cmd"},
            }
        },
    )
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: gemini_dir)

    # Decoy global files from other harnesses/IDEs that MUST NOT be scanned
    _write_json(fake_home / ".claude.json", {"mcpServers": {"claude_global": {"command": "x"}}})
    _write_json(fake_home / ".claude" / "settings.json", {"mcpServers": {"claude_settings": {"command": "x"}}})
    _write_json(fake_home / ".config" / "opencode" / "opencode.json", {"mcp": {"opencode_global": {"command": ["x"]}}})
    _write_json(fake_home / "AppData" / "Roaming" / "Code" / "User" / "mcp.json", {"mcpServers": {"vscode_global": {"command": "x"}}})

    ws = tmp_path / "workspace"
    _write_json(
        ws / "mcp.json",
        {"mcpServers": {"code-graph": {"command": "ws-cmd", "args": ["local"]}}},
    )

    detected = {srv.id: srv for srv in detect_host_mcp_servers(ws)}
    assert "code-graph" in detected
    assert detected["code-graph"].command == "ws-cmd"
    assert "global_only" in detected
    assert "claude_global" not in detected
    assert "claude_settings" not in detected
    assert "opencode_global" not in detected
    assert "vscode_global" not in detected


def test_antigravity_compile_skips_shared_and_embedded_global_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Shared and embedded global MCP duplicates are omitted from mcp_config.json when skip_global_mcp_duplicates=True."""
    gemini_dir = tmp_path / "gemini-config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {"command": "npx", "args": ["-y", "@sdsrs/code-graph@latest", "serve"]},
                "playwright": {"command": "npx", "args": ["-y", "@playwright/mcp@latest", "--headless"]},
            }
        },
    )
    _write_json(
        gemini_dir / "plugins" / "stitch-ext" / "mcp_config.json",
        {"mcpServers": {"stitch": {"command": "stitch-mcp"}}},
    )
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: gemini_dir)

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="dedup-test-arch", name="Dedup Test Arch"),
        orchestrator=OrchestratorSpec(
            id="root_orchestrator",
            mcp_servers=["memory-kg"],
        ),
        subagents=[
            SubagentSpec(
                id="qa",
                name="QA",
                role="QA verifier",
                system_prompt="Verify code and UI.",
                mcp_servers=["code-graph", "memory-kg"],
                embedded_mcp_servers=[
                    MCPServerSpec(id="playwright", command="npx", args=["-y", "@playwright/mcp@latest", "--headless"])
                ],
            ),
            SubagentSpec(
                id="designer",
                name="Designer",
                role="UI designer",
                system_prompt="Design screens.",
                embedded_mcp_servers=[
                    MCPServerSpec(id="stitch", command="stitch-mcp"),
                    MCPServerSpec(id="playwright", command="npx", args=["-y", "@playwright/mcp@latest"]),
                ],
            ),
        ],
        mcp_servers=[
            MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"]),
            MCPServerSpec(id="memory-kg", command="npx", args=["-y", "@modelcontextprotocol/server-memory"]),
        ],
    )

    comp_skip = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=True)
    files_skip = {f.relative_path: f.content for f in comp_skip.files}
    mcp_rel = ".agents/plugins/dedup-test-arch/mcp_config.json"
    assert mcp_rel in files_skip
    emitted_servers = json.loads(files_skip[mcp_rel])["mcpServers"]
    assert list(emitted_servers.keys()) == ["memory-kg"]

    # Compiled IDs for shared + embedded (both matching raw_id 'playwright' and 'stitch') were skipped
    assert set(comp_skip.skipped_global_mcps) == {
        "code-graph",
        "qa__playwright",
        "stitch",
        "designer__playwright",
    }
    assert any(
        "Reused global Antigravity MCP server(s)" in note
        and "~/.gemini/config/mcp_config.json" in note
        and "~/.gemini/config/plugins/stitch-ext/mcp_config.json" in note
        for note in comp_skip.notes
    )

    # GEMINI.md, rules/AGENTS.md, and agent markdowns retain full MCP assignments
    assert "`code-graph`" in files_skip["GEMINI.md"]
    assert "`qa__playwright`" in files_skip["GEMINI.md"]
    assert "`stitch`" in files_skip[".agents/plugins/dedup-test-arch/rules/AGENTS.md"]
    assert "enable_mcp_tools: true" in files_skip[".agents/plugins/dedup-test-arch/agents/qa.md"]
    assert "`code-graph` (shared)" in files_skip[".agents/plugins/dedup-test-arch/agents/qa.md"]
    assert "`qa__playwright` (embedded" in files_skip[".agents/plugins/dedup-test-arch/agents/qa.md"]
    assert "`stitch` (embedded)" in files_skip[".agents/plugins/dedup-test-arch/agents/designer.md"]

    # Opt-out emits all MCP servers into plugin mcp_config.json
    comp_keep = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    files_keep = {f.relative_path: f.content for f in comp_keep.files}
    emitted_keep = json.loads(files_keep[mcp_rel])["mcpServers"]
    assert comp_keep.skipped_global_mcps == []
    assert set(emitted_keep.keys()) == {
        "code-graph",
        "memory-kg",
        "qa__playwright",
        "stitch",
        "designer__playwright",
    }


def test_antigravity_compile_omits_mcp_config_and_deploy_cleans_stale_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Omitting all MCPs skips generating mcp_config.json and deploy_compiled_files unlinks stale one."""
    gemini_dir = tmp_path / "gemini-config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {"mcpServers": {"code-graph": {"command": "npx", "args": ["-y", "@sdsrs/code-graph@latest", "serve"]}}},
    )
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: gemini_dir)

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="all-global-arch", name="All Global Arch"),
        orchestrator=OrchestratorSpec(id="root_orchestrator", mcp_servers=["code-graph"]),
        mcp_servers=[
            MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"])
        ],
    )

    ws = tmp_path / "workspace"
    comp_with_file = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    deploy_compiled_files(comp_with_file, ws)
    stale_mcp_file = ws / ".agents" / "plugins" / "all-global-arch" / "mcp_config.json"
    assert stale_mcp_file.is_file()

    comp_omitted = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=True)
    assert comp_omitted.skipped_global_mcps == ["code-graph"]
    assert ".agents/plugins/all-global-arch/mcp_config.json" not in {
        f.relative_path for f in comp_omitted.files
    }

    deploy_compiled_files(comp_omitted, ws)
    assert not stale_mcp_file.exists()


def test_api_endpoints_and_mcp_tool_honor_skip_global_mcp_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """FastAPI compile/export endpoints and MCP compile_and_deploy_system honor skip_global_mcp_duplicates."""
    gemini_dir = tmp_path / "gemini-config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {"command": "npx", "args": ["-y", "@sdsrs/code-graph@latest", "serve"]},
                "stitch": {"command": "stitch-mcp"},
            }
        },
    )
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: gemini_dir)

    init_db()
    with TestClient(app) as client:
        # 1. GET /{id}/compile/{harness} default (True)
        resp_default = client.get("/api/blueprints/mcp-antigravity-fullstack-studio/compile/antigravity")
        assert resp_default.status_code == 200
        data_default = resp_default.json()
        assert set(data_default["skipped_global_mcps"]) == {"code-graph", "stitch"}
        mcp_file_default = next(
            f for f in data_default["files"]
            if f["relative_path"] == ".agents/plugins/mcp-antigravity-fullstack-studio/mcp_config.json"
        )
        assert list(json.loads(mcp_file_default["content"])["mcpServers"].keys()) == ["postgres"]

        # 2. GET /{id}/compile/{harness}?skip_global_mcp_duplicates=false
        resp_opt_out = client.get(
            "/api/blueprints/mcp-antigravity-fullstack-studio/compile/antigravity?skip_global_mcp_duplicates=false"
        )
        assert resp_opt_out.status_code == 200
        data_opt_out = resp_opt_out.json()
        assert data_opt_out["skipped_global_mcps"] == []
        mcp_file_opt_out = next(
            f for f in data_opt_out["files"]
            if f["relative_path"] == ".agents/plugins/mcp-antigravity-fullstack-studio/mcp_config.json"
        )
        assert set(json.loads(mcp_file_opt_out["content"])["mcpServers"].keys()) == {
            "code-graph",
            "stitch",
            "postgres",
        }

        # 3. POST /compile-preview
        bp_resp = client.get("/api/blueprints/mcp-antigravity-fullstack-studio")
        assert bp_resp.status_code == 200
        bp_json = bp_resp.json()["blueprint"]

        prev_skip = client.post(
            "/api/blueprints/compile-preview",
            json={"blueprint": bp_json, "harness": "antigravity", "skip_global_mcp_duplicates": True},
        )
        assert prev_skip.status_code == 200
        assert set(prev_skip.json()["skipped_global_mcps"]) == {"code-graph", "stitch"}

        prev_keep = client.post(
            "/api/blueprints/compile-preview",
            json={"blueprint": bp_json, "harness": "antigravity", "skip_global_mcp_duplicates": False},
        )
        assert prev_keep.status_code == 200
        assert prev_keep.json()["skipped_global_mcps"] == []

        # 4. POST /{id}/export
        export_dir = tmp_path / "exported-ws"
        exp_resp = client.post(
            "/api/blueprints/mcp-antigravity-fullstack-studio/export",
            json={
                "harness": "antigravity",
                "target_directory": str(export_dir),
                "skip_global_mcp_duplicates": True,
            },
        )
        assert exp_resp.status_code == 200
        exp_data = exp_resp.json()
        assert set(exp_data["skipped_global_mcps"]) == {"code-graph", "stitch"}
        assert any("Reused global Antigravity MCP server(s)" in n for n in exp_data["notes"])
        exported_mcp = json.loads(
            (export_dir / ".agents" / "plugins" / "mcp-antigravity-fullstack-studio" / "mcp_config.json").read_text(
                encoding="utf-8"
            )
        )
        assert list(exported_mcp["mcpServers"].keys()) == ["postgres"]

    # 5. MCP tool compile_and_deploy_system
    mcp_ws = tmp_path / "mcp-ws"
    mcp_res = json.loads(
        compile_and_deploy_system(
            blueprint_id="mcp-antigravity-fullstack-studio",
            harness="antigravity",
            target_workspace_dir=str(mcp_ws),
            skip_global_mcp_duplicates=True,
        )
    )
    assert mcp_res["status"] == "success"
    assert set(mcp_res["skipped_global_mcps"]) == {"code-graph", "stitch"}
    assert any("Reused global Antigravity MCP server(s)" in n for n in mcp_res["compilation_notes"])
