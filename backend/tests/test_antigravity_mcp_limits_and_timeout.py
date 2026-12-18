"""Tests for Antigravity 64-char qualified MCP tool-name guard and first-class MCP timeout support."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
import yaml

import app.mcp.catalog as mcp_catalog
from app.compilers import compile_architecture
from app.compilers.antigravity import (
    ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN,
    ANTIGRAVITY_RECOMMENDED_MIN_TOOL_BUDGET,
    check_antigravity_mcp_tool_name_limits,
)
from app.db.storage import blueprint_to_yaml, yaml_to_blueprint
from app.importers.directory_importer import (
    _normalize_mcp_entry_from_dict,
    import_architecture_from_directory,
)
from app.mcp.catalog import (
    MCP_PRESETS,
    _parse_mcp_servers_from_file,
    get_mcp_presets,
    resolve_mcp_spec,
)
from app.mcp.server import (
    _MCP_CONFIG_KEYS,
    _normalize_mcp_override_dict,
    _resolve_mcp_entry,
    list_mcp_catalog,
    mcp_server,
)
from app.schemas.blueprint import (
    AgentArchitecture,
    BlueprintMetadata,
    MCPServerSpec,
    MemoryStoreSpec,
    OrchestratorSpec,
    SubagentSpec,
    parse_optional_mcp_timeout,
)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# 1. Known-server 64-char warnings
def test_known_mcp_servers_warn_when_exceeding_antigravity_64_char_limit():
    """Known MCP servers whose longest tool exceeds 64 chars with `mcp_<plugin>_<srv>_` emit actionable warnings."""
    plugin_id = "memory-augmented-sdlc-react-python"  # 34 chars
    specs = [
        MCPServerSpec(id="harnessforge", command="python", args=["-m", "app.mcp.server"]),
        MCPServerSpec(id="playwright", command="npx", args=["-y", "@playwright/mcp@latest", "--headless"]),
        MCPServerSpec(id="memory-kg", command="npx", args=["-y", "@modelcontextprotocol/server-memory"]),
        MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"]),
        MCPServerSpec(id="memory-obsidian-vault", command="npx", args=["-y", "@bitbonsai/mcpvault@latest"]),
        # Custom server ID matched via command/args marker
        MCPServerSpec(id="custom-hf-alias", command="python", args=["-m", "app.mcp.server"]),
    ]

    warnings = check_antigravity_mcp_tool_name_limits(plugin_id, specs)
    assert len(warnings) == 6

    expected_tools = {
        "harnessforge": "evaluate_workspace_deliverables",
        "playwright": "browser_console_messages",
        "memory-kg": "delete_observations",
        "code-graph": "semantic_code_search",
        "memory-obsidian-vault": "list_directory_contents",
        "custom-hf-alias": "evaluate_workspace_deliverables",
    }
    for srv in specs:
        matching = [w for w in warnings if f"`{srv.id}`" in w]
        assert len(matching) == 1
        msg = matching[0]
        prefix = f"mcp_{plugin_id}_{srv.id}_"
        longest_tool = expected_tools[srv.id]
        assert msg.startswith("Warning:")
        assert prefix in msg
        assert str(len(prefix)) in msg
        assert longest_tool in msg
        assert str(len(prefix) + len(longest_tool)) in msg
        assert "~/.gemini/config/mcp_config.json" in msg

    # Compile does NOT mutate/rename blueprint ID or MCP server IDs
    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id=plugin_id, name="Long Plugin"),
        orchestrator=OrchestratorSpec(id="root", mcp_servers=["harnessforge"]),
        mcp_servers=[specs[0]],
    )
    comp = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    assert comp.architecture_id == plugin_id
    mcp_file = next(
        f for f in comp.files if f.relative_path == f".agents/plugins/{plugin_id}/mcp_config.json"
    )
    assert list(json.loads(mcp_file.content)["mcpServers"].keys()) == ["harnessforge"]
    assert any("evaluate_workspace_deliverables" in n for n in comp.notes)


# 2. Zero false positives for `tom` or short plugin ID `mem-sdlc`
def test_zero_false_positives_for_tom_and_short_plugin_id():
    """`tom` under 34-char plugin ID (43 + 18 = 61 <= 64) and all known servers under `mem-sdlc` produce 0 warnings."""
    assert check_antigravity_mcp_tool_name_limits("memory-augmented-sdlc-react-python", []) == []

    tom_spec = MCPServerSpec(
        id="tom",
        command="python",
        args=["-m", "app.mcp.memory_mcp_server"],
    )
    assert (
        check_antigravity_mcp_tool_name_limits("memory-augmented-sdlc-react-python", [tom_spec])
        == []
    )

    short_plugin = "mem-sdlc"
    short_specs = [
        MCPServerSpec(id="harnessforge", command="python", args=["-m", "app.mcp.server"]),
        tom_spec,
        MCPServerSpec(id="playwright", command="npx", args=["-y", "@playwright/mcp@latest"]),
        MCPServerSpec(id="memory-kg", command="npx", args=["-y", "@modelcontextprotocol/server-memory"]),
        MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"]),
        MCPServerSpec(id="memory-obsidian-vault", command="npx", args=["-y", "@bitbonsai/mcpvault@latest"]),
        MCPServerSpec(id="custom", command="python", args=["-m", "my_custom_server"]),
    ]
    assert check_antigravity_mcp_tool_name_limits(short_plugin, short_specs) == []


# 3. Unknown server `< 24` remaining budget warning & exact boundary checks
def test_unknown_server_remaining_budget_threshold_and_no_tom_substring_collision():
    """Unknown/custom servers warn iff remaining budget < 24 chars, without matching 'tom' inside 'custom'."""
    # Exact boundary: prefix_len = 40 -> remaining = 24 (OK); prefix_len = 41 -> remaining = 23 (WARN)
    # "mcp_" (4) + plugin_id (27) + "_" (1) + "custom" (6) + "_" (1) = 39; use 28-char plugin -> 40 chars
    ok_plugin = "a" * 28  # len("mcp_" + 28 + "_custom_") == 40 -> remaining == 24
    warn_plugin = "a" * 29  # len("mcp_" + 29 + "_custom_") == 41 -> remaining == 23

    # Intentionally named "custom" (contains substring "tom") to verify no false match to tom's 18-char tool
    custom_srv = MCPServerSpec(id="custom", command="python", args=["-m", "my_custom_mcp"])

    assert check_antigravity_mcp_tool_name_limits(ok_plugin, [custom_srv]) == []

    warnings = check_antigravity_mcp_tool_name_limits(warn_plugin, [custom_srv])
    assert len(warnings) == 1
    msg = warnings[0]
    assert msg.startswith("Warning:")
    assert f"mcp_{warn_plugin}_custom_" in msg
    assert "41 chars" in msg
    assert "23 chars remaining out of 64" in msg
    assert f"recommended minimum: {ANTIGRAVITY_RECOMMENDED_MIN_TOOL_BUDGET}" in msg
    assert "~/.gemini/config/mcp_config.json" in msg

    # Extreme prefix >= 64 clamps remaining display to 0
    huge_srv = MCPServerSpec(id="very-long-custom-mcp-server-identifier", command="npx")
    huge_warnings = check_antigravity_mcp_tool_name_limits("memory-augmented-sdlc-react-python", [huge_srv])
    assert len(huge_warnings) == 1
    assert "0 chars remaining" in huge_warnings[0]


# 4. Invalid char `.` warning
def test_invalid_character_dot_in_plugin_or_server_id_warns():
    """Blueprint or MCP server IDs containing '.' fail Antigravity's ^[a-zA-Z0-9_-]+$ check."""
    srv = MCPServerSpec(id="local-mcp", command="npx")
    warnings = check_antigravity_mcp_tool_name_limits("my.team.arch", [srv])
    assert len(warnings) == 1
    assert warnings[0].startswith("Warning:")
    assert "mcp_my.team.arch_local-mcp" in warnings[0]
    assert "[a-zA-Z0-9_-]" in warnings[0]

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="short.arch", name="Dot Arch"),
        orchestrator=OrchestratorSpec(id="root", mcp_servers=["srv.one"]),
        mcp_servers=[MCPServerSpec(id="srv.one", command="npx")],
    )
    comp = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    assert any("mcp_short.arch_srv.one" in n and "[a-zA-Z0-9_-]" in n for n in comp.notes)


# 5. Skipped global duplicates do not warn
def test_skipped_global_mcp_duplicates_do_not_trigger_limit_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """MCP servers deduplicated via global Antigravity config are skipped before tool-name limit checks."""
    gemini_dir = tmp_path / "gemini-config"
    _write_json(
        gemini_dir / "mcp_config.json",
        {
            "mcpServers": {
                "code-graph": {"command": "npx", "args": ["-y", "@sdsrs/code-graph@latest", "serve"]},
                "harnessforge": {"command": "python", "args": ["-m", "app.mcp.server"]},
            }
        },
    )
    monkeypatch.setattr(mcp_catalog, "_default_gemini_config_dir", lambda: gemini_dir)

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="memory-augmented-sdlc-react-python", name="Dedup Limit Test"),
        orchestrator=OrchestratorSpec(id="root", mcp_servers=["code-graph", "harnessforge", "tom"]),
        mcp_servers=[
            MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"]),
            MCPServerSpec(id="harnessforge", command="python", args=["-m", "app.mcp.server"]),
            MCPServerSpec(id="tom", command="python", args=["-m", "app.mcp.memory_mcp_server"]),
        ],
    )

    comp_skip = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=True)
    assert set(comp_skip.skipped_global_mcps) == {"code-graph", "harnessforge"}
    # Only `tom` remains, and `tom` fits within 64 chars (61 <= 64) -> zero limit warnings!
    assert not any(
        w in n
        for n in comp_skip.notes
        for w in ("evaluate_workspace_deliverables", "semantic_code_search", "Antigravity/Gemini")
    )
    assert not any(n.startswith("Warning:") for n in comp_skip.notes)

    # When ALL servers are global duplicates, specs_to_emit is empty and no warnings are emitted
    bp_all_global = AgentArchitecture(
        metadata=BlueprintMetadata(id="memory-augmented-sdlc-react-python", name="All Global"),
        orchestrator=OrchestratorSpec(id="root", mcp_servers=["code-graph"]),
        mcp_servers=[
            MCPServerSpec(id="code-graph", command="npx", args=["-y", "@sdsrs/code-graph@latest", "serve"])
        ],
    )
    comp_empty = compile_architecture(bp_all_global, harness="antigravity", skip_global_mcp_duplicates=True)
    assert comp_empty.skipped_global_mcps == ["code-graph"]
    assert not any(n.startswith("Warning:") for n in comp_empty.notes)

    # Opt-out DOES emit and DOES warn on the long servers
    comp_keep = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    assert any("evaluate_workspace_deliverables" in n for n in comp_keep.notes)
    assert any("semantic_code_search" in n for n in comp_keep.notes)


# 6. Misplaced `env.timeout` warning
def test_misplaced_env_timeout_emits_warning_when_top_level_timeout_is_none():
    """Putting `timeout`/`TIMEOUT` inside `env` when top-level `timeout` is None emits a clear migration warning."""
    srv_lower = MCPServerSpec(id="llm-mcp", command="python", env={"timeout": "240000"})
    srv_upper = MCPServerSpec(id="llm-upper", command="python", env={"TIMEOUT": "60000"})
    srv_proper = MCPServerSpec(id="llm-ok", command="python", timeout=240000, env={"TIMEOUT": "240000"})

    warnings_lower = check_antigravity_mcp_tool_name_limits("mem-sdlc", [srv_lower])
    assert len(warnings_lower) == 1
    assert warnings_lower[0].startswith("Warning:")
    assert "inside `env`" in warnings_lower[0]
    assert "top-level `timeout`" in warnings_lower[0]

    warnings_upper = check_antigravity_mcp_tool_name_limits("mem-sdlc", [srv_upper])
    assert len(warnings_upper) == 1
    assert "inside `env`" in warnings_upper[0]

    assert check_antigravity_mcp_tool_name_limits("mem-sdlc", [srv_proper]) == []


# 7. `MCPServerSpec.timeout` validation, inline hoisting, YAML compaction & multi-harness emission
def test_parse_optional_mcp_timeout_and_spec_validation():
    """Verify strict vs lenient parsing rules for MCP timeout."""
    assert parse_optional_mcp_timeout(None, strict=True) is None
    assert parse_optional_mcp_timeout("", strict=True) is None
    assert parse_optional_mcp_timeout("   ", strict=True) is None
    assert parse_optional_mcp_timeout(240000, strict=True) == 240000
    assert parse_optional_mcp_timeout("240000", strict=True) == 240000
    assert parse_optional_mcp_timeout(" +5000 ", strict=True) == 5000
    assert parse_optional_mcp_timeout(120000.0, strict=True) == 120000

    invalid_values: list[Any] = [
        True,
        False,
        0,
        -100,
        "0",
        "-5",
        "12.5",
        "240000ms",
        "abc",
        1.5,
        float("inf"),
        float("nan"),
        [1000],
        {"ms": 1000},
    ]
    for bad in invalid_values:
        assert parse_optional_mcp_timeout(bad, strict=False) is None
        with pytest.raises(ValueError):
            parse_optional_mcp_timeout(bad, strict=True)
        with pytest.raises(ValidationError):
            MCPServerSpec(id="bad", command="npx", timeout=bad)

    ok_spec = MCPServerSpec(id="ok", command="npx", timeout="240000")  # type: ignore[arg-type]
    assert ok_spec.timeout == 240000


def test_inline_normalization_yaml_compaction_and_multi_harness_emission():
    """Timeout survives inline agent/memory normalization, compacts cleanly in YAML, and compiles across all harnesses."""
    bp = AgentArchitecture.model_validate(
        {
            "metadata": {"id": "mem-sdlc", "name": "Timeout Arch"},
            "orchestrator": {
                "id": "root",
                "mcp_servers": [
                    {
                        "id": "top-local",
                        "command": "python",
                        "args": ["-m", "local_srv"],
                        "timeout": 240000,
                    }
                ],
                "embedded_mcp_servers": [
                    {
                        "id": "orch-emb-timeout",
                        "command": "npx",
                        "args": ["srv"],
                        "timeout": "180000",
                    },
                    {
                        "id": "orch-emb-none",
                        "command": "npx",
                        "args": ["srv2"],
                    },
                ],
                "private_memory": [
                    {
                        "id": "priv-mem",
                        "backend": "mcp",
                        "mcp_server": {
                            "id": "priv-mem-srv",
                            "command": "npx",
                            "args": ["pm"],
                            "timeout": 90000,
                        },
                    }
                ],
            },
            "subagents": [
                {
                    "id": "worker",
                    "name": "Worker",
                    "role": "Worker",
                    "system_prompt": "Work",
                    "embedded_mcp_servers": [
                        {
                            "id": "sa-emb-remote",
                            "transport": "http",
                            "url": "https://example.com/mcp",
                            "timeout": 120000,
                        }
                    ],
                }
            ],
            "mcp_servers": [
                {
                    "id": "top-no-timeout",
                    "command": "npx",
                    "args": ["plain"],
                }
            ],
            "memory_stores": [
                {
                    "id": "shared-mem",
                    "backend": "mcp",
                    "mcp_server": {
                        "id": "shared-mem-srv",
                        "command": "npx",
                        "args": ["sm"],
                        "timeout": 150000,
                    },
                },
                {
                    "id": "shared-mem-no-timeout",
                    "backend": "mcp",
                    "mcp_server": {
                        "id": "shared-mem-plain",
                        "command": "npx",
                        "args": ["sm2"],
                    },
                },
            ],
        }
    )

    assert next(s for s in bp.mcp_servers if s.id == "top-local").timeout == 240000
    assert next(s for s in bp.mcp_servers if s.id == "top-no-timeout").timeout is None
    assert bp.orchestrator.embedded_mcp_servers[0].timeout == 180000
    assert bp.orchestrator.embedded_mcp_servers[1].timeout is None
    assert bp.orchestrator.private_memory[0].mcp_server is not None
    assert bp.orchestrator.private_memory[0].mcp_server.timeout == 90000
    assert bp.subagents[0].embedded_mcp_servers[0].timeout == 120000
    assert bp.memory_stores[0].mcp_server is not None
    assert bp.memory_stores[0].mcp_server.timeout == 150000
    assert bp.memory_stores[1].mcp_server is not None
    assert bp.memory_stores[1].mcp_server.timeout is None

    # YAML compaction omits timeout when None, preserves when set, and round-trips cleanly
    dumped_yaml = blueprint_to_yaml(bp)
    parsed_yaml = yaml.safe_load(dumped_yaml)
    yaml_top_by_id = {s["id"]: s for s in parsed_yaml["mcp_servers"]}
    assert yaml_top_by_id["top-local"]["timeout"] == 240000
    assert "timeout" not in yaml_top_by_id["top-no-timeout"]
    assert parsed_yaml["orchestrator"]["embedded_mcp_servers"][0]["timeout"] == 180000
    assert "timeout" not in parsed_yaml["orchestrator"]["embedded_mcp_servers"][1]
    assert parsed_yaml["orchestrator"]["private_memory"][0]["mcp_server"]["timeout"] == 90000
    assert parsed_yaml["subagents"][0]["embedded_mcp_servers"][0]["timeout"] == 120000
    assert parsed_yaml["memory_stores"][0]["mcp_server"]["timeout"] == 150000
    assert "timeout" not in parsed_yaml["memory_stores"][1]["mcp_server"]

    reloaded = yaml_to_blueprint(dumped_yaml)
    assert next(s for s in reloaded.mcp_servers if s.id == "top-local").timeout == 240000
    assert reloaded.subagents[0].embedded_mcp_servers[0].timeout == 120000

    # Multi-harness emission: Claude Code, Antigravity, OpenCode V1, OpenCode V2
    comp_cc = compile_architecture(bp, harness="claude_code")
    cc_mcp = json.loads(next(f.content for f in comp_cc.files if f.relative_path == ".mcp.json"))["mcpServers"]
    assert cc_mcp["top-local"]["timeout"] == 240000
    assert "timeout" not in cc_mcp["top-local"].get("env", {})
    assert "timeout" not in cc_mcp["top-no-timeout"]
    assert cc_mcp["sa-emb-remote"]["timeout"] == 120000

    comp_agy = compile_architecture(bp, harness="antigravity", skip_global_mcp_duplicates=False)
    agy_mcp = json.loads(
        next(f.content for f in comp_agy.files if f.relative_path == ".agents/plugins/mem-sdlc/mcp_config.json")
    )["mcpServers"]
    assert agy_mcp["top-local"]["timeout"] == 240000
    assert agy_mcp["sa-emb-remote"]["timeout"] == 120000
    assert "timeout" not in agy_mcp["top-no-timeout"]

    comp_oc1 = compile_architecture(bp, harness="opencode")
    oc1_mcp = json.loads(next(f.content for f in comp_oc1.files if f.relative_path == "opencode.json"))["mcp"]
    assert oc1_mcp["top-local"]["timeout"] == 240000
    assert "timeout" not in oc1_mcp["top-local"].get("environment", {})
    assert oc1_mcp["sa-emb-remote"]["timeout"] == 120000
    assert "timeout" not in oc1_mcp["top-no-timeout"]

    comp_oc2 = compile_architecture(bp, harness="opencode_v2")
    oc2_mcp = json.loads(next(f.content for f in comp_oc2.files if f.relative_path == "opencode.json"))["mcp"]["servers"]
    assert oc2_mcp["top-local"]["timeout"] == 240000
    assert oc2_mcp["sa-emb-remote"]["timeout"] == 120000
    assert "timeout" not in oc2_mcp["top-no-timeout"]


# 8. Round-trip parsing in `catalog`, `directory_importer`, and `server`
def test_catalog_importer_and_mcp_server_timeout_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify timeout survives catalog parsing, directory import round-trip, and MCP server override/listing."""
    # catalog._parse_mcp_servers_from_file
    cfg_file = tmp_path / "mcp.json"
    _write_json(
        cfg_file,
        {
            "mcpServers": {
                "slow-local": {"command": "python", "args": ["-m", "slow"], "timeout": 240000},
                "slow-remote": {"type": "http", "url": "https://api.example.com/mcp", "timeout": "90000"},
                "bad-timeout": {"command": "npx", "timeout": True},
            }
        },
    )
    parsed_catalog = {s.id: s for s in _parse_mcp_servers_from_file(cfg_file)}
    assert parsed_catalog["slow-local"].timeout == 240000
    assert parsed_catalog["slow-remote"].timeout == 90000
    assert parsed_catalog["bad-timeout"].timeout is None

    # catalog.resolve_mcp_spec
    assert resolve_mcp_spec("x", custom_override={"command": "npx", "timeout": 45000}).timeout == 45000
    assert resolve_mcp_spec("x", custom_override={"command": "npx", "timeout": False}).timeout is None

    # directory_importer._normalize_mcp_entry_from_dict
    assert _normalize_mcp_entry_from_dict("s1", {"command": "npx", "timeout": 240000}).timeout == 240000
    assert _normalize_mcp_entry_from_dict("s2", {"command": "npx", "timeout": "invalid"}).timeout is None

    # Full directory_importer round-trip from compiled OpenCode V2 and Antigravity directories (save=False)
    bp = AgentArchitecture(
        metadata=BlueprintMetadata(id="roundtrip-timeout", name="Roundtrip Timeout"),
        orchestrator=OrchestratorSpec(id="root", mcp_servers=["local-llm", "remote-llm"]),
        mcp_servers=[
            MCPServerSpec(id="local-llm", command="python", args=["-m", "llm_mcp"], timeout=240000),
            MCPServerSpec(id="remote-llm", transport="http", url="https://llm.local/mcp", timeout=180000),
        ],
    )
    for harness_name in ("opencode_v2", "antigravity"):
        comp = compile_architecture(bp, harness=harness_name, skip_global_mcp_duplicates=False)
        ws = tmp_path / f"{harness_name}-ws"
        for cf in comp.files:
            target = ws / cf.relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(cf.content, encoding="utf-8")

        imported = import_architecture_from_directory(str(ws), harness=harness_name, save=False)
        imp_mcps = {s.id: s for s in imported.blueprint.mcp_servers}
        assert imp_mcps["local-llm"].timeout == 240000
        assert imp_mcps["remote-llm"].timeout == 180000

    # server.py helpers & list_mcp_catalog
    assert "timeout" in _MCP_CONFIG_KEYS
    assert _normalize_mcp_override_dict("m", {"command": "npx", "timeout": 240000})["timeout"] == 240000
    with pytest.raises(ValueError):
        _normalize_mcp_override_dict("m", {"command": "npx", "timeout": True})
    resolved_srv = _resolve_mcp_entry({"id": "custom-srv", "command": "npx", "timeout": "120000"})
    assert resolved_srv.timeout == 120000

    monkeypatch.setattr(
        "app.mcp.server.get_all_available_mcp_servers",
        lambda _p: [
            MCPServerSpec(id="with-timeout", command="npx", timeout=240000),
            MCPServerSpec(id="no-timeout", command="npx"),
        ],
    )
    catalog_json = json.loads(list_mcp_catalog())
    items_by_id = {item["id"]: item for item in catalog_json["mcp_servers"]}
    assert items_by_id["with-timeout"]["timeout"] == 240000
    assert "timeout" not in items_by_id["no-timeout"]


# 9. 21-tool and 13-preset invariants
def test_repository_mcp_tool_and_preset_count_invariants():
    """Preserve exact 13 MCP_PRESETS and 21 @mcp_server.tool() definitions."""
    assert len(MCP_PRESETS) == 13
    assert len(get_mcp_presets()) == 13
    tools = asyncio.run(mcp_server.list_tools())
    assert len(tools) == 21
    assert ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN == 64
