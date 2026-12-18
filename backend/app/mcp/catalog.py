"""MCP Catalog and Auto-Detection Registry for HarnessForge.

Discovers local MCP servers from host environments (mcp.json, settings, etc.)
and provides a curated catalog of standard presets (code-graph, sqlite, yahoofinance, stitch, postgres, etc.).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import ROOT_DIR
from app.schemas.blueprint import MCPServerSpec, parse_optional_mcp_timeout
from app.utils.unicode import json_loads_sanitized, read_text_sanitized

# Built-in Standard Presets for common agentic workflows
MCP_PRESETS: Dict[str, MCPServerSpec] = {
    "sqlite": MCPServerSpec(
        id="sqlite",
        description="SQLite Database Explorer & Query Engine. Allows running SQL queries, reading schemas, and analyzing structured data.",
        transport="stdio",
        command="uvx",
        args=["mcp-server-sqlite", "--db-path", "database.db"],
        env={},
    ),
    "yahoofinance": MCPServerSpec(
        id="yahoofinance",
        description="Yahoo Finance Market & News Ingestion. Fetches historical stock prices, market metrics, corporate actions, and financial news.",
        transport="stdio",
        command="python",
        args=["-m", "yfinance_mcp_server"],
        env={},
    ),
    "code-graph": MCPServerSpec(
        id="code-graph",
        description="Graph-based Code Intelligence & AST Search. Provides call graphs, semantic search, symbol references, and architecture impact analysis.",
        transport="stdio",
        command="npx",
        args=["-y", "@sdsrs/code-graph@latest", "serve"],
        env={"MCP_MODE": "stdio", "LOG_LEVEL": "error", "DISABLE_CONSOLE_OUTPUT": "true"},
    ),
    "stitch": MCPServerSpec(
        id="stitch",
        description="UI Screen Design, Layout Variants, and Design System Token Generator.",
        transport="stdio",
        command="stitch-mcp",
        args=[],
        env={},
    ),
    "postgres": MCPServerSpec(
        id="postgres",
        description="PostgreSQL Database Inspector. Connects to PostgreSQL databases for schema verification, queries, and migrations.",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/mydb"],
        env={},
    ),
    "github": MCPServerSpec(
        id="github",
        description="GitHub Integration. Inspect pull requests, issues, commits, branches, and repository contents.",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={"GITHUB_PERSONAL_ACCESS_TOKEN": ""},
    ),
    "playwright": MCPServerSpec(
        id="playwright",
        description="Browser Automation & End-to-End Testing. Navigates pages, interacts with DOM elements, captures screenshots, and validates UI behavior.",
        transport="stdio",
        command="npx",
        args=["-y", "@playwright/mcp@latest", "--headless"],
        env={},
    ),
    "filesystem": MCPServerSpec(
        id="filesystem",
        description="Secure Local Filesystem Access. Read, search, list, and manipulate files in designated directory paths.",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-filesystem", "."],
        env={},
    ),
    "memory-kg": MCPServerSpec(
        id="memory-kg",
        description="Knowledge Graph Memory Server. Persists entities, relations, and semantic observations across sessions.",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-memory"],
        env={},
    ),
    "memory-sqlite": MCPServerSpec(
        id="memory-sqlite",
        description="SQLite Persistent Memory Server. Stores structured episodic logs and architectural state in local SQLite.",
        transport="stdio",
        command="uvx",
        args=["mcp-server-sqlite", "--db-path", ".harness-eval/memory.db"],
        env={},
    ),
    "memory-mem0": MCPServerSpec(
        id="memory-mem0",
        description="Mem0 Vector Memory Server. Semantic recall and long-term cross-session memory retrieval.",
        transport="stdio",
        command="uvx",
        args=["mem0-mcp-server"],
        env={"MEM0_API_KEY": ""},
    ),
    "memory-obsidian-vault": MCPServerSpec(
        id="memory-obsidian-vault",
        description="Obsidian Vault Direct Filesystem Memory Server (MCPVault). Reads and writes Markdown notes, frontmatter, and wikilinks directly in a local Obsidian vault without requiring the Obsidian desktop app to be open.",
        transport="stdio",
        command="npx",
        args=["-y", "@bitbonsai/mcpvault@latest", "${OBSIDIAN_VAULT_PATH}"],
        env={"OBSIDIAN_VAULT_PATH": ""},
    ),
    "memory-obsidian-rest": MCPServerSpec(
        id="memory-obsidian-rest",
        description="Obsidian Local REST API Memory Server (mcp-obsidian). Connects to a running Obsidian desktop vault via the Local REST API community plugin for live search, notes, and frontmatter access.",
        transport="stdio",
        command="uvx",
        args=["mcp-obsidian"],
        env={"OBSIDIAN_API_KEY": "", "OBSIDIAN_HOST": "127.0.0.1", "OBSIDIAN_PORT": "27124"},
    ),
}


def get_mcp_presets() -> List[MCPServerSpec]:
    """Return all curated built-in MCP server presets."""
    return list(MCP_PRESETS.values())


def _default_gemini_config_dir() -> Path:
    """Return the host Antigravity global configuration directory (~/.gemini/config)."""
    return Path.home() / ".gemini" / "config"


def _parse_mcp_servers_from_file(cfg_path: Path) -> List[MCPServerSpec]:
    """Parse MCPServerSpec entries from a JSON config supporting mcpServers, mcp_servers, or mcp."""
    if not cfg_path.is_file():
        return []
    try:
        raw = read_text_sanitized(cfg_path)
        data = json_loads_sanitized(raw)
        if not isinstance(data, dict):
            return []
        mcp_servers = data.get("mcpServers") or data.get("mcp_servers") or data.get("mcp") or {}
        if not isinstance(mcp_servers, dict):
            return []

        parsed: List[MCPServerSpec] = []
        for raw_name, spec in mcp_servers.items():
            name = str(raw_name).strip()
            if not name or not isinstance(spec, dict):
                continue
            url = spec.get("url") or spec.get("serverUrl")
            raw_type = str(spec.get("type") or spec.get("transport") or "").lower().strip()
            if raw_type in ("sse", "http", "stdio"):
                transport = raw_type
            elif raw_type == "local":
                transport = "stdio"
            elif raw_type == "remote" or url:
                transport = "http"
            else:
                transport = "stdio"

            raw_cmd = spec.get("command")
            raw_args = spec.get("args", [])
            if isinstance(raw_cmd, list):
                cmd = str(raw_cmd[0]) if raw_cmd else None
                args = [str(a) for a in raw_cmd[1:]]
            else:
                cmd = str(raw_cmd) if raw_cmd is not None else None
                args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []

            raw_cwd = spec.get("cwd")
            cwd = str(raw_cwd).strip() if isinstance(raw_cwd, str) and raw_cwd.strip() else None

            raw_env = spec.get("env") if isinstance(spec.get("env"), dict) else spec.get("environment")
            env = {str(k): str(v) for k, v in raw_env.items()} if isinstance(raw_env, dict) else {}

            raw_headers = spec.get("headers")
            headers = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {}

            parsed.append(
                MCPServerSpec(
                    id=name,
                    description=spec.get("description", f"Host-detected MCP server: {name}"),
                    transport=transport,  # type: ignore[arg-type]
                    command=cmd,
                    args=args,
                    cwd=cwd,
                    url=url,
                    headers=headers,
                    env=env,
                    timeout=parse_optional_mcp_timeout(spec.get("timeout"), strict=False),
                )
            )
        return parsed
    except Exception:
        return []


def detect_antigravity_global_mcp_servers_with_sources(
    gemini_config_dir: Optional[Path] = None,
) -> List[tuple[MCPServerSpec, str]]:
    """Detect MCP servers configured in global Antigravity config and enabled global plugins."""
    config_dir = gemini_config_dir or _default_gemini_config_dir()
    if not config_dir.is_dir():
        return []

    results: List[tuple[MCPServerSpec, str]] = []
    seen_ids: set[str] = set()

    def _add_entries(entries: List[MCPServerSpec], source_label: str) -> None:
        for srv in entries:
            if srv.id not in seen_ids:
                seen_ids.add(srv.id)
                results.append((srv, source_label))

    # 1. Global mcp_config.json (takes precedence over plugin MCPs)
    _add_entries(
        _parse_mcp_servers_from_file(config_dir / "mcp_config.json"),
        "~/.gemini/config/mcp_config.json",
    )

    # 2. Global plugins map in config.json (overrides plugin.json disabled flag)
    config_plugins: Dict[str, Any] = {}
    config_json_path = config_dir / "config.json"
    if config_json_path.is_file():
        try:
            cfg_data = json_loads_sanitized(read_text_sanitized(config_json_path))
            if isinstance(cfg_data, dict) and isinstance(cfg_data.get("plugins"), dict):
                config_plugins = cfg_data["plugins"]
        except Exception:
            config_plugins = {}

    # 3. Scan ~/.gemini/config/plugins/*
    plugins_dir = config_dir / "plugins"
    if plugins_dir.is_dir():
        for plugin_dir in sorted(plugins_dir.iterdir(), key=lambda p: p.name):
            if not plugin_dir.is_dir():
                continue
            enabled = True
            manifest_path = plugin_dir / "plugin.json"
            if manifest_path.is_file():
                try:
                    manifest = json_loads_sanitized(read_text_sanitized(manifest_path))
                    if isinstance(manifest, dict):
                        enabled = not bool(manifest.get("disabled", False))
                except Exception:
                    pass

            cfg_override = config_plugins.get(plugin_dir.name)
            if isinstance(cfg_override, dict) and isinstance(cfg_override.get("enabled"), bool):
                enabled = cfg_override["enabled"]

            if not enabled:
                continue

            cfg_file = plugin_dir / "mcp_config.json"
            if not cfg_file.is_file():
                alt_cfg = plugin_dir / ".mcp.json"
                if alt_cfg.is_file():
                    cfg_file = alt_cfg
                else:
                    continue

            source_label = f"~/.gemini/config/plugins/{plugin_dir.name}/{cfg_file.name}"
            _add_entries(_parse_mcp_servers_from_file(cfg_file), source_label)

    return results


def detect_antigravity_global_mcp_servers(
    gemini_config_dir: Optional[Path] = None,
) -> List[MCPServerSpec]:
    """Return MCPServerSpec list detected from global Antigravity config and enabled plugins."""
    return [spec for spec, _ in detect_antigravity_global_mcp_servers_with_sources(gemini_config_dir)]


def get_antigravity_global_mcp_sources(
    gemini_config_dir: Optional[Path] = None,
) -> Dict[str, str]:
    """Return mapping of global Antigravity MCP server ID to its source config path label."""
    return {
        spec.id: source
        for spec, source in detect_antigravity_global_mcp_servers_with_sources(gemini_config_dir)
    }


def detect_host_mcp_servers(workspace_dir: Optional[Path] = None) -> List[MCPServerSpec]:
    """Auto-detect configured MCP servers from workspace files and Antigravity global config."""
    detected: Dict[str, MCPServerSpec] = {}
    base_dir = workspace_dir or ROOT_DIR

    candidate_files = [
        base_dir / "mcp.json",
        base_dir / ".agent" / "mcp.json",
        base_dir / ".agents" / "mcp.json",
        base_dir / "opencode.json",
        Path.home() / ".codegraphcontext" / "mcp.json",
    ]

    for cfg_path in candidate_files:
        for srv in _parse_mcp_servers_from_file(cfg_path):
            if srv.id not in detected:
                detected[srv.id] = srv

    for srv in detect_antigravity_global_mcp_servers():
        if srv.id not in detected:
            detected[srv.id] = srv

    return list(detected.values())


def get_all_available_mcp_servers(workspace_dir: Optional[Path] = None) -> List[MCPServerSpec]:
    """Combine host-detected MCP servers with built-in presets (host overrides presets)."""
    detected = detect_host_mcp_servers(workspace_dir)
    merged: Dict[str, MCPServerSpec] = {preset.id: preset for preset in get_mcp_presets()}
    for srv in detected:
        merged[srv.id] = srv
    return list(merged.values())


def resolve_mcp_spec(
    mcp_id: str,
    custom_override: Optional[Dict[str, Any]] = None,
    workspace_dir: Optional[Path] = None,
) -> MCPServerSpec:
    """Resolve an MCP spec by ID using presets, detected servers, or a custom override."""
    if custom_override:
        raw_cwd = custom_override.get("cwd")
        cwd_val = str(raw_cwd).strip() if isinstance(raw_cwd, str) and raw_cwd.strip() else None
        raw_headers = custom_override.get("headers") or {}
        headers_val = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {}
        return MCPServerSpec(
            id=mcp_id,
            description=custom_override.get("description", f"Custom MCP: {mcp_id}"),
            transport=custom_override.get("transport", "stdio"),
            command=custom_override.get("command"),
            args=custom_override.get("args", []),
            cwd=cwd_val,
            url=custom_override.get("url"),
            headers=headers_val,
            env=custom_override.get("env", {}),
            timeout=parse_optional_mcp_timeout(custom_override.get("timeout"), strict=False),
        )

    all_servers = {srv.id: srv for srv in get_all_available_mcp_servers(workspace_dir)}
    if mcp_id in all_servers:
        return all_servers[mcp_id]

    # Fallback default stub
    return MCPServerSpec(
        id=mcp_id,
        description=f"Auto-generated MCP spec for {mcp_id}",
        transport="stdio",
        command=mcp_id,
        args=[],
        env={},
    )
