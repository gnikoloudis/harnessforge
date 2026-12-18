"""HarnessForge MCP Server.

Exposes HarnessForge agent architecture design, compilation, deployment,
benchmark task authoring, evaluation, and AI Advisor capabilities via the Model Context Protocol (MCP).
Supports dual mode: direct Python engine (default) or HTTP proxy via HARNESSFORGE_API_URL.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from pydantic import ValidationError
import yaml
from mcp.server.mcpserver import MCPServer

from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import (
    DEFAULT_MODEL_TIER_MAP,
    detect_memory_grant_contradictions,
    discover_and_inject_external_docs,
    find_missing_skill_references,
    inspect_skill_directory,
    is_generic_skill_description,
    load_skill_bundle_files,
    resolve_compiled_mcp_registry,
    resolve_effective_skill_slug,
    resolve_skill_source_dir,
)
from app.config import BLUEPRINTS_DIR, ROOT_DIR, TASKS_DIR, ensure_directories, settings
from app.db.database import get_run, init_db
from app.db.storage import (
    blueprint_to_yaml,
    delete_blueprint as _storage_delete_blueprint,
    get_blueprint as _storage_get_blueprint,
    get_task,
    list_blueprints,
    list_tasks,
    save_blueprint as _storage_save_blueprint,
    save_task,
    yaml_to_blueprint,
    yaml_to_task,
)
from app.evaluator.advisor import generate_advisor_suggestion
from app.importers import import_architecture_from_directory
from app.mcp.catalog import (
    get_all_available_mcp_servers,
    get_mcp_presets,
    resolve_mcp_spec,
)
from app.patterns import build_blueprint_from_pattern, list_pattern_definitions
from app.runner.executor import start_execution_run
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    BlueprintMetadata,
    CANONICAL_TOPOLOGY_PATTERNS,
    CommandSpec,
    HarnessType,
    HookSpec,
    LEGACY_TOPOLOGY_PATTERNS,
    MCPServerSpec,
    MemoryFlowSpec,
    MemoryStoreSpec,
    NodePosition,
    SkillFileSpec,
    SkillSpec,
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
    should_preload_memory_store,
    OrchestratorSpec,
    RoleSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologySpec,
    VisualLayout,
    canonical_model_harness,
    compact_pattern_config_dict,
    parse_optional_mcp_timeout,
    validate_safe_slug_id,
)
from app.schemas.evaluation import RunMode
from app.schemas.task import RubricDimension, TaskSpec, VerificationCheck
from app.utils.unicode import json_loads_sanitized, sanitize_unicode_data, yaml_safe_load_sanitized

# Initialize MCP Server
mcp_server = MCPServer(
    "harnessforge",
    instructions=(
        "HarnessForge MCP Server: Author, save, patch, delete, compile, deploy, benchmark, and evaluate "
        "multi-agent architectures for Claude Code, Antigravity, and OpenCode with native MCP integration. "
        "Tools include `list_architecture_patterns` (returning the 7 canonical patterns: orchestrator-workers, "
        "gated-verification, planner-worker, artifact-only-pipeline, swarm-p2p, debate-consensus, neuro-symbolic), "
        "`save_blueprint`, `update_blueprint`, `delete_blueprint`, `validate_and_save_blueprint`, "
        "custom-architecture `describe_and_build_system` (supporting canonical & classic patterns, pattern_config_json, "
        "custom orchestrator, subagents, roles, skills, commands, hooks, edges, independent & embedded MCPs with save=True "
        "persistence by default), `compile_and_deploy_system` (supporting blueprint_id or inline YAML/spec plus external_docs_dir), "
        "and `import_blueprint_from_directory` (reverse-compiling existing Antigravity, Claude Code, OpenCode, or generic directories into blueprints)."
    ),
)


# Helper: Initialize DB and directories lazily
def _ensure_backend_ready() -> None:
    ensure_directories()
    init_db()


_MCP_CONFIG_KEYS = frozenset({
    "description",
    "transport",
    "type",
    "command",
    "args",
    "cwd",
    "url",
    "serverUrl",
    "headers",
    "env",
    "environment",
    "timeout",
})


def _normalize_mcp_override_dict(mcp_id: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    url_val = cfg.get("url") or cfg.get("serverUrl")
    raw_type = str(cfg.get("type") or cfg.get("transport") or "").lower().strip()
    if raw_type in ("stdio", "sse", "http"):
        transport = raw_type
    elif raw_type == "local":
        transport = "stdio"
    elif raw_type == "remote" or url_val:
        transport = "sse" if (url_val and "/sse" in str(url_val).lower()) else "http"
    else:
        transport = "stdio"

    raw_cmd = cfg.get("command")
    raw_args = cfg.get("args")
    if isinstance(raw_cmd, list) and raw_cmd:
        command: Optional[str] = str(raw_cmd[0])
        args = [str(a) for a in raw_cmd[1:]]
    else:
        command = str(raw_cmd) if raw_cmd is not None else None
        args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    if transport == "stdio" and not command and ("command" not in cfg or cfg.get("command") == ""):
        command = "npx"

    raw_cwd = cfg.get("cwd")
    cwd = str(raw_cwd).strip() if isinstance(raw_cwd, str) and raw_cwd.strip() else None

    raw_env = cfg.get("env") if isinstance(cfg.get("env"), dict) else cfg.get("environment")
    env = (
        {str(k).strip(): str(v if v is not None else "") for k, v in raw_env.items() if str(k).strip()}
        if isinstance(raw_env, dict)
        else {}
    )

    raw_headers = cfg.get("headers")
    headers = (
        {str(k).strip(): str(v if v is not None else "") for k, v in raw_headers.items() if str(k).strip()}
        if isinstance(raw_headers, dict)
        else {}
    )

    return {
        "description": str(cfg.get("description") or f"Custom MCP: {mcp_id}").strip(),
        "transport": transport,
        "command": command if transport == "stdio" else None,
        "args": args if transport == "stdio" else [],
        "cwd": cwd if transport == "stdio" else None,
        "url": str(url_val).strip() if (transport != "stdio" and url_val) else None,
        "headers": headers if transport != "stdio" else {},
        "env": env,
        "timeout": parse_optional_mcp_timeout(cfg.get("timeout"), strict=True),
    }


def _resolve_mcp_entry(
    raw_entry: Any,
    fallback_id: str = "",
    workspace_dir: Optional[Path] = None,
) -> MCPServerSpec:
    """Resolve an MCP server spec from a string ID, MCPServerSpec, direct dict, or {"mcpServers": {...}} wrapper."""
    if isinstance(raw_entry, MCPServerSpec):
        return raw_entry
    if isinstance(raw_entry, str):
        mid = raw_entry.strip() or fallback_id.strip()
        if not mid:
            raise ValueError("MCP server ID must be non-empty.")
        return resolve_mcp_spec(mid, workspace_dir=workspace_dir)
    if not isinstance(raw_entry, dict):
        raise ValueError(f"Unsupported MCP entry type: {type(raw_entry).__name__}")

    target_id = (fallback_id or "").strip()
    cfg: Dict[str, Any] = raw_entry

    for wrapper_key in ("mcpServers", "mcp"):
        if isinstance(raw_entry.get(wrapper_key), dict):
            inner = raw_entry[wrapper_key]
            if not inner:
                raise ValueError(f"'{wrapper_key}' object cannot be empty.")
            if target_id and target_id in inner and isinstance(inner[target_id], dict):
                cfg = inner[target_id]
            else:
                first_key, first_val = next(iter(inner.items()))
                if not target_id:
                    target_id = str(first_key).strip()
                if isinstance(first_val, dict):
                    cfg = first_val
            break
    else:
        if isinstance(raw_entry.get("id"), str) and raw_entry["id"].strip():
            if not target_id:
                target_id = raw_entry["id"].strip()
            cfg = raw_entry
        elif not any(k in raw_entry for k in _MCP_CONFIG_KEYS):
            dict_items = [
                (str(k).strip(), v)
                for k, v in raw_entry.items()
                if str(k).strip() and isinstance(v, dict)
            ]
            if len(dict_items) == 1:
                k0, v0 = dict_items[0]
                if not target_id:
                    target_id = k0
                cfg = v0

    if not target_id:
        target_id = str(cfg.get("id") or "").strip()
    if not target_id:
        raise ValueError("MCP server ID must be non-empty.")

    if not any(k in cfg for k in _MCP_CONFIG_KEYS):
        return resolve_mcp_spec(target_id, workspace_dir=workspace_dir)

    override = _normalize_mcp_override_dict(target_id, cfg)
    return resolve_mcp_spec(target_id, custom_override=override, workspace_dir=workspace_dir)


def _summarize_blueprint_mcps(bp: AgentArchitecture) -> Dict[str, Any]:
    """Summarize independent, embedded, per-agent MCP bindings, and compiled MCP mappings for a blueprint."""
    registry = resolve_compiled_mcp_registry(bp)
    all_agents = [bp.orchestrator, *bp.subagents]
    indep_ids = [srv.id for srv in bp.mcp_servers]
    embedded_by_agent = {
        ag.id: [srv.id for srv in ag.embedded_mcp_servers]
        for ag in all_agents
        if ag.embedded_mcp_servers
    }
    agent_mcp_bindings = {
        ag.id: {
            "shared": list(ag.mcp_servers),
            "embedded": [srv.id for srv in ag.embedded_mcp_servers],
            "compiled_ids": registry.agent_compiled_ids(ag.id),
        }
        for ag in all_agents
    }
    compiled_mcp_mappings = [
        {
            "raw_id": entry.raw_id,
            "compiled_id": entry.compiled_id,
            "scope": entry.scope,
            "owner_agent_id": entry.owner_agent_id,
            "assigned_agent_ids": list(entry.assigned_agent_ids),
            "was_namespaced": entry.was_namespaced,
            "transport": entry.spec.transport,
        }
        for entry in registry.entries
    ]
    return {
        "mcp_servers": indep_ids,
        "independent_mcp_servers": indep_ids,
        "embedded_mcp_servers": embedded_by_agent,
        "agent_mcp_bindings": agent_mcp_bindings,
        "compiled_mcp_mappings": compiled_mcp_mappings,
    }


def _summarize_blueprint_memory(bp: AgentArchitecture) -> Dict[str, Any]:
    """Summarize shared/private memory stores, bindings, flows, and compaction settings for a blueprint."""
    all_agents = [bp.orchestrator, *bp.subagents]
    return {
        "memory_stores": [m.id for m in bp.memory_stores],
        "memory_flows": [f.id for f in bp.memory_flows],
        "auto_generate_memory_skills": bp.auto_generate_memory_skills,
        "context_compaction_threshold_pct": bp.orchestrator.budgets.context_compaction_threshold_pct,
        "agent_memory_bindings": {
            ag.id: [
                {
                    "memory_id": b.store.id,
                    "access": b.access,
                    "is_private": b.is_private,
                    "backend": b.store.backend,
                    "resolved_path": b.resolved_path,
                    **({"mcp_server_id": eff_mcp_id} if (eff_mcp_id := resolve_memory_mcp_server_id(b.store)) else {}),
                    **({"mcp_write_scope": b.store.mcp_write_scope} if b.store.mcp_write_scope else {}),
                }
                for b in effective_memory_bindings_for_agent(bp, ag.id)
            ]
            for ag in all_agents
            if effective_memory_bindings_for_agent(bp, ag.id) or ag.native_memory_scope
        },
    }


def _find_agent_in_blueprint(bp: AgentArchitecture, agent_id: str) -> Any:
    clean = (agent_id or "").strip()
    if not clean:
        return None
    if clean == bp.orchestrator.id:
        return bp.orchestrator
    for sa in bp.subagents:
        if sa.id == clean:
            return sa
    if clean == "orchestrator":
        return bp.orchestrator
    return None


def _remove_independent_mcp_layout_node(bp: AgentArchitecture, mcp_id: str) -> None:
    bp.visual_layout.nodes.pop(f"mcp:{mcp_id}", None)
    non_mcp_ids = (
        {bp.orchestrator.id}
        | {sa.id for sa in bp.subagents}
        | {sk.id for sk in bp.skills}
        | {hk.id for hk in bp.hooks}
    )
    if mcp_id not in non_mcp_ids:
        bp.visual_layout.nodes.pop(mcp_id, None)


def _place_independent_mcp_layout_node(
    bp: AgentArchitecture,
    mcp_id: str,
    near_agent_id: Optional[str] = None,
) -> None:
    layout_key = f"mcp:{mcp_id}"
    if near_agent_id:
        if near_agent_id == bp.orchestrator.id:
            agent_pos = (
                bp.visual_layout.nodes.get(f"orchestrator:{near_agent_id}")
                or bp.visual_layout.nodes.get(near_agent_id)
            )
        else:
            agent_pos = (
                bp.visual_layout.nodes.get(f"subagent:{near_agent_id}")
                or bp.visual_layout.nodes.get(near_agent_id)
            )
        if agent_pos is not None:
            bp.visual_layout.nodes[layout_key] = NodePosition(
                x=agent_pos.x + 260.0,
                y=agent_pos.y + 80.0,
            )
            return
    if layout_key not in bp.visual_layout.nodes and mcp_id not in bp.visual_layout.nodes:
        bp.visual_layout.nodes[layout_key] = NodePosition(
            x=680.0,
            y=300.0 + max(0, len(bp.mcp_servers) - 1) * 130.0,
        )


def _remove_memory_layout_node(bp: AgentArchitecture, memory_id: str) -> None:
    bp.visual_layout.nodes.pop(f"memory:{memory_id}", None)
    non_mem_ids = (
        {bp.orchestrator.id}
        | {sa.id for sa in bp.subagents}
        | {sk.id for sk in bp.skills}
        | {hk.id for hk in bp.hooks}
        | {srv.id for srv in bp.mcp_servers}
    )
    if memory_id not in non_mem_ids:
        bp.visual_layout.nodes.pop(memory_id, None)


def _place_memory_layout_node(
    bp: AgentArchitecture,
    memory_id: str,
    near_agent_id: Optional[str] = None,
) -> None:
    layout_key = f"memory:{memory_id}"
    if near_agent_id:
        if near_agent_id == bp.orchestrator.id:
            agent_pos = (
                bp.visual_layout.nodes.get(f"orchestrator:{near_agent_id}")
                or bp.visual_layout.nodes.get(near_agent_id)
            )
        else:
            agent_pos = (
                bp.visual_layout.nodes.get(f"subagent:{near_agent_id}")
                or bp.visual_layout.nodes.get(near_agent_id)
            )
        if agent_pos is not None:
            bp.visual_layout.nodes[layout_key] = NodePosition(
                x=agent_pos.x + 260.0,
                y=agent_pos.y + 150.0,
            )
            return
    if layout_key not in bp.visual_layout.nodes:
        mcp_count = len(bp.mcp_servers)
        mem_start_y = 300.0 + mcp_count * 140.0 + (40.0 if mcp_count else 0.0)
        bp.visual_layout.nodes[layout_key] = NodePosition(
            x=680.0,
            y=mem_start_y + max(0, len(bp.memory_stores) - 1) * 140.0,
        )


def _format_validation_errors(exc: Exception) -> List[Dict[str, Any]]:
    if isinstance(exc, ValidationError):
        return [
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
    return [{"loc": [], "msg": str(exc), "type": type(exc).__name__}]


def _parse_json_or_obj(
    raw: Any,
    param_name: str,
    expected_types: tuple[type, ...],
) -> Any:
    if raw is None:
        return None
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            parsed = json_loads_sanitized(stripped)
        except Exception as exc:
            raise ValueError(f"Invalid {param_name}: {exc}") from exc
    else:
        parsed = sanitize_unicode_data(raw)
    if not isinstance(parsed, expected_types):
        expected_names = " or ".join(t.__name__ for t in expected_types)
        raise ValueError(f"{param_name} must decode to {expected_names}.")
    return parsed


def _deep_merge_dicts(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_dicts(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def _ensure_visual_layout(
    bp: AgentArchitecture,
    existing_layout: Optional[VisualLayout] = None,
    preserve_existing: bool = True,
    prune_stale: bool = False,
    auto_populate: bool = True,
) -> None:
    """Preserve/prune/auto-populate visual_layout.nodes for top-level blueprint nodes (NEVER embedded MCPs)."""
    orch_id = bp.orchestrator.id
    sa_ids = {sa.id for sa in bp.subagents}
    sk_ids = {sk.id for sk in bp.skills}
    hk_ids = {hk.id for hk in bp.hooks}
    indep_mcp_ids = {srv.id for srv in bp.mcp_servers}
    shared_mem_ids = {m.id for m in bp.memory_stores}
    non_mcp_ids = {orch_id} | sa_ids | sk_ids | hk_ids
    non_mem_ids = non_mcp_ids | indep_mcp_ids

    valid_keys: set[str] = {
        orch_id,
        f"orchestrator:{orch_id}",
        *sa_ids,
        *(f"subagent:{sid}" for sid in sa_ids),
        *sk_ids,
        *(f"skill:{sid}" for sid in sk_ids),
        *hk_ids,
        *(f"hook:{hid}" for hid in hk_ids),
        *(f"mcp:{mid}" for mid in indep_mcp_ids),
        *(mid for mid in indep_mcp_ids if mid not in non_mcp_ids),
        *(f"memory:{mid}" for mid in shared_mem_ids),
        *(mid for mid in shared_mem_ids if mid not in non_mem_ids),
    }

    if preserve_existing and not bp.visual_layout.nodes and existing_layout and existing_layout.nodes:
        for key, pos in existing_layout.nodes.items():
            if key in valid_keys:
                bp.visual_layout.nodes[key] = pos.model_copy()

    if prune_stale:
        for stale_key in [k for k in list(bp.visual_layout.nodes.keys()) if k not in valid_keys]:
            bp.visual_layout.nodes.pop(stale_key, None)

    if not auto_populate:
        return

    nodes = bp.visual_layout.nodes
    if orch_id not in nodes and f"orchestrator:{orch_id}" not in nodes:
        nodes[orch_id] = NodePosition(x=380.0, y=40.0)

    for idx, sa in enumerate(bp.subagents):
        if sa.id not in nodes and f"subagent:{sa.id}" not in nodes:
            nodes[sa.id] = NodePosition(x=100.0 + idx * 290.0, y=260.0)

    for idx, sk in enumerate(bp.skills):
        prefixed = f"skill:{sk.id}"
        has_unprefixed = sk.id in nodes and sk.id not in ({orch_id} | sa_ids)
        if prefixed not in nodes and not has_unprefixed:
            key = prefixed if sk.id in ({orch_id} | sa_ids) else sk.id
            nodes[key] = NodePosition(x=100.0 + idx * 260.0, y=480.0)

    for idx, hk in enumerate(bp.hooks):
        prefixed = f"hook:{hk.id}"
        has_unprefixed = hk.id in nodes and hk.id not in ({orch_id} | sa_ids | sk_ids)
        if prefixed not in nodes and not has_unprefixed:
            key = prefixed if hk.id in ({orch_id} | sa_ids | sk_ids) else hk.id
            nodes[key] = NodePosition(x=680.0 + idx * 260.0, y=40.0)

    for idx, srv in enumerate(bp.mcp_servers):
        prefixed = f"mcp:{srv.id}"
        has_unprefixed = srv.id in nodes and srv.id not in non_mcp_ids
        if prefixed not in nodes and not has_unprefixed:
            key = prefixed if srv.id in non_mcp_ids else srv.id
            nodes[key] = NodePosition(x=680.0, y=300.0 + idx * 140.0)

    mem_start_y = 300.0 + len(bp.mcp_servers) * 140.0 + (40.0 if bp.mcp_servers else 0.0)
    for idx, mem in enumerate(bp.memory_stores):
        prefixed = f"memory:{mem.id}"
        has_unprefixed = mem.id in nodes and mem.id not in non_mem_ids
        if prefixed not in nodes and not has_unprefixed:
            nodes[prefixed] = NodePosition(x=680.0, y=mem_start_y + idx * 140.0)


def _collect_blueprint_warnings(
    bp: AgentArchitecture,
    raw_edges: Optional[List[Any]] = None,
) -> List[str]:
    """Collect non-blocking authoring warnings (unresolved MCP refs, dangling role_ids, unknown targets, pruned edges)."""
    warnings: List[str] = []
    agent_ids = {bp.orchestrator.id} | {sa.id for sa in bp.subagents}
    role_ids = {r.id for r in bp.roles}
    skill_ids = {sk.id for sk in bp.skills}
    top_mcp_ids = {srv.id for srv in bp.mcp_servers}
    shared_mem_ids = {m.id for m in bp.memory_stores}

    for ag in [bp.orchestrator, *bp.subagents]:
        for mid in ag.mcp_servers:
            if mid not in top_mcp_ids:
                warnings.append(
                    f"Agent '{ag.id}' references unresolved independent MCP server '{mid}' not defined in top-level mcp_servers."
                )
        ag_private_ids = {pm.id for pm in ag.private_memory}
        ag_emb_ids = {em.id for em in ag.embedded_mcp_servers}
        for binding in ag.memory_access:
            if binding.memory_id not in shared_mem_ids and binding.memory_id not in ag_private_ids:
                warnings.append(
                    f"Agent '{ag.id}' references unknown memory store '{binding.memory_id}'."
                )
        for pm in ag.private_memory:
            if pm.backend == "mcp":
                if pm.mcp_server is not None:
                    if not pm.mcp_server.id:
                        warnings.append(
                            f"Private MCP memory store '{pm.id}' on agent '{ag.id}' has empty inline mcp_server.id."
                        )
                elif not pm.mcp_server_id:
                    warnings.append(
                        f"Private MCP memory store '{pm.id}' on agent '{ag.id}' has empty mcp_server_id and no inline mcp_server."
                    )
                elif pm.mcp_server_id not in top_mcp_ids and pm.mcp_server_id not in ag_emb_ids:
                    warnings.append(
                        f"Private MCP memory store '{pm.id}' on agent '{ag.id}' references unresolved MCP server '{pm.mcp_server_id}'."
                    )

    for mem in bp.memory_stores:
        if mem.backend == "file":
            _, preload_warn = should_preload_memory_store(mem)
            if preload_warn:
                warnings.append(preload_warn)
        elif mem.backend == "mcp":
            if mem.mcp_server is not None:
                if not mem.mcp_server.id:
                    warnings.append(f"Shared MCP memory store '{mem.id}' has empty inline mcp_server.id.")
            elif not mem.mcp_server_id:
                warnings.append(f"Shared MCP memory store '{mem.id}' has empty mcp_server_id and no inline mcp_server.")
            elif mem.mcp_server_id not in top_mcp_ids:
                warnings.append(
                    f"Shared MCP memory store '{mem.id}' references unresolved top-level MCP server '{mem.mcp_server_id}'."
                )

    all_store_ids = set(shared_mem_ids) | {
        pm.id for ag in (bp.orchestrator, *bp.subagents) for pm in ag.private_memory
    }
    for flow in bp.memory_flows:
        if flow.source_memory_id not in all_store_ids:
            warnings.append(
                f"Memory flow '{flow.id}' references unknown source_memory_id '{flow.source_memory_id}'."
            )
        if flow.target_memory_id not in all_store_ids:
            warnings.append(
                f"Memory flow '{flow.id}' references unknown target_memory_id '{flow.target_memory_id}'."
            )
        if flow.source_memory_id == flow.target_memory_id:
            warnings.append(
                f"Memory flow '{flow.id}' has identical source_memory_id and target_memory_id ('{flow.source_memory_id}')."
            )
        if flow.executor_agent_id and flow.executor_agent_id not in agent_ids:
            warnings.append(
                f"Memory flow '{flow.id}' references unknown executor_agent_id '{flow.executor_agent_id}'."
            )

    for sa in bp.subagents:
        if sa.role_id and sa.role_id not in role_ids:
            warnings.append(
                f"Subagent '{sa.id}' references role_id '{sa.role_id}' which is not defined in blueprint roles."
            )

    if bp.topology.entry_node not in agent_ids:
        warnings.append(
            f"Topology entry_node '{bp.topology.entry_node}' is not a known agent id."
        )

    for cmd in bp.commands:
        if cmd.agent and cmd.agent.strip() and cmd.agent.strip() not in agent_ids:
            warnings.append(f"Command '/{cmd.id}' targets unknown agent '{cmd.agent}'.")
        for assigned_id in cmd.assigned_agents:
            if assigned_id and assigned_id.strip() and assigned_id.strip() not in agent_ids:
                warnings.append(
                    f"Command '/{cmd.id}' assigned_agents references unknown agent '{assigned_id}'."
                )

    for hk in bp.hooks:
        tgt = (hk.target_agent or "").strip()
        if tgt and tgt != "*" and tgt not in agent_ids:
            warnings.append(f"Hook '{hk.id}' targets unknown agent '{hk.target_agent}'.")

    for sk in bp.skills:
        if is_generic_skill_description(sk.description):
            warnings.append(
                f"Skill '{sk.id}' has a generic placeholder or empty description; "
                "write a specific trigger description (what it does and when to apply it) "
                "so agents load it reliably via progressive disclosure."
            )
        sk_slug = resolve_effective_skill_slug(sk)
        if sk.source_dir and sk.source_dir.strip():
            resolved_dir = resolve_skill_source_dir(sk.source_dir)
            if resolved_dir is None and not sk.files:
                warnings.append(
                    f"Skill '{sk.id}' has unresolved source_dir '{sk.source_dir}' and no embedded files."
                )
        bundle_files, effective_body = load_skill_bundle_files(sk, f"skills/{sk_slug}")
        missing_refs = find_missing_skill_references(bundle_files, effective_body)
        if missing_refs:
            warnings.append(
                f"Skill '{sk.id}' references missing bundled file(s): {', '.join(missing_refs)}."
            )

    if raw_edges:
        kept_ids = {e.id for e in bp.topology.edges}
        for idx, raw_e in enumerate(raw_edges):
            if isinstance(raw_e, TopologyEdge):
                eid, src, tgt = raw_e.id, raw_e.source, raw_e.target
            elif isinstance(raw_e, dict):
                eid = str(raw_e.get("id") or f"edge_{idx}")
                src = str(raw_e.get("source") or "")
                tgt = str(raw_e.get("target") or "")
            else:
                continue
            valid_agent_edge = src in agent_ids and tgt in agent_ids and src != tgt
            valid_skill_edge = (src in agent_ids and tgt in skill_ids) or (src in skill_ids and tgt in agent_ids)
            if (eid not in kept_ids) or (not valid_agent_edge and not valid_skill_edge):
                warnings.append(
                    f"Topology edge '{eid}' ({src} -> {tgt}) was pruned or deduplicated during normalization."
                )

    warnings.extend(detect_memory_grant_contradictions(bp))
    return warnings


def _extract_raw_edges_from_dict(data: Dict[str, Any]) -> Optional[List[Any]]:
    topo = data.get("topology")
    if isinstance(topo, dict) and isinstance(topo.get("edges"), list):
        return list(topo["edges"])
    return None


def _build_blueprint_response_payload(
    bp: AgentArchitecture,
    clean_yaml: str,
    action: str,
    file_path: Optional[Path] = None,
    warnings: Optional[List[str]] = None,
    saved: Optional[bool] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "status": "success",
        "action": action,
        "blueprint_id": bp.metadata.id,
        "name": bp.metadata.name,
        "version": bp.metadata.version,
        "file_path": str(file_path) if file_path is not None else None,
        "orchestrator_id": bp.orchestrator.id,
        "subagents": [sa.id for sa in bp.subagents],
        "roles": [r.id for r in bp.roles],
        "skills": [s.id for s in bp.skills],
        "commands": [c.id for c in bp.commands],
        "hooks": [h.id for h in bp.hooks],
        "subagents_count": len(bp.subagents),
        "warnings": warnings if warnings is not None else [],
        "yaml": clean_yaml,
        **_summarize_blueprint_mcps(bp),
        **_summarize_blueprint_memory(bp),
    }
    if saved is not None:
        payload["saved"] = saved
    return payload


def _save_blueprint_impl(
    blueprint_yaml: str = "",
    blueprint_spec: Optional[Union[Dict[str, Any], str]] = None,
    blueprint_id: str = "",
    overwrite: bool = True,
    previous_id: str = "",
    preserve_layout: bool = True,
    auto_layout: bool = True,
) -> str:
    _ensure_backend_ready()
    has_yaml = isinstance(blueprint_yaml, str) and bool(blueprint_yaml.strip())
    has_spec = blueprint_spec is not None and not (isinstance(blueprint_spec, str) and not blueprint_spec.strip())

    if has_yaml and has_spec:
        msg = "Provide either blueprint_yaml or blueprint_spec, not both."
        return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})
    if not has_yaml and not has_spec:
        msg = "Either blueprint_yaml or blueprint_spec must be provided."
        return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})

    if has_yaml:
        try:
            parsed = yaml_safe_load_sanitized(blueprint_yaml)
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Invalid YAML: {exc}", "errors": _format_validation_errors(exc)})
        if not isinstance(parsed, dict):
            msg = "blueprint_yaml must decode to a YAML mapping/object."
            return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})
        data = copy.deepcopy(parsed)
    else:
        try:
            parsed_spec = _parse_json_or_obj(blueprint_spec, "blueprint_spec", (dict,))
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})
        data = copy.deepcopy(parsed_spec)

    raw_edges = _extract_raw_edges_from_dict(data)

    clean_prev_id = ""
    if previous_id != "":
        try:
            clean_prev_id = validate_safe_slug_id(previous_id, "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    if blueprint_id != "":
        try:
            clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

        raw_meta = data.get("metadata")
        if raw_meta is None:
            data["metadata"] = {"id": clean_bp_id, "name": clean_bp_id.replace("-", " ").title()}
        elif not isinstance(raw_meta, dict):
            msg = "metadata must be an object."
            return json.dumps({"status": "error", "message": msg, "errors": [{"loc": ["metadata"], "msg": msg, "type": "type_error"}]})
        else:
            meta_copy = dict(raw_meta)
            meta_id = meta_copy.get("id")
            if meta_id is None or (isinstance(meta_id, str) and not meta_id.strip()):
                meta_copy["id"] = clean_bp_id
                data["metadata"] = meta_copy
            elif str(meta_id).strip() != clean_bp_id:
                msg = f"blueprint_id '{clean_bp_id}' does not match metadata.id '{meta_id}'."
                return json.dumps({
                    "status": "error",
                    "message": msg,
                    "errors": [{"loc": ["metadata", "id"], "msg": msg, "type": "value_mismatch"}],
                })

    try:
        bp = AgentArchitecture.model_validate(data)
    except (ValidationError, ValueError) as exc:
        return json.dumps({
            "status": "error",
            "message": f"Schema validation failed: {exc}",
            "errors": _format_validation_errors(exc),
        })

    existing = _storage_get_blueprint(bp.metadata.id)
    if existing is not None and not overwrite:
        msg = f"Blueprint `{bp.metadata.id}` already exists and overwrite=False."
        return json.dumps({
            "status": "error",
            "code": "already_exists",
            "message": msg,
            "errors": [{"loc": ["metadata", "id"], "msg": msg, "type": "already_exists"}],
        })

    existing_layout: Optional[VisualLayout] = existing[0].visual_layout if existing else None
    if existing_layout is None and clean_prev_id:
        prev_found = _storage_get_blueprint(clean_prev_id)
        if prev_found:
            existing_layout = prev_found[0].visual_layout

    _ensure_visual_layout(
        bp,
        existing_layout=existing_layout,
        preserve_existing=preserve_layout,
        prune_stale=False,
        auto_populate=auto_layout,
    )
    bp.normalize_topology_edges()
    warnings = _collect_blueprint_warnings(bp, raw_edges)
    saved_bp, clean_yaml, target_path = _storage_save_blueprint(bp)

    if clean_prev_id and clean_prev_id != saved_bp.metadata.id:
        _storage_delete_blueprint(clean_prev_id)

    payload = _build_blueprint_response_payload(
        saved_bp,
        clean_yaml=clean_yaml,
        action="updated" if existing else "created",
        file_path=target_path,
        warnings=warnings,
    )
    return json.dumps(payload, indent=2)


@mcp_server.tool()
def list_architecture_patterns() -> str:
    """List the 7 canonical agentic architecture patterns with trade-offs, capabilities, and default configs.

    Returns:
        JSON string describing all 7 canonical patterns and their default pattern_config parameters.
    """
    _ensure_backend_ready()
    canonical = list_pattern_definitions(include_legacy=False)
    patterns_out = [
        {
            "id": p.id,
            "name": p.name,
            "category": p.category,
            "tagline": p.tagline,
            "summary": p.summary,
            "control_topology": p.control_topology,
            "communication_mechanism": p.communication_mechanism,
            "core_strength": p.core_strength,
            "key_tradeoff": p.key_tradeoff,
            "capability_pills": p.capability_pills,
            "default_pattern_config": compact_pattern_config_dict(p.id, p.default_pattern_config),
        }
        for p in canonical
    ]
    return json.dumps({"count": len(patterns_out), "patterns": patterns_out}, indent=2)


@mcp_server.tool()
def list_mcp_catalog(workspace_dir: str = "") -> str:
    """List all available MCP server presets and host-detected MCP servers.

    Args:
        workspace_dir: Optional workspace directory to scan for local mcp.json files.

    Returns:
        JSON string containing the list of available MCP servers with their IDs, descriptions, and commands.
    """
    _ensure_backend_ready()
    target_path = Path(workspace_dir) if workspace_dir else ROOT_DIR
    servers = get_all_available_mcp_servers(target_path)
    output = [
        {
            "id": s.id,
            "description": s.description,
            "transport": s.transport,
            "command": s.command,
            "args": s.args,
            **({"cwd": s.cwd} if s.cwd else {}),
            **({"url": s.url} if s.url else {}),
            **({"timeout": s.timeout} if s.timeout is not None else {}),
            "env": {k: "***" if "token" in k.lower() or "key" in k.lower() else v for k, v in s.env.items()},
        }
        for s in servers
    ]
    return json.dumps({"count": len(output), "mcp_servers": output}, indent=2)


@mcp_server.tool()
def list_blueprints_and_tasks() -> str:
    """List all architecture blueprints and benchmark tasks available in HarnessForge.

    Returns:
        JSON string summarizing all existing blueprints and benchmark tasks.
    """
    _ensure_backend_ready()
    bps = list_blueprints()
    tasks = list_tasks()
    return json.dumps(
        {
            "blueprints": [
                {
                    "id": bp.metadata.id,
                    "name": bp.metadata.name,
                    "version": bp.metadata.version,
                    "description": bp.metadata.description,
                    "orchestrator": bp.orchestrator.id,
                    "subagents": [sa.id for sa in bp.subagents],
                    **_summarize_blueprint_mcps(bp),
                }
                for bp in bps
            ],
            "benchmark_tasks": [
                {
                    "id": t.id,
                    "name": t.name,
                    "description": t.description,
                    "verifiers_count": len(t.verifiers),
                }
                for t in tasks
            ],
        },
        indent=2,
    )


@mcp_server.tool()
def inspect_blueprint(blueprint_id: str) -> str:
    """Get full details and raw YAML of a specific architecture blueprint.

    Args:
        blueprint_id: Blueprint ID (e.g. 'technical-business-analyst').

    Returns:
        Raw YAML representation, parsed blueprint schema, and metadata of the blueprint.
    """
    _ensure_backend_ready()
    try:
        clean_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "error": str(exc), "message": str(exc)})
    found = _storage_get_blueprint(clean_id)
    if not found:
        msg = f"Blueprint `{clean_id}` not found."
        return json.dumps({"status": "error", "error": msg, "message": msg})
    bp, raw_yaml, path = found
    return json.dumps(
        {
            "status": "success",
            "id": bp.metadata.id,
            "name": bp.metadata.name,
            "version": bp.metadata.version,
            "description": bp.metadata.description,
            "file_path": str(path),
            "yaml": raw_yaml,
            "orchestrator": bp.orchestrator.id,
            "subagents": [sa.id for sa in bp.subagents],
            "roles": [r.id for r in bp.roles],
            "skills": [s.id for s in bp.skills],
            "commands": [c.id for c in bp.commands],
            "hooks": [h.id for h in bp.hooks],
            "topology": bp.topology.model_dump(mode="json"),
            "blueprint": bp.model_dump(mode="json"),
            **_summarize_blueprint_mcps(bp),
            **_summarize_blueprint_memory(bp),
        },
        indent=2,
    )


def _resolve_independent_mcps_payload(
    raw_indep: Any,
    param_name: str,
    resolved_by_id: Dict[str, MCPServerSpec],
    requested_mcps: List[str],
    explicit_assigned_agents: Dict[str, List[str]],
) -> None:
    indep_items: List[tuple[str, Any, Optional[List[str]]]] = []
    if isinstance(raw_indep, dict):
        if isinstance(raw_indep.get("mcpServers"), dict):
            for k, v in raw_indep["mcpServers"].items():
                assigned = v.get("assigned_agents") if isinstance(v, dict) else None
                indep_items.append((str(k).strip(), v, assigned if isinstance(assigned, list) else None))
        elif isinstance(raw_indep.get("mcp"), dict):
            for k, v in raw_indep["mcp"].items():
                assigned = v.get("assigned_agents") if isinstance(v, dict) else None
                indep_items.append((str(k).strip(), v, assigned if isinstance(assigned, list) else None))
        elif "id" in raw_indep or any(k in raw_indep for k in _MCP_CONFIG_KEYS):
            assigned = raw_indep.get("assigned_agents")
            indep_items.append(
                (
                    str(raw_indep.get("id") or "").strip(),
                    raw_indep,
                    assigned if isinstance(assigned, list) else None,
                )
            )
        else:
            for k, v in raw_indep.items():
                assigned = v.get("assigned_agents") if isinstance(v, dict) else None
                indep_items.append((str(k).strip(), v, assigned if isinstance(assigned, list) else None))
    elif isinstance(raw_indep, list):
        for item in raw_indep:
            if isinstance(item, dict) and isinstance(item.get("mcpServers"), dict):
                for k, v in item["mcpServers"].items():
                    assigned = v.get("assigned_agents") if isinstance(v, dict) else None
                    indep_items.append((str(k).strip(), v, assigned if isinstance(assigned, list) else None))
            elif isinstance(item, dict) and isinstance(item.get("mcp"), dict):
                for k, v in item["mcp"].items():
                    assigned = v.get("assigned_agents") if isinstance(v, dict) else None
                    indep_items.append((str(k).strip(), v, assigned if isinstance(assigned, list) else None))
            elif isinstance(item, dict):
                assigned = item.get("assigned_agents")
                indep_items.append(
                    (
                        str(item.get("id") or "").strip(),
                        item,
                        assigned if isinstance(assigned, list) else None,
                    )
                )
            else:
                indep_items.append(("", item, None))
    else:
        raise ValueError(f"{param_name} must be a JSON list or object.")

    for fb_id, entry_obj, assigned in indep_items:
        spec = _resolve_mcp_entry(entry_obj, fallback_id=fb_id)
        resolved_by_id[spec.id] = spec
        if spec.id not in requested_mcps:
            requested_mcps.append(spec.id)
        if assigned is not None:
            explicit_assigned_agents[spec.id] = [str(a).strip() for a in assigned if str(a).strip()]


def _parse_embedded_mcps_payload(raw_emb: Any) -> tuple[List[tuple[str, str, Any]], set[str]]:
    """Parse embedded_mcp_servers_json into `(agent_key, fallback_mcp_id, raw_spec)` entries + seen agent keys."""
    emb_pairs: List[tuple[str, str, Any]] = []
    seen_agents: set[str] = set()

    def _consume_list_item(item: Any) -> None:
        if not isinstance(item, dict):
            raise ValueError("Each item in embedded_mcp_servers_json list must be an object.")
        ag_key = str(item.get("agent_id") or item.get("owner_agent_id") or "").strip()
        if not ag_key:
            raise ValueError("Each item in embedded_mcp_servers_json list must specify 'agent_id'.")
        seen_agents.add(ag_key)
        if "embedded_mcp_servers" in item or "mcp_servers" in item:
            nested = item["embedded_mcp_servers"] if "embedded_mcp_servers" in item else item["mcp_servers"]
            if not isinstance(nested, list):
                raise ValueError(f"Embedded MCP list for agent '{ag_key}' must be a JSON array.")
            for sub_it in nested:
                if isinstance(sub_it, dict) and isinstance(sub_it.get("mcpServers"), dict):
                    for mk, mv in sub_it["mcpServers"].items():
                        emb_pairs.append((ag_key, str(mk).strip(), mv))
                elif isinstance(sub_it, dict) and isinstance(sub_it.get("mcp"), dict):
                    for mk, mv in sub_it["mcp"].items():
                        emb_pairs.append((ag_key, str(mk).strip(), mv))
                else:
                    emb_pairs.append((ag_key, "", sub_it))
        elif "mcp_server" in item:
            emb_pairs.append((ag_key, "", item["mcp_server"]))
        elif "config" in item and isinstance(item["config"], dict):
            cfg_copy = dict(item["config"])
            fb_id = str(cfg_copy.get("id") or item.get("id") or item.get("mcp_id") or "").strip()
            if "id" not in cfg_copy and fb_id:
                cfg_copy["id"] = fb_id
            emb_pairs.append((ag_key, fb_id, cfg_copy))
        elif isinstance(item.get("mcpServers"), dict):
            for mk, mv in item["mcpServers"].items():
                emb_pairs.append((ag_key, str(mk).strip(), mv))
        elif isinstance(item.get("mcp"), dict):
            for mk, mv in item["mcp"].items():
                emb_pairs.append((ag_key, str(mk).strip(), mv))
        else:
            cleaned_item = {k: v for k, v in item.items() if k not in ("agent_id", "owner_agent_id")}
            fb_id = str(cleaned_item.get("id") or item.get("mcp_id") or "").strip()
            if "id" not in cleaned_item and fb_id:
                cleaned_item["id"] = fb_id
            emb_pairs.append((ag_key, fb_id, cleaned_item))

    if isinstance(raw_emb, dict):
        if "agent_id" in raw_emb or "owner_agent_id" in raw_emb:
            _consume_list_item(raw_emb)
        else:
            for raw_ag_key, val in raw_emb.items():
                ag_key = str(raw_ag_key).strip()
                if not ag_key:
                    raise ValueError("Agent key in embedded_mcp_servers_json cannot be empty.")
                seen_agents.add(ag_key)
                if isinstance(val, list):
                    for it in val:
                        if isinstance(it, dict) and isinstance(it.get("mcpServers"), dict):
                            for mk, mv in it["mcpServers"].items():
                                emb_pairs.append((ag_key, str(mk).strip(), mv))
                        elif isinstance(it, dict) and isinstance(it.get("mcp"), dict):
                            for mk, mv in it["mcp"].items():
                                emb_pairs.append((ag_key, str(mk).strip(), mv))
                        else:
                            emb_pairs.append((ag_key, "", it))
                elif isinstance(val, dict):
                    if isinstance(val.get("mcpServers"), dict):
                        for mk, mv in val["mcpServers"].items():
                            emb_pairs.append((ag_key, str(mk).strip(), mv))
                    elif isinstance(val.get("mcp"), dict):
                        for mk, mv in val["mcp"].items():
                            emb_pairs.append((ag_key, str(mk).strip(), mv))
                    elif "id" in val or any(k in val for k in _MCP_CONFIG_KEYS):
                        emb_pairs.append((ag_key, "", val))
                    else:
                        for mk, mv in val.items():
                            emb_pairs.append((ag_key, str(mk).strip(), mv))
                else:
                    emb_pairs.append((ag_key, "", val))
    elif isinstance(raw_emb, list):
        for item in raw_emb:
            _consume_list_item(item)
    else:
        raise ValueError("embedded_mcp_servers_json must be a JSON object or list.")

    return emb_pairs, seen_agents


@mcp_server.tool()
def describe_and_build_system(
    description: str = "",
    target_harness: str = "antigravity",
    topology_pattern: str = "generator-verifier-loop",
    mcp_servers: str = "",
    system_id: str = "",
    system_name: str = "",
    embedded_mcp_servers_json: Union[str, Dict[str, Any], List[Any]] = "",
    independent_mcp_servers_json: Union[str, Dict[str, Any], List[Any]] = "",
    mcp_configs_json: Union[str, Dict[str, Any], List[Any]] = "",
    mcp_server_ids: str = "",
    orchestrator_id: str = "",
    orchestrator_json: Union[Dict[str, Any], str] = "",
    subagents_json: Union[List[Dict[str, Any]], str] = "",
    roles_json: Union[List[Dict[str, Any]], str] = "",
    skills_json: Union[List[Dict[str, Any]], str] = "",
    commands_json: Union[List[Dict[str, Any]], str] = "",
    hooks_json: Union[List[Dict[str, Any]], str] = "",
    edges_json: Union[List[Dict[str, Any]], str] = "",
    topology_json: Union[Dict[str, Any], str] = "",
    blueprint_spec_json: Union[Dict[str, Any], str] = "",
    enforcement_mode: str = "dual",
    version: str = "1.0.0",
    tags_json: Union[List[str], str] = "",
    visual_layout_json: Union[Dict[str, Any], str] = "",
    save: bool = True,
    pattern_config_json: Union[Dict[str, Any], str] = "",
    memory_stores_json: Union[List[Dict[str, Any]], str] = "",
    memory_flows_json: Union[List[Dict[str, Any]], str] = "",
    auto_generate_memory_skills: Optional[bool] = None,
) -> str:
    """Design and build a HarnessForge AgentArchitecture blueprint from a description or full custom specification.

    Supports canonical pattern scaffolding (`orchestrator-workers`, `gated-verification`, `planner-worker`,
    `artifact-only-pipeline`, `swarm-p2p`, `debate-consensus`, `neuro-symbolic`), classic template scaffolding,
    and full custom multi-agent systems (custom orchestrator, subagents, roles, skills, commands, hooks,
    topology edges, pattern_config_json, and independent/embedded MCP servers). By default (`save=True`),
    persists the validated blueprint directly to disk so it can be immediately inspected or compiled.

    Args:
        description: Plain-English description of the multi-agent system, its purpose, roles, and workflow.
        target_harness: Primary target harness ('antigravity', 'claude_code', 'opencode', or 'opencode_v2').
        topology_pattern: Workflow pattern (7 canonical patterns or 6 classic patterns).
        mcp_servers: Comma-separated list of independent MCP server IDs (e.g. 'code-graph, sqlite, yahoofinance').
        system_id: Optional safe slug ID for the architecture. If empty, derived from description/spec.
        system_name: Optional human-readable name for the architecture.
        embedded_mcp_servers_json: Optional JSON dict/object or list defining private per-agent embedded MCP servers (supports 'orchestrator' alias).
        independent_mcp_servers_json: Optional JSON list or {"mcpServers": {...}} dict of independent MCP server configs with optional 'assigned_agents'.
        mcp_configs_json: Optional alias for independent_mcp_servers_json.
        mcp_server_ids: Optional alias for mcp_servers comma-separated IDs.
        orchestrator_id: Optional custom orchestrator ID override.
        orchestrator_json: Optional custom orchestrator configuration dict/JSON.
        subagents_json: Optional list/JSON array of custom SubagentSpec dicts.
        roles_json: Optional list/JSON array of RoleSpec dicts.
        skills_json: Optional list/JSON array of SkillSpec dicts (each may include optional `files`: [{"path", "content", "encoding", "executable"}]).
        commands_json: Optional list/JSON array of CommandSpec dicts.
        hooks_json: Optional list/JSON array of HookSpec dicts.
        edges_json: Optional list/JSON array of TopologyEdge dicts.
        topology_json: Optional TopologySpec dict/JSON.
        blueprint_spec_json: Optional base AgentArchitecture dict/JSON overlaid by explicit arguments.
        enforcement_mode: Topology enforcement mode ('dual', 'prompt', or 'hook').
        version: Semantic version string (default '1.0.0').
        tags_json: Optional list/JSON array of tag strings.
        visual_layout_json: Optional VisualLayout dict/JSON (`{"nodes": {...}}`).
        save: Persist the blueprint to disk when True (default); run in-memory dry-run when False.
        pattern_config_json: Optional PatternConfig overrides dict/JSON for canonical/classic pattern capabilities.

    Returns:
        JSON string containing status, persistence info, blueprint metadata, MCP summaries, warnings, and YAML.
    """
    _ensure_backend_ready()

    valid_harnesses = ("antigravity", "claude_code", "opencode", "opencode_v2")
    if target_harness not in valid_harnesses:
        return json.dumps(
            {
                "status": "error",
                "message": f"Invalid target_harness `{target_harness}`. Must be one of {list(valid_harnesses)}.",
            }
        )

    try:
        base_spec = _parse_json_or_obj(blueprint_spec_json, "blueprint_spec_json", (dict,)) or {}
        orch_override = _parse_json_or_obj(orchestrator_json, "orchestrator_json", (dict,))
        subagents_override = _parse_json_or_obj(subagents_json, "subagents_json", (list,))
        roles_override = _parse_json_or_obj(roles_json, "roles_json", (list,))
        skills_override = _parse_json_or_obj(skills_json, "skills_json", (list,))
        commands_override = _parse_json_or_obj(commands_json, "commands_json", (list,))
        hooks_override = _parse_json_or_obj(hooks_json, "hooks_json", (list,))
        edges_override = _parse_json_or_obj(edges_json, "edges_json", (list,))
        topology_override = _parse_json_or_obj(topology_json, "topology_json", (dict,))
        tags_override = _parse_json_or_obj(tags_json, "tags_json", (list,))
        layout_override = _parse_json_or_obj(visual_layout_json, "visual_layout_json", (dict,))
        pattern_config_override = _parse_json_or_obj(pattern_config_json, "pattern_config_json", (dict,))
        memory_stores_override = _parse_json_or_obj(memory_stores_json, "memory_stores_json", (list,))
        memory_flows_override = _parse_json_or_obj(memory_flows_json, "memory_flows_json", (list,))
        raw_indep_primary = _parse_json_or_obj(
            independent_mcp_servers_json, "independent_mcp_servers_json", (dict, list)
        )
        raw_indep_alias = _parse_json_or_obj(mcp_configs_json, "mcp_configs_json", (dict, list))
        raw_emb = _parse_json_or_obj(embedded_mcp_servers_json, "embedded_mcp_servers_json", (dict, list))
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    base_meta = base_spec.get("metadata") if isinstance(base_spec.get("metadata"), dict) else {}
    effective_desc = description.strip() if description.strip() else str(base_meta.get("description") or "").strip()

    # Validate explicit system_id or derive safe slug ID
    if system_id != "":
        try:
            clean_id = validate_safe_slug_id(system_id, "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})
    elif isinstance(base_meta.get("id"), str) and base_meta["id"].strip():
        try:
            clean_id = validate_safe_slug_id(base_meta["id"], "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})
    else:
        derived_id = (
            re.sub(r"[^a-z0-9_-]+", "-", effective_desc.split(".")[0].strip().lower()[:32]).strip("-")
            if effective_desc
            else "agentic-system-custom"
        )
        if not derived_id:
            derived_id = "agentic-system-custom"
        try:
            clean_id = validate_safe_slug_id(derived_id, "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    display_name = (
        system_name.strip()
        if system_name.strip()
        else (str(base_meta.get("name") or "").strip() or clean_id.replace("-", " ").title())
    )
    effective_version = (
        version.strip()
        if (version and version.strip() and version.strip() != "1.0.0")
        else (str(base_meta.get("version") or "").strip() or "1.0.0")
    )

    # Parse requested independent MCP IDs and configs
    combined_mcp_str = ",".join(
        part for part in (mcp_servers, mcp_server_ids) if isinstance(part, str) and part.strip()
    )
    requested_mcps = list(dict.fromkeys(m.strip() for m in combined_mcp_str.split(",") if m.strip()))
    resolved_by_id: Dict[str, MCPServerSpec] = {m: resolve_mcp_spec(m) for m in requested_mcps}
    explicit_assigned_agents: Dict[str, List[str]] = {}

    for raw_indep_obj, p_name in (
        (raw_indep_primary, "independent_mcp_servers_json"),
        (raw_indep_alias, "mcp_configs_json"),
    ):
        if raw_indep_obj is not None:
            try:
                _resolve_independent_mcps_payload(
                    raw_indep_obj,
                    p_name,
                    resolved_by_id,
                    requested_mcps,
                    explicit_assigned_agents,
                )
            except Exception as exc:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Invalid independent MCP entry: {exc}",
                        "errors": _format_validation_errors(exc),
                    }
                )

    # Combine top-level MCPs from base_spec (preserving any duplicates for schema validation) + resolved_by_id
    base_top_mcps: List[Any] = []
    if isinstance(base_spec.get("mcp_servers"), list):
        for entry in base_spec["mcp_servers"]:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip() in resolved_by_id:
                base_top_mcps.append(resolved_by_id[entry["id"].strip()].model_dump(mode="python"))
            else:
                base_top_mcps.append(copy.deepcopy(entry))
    seen_base_mcp_ids = {
        str(m.get("id")).strip()
        for m in base_top_mcps
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"].strip()
    }
    for mid, spec in resolved_by_id.items():
        if mid not in seen_base_mcp_ids:
            base_top_mcps.append(spec.model_dump(mode="python"))

    has_custom_spec = bool(
        base_spec
        or orch_override is not None
        or subagents_override is not None
        or roles_override is not None
        or skills_override is not None
        or commands_override is not None
        or hooks_override is not None
        or edges_override is not None
        or topology_override is not None
        or orchestrator_id.strip()
    )

    default_orch_models = {
        "antigravity": "gemini-4-argon-medium",
        "claude_code": "claude-3-5-sonnet-20241022",
        "opencode": DEFAULT_MODEL_TIER_MAP["opencode"]["default"],
        "opencode_v2": DEFAULT_MODEL_TIER_MAP["opencode"]["default"],
    }
    default_subagent_models = {
        "antigravity": "gemini-4-argon-high",
        "claude_code": "claude-3-5-sonnet-20241022",
        "opencode": DEFAULT_MODEL_TIER_MAP["opencode"]["coding"],
        "opencode_v2": DEFAULT_MODEL_TIER_MAP["opencode"]["coding"],
    }
    default_verifier_models = {
        "antigravity": "gemini-4-neon-high",
        "claude_code": "claude-3-5-sonnet-20241022",
        "opencode": DEFAULT_MODEL_TIER_MAP["opencode"]["reasoning"],
        "opencode_v2": DEFAULT_MODEL_TIER_MAP["opencode"]["reasoning"],
    }
    harness_tier_defaults = DEFAULT_MODEL_TIER_MAP.get(canonical_model_harness(target_harness), {})  # type: ignore[arg-type]

    # Resolve topology pattern & enforcement mode
    topo_raw: Dict[str, Any] = copy.deepcopy(base_spec.get("topology")) if isinstance(base_spec.get("topology"), dict) else {}
    if topology_override is not None:
        topo_raw = _deep_merge_dicts(topo_raw, topology_override)

    valid_topology_patterns = [
        *LEGACY_TOPOLOGY_PATTERNS,
        *CANONICAL_TOPOLOGY_PATTERNS,
    ]
    if "pattern" in topo_raw and topo_raw["pattern"]:
        pattern_val = str(topo_raw["pattern"])
    else:
        pattern_val = topology_pattern if topology_pattern in valid_topology_patterns else "generator-verifier-loop"

    merged_pattern_cfg: Dict[str, Any] = (
        copy.deepcopy(topo_raw.get("pattern_config"))
        if isinstance(topo_raw.get("pattern_config"), dict)
        else {}
    )
    if pattern_config_override is not None:
        merged_pattern_cfg = _deep_merge_dicts(merged_pattern_cfg, pattern_config_override)

    if pattern_val in CANONICAL_TOPOLOGY_PATTERNS and not has_custom_spec:
        try:
            blueprint = build_blueprint_from_pattern(
                pattern_id=pattern_val,
                blueprint_id=clean_id,
                name=display_name,
                description=effective_desc or None,
                target_harness=target_harness,  # type: ignore[arg-type]
                pattern_config_overrides=merged_pattern_cfg or None,
                version=effective_version,
            )
        except (ValidationError, ValueError) as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Canonical pattern scaffolding failed: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )
        if enforcement_mode and enforcement_mode != blueprint.topology.enforcement_mode:
            blueprint.topology.enforcement_mode = enforcement_mode  # type: ignore[assignment]
        if tags_override is not None:
            blueprint.metadata.tags = [str(t).strip() for t in tags_override if str(t).strip()]
        elif requested_mcps and "mcp" not in blueprint.metadata.tags:
            blueprint.metadata.tags.append("mcp")
        if base_top_mcps:
            try:
                blueprint.mcp_servers = [MCPServerSpec.model_validate(m) for m in base_top_mcps]
                if not explicit_assigned_agents and requested_mcps:
                    for mid in requested_mcps:
                        if mid not in blueprint.orchestrator.mcp_servers:
                            blueprint.orchestrator.mcp_servers.append(mid)
                        for sa in blueprint.subagents:
                            if mid not in sa.mcp_servers:
                                sa.mcp_servers.append(mid)
            except (ValidationError, ValueError) as exc:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Invalid MCP server configuration: {exc}",
                        "errors": _format_validation_errors(exc),
                    }
                )
        if layout_override is not None and isinstance(layout_override.get("nodes"), dict):
            for k, v in layout_override["nodes"].items():
                blueprint.visual_layout.nodes[str(k)] = NodePosition.model_validate(v)
        if memory_stores_override is not None:
            try:
                blueprint.memory_stores = [MemoryStoreSpec.model_validate(m) for m in memory_stores_override]
            except (ValidationError, ValueError) as exc:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Invalid memory_stores_json: {exc}",
                        "errors": _format_validation_errors(exc),
                    }
                )
        if memory_flows_override is not None:
            try:
                blueprint.memory_flows = [MemoryFlowSpec.model_validate(f) for f in memory_flows_override]
            except (ValidationError, ValueError) as exc:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Invalid memory_flows_json: {exc}",
                        "errors": _format_validation_errors(exc),
                    }
                )
        if auto_generate_memory_skills is not None:
            blueprint.auto_generate_memory_skills = bool(auto_generate_memory_skills)
        raw_edges_for_warnings = None
    else:
        # Build subagents list (custom spec, solo empty, or legacy 4-template heuristics)
        raw_subagents_spec: Optional[List[Any]] = None
        if subagents_override is not None:
            raw_subagents_spec = subagents_override
        elif isinstance(base_spec.get("subagents"), list):
            raw_subagents_spec = base_spec["subagents"]

        if raw_subagents_spec is not None:
            subagent_dicts: List[Dict[str, Any]] = []
            for sa_item in raw_subagents_spec:
                if not isinstance(sa_item, dict):
                    return json.dumps(
                        {
                            "status": "error",
                            "message": "Each subagent entry must be an object.",
                            "errors": [{"loc": ["subagents"], "msg": "Each subagent entry must be an object.", "type": "type_error"}],
                        }
                    )
                sa_dict = copy.deepcopy(sa_item)
                sa_model = str(sa_dict.get("model") or "coding").strip() or "coding"
                sa_dict.setdefault("model", sa_model)
                if "harness_models" not in sa_dict and sa_model in harness_tier_defaults:
                    sa_dict["harness_models"] = {target_harness: harness_tier_defaults[sa_model]}
                subagent_dicts.append(sa_dict)
        elif pattern_val == "solo":
            subagent_dicts = []
        else:
            desc_lower = effective_desc.lower()
            is_financial = any(m in requested_mcps for m in ["sqlite", "yahoofinance"]) or "financial" in desc_lower
            is_tdd = "tdd" in desc_lower or "test-driven" in desc_lower or "user story" in desc_lower
            is_security = (
                "security" in desc_lower
                or "bugfix" in desc_lower
                or "triage" in desc_lower
                or "code-graph" in requested_mcps
            )

            if is_financial:
                template_subagents = [
                    SubagentSpec(
                        id="market_data_collector",
                        name="Market Data & News Ingestion Analyst",
                        role="Uses yahoofinance and sqlite MCPs to fetch ticker history, earnings reports, and historical news.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Fetch stock price history, company metrics, and recent news articles via Yahoo Finance and SQLite MCP tools. Never fabricate financial data.",
                        tools=["read", "grep", "glob"],
                        mcp_servers=[m for m in requested_mcps if m in ["sqlite", "yahoofinance"]],
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": True},
                        max_turns=15,
                    ),
                    SubagentSpec(
                        id="correlation_analyst",
                        name="Financial Correlation & Anomaly Analyst",
                        role="Correlates historical price movements with news sentiment and macro events, storing findings in SQLite.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Analyze ingested financial data for anomalies and correlations with published news. Formulate structured insight tables and charts.",
                        tools=["read", "write", "edit", "grep"],
                        mcp_servers=[m for m in requested_mcps if m in ["sqlite"]],
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=20,
                    ),
                    SubagentSpec(
                        id="report_qa_auditor",
                        name="Financial Report QA & Verification Auditor",
                        role="Verifies calculations, source citations, and outputs against deterministic accuracy checks.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Audit all generated financial findings. Verify numbers against SQLite queries and confirm zero hallucinated tickers.",
                        tools=["read", "bash"],
                        mcp_servers=[m for m in requested_mcps if m in ["sqlite"]],
                        permissions={"allow_shell": True, "allow_write": False, "allow_network": False},
                        max_turns=12,
                    ),
                ]
            elif is_tdd:
                template_subagents = [
                    SubagentSpec(
                        id="test_suite_author",
                        name="TDD Test Suite Author (Red Phase)",
                        role="Reads user stories and acceptance criteria, then drafts comprehensive pytest suites before implementation begins.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Write comprehensive, failing unit and integration tests based on the user story acceptance criteria. Strictly follow TDD Red Phase.",
                        tools=["read", "write", "edit", "grep", "glob"],
                        mcp_servers=[m for m in requested_mcps if m != "stitch"],
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=15,
                    ),
                    SubagentSpec(
                        id="feature_developer",
                        name="Feature Implementation Developer (Green Phase)",
                        role="Implements minimal clean code to make all test cases pass without modifying the tests.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Implement the requested functions and classes to pass all authored tests. Do not touch test files.",
                        tools=["read", "write", "edit", "grep", "glob"],
                        mcp_servers=[m for m in requested_mcps if m != "stitch"],
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=25,
                    ),
                    SubagentSpec(
                        id="refactor_and_verifier",
                        name="TDD Refactorer & Coverage Verifier (Refactor Phase)",
                        role="Runs pytest suites, audits code coverage, refactors code for cleanliness, and validates final pass verdict.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Run pytest -v inside the sandbox, verify 100% test pass rate and high coverage, and refactor for maintainability.",
                        tools=["read", "write", "edit", "bash"],
                        mcp_servers=[m for m in requested_mcps],
                        permissions={"allow_shell": True, "allow_write": True, "allow_network": False},
                        max_turns=15,
                    ),
                ]
            elif is_security:
                template_subagents = [
                    SubagentSpec(
                        id="code_graph_architect",
                        name="Codebase AST & Impact Auditor",
                        role="Uses code-graph MCP to inspect AST nodes, call graphs, and dead code to locate vulnerable entrypoints.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Inspect the codebase using code-graph MCP tools. Map function call trees, data flow, and identify vulnerability blast radius.",
                        tools=["read", "grep", "glob"],
                        mcp_servers=[m for m in requested_mcps if m == "code-graph"],
                        permissions={"allow_shell": False, "allow_write": False, "allow_network": False},
                        max_turns=15,
                    ),
                    SubagentSpec(
                        id="security_patch_engineer",
                        name="Security Patch & Bugfix Engineer",
                        role="Applies targeted, least-intrusive patches to fix identified security vulnerabilities and bugs.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Implement precise security patches and bugfixes. Ensure no regressions in existing functionality.",
                        tools=["read", "write", "edit", "grep", "glob"],
                        mcp_servers=[m for m in requested_mcps if m == "code-graph"],
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=20,
                    ),
                    SubagentSpec(
                        id="regression_security_verifier",
                        name="Regression & Static Audit Verifier",
                        role="Executes pytest suites, AST validation, and security regression checks to ensure zero vulnerabilities remain.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Run pytest -v, execute AST static checks, and verify that the security issue is resolved with zero side effects.",
                        tools=["read", "bash"],
                        mcp_servers=[m for m in requested_mcps if m == "code-graph"],
                        permissions={"allow_shell": True, "allow_write": False, "allow_network": False},
                        max_turns=12,
                    ),
                ]
            else:
                template_subagents = [
                    SubagentSpec(
                        id="specialist_investigator",
                        name="Domain Specialist & Investigator",
                        role="Explores requirements, analyzes inputs, and utilizes assigned MCP servers.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Investigate inputs and utilize assigned MCP tools to formulate the core plan.",
                        tools=["read", "grep", "glob"],
                        mcp_servers=requested_mcps,
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=15,
                    ),
                    SubagentSpec(
                        id="implementation_specialist",
                        name="Implementation Specialist",
                        role="Executes the planned changes with write access.",
                        model="coding",
                        harness_models={target_harness: default_subagent_models.get(target_harness, "default")},
                        system_prompt="Implement deliverables accurately according to the plan.",
                        tools=["read", "write", "edit", "grep", "glob"],
                        mcp_servers=requested_mcps,
                        permissions={"allow_shell": False, "allow_write": True, "allow_network": False},
                        max_turns=20,
                    ),
                    SubagentSpec(
                        id="quality_verifier",
                        name="Quality & Test Verifier",
                        role="Validates outputs and runs verification checks.",
                        model="reasoning",
                        harness_models={target_harness: default_verifier_models.get(target_harness, "default")},
                        system_prompt="Audit deliverables and execute verification tests to ensure quality.",
                        tools=["read", "bash"],
                        mcp_servers=requested_mcps,
                        permissions={"allow_shell": True, "allow_write": False, "allow_network": False},
                        max_turns=12,
                    ),
                ]
            subagent_dicts = [sa.model_dump(mode="python") for sa in template_subagents]

        # Build orchestrator dict
        base_orch_raw: Dict[str, Any] = (
            copy.deepcopy(base_spec.get("orchestrator")) if isinstance(base_spec.get("orchestrator"), dict) else {}
        )
        if orch_override is not None:
            base_orch_raw = _deep_merge_dicts(base_orch_raw, orch_override)

        if has_custom_spec:
            orch_id_val = (
                orchestrator_id.strip()
                or str(base_orch_raw.get("id") or "").strip()
                or "root_orchestrator"
            )
            default_sub_summary = "\n".join(
                f"{i + 1}. Delegate to `{sa.get('id', f'subagent_{i+1}')}`: {sa.get('role', '')}"
                for i, sa in enumerate(subagent_dicts)
            )
            default_orch_prompt = (
                f"You are the Lead Orchestrator for {display_name}.\n"
                + (f"Description: {effective_desc}\n" if effective_desc else "")
                + (f"Delegate across specialist subagents:\n{default_sub_summary}\n" if default_sub_summary else "")
            ).strip()
            orch_model_val = str(base_orch_raw.get("model") or "default").strip() or "default"
            orch_dict: Dict[str, Any] = {
                "id": orch_id_val,
                "name": base_orch_raw.get("name") or f"{display_name} Lead Orchestrator",
                "role": base_orch_raw.get("role") or f"Leads and coordinates the {display_name} pipeline across subagents.",
                "model": orch_model_val,
                "harness_models": (
                    base_orch_raw["harness_models"]
                    if "harness_models" in base_orch_raw
                    else {target_harness: default_orch_models.get(target_harness, "default")}
                ),
                "system_prompt": base_orch_raw.get("system_prompt") or default_orch_prompt,
                "tools": base_orch_raw["tools"] if "tools" in base_orch_raw else ["read", "grep", "glob", "subagent"],
                "mcp_servers": base_orch_raw["mcp_servers"] if "mcp_servers" in base_orch_raw else [],
                "embedded_mcp_servers": base_orch_raw.get("embedded_mcp_servers", []),
                "memory_access": base_orch_raw.get("memory_access", []),
                "private_memory": base_orch_raw.get("private_memory", []),
                "native_memory_scope": base_orch_raw.get("native_memory_scope"),
                "permissions": base_orch_raw.get("permissions") or {"allow_shell": False, "allow_write": False, "allow_network": False},
                "budgets": base_orch_raw.get("budgets") or {"max_turns": 40, "max_cost_usd": 3.0, "timeout_seconds": 600},
            }
        else:
            orch_id_val = f"{clean_id.replace('-', '_')}_orchestrator"
            orch_dict = {
                "id": orch_id_val,
                "name": f"{display_name} Lead Orchestrator",
                "role": f"Leads and coordinates the {display_name} pipeline across subagents.",
                "model": "default",
                "harness_models": {target_harness: default_orch_models.get(target_harness, "default")},
                "system_prompt": (
                    f"You are the Lead Orchestrator for {display_name}.\n"
                    f"Description: {effective_desc}\n"
                    + (
                        "Delegate in strict sequence to your specialist subagents:\n"
                        + "\n".join(
                            f"{i + 1}. Delegate to `{sa['id']}`: {sa.get('role', '')}"
                            for i, sa in enumerate(subagent_dicts)
                        )
                        + "\nEnsure all deliverables pass verification checks before declaring completion."
                        if subagent_dicts
                        else "Execute the requested task directly and verify all outputs before declaring completion."
                    )
                ),
                "tools": ["read", "grep", "glob", "subagent"],
                "mcp_servers": requested_mcps[:1] if requested_mcps else [],
                "embedded_mcp_servers": [],
                "permissions": {"allow_shell": False, "allow_write": False, "allow_network": False},
                "budgets": {"max_turns": 40, "max_cost_usd": 3.0, "timeout_seconds": 600},
            }

        roles_list = roles_override if roles_override is not None else (base_spec.get("roles") if "roles" in base_spec else [])
        skills_list = skills_override if skills_override is not None else (base_spec.get("skills") if "skills" in base_spec else [])
        commands_list = commands_override if commands_override is not None else (base_spec.get("commands") if "commands" in base_spec else [])
        hooks_list = hooks_override if hooks_override is not None else (base_spec.get("hooks") if "hooks" in base_spec else [])

        if tags_override is not None:
            tags_list = [str(t).strip() for t in tags_override if str(t).strip()]
        elif isinstance(base_meta.get("tags"), list):
            tags_list = [str(t).strip() for t in base_meta["tags"] if str(t).strip()]
        else:
            tags_list = [target_harness, "mcp", pattern_val]

        # Topology edges (explicit or auto-generated only when omitted)
        explicit_edges_raw: Optional[List[Any]] = None
        if edges_override is not None:
            explicit_edges_raw = edges_override
        elif isinstance(topo_raw.get("edges"), list):
            explicit_edges_raw = list(topo_raw["edges"])

        raw_edges_for_warnings = copy.deepcopy(explicit_edges_raw) if explicit_edges_raw is not None else None

        if explicit_edges_raw is not None:
            edges_payload = explicit_edges_raw
        else:
            auto_edges: List[Dict[str, Any]] = []
            if subagent_dicts:
                first_sa = subagent_dicts[0]
                auto_edges.append(
                    {
                        "id": f"edge_orch_to_{first_sa['id']}",
                        "source": orch_dict["id"],
                        "target": first_sa["id"],
                        "condition": "Step 1: Ingest and analyze domain requirements",
                        "order": 1,
                        "required": True,
                        "max_loops": 1,
                    }
                )
                for i in range(len(subagent_dicts) - 1):
                    src_sa = subagent_dicts[i]
                    tgt_sa = subagent_dicts[i + 1]
                    auto_edges.append(
                        {
                            "id": f"edge_{src_sa['id']}_to_{tgt_sa['id']}",
                            "source": src_sa["id"],
                            "target": tgt_sa["id"],
                            "condition": f"Step {i + 2}: Handoff to {tgt_sa.get('name', tgt_sa['id'])}",
                            "order": i + 2,
                            "required": True,
                            "max_loops": 1,
                        }
                    )
                if pattern_val == "generator-verifier-loop" and len(subagent_dicts) >= 2:
                    last_sa = subagent_dicts[-1]
                    prev_sa = subagent_dicts[-2]
                    auto_edges.append(
                        {
                            "id": f"edge_loopback_{last_sa['id']}_to_{prev_sa['id']}",
                            "source": last_sa["id"],
                            "target": prev_sa["id"],
                            "condition": "Conditional: If verifier reports FAIL, loop back for revision (max 3 loops)",
                            "order": len(subagent_dicts) + 1,
                            "required": False,
                            "max_loops": 3,
                        }
                    )
            edges_payload = auto_edges

        enf_val = str(topo_raw.get("enforcement_mode") or enforcement_mode or "dual").strip()
        entry_val = str(topo_raw.get("entry_node") or orch_dict["id"]).strip() or orch_dict["id"]

        layout_payload: Dict[str, Any] = (
            copy.deepcopy(base_spec.get("visual_layout")) if isinstance(base_spec.get("visual_layout"), dict) else {"nodes": {}}
        )
        if layout_override is not None:
            layout_payload = _deep_merge_dicts(layout_payload, layout_override)

        memory_stores_list = (
            memory_stores_override
            if memory_stores_override is not None
            else (base_spec.get("memory_stores") if "memory_stores" in base_spec else [])
        )
        memory_flows_list = (
            memory_flows_override
            if memory_flows_override is not None
            else (base_spec.get("memory_flows") if "memory_flows" in base_spec else [])
        )
        auto_gen_mem_skills = (
            auto_generate_memory_skills
            if auto_generate_memory_skills is not None
            else bool(base_spec.get("auto_generate_memory_skills", False))
        )

        raw_arch: Dict[str, Any] = {
            "api_version": str(base_spec.get("api_version") or "harnessforge/v1"),
            "kind": str(base_spec.get("kind") or "AgentArchitecture"),
            "metadata": {
                **base_meta,
                "id": clean_id,
                "name": display_name,
                "version": effective_version,
                "description": effective_desc,
                "tags": tags_list,
            },
            "orchestrator": orch_dict,
            "subagents": subagent_dicts,
            "roles": roles_list,
            "skills": skills_list,
            "commands": commands_list,
            "hooks": hooks_list,
            "mcp_servers": base_top_mcps,
            "memory_stores": memory_stores_list,
            "memory_flows": memory_flows_list,
            "auto_generate_memory_skills": auto_gen_mem_skills,
            "topology": {
                "pattern": pattern_val,
                "enforcement_mode": enf_val,
                "entry_node": entry_val,
                "edges": edges_payload,
                **({"pattern_config": merged_pattern_cfg} if merged_pattern_cfg else {}),
            },
            "visual_layout": layout_payload,
        }

        try:
            blueprint = AgentArchitecture.model_validate(raw_arch)
        except (ValidationError, ValueError) as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Blueprint schema validation failed: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )

    # Validate & apply explicit MCP bindings (NEVER silently drop unmatched agent IDs)
    agent_lookup: Dict[str, Any] = {
        "orchestrator": blueprint.orchestrator,
        blueprint.orchestrator.id: blueprint.orchestrator,
        **{sa.id: sa for sa in blueprint.subagents},
    }
    available_agent_ids = [blueprint.orchestrator.id, *[sa.id for sa in blueprint.subagents]]

    unmatched_assigned: set[str] = set()
    if explicit_assigned_agents:
        for raw_targets in explicit_assigned_agents.values():
            for tgt in raw_targets:
                if tgt not in agent_lookup:
                    unmatched_assigned.add(tgt)

    emb_pairs: List[tuple[str, str, Any]] = []
    seen_emb_agents: set[str] = set()
    if raw_emb is not None:
        try:
            emb_pairs, seen_emb_agents = _parse_embedded_mcps_payload(raw_emb)
        except Exception as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Invalid embedded_mcp_servers_json: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )

    unmatched_emb = {ag_key for ag_key in seen_emb_agents if ag_key not in agent_lookup}
    all_unmatched = unmatched_assigned | unmatched_emb
    if all_unmatched:
        return json.dumps(
            {
                "status": "error",
                "message": (
                    f"Unmatched agent ID(s) in MCP bindings: {sorted(all_unmatched)}. "
                    f"Available agents: {available_agent_ids}."
                ),
                "unmatched_agent_ids": sorted(all_unmatched),
                "available_agent_ids": available_agent_ids,
            }
        )

    if explicit_assigned_agents:
        all_created_agents = [blueprint.orchestrator, *blueprint.subagents]
        for mid, raw_targets in explicit_assigned_agents.items():
            resolved_targets = {
                blueprint.orchestrator.id if t == "orchestrator" else t
                for t in raw_targets
            }
            for ag in all_created_agents:
                if ag.id in resolved_targets:
                    if mid not in ag.mcp_servers:
                        ag.mcp_servers.append(mid)
                else:
                    ag.mcp_servers = [x for x in ag.mcp_servers if x != mid]

    for ag_key, fb_mcp_id, raw_spec in emb_pairs:
        target_ag = agent_lookup[ag_key]
        try:
            spec = _resolve_mcp_entry(raw_spec, fallback_id=fb_mcp_id)
        except Exception as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Invalid embedded MCP entry for '{ag_key}': {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )
        if all(existing.id != spec.id for existing in target_ag.embedded_mcp_servers):
            target_ag.embedded_mcp_servers.append(spec)

    _ensure_visual_layout(blueprint, preserve_existing=True, prune_stale=False, auto_populate=True)
    blueprint.normalize_topology_edges()
    warnings = _collect_blueprint_warnings(blueprint, raw_edges_for_warnings)

    if save:
        existing_before = _storage_get_blueprint(blueprint.metadata.id)
        saved_bp, yaml_str, target_path = _storage_save_blueprint(blueprint)
        action = "updated" if existing_before else "created"
        file_path_out: Optional[Path] = target_path
    else:
        saved_bp = blueprint
        yaml_str = blueprint_to_yaml(blueprint)
        action = "dry_run"
        file_path_out = None

    payload = _build_blueprint_response_payload(
        saved_bp,
        clean_yaml=yaml_str,
        action=action,
        file_path=file_path_out,
        warnings=warnings,
        saved=save,
    )
    return json.dumps(payload, indent=2)


@mcp_server.tool()
def save_blueprint(
    blueprint_yaml: str = "",
    blueprint_spec: Optional[Union[Dict[str, Any], str]] = None,
    blueprint_id: str = "",
    overwrite: bool = True,
    previous_id: str = "",
    preserve_layout: bool = True,
    auto_layout: bool = True,
) -> str:
    """Create or upsert a HarnessForge AgentArchitecture blueprint from YAML or structured JSON spec.

    Args:
        blueprint_yaml: Raw YAML string of the AgentArchitecture blueprint (mutually exclusive with blueprint_spec).
        blueprint_spec: Structured AgentArchitecture dict or JSON string (mutually exclusive with blueprint_yaml).
        blueprint_id: Optional slug ID override/verification for metadata.id.
        overwrite: Allow updating an existing blueprint with the same ID (default True).
        previous_id: Optional old blueprint ID to delete after renaming/saving to a new ID.
        preserve_layout: Preserve matching visual_layout nodes from existing blueprint when omitted (default True).
        auto_layout: Auto-populate missing visual_layout coordinates for top-level nodes (default True).

    Returns:
        JSON string with validation status, action ('created'/'updated'), file_path, warnings, MCP summary, and YAML.
    """
    return _save_blueprint_impl(
        blueprint_yaml=blueprint_yaml,
        blueprint_spec=blueprint_spec,
        blueprint_id=blueprint_id,
        overwrite=overwrite,
        previous_id=previous_id,
        preserve_layout=preserve_layout,
        auto_layout=auto_layout,
    )


@mcp_server.tool()
def update_blueprint(
    blueprint_id: str,
    patch_spec: Optional[Union[Dict[str, Any], str]] = None,
    patch_yaml: str = "",
    merge_lists_by_id: bool = False,
    auto_layout: bool = True,
) -> str:
    """Partially update an existing saved blueprint using a JSON/dict or YAML patch.

    Deep-merges `metadata`, `orchestrator` (including `permissions`/`budgets`/`harness_models`), `topology`, and
    `visual_layout`. Top-level list fields (`subagents`, `roles`, `skills`, `commands`, `hooks`, `mcp_servers`) are
    either replaced (`merge_lists_by_id=False`) or merged by item `id` (`merge_lists_by_id=True`).

    Args:
        blueprint_id: Existing blueprint slug ID to patch.
        patch_spec: Partial blueprint patch dict or JSON string (mutually exclusive with patch_yaml).
        patch_yaml: Partial blueprint patch YAML string (mutually exclusive with patch_spec).
        merge_lists_by_id: When True, merge top-level list items by `id` instead of replacing lists.
        auto_layout: Auto-populate missing visual_layout nodes and prune stale node keys (default True).

    Returns:
        JSON string with updated blueprint metadata, warnings, MCP summary, and canonical YAML.
    """
    _ensure_backend_ready()
    try:
        clean_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    found = _storage_get_blueprint(clean_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_id}` not found."})
    existing_bp, _, _ = found

    has_yaml = isinstance(patch_yaml, str) and bool(patch_yaml.strip())
    has_spec = patch_spec is not None and not (isinstance(patch_spec, str) and not patch_spec.strip())
    if has_yaml and has_spec:
        msg = "Provide either patch_spec or patch_yaml, not both."
        return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})
    if not has_yaml and not has_spec:
        msg = "Either patch_spec or patch_yaml must be provided."
        return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})

    if has_yaml:
        try:
            parsed_patch = yaml_safe_load_sanitized(patch_yaml)
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Invalid patch_yaml: {exc}", "errors": _format_validation_errors(exc)})
        if not isinstance(parsed_patch, dict):
            msg = "patch_yaml must decode to a YAML mapping/object."
            return json.dumps({"status": "error", "message": msg, "errors": [{"loc": [], "msg": msg, "type": "ValueError"}]})
        patch_dict = copy.deepcopy(parsed_patch)
    else:
        try:
            patch_dict = copy.deepcopy(_parse_json_or_obj(patch_spec, "patch_spec", (dict,)))
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    base_dict = existing_bp.model_dump(mode="python")
    top_list_fields = ("subagents", "roles", "skills", "commands", "hooks", "mcp_servers", "memory_stores", "memory_flows")

    merged_dict = _deep_merge_dicts(base_dict, {k: v for k, v in patch_dict.items() if k not in top_list_fields})
    for list_field in top_list_fields:
        if list_field not in patch_dict:
            continue
        patch_list = patch_dict[list_field]
        if not merge_lists_by_id or not isinstance(patch_list, list):
            merged_dict[list_field] = copy.deepcopy(patch_list)
            continue
        existing_list = list(base_dict.get(list_field) or [])
        by_id_idx: Dict[str, int] = {}
        for idx, item in enumerate(existing_list):
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                by_id_idx[item["id"].strip()] = idx
        for patch_item in patch_list:
            if isinstance(patch_item, dict) and isinstance(patch_item.get("id"), str) and patch_item["id"].strip():
                pid = patch_item["id"].strip()
                if pid in by_id_idx:
                    ex_idx = by_id_idx[pid]
                    existing_list[ex_idx] = _deep_merge_dicts(existing_list[ex_idx], patch_item)
                    continue
            existing_list.append(copy.deepcopy(patch_item))
        merged_dict[list_field] = existing_list

    raw_edges = _extract_raw_edges_from_dict(merged_dict)

    try:
        updated_bp = AgentArchitecture.model_validate(merged_dict)
    except (ValidationError, ValueError) as exc:
        return json.dumps(
            {
                "status": "error",
                "message": f"Schema validation failed: {exc}",
                "errors": _format_validation_errors(exc),
            }
        )

    if auto_layout:
        _ensure_visual_layout(
            updated_bp,
            existing_layout=existing_bp.visual_layout,
            preserve_existing=True,
            prune_stale=True,
            auto_populate=True,
        )
    updated_bp.normalize_topology_edges()
    warnings = _collect_blueprint_warnings(updated_bp, raw_edges)
    saved_bp, clean_yaml, target_path = _storage_save_blueprint(updated_bp)

    if saved_bp.metadata.id != clean_id:
        _storage_delete_blueprint(clean_id)

    payload = _build_blueprint_response_payload(
        saved_bp,
        clean_yaml=clean_yaml,
        action="updated",
        file_path=target_path,
        warnings=warnings,
    )
    return json.dumps(payload, indent=2)


@mcp_server.tool()
def delete_blueprint(blueprint_id: str) -> str:
    """Delete a saved architecture blueprint from persistent YAML storage.

    Args:
        blueprint_id: Safe slug ID of the blueprint to delete.

    Returns:
        JSON string confirming deletion or returning an error if invalid or missing.
    """
    _ensure_backend_ready()
    try:
        clean_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "deleted": False, "message": str(exc)})
    deleted = _storage_delete_blueprint(clean_id)
    if not deleted:
        return json.dumps(
            {
                "status": "error",
                "deleted": False,
                "blueprint_id": clean_id,
                "message": f"Blueprint `{clean_id}` not found.",
            }
        )
    return json.dumps({"status": "success", "deleted": True, "blueprint_id": clean_id}, indent=2)


@mcp_server.tool()
def validate_and_save_blueprint(
    blueprint_yaml: str = "",
    blueprint_spec: Optional[Union[Dict[str, Any], str]] = None,
    blueprint_id: str = "",
    overwrite: bool = True,
    previous_id: str = "",
    preserve_layout: bool = True,
    auto_layout: bool = True,
) -> str:
    """Validate a blueprint YAML or JSON spec against the HarnessForge schema and save it to disk.

    Args:
        blueprint_yaml: The raw YAML string of the AgentArchitecture blueprint.
        blueprint_spec: Optional structured AgentArchitecture dict or JSON string (alternative to blueprint_yaml).
        blueprint_id: Optional slug ID override/verification for metadata.id.
        overwrite: Allow updating an existing blueprint with the same ID (default True).
        previous_id: Optional old blueprint ID to delete after renaming/saving.
        preserve_layout: Preserve matching visual_layout nodes from existing blueprint when omitted (default True).
        auto_layout: Auto-populate missing visual_layout coordinates (default True).

    Returns:
        JSON string confirming validation, saved file path, warnings, and blueprint summary.
    """
    return _save_blueprint_impl(
        blueprint_yaml=blueprint_yaml,
        blueprint_spec=blueprint_spec,
        blueprint_id=blueprint_id,
        overwrite=overwrite,
        previous_id=previous_id,
        preserve_layout=preserve_layout,
        auto_layout=auto_layout,
    )


@mcp_server.tool()
def upsert_blueprint_mcp_server(
    blueprint_id: str,
    mcp_id: str,
    scope: str = "independent",
    owner_agent_id: str = "",
    assigned_agents_json: str = "",
    config_json: str = "{}",
) -> str:
    """Add or update an independent (shared) or per-agent embedded MCP server in a saved blueprint.

    Args:
        blueprint_id: Blueprint ID to modify.
        mcp_id: MCP server identifier to create or update.
        scope: Ownership scope ('independent' for shared blueprint-level, or 'embedded' for private agent-level).
        owner_agent_id: Required target agent ID when scope='embedded' (supports 'orchestrator' alias).
        assigned_agents_json: Optional JSON array of agent IDs bound to this independent MCP (when scope='independent').
        config_json: JSON object specifying MCP server configuration (supports stdio/sse/http or {"mcpServers": {...}} wrapper; '{}' resolves from catalog or preserves existing config).

    Returns:
        JSON string with updated blueprint MCP summary and YAML.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    bp, _, _ = found

    clean_mcp_id = (mcp_id or "").strip()
    if not clean_mcp_id:
        return json.dumps({"status": "error", "message": "mcp_id must be non-empty."})

    clean_scope = (scope or "").strip().lower()
    if clean_scope not in ("independent", "embedded"):
        return json.dumps({"status": "error", "message": f"Invalid scope `{scope}`. Must be 'independent' or 'embedded'."})

    raw_cfg_text = (config_json or "").strip() or "{}"
    try:
        cfg_obj = json_loads_sanitized(raw_cfg_text)
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Invalid config_json: {exc}"})
    if not isinstance(cfg_obj, dict):
        return json.dumps({"status": "error", "message": "config_json must decode to a JSON object."})

    if clean_scope == "embedded":
        clean_owner = (owner_agent_id or "").strip()
        if not clean_owner:
            return json.dumps({"status": "error", "message": "owner_agent_id is required when scope='embedded'."})
        owner_agent = _find_agent_in_blueprint(bp, clean_owner)
        if owner_agent is None:
            return json.dumps({"status": "error", "message": f"Agent `{clean_owner}` not found in blueprint `{blueprint_id}`."})

        existing_idx = next(
            (i for i, srv in enumerate(owner_agent.embedded_mcp_servers) if srv.id == clean_mcp_id),
            None,
        )
        if not cfg_obj and existing_idx is not None:
            spec = owner_agent.embedded_mcp_servers[existing_idx]
        else:
            try:
                spec = _resolve_mcp_entry(cfg_obj, fallback_id=clean_mcp_id)
            except Exception as exc:
                return json.dumps({"status": "error", "message": f"Failed to resolve MCP config: {exc}"})
            if spec.id != clean_mcp_id:
                spec = spec.model_copy(update={"id": clean_mcp_id})

        if existing_idx is not None:
            owner_agent.embedded_mcp_servers[existing_idx] = spec
            action = "updated"
        else:
            owner_agent.embedded_mcp_servers.append(spec)
            action = "created"

        saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
        return json.dumps(
            {
                "status": "success",
                "blueprint_id": saved_bp.metadata.id,
                "mcp_id": clean_mcp_id,
                "scope": "embedded",
                "owner_agent_id": owner_agent.id,
                "action": action,
                "yaml": clean_yaml,
                **_summarize_blueprint_mcps(saved_bp),
            },
            indent=2,
        )

    # scope == "independent"
    existing_indep_idx = next(
        (i for i, srv in enumerate(bp.mcp_servers) if srv.id == clean_mcp_id),
        None,
    )
    if not cfg_obj and existing_indep_idx is not None:
        spec = bp.mcp_servers[existing_indep_idx]
    else:
        try:
            spec = _resolve_mcp_entry(cfg_obj, fallback_id=clean_mcp_id)
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Failed to resolve MCP config: {exc}"})
        if spec.id != clean_mcp_id:
            spec = spec.model_copy(update={"id": clean_mcp_id})

    if assigned_agents_json.strip():
        try:
            raw_assigned = json_loads_sanitized(assigned_agents_json)
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Invalid assigned_agents_json: {exc}"})
        if not isinstance(raw_assigned, list):
            return json.dumps({"status": "error", "message": "assigned_agents_json must be a JSON array of agent IDs."})
        target_agent_ids: set[str] = set()
        for raw_aid in raw_assigned:
            ag = _find_agent_in_blueprint(bp, str(raw_aid))
            if ag is None:
                return json.dumps({"status": "error", "message": f"Assigned agent `{raw_aid}` not found in blueprint `{blueprint_id}`."})
            target_agent_ids.add(ag.id)

        for ag in [bp.orchestrator, *bp.subagents]:
            if ag.id in target_agent_ids:
                if clean_mcp_id not in ag.mcp_servers:
                    ag.mcp_servers.append(clean_mcp_id)
            else:
                ag.mcp_servers = [m for m in ag.mcp_servers if m != clean_mcp_id]

    if existing_indep_idx is not None:
        bp.mcp_servers[existing_indep_idx] = spec
        action = "updated"
    else:
        bp.mcp_servers.append(spec)
        action = "created"

    _place_independent_mcp_layout_node(bp, clean_mcp_id)
    saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
    return json.dumps(
        {
            "status": "success",
            "blueprint_id": saved_bp.metadata.id,
            "mcp_id": clean_mcp_id,
            "scope": "independent",
            "action": action,
            "yaml": clean_yaml,
            **_summarize_blueprint_mcps(saved_bp),
        },
        indent=2,
    )


@mcp_server.tool()
def convert_blueprint_mcp_scope(
    blueprint_id: str,
    mcp_id: str,
    target_scope: str,
    agent_id: str = "",
    keep_shared_copy: bool = False,
) -> str:
    """Convert an MCP server between private embedded scope and shared independent scope in a saved blueprint.

    Args:
        blueprint_id: Blueprint ID to modify.
        mcp_id: MCP server ID to convert.
        target_scope: Target ownership scope ('independent' or 'embedded').
        agent_id: Agent ID owning/receiving the embedded MCP (optional if unambiguous; supports 'orchestrator' alias).
        keep_shared_copy: When converting independent -> embedded, detach & clone onto agent_id while preserving the shared server for other agents.

    Returns:
        JSON string describing the conversion result, resulting ID, MCP summary, and YAML.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    bp, _, _ = found

    clean_mcp_id = (mcp_id or "").strip()
    if not clean_mcp_id:
        return json.dumps({"status": "error", "message": "mcp_id must be non-empty."})

    clean_target = (target_scope or "").strip().lower()
    if clean_target not in ("independent", "embedded"):
        return json.dumps({"status": "error", "message": f"Invalid target_scope `{target_scope}`. Must be 'independent' or 'embedded'."})

    clean_agent_id = (agent_id or "").strip()
    all_agents = [bp.orchestrator, *bp.subagents]

    if clean_target == "independent":
        # embedded -> independent
        if clean_agent_id:
            source_agent = _find_agent_in_blueprint(bp, clean_agent_id)
            if source_agent is None:
                return json.dumps({"status": "error", "message": f"Agent `{clean_agent_id}` not found in blueprint `{blueprint_id}`."})
            emb_idx = next(
                (i for i, s in enumerate(source_agent.embedded_mcp_servers) if s.id == clean_mcp_id),
                None,
            )
            if emb_idx is None:
                return json.dumps({"status": "error", "message": f"Embedded MCP `{clean_mcp_id}` not found on agent `{source_agent.id}`."})
        else:
            matches = [
                (ag, idx)
                for ag in all_agents
                for idx, s in enumerate(ag.embedded_mcp_servers)
                if s.id == clean_mcp_id
            ]
            if not matches:
                return json.dumps({"status": "error", "message": f"Embedded MCP `{clean_mcp_id}` not found on any agent in `{blueprint_id}`."})
            if len(matches) > 1:
                owner_ids = [m[0].id for m in matches]
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Embedded MCP `{clean_mcp_id}` exists on multiple agents ({owner_ids}); specify agent_id.",
                    }
                )
            source_agent, emb_idx = matches[0]

        spec = source_agent.embedded_mcp_servers.pop(emb_idx)
        existing_indep_ids = {s.id for s in bp.mcp_servers}
        promoted_id = clean_mcp_id
        if promoted_id in existing_indep_ids:
            base_id = f"{source_agent.id}__{clean_mcp_id}"
            promoted_id = base_id
            suffix = 2
            while promoted_id in existing_indep_ids:
                promoted_id = f"{base_id}_{suffix}"
                suffix += 1
        promoted_spec = spec.model_copy(deep=True, update={"id": promoted_id})
        bp.mcp_servers.append(promoted_spec)
        if promoted_id not in source_agent.mcp_servers:
            source_agent.mcp_servers.append(promoted_id)
        _place_independent_mcp_layout_node(bp, promoted_id, near_agent_id=source_agent.id)

        saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
        return json.dumps(
            {
                "status": "success",
                "blueprint_id": saved_bp.metadata.id,
                "raw_id": clean_mcp_id,
                "promoted_id": promoted_id,
                "was_disambiguated": promoted_id != clean_mcp_id,
                "target_scope": "independent",
                "agent_id": source_agent.id,
                "yaml": clean_yaml,
                **_summarize_blueprint_mcps(saved_bp),
            },
            indent=2,
        )

    # independent -> embedded
    indep_idx = next((i for i, s in enumerate(bp.mcp_servers) if s.id == clean_mcp_id), None)
    if indep_idx is None:
        return json.dumps({"status": "error", "message": f"Independent MCP `{clean_mcp_id}` not found in blueprint `{blueprint_id}`."})
    spec = bp.mcp_servers[indep_idx]
    bound_agents = [ag for ag in all_agents if clean_mcp_id in ag.mcp_servers]

    if clean_agent_id:
        target_agent = _find_agent_in_blueprint(bp, clean_agent_id)
        if target_agent is None:
            return json.dumps({"status": "error", "message": f"Agent `{clean_agent_id}` not found in blueprint `{blueprint_id}`."})
    else:
        if len(bound_agents) == 1:
            target_agent = bound_agents[0]
        elif not bound_agents:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Independent MCP `{clean_mcp_id}` is not bound to any agent; specify agent_id to embed it.",
                }
            )
        else:
            return json.dumps(
                {
                    "status": "error",
                    "message": (
                        f"Independent MCP `{clean_mcp_id}` is shared across multiple agents "
                        f"({[a.id for a in bound_agents]}); specify agent_id and set keep_shared_copy=True to detach & clone."
                    ),
                }
            )

    if not keep_shared_copy:
        if len(bound_agents) > 1:
            return json.dumps(
                {
                    "status": "error",
                    "message": (
                        f"Cannot move shared MCP `{clean_mcp_id}` (bound to {len(bound_agents)} agents: "
                        f"{[a.id for a in bound_agents]}) into `{target_agent.id}` when keep_shared_copy=False."
                    ),
                }
            )
        bp.mcp_servers.pop(indep_idx)
        for ag in all_agents:
            ag.mcp_servers = [m for m in ag.mcp_servers if m != clean_mcp_id]
        _remove_independent_mcp_layout_node(bp, clean_mcp_id)
    else:
        target_agent.mcp_servers = [m for m in target_agent.mcp_servers if m != clean_mcp_id]

    cloned_spec = spec.model_copy(deep=True)
    existing_target_emb_idx = next(
        (i for i, s in enumerate(target_agent.embedded_mcp_servers) if s.id == clean_mcp_id),
        None,
    )
    if existing_target_emb_idx is not None:
        target_agent.embedded_mcp_servers[existing_target_emb_idx] = cloned_spec
    else:
        target_agent.embedded_mcp_servers.append(cloned_spec)

    saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
    return json.dumps(
        {
            "status": "success",
            "blueprint_id": saved_bp.metadata.id,
            "mcp_id": clean_mcp_id,
            "target_scope": "embedded",
            "agent_id": target_agent.id,
            "kept_shared_copy": keep_shared_copy,
            "yaml": clean_yaml,
            **_summarize_blueprint_mcps(saved_bp),
        },
        indent=2,
    )


@mcp_server.tool()
def remove_blueprint_mcp_server(
    blueprint_id: str,
    mcp_id: str,
    scope: str = "auto",
    agent_id: str = "",
    detach_only: bool = False,
) -> str:
    """Remove or detach an independent or embedded MCP server from a saved blueprint.

    Args:
        blueprint_id: Blueprint ID to modify.
        mcp_id: MCP server ID to remove or detach.
        scope: Target scope ('auto', 'independent', or 'embedded').
        agent_id: Optional agent ID (required when disambiguating shared embedded IDs or detaching from a single agent).
        detach_only: When True for independent MCPs, unbind from agent(s) without deleting the shared server definition.

    Returns:
        JSON string confirming removal/detachment with updated MCP summary and YAML.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    bp, _, _ = found

    clean_mcp_id = (mcp_id or "").strip()
    if not clean_mcp_id:
        return json.dumps({"status": "error", "message": "mcp_id must be non-empty."})

    clean_scope = (scope or "auto").strip().lower()
    if clean_scope not in ("auto", "independent", "embedded"):
        return json.dumps({"status": "error", "message": f"Invalid scope `{scope}`. Must be 'auto', 'independent', or 'embedded'."})

    clean_agent_id = (agent_id or "").strip()
    target_agent = None
    if clean_agent_id:
        target_agent = _find_agent_in_blueprint(bp, clean_agent_id)
        if target_agent is None:
            return json.dumps({"status": "error", "message": f"Agent `{clean_agent_id}` not found in blueprint `{blueprint_id}`."})

    all_agents = [bp.orchestrator, *bp.subagents]
    in_indep = any(s.id == clean_mcp_id for s in bp.mcp_servers)
    emb_owners = [ag for ag in all_agents if any(s.id == clean_mcp_id for s in ag.embedded_mcp_servers)]

    if clean_scope == "auto":
        if target_agent is not None:
            has_emb = any(s.id == clean_mcp_id for s in target_agent.embedded_mcp_servers)
            has_shared_binding = clean_mcp_id in target_agent.mcp_servers
            if detach_only:
                if not has_shared_binding and not in_indep:
                    return json.dumps({"status": "error", "message": f"Independent MCP `{clean_mcp_id}` not found on agent `{target_agent.id}`."})
                effective_scope = "independent"
            elif has_emb and has_shared_binding:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"MCP `{clean_mcp_id}` exists in both embedded and shared bindings on `{target_agent.id}`; specify scope.",
                    }
                )
            elif has_emb:
                effective_scope = "embedded"
            elif has_shared_binding or in_indep:
                effective_scope = "independent"
            else:
                return json.dumps({"status": "error", "message": f"MCP `{clean_mcp_id}` not found on agent `{target_agent.id}`."})
        else:
            if in_indep and emb_owners:
                if detach_only:
                    effective_scope = "independent"
                else:
                    return json.dumps(
                        {
                            "status": "error",
                            "message": f"MCP `{clean_mcp_id}` exists in both independent and embedded scopes; specify scope.",
                        }
                    )
            elif in_indep:
                effective_scope = "independent"
            elif emb_owners:
                effective_scope = "embedded"
            else:
                return json.dumps({"status": "error", "message": f"MCP `{clean_mcp_id}` not found in blueprint `{blueprint_id}`."})
    else:
        effective_scope = clean_scope

    if effective_scope == "embedded":
        if detach_only:
            return json.dumps(
                {
                    "status": "error",
                    "message": "detach_only=True is only valid for independent MCPs; omit detach_only to remove an embedded MCP.",
                }
            )
        if target_agent is not None:
            owner = target_agent
            before_len = len(owner.embedded_mcp_servers)
            owner.embedded_mcp_servers = [s for s in owner.embedded_mcp_servers if s.id != clean_mcp_id]
            if len(owner.embedded_mcp_servers) == before_len:
                return json.dumps({"status": "error", "message": f"Embedded MCP `{clean_mcp_id}` not found on agent `{owner.id}`."})
        else:
            if not emb_owners:
                return json.dumps({"status": "error", "message": f"Embedded MCP `{clean_mcp_id}` not found on any agent."})
            if len(emb_owners) > 1:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Embedded MCP `{clean_mcp_id}` exists on multiple agents ({[a.id for a in emb_owners]}); specify agent_id.",
                    }
                )
            owner = emb_owners[0]
            owner.embedded_mcp_servers = [s for s in owner.embedded_mcp_servers if s.id != clean_mcp_id]

        saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
        return json.dumps(
            {
                "status": "success",
                "blueprint_id": saved_bp.metadata.id,
                "mcp_id": clean_mcp_id,
                "scope": "embedded",
                "owner_agent_id": owner.id,
                "detached_only": False,
                "yaml": clean_yaml,
                **_summarize_blueprint_mcps(saved_bp),
            },
            indent=2,
        )

    # effective_scope == "independent"
    if not in_indep:
        return json.dumps({"status": "error", "message": f"Independent MCP `{clean_mcp_id}` not found in blueprint `{blueprint_id}`."})

    if detach_only:
        if target_agent is not None:
            if clean_mcp_id not in target_agent.mcp_servers:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"Independent MCP `{clean_mcp_id}` is not attached to agent `{target_agent.id}`.",
                    }
                )
            target_agent.mcp_servers = [m for m in target_agent.mcp_servers if m != clean_mcp_id]
        else:
            for ag in all_agents:
                ag.mcp_servers = [m for m in ag.mcp_servers if m != clean_mcp_id]
    else:
        bp.mcp_servers = [s for s in bp.mcp_servers if s.id != clean_mcp_id]
        for ag in all_agents:
            ag.mcp_servers = [m for m in ag.mcp_servers if m != clean_mcp_id]
        _remove_independent_mcp_layout_node(bp, clean_mcp_id)

    saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
    return json.dumps(
        {
            "status": "success",
            "blueprint_id": saved_bp.metadata.id,
            "mcp_id": clean_mcp_id,
            "scope": "independent",
            "detached_only": detach_only,
            "yaml": clean_yaml,
            **_summarize_blueprint_mcps(saved_bp),
        },
        indent=2,
    )


@mcp_server.tool()
def upsert_blueprint_memory(
    blueprint_id: str,
    memory_id: str,
    scope: str = "shared",
    owner_agent_id: str = "",
    backend: str = "file",
    kind: str = "semantic",
    lifetime: str = "persistent",
    path: str = "",
    format: str = "markdown",
    track_in_git: bool = False,
    seed_content: str = "",
    native_scope: str = "",
    auto_memory_enabled: Optional[bool] = None,
    mcp_server_id: str = "",
    mcp_server_json: Union[Dict[str, Any], str] = "",
    mcp_write_scope: str = "",
    max_entries: Optional[int] = None,
    retention_policy: str = "",
    flush_on_compact: bool = False,
    flush_on_stop: bool = False,
    auto_generate_skills: bool = False,
    name: str = "",
    description: str = "",
    agent_bindings_json: Union[List[Dict[str, Any]], Dict[str, str], str] = "",
    auto_generate_memory_skills: Optional[bool] = None,
    preload_in_context: Optional[bool] = None,
) -> str:
    """Create or update a shared or agent-private memory store on an existing blueprint, including least-privilege agent bindings.

    Args:
        blueprint_id: Target blueprint ID.
        memory_id: Safe slug ID for the memory store (e.g. 'project_memory', 'agent_scratchpad').
        scope: 'shared' (top-level blueprint.memory_stores) or 'private' (owner_agent.private_memory).
        owner_agent_id: Required agent ID when scope=='private' (supports 'orchestrator' alias); optional layout anchor for shared stores.
        backend: Storage backend ('file', 'native', or 'mcp').
        kind: Cognitive memory type ('semantic', 'episodic', 'working', or 'procedural').
        lifetime: Retention lifetime ('persistent' or 'session').
        path: Optional project-relative file path for file/native stores (defaults to .harness-eval/memory/...).
        format: File serialization format ('markdown' or 'json').
        track_in_git: If True, changes to non-.harness-eval memory paths are kept in benchmark diffs.
        seed_content: Initial template content written if file does not yet exist.
        native_scope: Optional native harness memory scope ('project', 'user', 'local').
        auto_memory_enabled: Optional toggle for native harness auto-memory (e.g. Claude autoMemoryEnabled).
        mcp_server_id: MCP server ID when backend=='mcp'.
        mcp_write_scope: Optional relative folder prefix inside an MCP memory backend (e.g. Obsidian vault subfolder) restricting write operations while allowing full-store reads.
        max_entries: Optional max entry cap (1..10000).
        retention_policy: Optional human-readable retention rule string.
        flush_on_compact: Remind/instruct agents to flush unsaved durable memory before compaction.
        flush_on_stop: Remind/instruct agents to flush durable memory before session stop.
        auto_generate_skills: Synthesize /recall & /remember skills for agents bound to this store.
        name: Human-readable title (defaults to memory_id).
        description: Purpose summary for the memory store.
        agent_bindings_json: Optional JSON/dict (`{agent_id: "read"|"read_write"}`) or list (`[{"agent_id": ..., "access": "read"|"read_write", "instructions": ...}]`).
        auto_generate_memory_skills: Optional blueprint-level flag override.
        preload_in_context: Optional startup context preload override for file-backed stores (None=auto: preload persistent Markdown <=64 KiB, load JSON/working/session on demand; True=always preload; False=never preload).

    Returns:
        JSON status, resolved_path, mcp_write_scope, warnings, memory summary, and updated YAML.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    bp, _, _ = found

    norm_scope = (scope or "shared").strip().lower()
    if norm_scope not in ("shared", "private"):
        return json.dumps({"status": "error", "message": "scope must be 'shared' or 'private'."})

    target_owner = None
    if owner_agent_id.strip():
        target_owner = _find_agent_in_blueprint(bp, owner_agent_id)
        if target_owner is None:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Agent `{owner_agent_id}` not found in blueprint `{clean_bp_id}`.",
                }
            )
    elif norm_scope == "private":
        return json.dumps({"status": "error", "message": "owner_agent_id is required when scope=='private'."})

    parsed_inline_mcp: Optional[MCPServerSpec] = None
    try:
        raw_mcp_srv = _parse_json_or_obj(mcp_server_json, "mcp_server_json", (dict,))
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc), "errors": _format_validation_errors(exc)})

    if isinstance(raw_mcp_srv, dict):
        try:
            merged_srv = dict(raw_mcp_srv)
            cand_id = str(merged_srv.get("id") or mcp_server_id or "").strip()
            if cand_id and not merged_srv.get("command") and not merged_srv.get("url"):
                preset_dict = resolve_mcp_spec(cand_id).model_dump(mode="python")
                merged_srv = _deep_merge_dicts(preset_dict, merged_srv)
            elif cand_id and not merged_srv.get("id"):
                merged_srv["id"] = cand_id
            parsed_inline_mcp = MCPServerSpec.model_validate(merged_srv)
        except (ValidationError, ValueError) as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Invalid inline mcp_server_json specification: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )

    try:
        eff_mcp_id = mcp_server_id or (parsed_inline_mcp.id if parsed_inline_mcp is not None else None)
        store = MemoryStoreSpec(
            id=memory_id,
            name=name,
            description=description,
            backend=backend,  # type: ignore[arg-type]
            kind=kind,  # type: ignore[arg-type]
            lifetime=lifetime,  # type: ignore[arg-type]
            path=path or None,
            format=format,  # type: ignore[arg-type]
            track_in_git=track_in_git,
            seed_content=seed_content,
            preload_in_context=preload_in_context,
            native_scope=native_scope or None,  # type: ignore[arg-type]
            auto_memory_enabled=auto_memory_enabled,
            mcp_server_id=eff_mcp_id,
            mcp_server=parsed_inline_mcp,
            mcp_write_scope=mcp_write_scope or None,
            max_entries=max_entries,
            retention_policy=retention_policy or None,
            flush_on_compact=flush_on_compact,
            flush_on_stop=flush_on_stop,
            auto_generate_skills=auto_generate_skills,
        )
    except (ValidationError, ValueError) as exc:
        return json.dumps(
            {
                "status": "error",
                "message": f"Invalid memory store specification: {exc}",
                "errors": _format_validation_errors(exc),
            }
        )

    parsed_bindings: List[tuple[Any, AgentMemoryBinding]] = []
    try:
        raw_bindings = _parse_json_or_obj(agent_bindings_json, "agent_bindings_json", (list, dict))
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    if isinstance(raw_bindings, dict):
        for ag_key, mode in raw_bindings.items():
            ag_obj = _find_agent_in_blueprint(bp, str(ag_key))
            if ag_obj is None:
                return json.dumps({"status": "error", "message": f"Unknown agent `{ag_key}` in agent_bindings_json."})
            parsed_bindings.append(
                (ag_obj, AgentMemoryBinding(memory_id=store.id, access=str(mode)))  # type: ignore[arg-type]
            )
    elif isinstance(raw_bindings, list):
        for entry in raw_bindings:
            if not isinstance(entry, dict) or not entry.get("agent_id"):
                return json.dumps({"status": "error", "message": "Each list entry in agent_bindings_json must include 'agent_id'."})
            ag_obj = _find_agent_in_blueprint(bp, str(entry["agent_id"]))
            if ag_obj is None:
                return json.dumps({"status": "error", "message": f"Unknown agent `{entry['agent_id']}` in agent_bindings_json."})
            try:
                parsed_bindings.append(
                    (
                        ag_obj,
                        AgentMemoryBinding(
                            memory_id=store.id,
                            access=str(entry.get("access") or "read_write"),  # type: ignore[arg-type]
                            instructions=str(entry.get("instructions") or ""),
                        ),
                    )
                )
            except (ValidationError, ValueError) as exc:
                return json.dumps({"status": "error", "message": f"Invalid binding: {exc}", "errors": _format_validation_errors(exc)})

    if norm_scope == "private" and target_owner is not None:
        replaced = False
        updated_priv: List[MemoryStoreSpec] = []
        for pm in target_owner.private_memory:
            if pm.id == store.id:
                updated_priv.append(store)
                replaced = True
            else:
                updated_priv.append(pm)
        if not replaced:
            updated_priv.append(store)
        target_owner.private_memory = updated_priv
        resolved_path = resolve_effective_memory_path(store, owner_agent_id=target_owner.id)
    else:
        replaced = False
        updated_shared: List[MemoryStoreSpec] = []
        for sm in bp.memory_stores:
            if sm.id == store.id:
                updated_shared.append(store)
                replaced = True
            else:
                updated_shared.append(sm)
        if not replaced:
            updated_shared.append(store)
        bp.memory_stores = updated_shared
        _place_memory_layout_node(
            bp,
            store.id,
            near_agent_id=target_owner.id if target_owner is not None else None,
        )
        resolved_path = resolve_effective_memory_path(store)

    for ag_obj, binding in parsed_bindings:
        ag_obj.memory_access = [
            *[b for b in ag_obj.memory_access if b.memory_id != store.id],
            binding,
        ]

    if auto_generate_memory_skills is not None:
        bp.auto_generate_memory_skills = bool(auto_generate_memory_skills)

    bp.normalize_topology_edges()
    warnings = _collect_blueprint_warnings(bp)
    saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
    return json.dumps(
        {
            "status": "success",
            "blueprint_id": saved_bp.metadata.id,
            "memory_id": store.id,
            "scope": norm_scope,
            "owner_agent_id": target_owner.id if (norm_scope == "private" and target_owner is not None) else None,
            "resolved_path": resolved_path,
            "mcp_write_scope": store.mcp_write_scope,
            "warnings": warnings,
            "yaml": clean_yaml,
            **_summarize_blueprint_memory(saved_bp),
        },
        indent=2,
    )


@mcp_server.tool()
def remove_blueprint_memory(
    blueprint_id: str,
    memory_id: str,
    scope: str = "auto",
    owner_agent_id: str = "",
    detach_only: bool = False,
) -> str:
    """Remove a shared/private memory store or detach an agent binding from an existing blueprint.

    Args:
        blueprint_id: Target blueprint ID.
        memory_id: ID of the memory store to remove or detach.
        scope: 'auto', 'shared', or 'private'.
        owner_agent_id: Target agent ID when removing private memory or detaching a shared binding from one agent.
        detach_only: When True on a shared store, only removes `memory_access` binding(s) without deleting the shared store.

    Returns:
        JSON status, memory summary, and updated YAML.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
        clean_mem_id = validate_safe_slug_id(memory_id, "memory_store")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    bp, _, _ = found

    all_agents = [bp.orchestrator, *bp.subagents]
    target_agent = None
    if owner_agent_id.strip():
        target_agent = _find_agent_in_blueprint(bp, owner_agent_id)
        if target_agent is None:
            return json.dumps({"status": "error", "message": f"Agent `{owner_agent_id}` not found in blueprint `{clean_bp_id}`."})

    norm_scope = (scope or "auto").strip().lower()
    if norm_scope not in ("auto", "shared", "private"):
        return json.dumps({"status": "error", "message": "scope must be 'auto', 'shared', or 'private'."})

    in_shared = any(m.id == clean_mem_id for m in bp.memory_stores)
    priv_owners = [
        ag
        for ag in ([target_agent] if target_agent is not None else all_agents)
        if any(pm.id == clean_mem_id for pm in ag.private_memory)
    ]

    effective_scope = norm_scope
    if effective_scope == "auto":
        if target_agent is not None and priv_owners:
            effective_scope = "private"
        elif in_shared:
            effective_scope = "shared"
        elif priv_owners:
            effective_scope = "private"
        else:
            return json.dumps({"status": "error", "message": f"Memory store `{clean_mem_id}` not found in blueprint `{clean_bp_id}`."})

    if effective_scope == "private":
        if not priv_owners:
            return json.dumps({"status": "error", "message": f"Private memory `{clean_mem_id}` not found."})
        if target_agent is None and len(priv_owners) > 1:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Private memory `{clean_mem_id}` exists on multiple agents ({[a.id for a in priv_owners]}); specify owner_agent_id.",
                }
            )
        owner = priv_owners[0]
        owner.private_memory = [pm for pm in owner.private_memory if pm.id != clean_mem_id]
        owner.memory_access = [b for b in owner.memory_access if b.memory_id != clean_mem_id]
        saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
        return json.dumps(
            {
                "status": "success",
                "blueprint_id": saved_bp.metadata.id,
                "memory_id": clean_mem_id,
                "scope": "private",
                "owner_agent_id": owner.id,
                "detached_only": False,
                "yaml": clean_yaml,
                **_summarize_blueprint_memory(saved_bp),
            },
            indent=2,
        )

    if not in_shared:
        return json.dumps({"status": "error", "message": f"Shared memory store `{clean_mem_id}` not found."})

    if detach_only:
        targets = [target_agent] if target_agent is not None else all_agents
        removed_binding = False
        for ag in targets:
            before_len = len(ag.memory_access)
            ag.memory_access = [b for b in ag.memory_access if b.memory_id != clean_mem_id]
            if len(ag.memory_access) < before_len:
                removed_binding = True
        if not removed_binding and target_agent is not None:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Agent `{target_agent.id}` is not bound to shared memory `{clean_mem_id}`.",
                }
            )
    else:
        bp.memory_stores = [m for m in bp.memory_stores if m.id != clean_mem_id]
        for ag in all_agents:
            ag.memory_access = [b for b in ag.memory_access if b.memory_id != clean_mem_id]
        remaining_ids = {m.id for m in bp.memory_stores} | {
            pm.id for ag in all_agents for pm in ag.private_memory
        }
        bp.memory_flows = [
            f
            for f in bp.memory_flows
            if f.source_memory_id in remaining_ids and f.target_memory_id in remaining_ids
        ]
        _remove_memory_layout_node(bp, clean_mem_id)

    saved_bp, clean_yaml, _ = _storage_save_blueprint(bp)
    return json.dumps(
        {
            "status": "success",
            "blueprint_id": saved_bp.metadata.id,
            "memory_id": clean_mem_id,
            "scope": "shared",
            "detached_only": detach_only,
            "yaml": clean_yaml,
            **_summarize_blueprint_memory(saved_bp),
        },
        indent=2,
    )


@mcp_server.tool()
def compile_and_deploy_system(
    blueprint_id: str = "",
    harness: str = "antigravity",
    target_workspace_dir: str = "",
    external_docs_dir: str = "",
    blueprint_yaml: str = "",
    blueprint_spec: Optional[Union[Dict[str, Any], str]] = None,
    skip_global_mcp_duplicates: bool = True,
    preserve_existing_memory: bool = True,
) -> str:
    """Compile an agent architecture and deploy native files directly to a target workspace.

    Generates all native agent prompts, skills, commands, rules, telemetry hooks, and mcp.json
    for Claude Code, Antigravity, or OpenCode. Accepts a persisted `blueprint_id` OR inline
    `blueprint_yaml` / `blueprint_spec`, and optionally injects `external_docs_dir` Section 7 manifests.

    Args:
        blueprint_id: Blueprint ID (optional when `blueprint_yaml` or `blueprint_spec` is provided).
        harness: Target harness ('antigravity', 'claude_code', 'opencode', or 'opencode_v2').
        target_workspace_dir: Directory where the system should be deployed.
        external_docs_dir: Optional path to external reference documentation directory.
        blueprint_yaml: Optional inline YAML string of the AgentArchitecture blueprint.
        blueprint_spec: Optional inline structured AgentArchitecture dict or JSON string.
        skip_global_mcp_duplicates: For Antigravity, omit MCP servers already present in ~/.gemini/config from plugin mcp_config.json (default True).
        preserve_existing_memory: Preserve existing persistent memory files when deploying (default True; pass False to purge `.harness-eval/memory/` and file stores before re-seeding).

    Returns:
        JSON string listing all generated files, target harness, discovered docs, and deployment status.
    """
    _ensure_backend_ready()

    valid_harnesses = ["antigravity", "claude_code", "opencode", "opencode_v2"]
    if harness not in valid_harnesses:
        return json.dumps(
            {"status": "error", "message": f"Invalid harness `{harness}`. Must be one of {valid_harnesses}."}
        )

    has_id = blueprint_id != ""
    has_yaml = isinstance(blueprint_yaml, str) and bool(blueprint_yaml.strip())
    has_spec = blueprint_spec is not None and not (isinstance(blueprint_spec, str) and not blueprint_spec.strip())
    source_count = int(has_id) + int(has_yaml) + int(has_spec)
    if source_count == 0:
        return json.dumps(
            {
                "status": "error",
                "message": "Provide one of `blueprint_id`, `blueprint_yaml`, or `blueprint_spec`.",
            }
        )
    if source_count > 1:
        return json.dumps(
            {
                "status": "error",
                "message": "Provide only one of `blueprint_id`, `blueprint_yaml`, or `blueprint_spec`.",
            }
        )

    if has_id:
        try:
            clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
        except ValueError as exc:
            return json.dumps({"status": "error", "message": str(exc)})
        found = _storage_get_blueprint(clean_bp_id)
        if not found:
            return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
        blueprint, _, _ = found
    elif has_yaml:
        try:
            blueprint = yaml_to_blueprint(blueprint_yaml)
        except Exception as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Invalid inline blueprint_yaml: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )
    else:
        try:
            spec_obj = _parse_json_or_obj(blueprint_spec, "blueprint_spec", (dict,))
            blueprint = AgentArchitecture.model_validate(spec_obj)
        except (ValidationError, ValueError) as exc:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"Invalid inline blueprint_spec: {exc}",
                    "errors": _format_validation_errors(exc),
                }
            )

    docs_path: Optional[Path] = None
    if external_docs_dir and external_docs_dir.strip():
        cand_docs = Path(external_docs_dir.strip())
        docs_path = cand_docs.resolve() if cand_docs.is_absolute() else (ROOT_DIR / cand_docs).resolve()
        if not docs_path.exists() or not docs_path.is_dir():
            return json.dumps(
                {
                    "status": "error",
                    "message": f"external_docs_dir `{external_docs_dir}` does not exist or is not a directory.",
                }
            )

    out_dir = Path(target_workspace_dir) if target_workspace_dir else ROOT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    compilation = compile_architecture(
        blueprint=blueprint,
        harness=harness,  # type: ignore
        workspace_dir=str(out_dir),
        skip_global_mcp_duplicates=skip_global_mcp_duplicates,
    )

    discovered_docs = (
        discover_and_inject_external_docs(compilation, docs_path)
        if docs_path is not None
        else []
    )

    deploy_summary = deploy_compiled_files(
        compilation,
        out_dir,
        preserve_existing_memory=preserve_existing_memory,
    )

    return json.dumps(
        {
            "status": "success",
            "blueprint_id": blueprint.metadata.id,
            "harness": harness,
            "target_workspace": str(out_dir.resolve()),
            "external_docs_dir": str(docs_path) if docs_path is not None else None,
            "discovered_docs": discovered_docs,
            "preserve_existing_memory": preserve_existing_memory,
            "files_count": len(compilation.files),
            "deployed_files": [f.relative_path for f in compilation.files],
            "files_written": deploy_summary["files_written"],
            "preserved_memory_files": deploy_summary["preserved_memory_files"],
            "purged_memory_files": deploy_summary["purged_memory_files"],
            "skipped_global_mcps": compilation.skipped_global_mcps,
            "compilation_notes": compilation.notes,
            **_summarize_blueprint_mcps(blueprint),
        },
        indent=2,
    )


@mcp_server.tool()
def import_blueprint_from_directory(
    directory_path: str,
    harness: str = "auto",
    plugin_id: str = "",
    blueprint_id: str = "",
    name: str = "",
    dry_run: bool = False,
    overwrite: bool = False,
    redact_secrets: bool = True,
    link_skill_source_dirs: bool = True,
) -> str:
    """Reverse-compile an existing directory into a validated AgentArchitecture blueprint.

    Detects Antigravity (.agents/plugins, GEMINI.md), Claude Code (CLAUDE.md, .claude/, .mcp.json),
    OpenCode (AGENTS.md, opencode.json, .opencode/), or generic AGENTS.md/mcp.json layouts,
    performs lossless restoration when `.harness-eval/topology_config.json` is present or heuristic
    topology inference otherwise, separates embedded vs. independent MCP servers, and optionally
    redacts literal MCP env/header secrets.

    Args:
        directory_path: Path to the directory to reverse-compile (absolute or relative to repo root).
        harness: Harness mode ('auto', 'antigravity', 'claude_code', 'opencode', 'opencode_v2', or 'generic').
        plugin_id: Optional Antigravity plugin ID under .agents/plugins/ when multiple plugins exist.
        blueprint_id: Optional slug ID override for the imported blueprint.
        name: Optional human-readable display name override for the imported blueprint.
        dry_run: When True, return preview YAML and diagnostics without writing blueprints/*.yaml.
        overwrite: When True, allow replacing an existing blueprint with the same ID.
        redact_secrets: Redact literal secrets in MCP env/headers into ${ENV_VAR} placeholders (default True).
        link_skill_source_dirs: Link multi-file skill bundles via SkillSpec.source_dir (default True).

    Returns:
        JSON string containing status, blueprint_id, action, saved, yaml, MCP bindings, and import diagnostics.
    """
    _ensure_backend_ready()
    try:
        res = import_architecture_from_directory(
            directory_path=directory_path,
            harness=harness,  # type: ignore[arg-type]
            plugin_id=plugin_id.strip() or None,
            blueprint_id=blueprint_id.strip() or None,
            name=name.strip() or None,
            overwrite=overwrite,
            redact_secrets=redact_secrets,
            link_skill_source_dirs=link_skill_source_dirs,
            save=not dry_run,
        )
        payload = _build_blueprint_response_payload(
            res.blueprint,
            clean_yaml=res.raw_yaml,
            action=res.action,
            file_path=Path(res.file_path) if res.file_path else None,
            warnings=res.diagnostics.warnings,
            saved=not dry_run,
        )
        payload["pattern"] = res.blueprint.topology.pattern
        payload["selected_harness"] = res.diagnostics.selected_harness
        payload["used_topology_config"] = res.diagnostics.used_topology_config
        payload["diagnostics"] = res.diagnostics.model_dump(mode="json")
        return json.dumps(payload, indent=2)
    except Exception as exc:
        return json.dumps(
            {
                "status": "error",
                "error_type": type(exc).__name__,
                "message": str(exc),
            },
            indent=2,
        )


@mcp_server.tool()
def create_benchmark_task(
    task_id: str,
    name: str,
    description: str,
    prompt: str,
    verifiers_json: str = "[]",
    workspace_source: str = "",
    rubric_dimensions_json: str = "[]",
) -> str:
    """Create a new evaluation benchmark task with deterministic verifiers and LLM judge rubrics.

    Args:
        task_id: Unique task identifier (e.g. 'financial-anomaly-triage').
        name: Human-readable task name.
        description: Summary of what the task evaluates.
        prompt: Initial prompt given to the agent architecture.
        verifiers_json: JSON array of VerificationCheck dicts (e.g. pytest_pass, file_exists, command_exit_code).
        workspace_source: Optional template workspace path for the task sandbox.
        rubric_dimensions_json: Optional JSON array of RubricDimension dicts for LLM Judge.

    Returns:
        JSON string confirming task creation, file path, and verification checks.
    """
    _ensure_backend_ready()
    try:
        clean_id = validate_safe_slug_id(task_id, "task")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    # Parse verifiers
    raw_verifiers: List[Dict[str, Any]] = []
    if verifiers_json.strip():
        try:
            raw_verifiers = json_loads_sanitized(verifiers_json)
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Invalid verifiers_json: {exc}"})
        if not isinstance(raw_verifiers, list):
            return json.dumps({"status": "error", "message": "verifiers_json must decode to a JSON array."})

    checks: List[VerificationCheck] = []
    for idx, v in enumerate(raw_verifiers):
        check_id = v.get("id", f"check_{idx+1}")
        check_name = v.get("name", check_id.replace("_", " ").title())
        check_type = v.get("type", "command_exit_code")
        checks.append(
            VerificationCheck(
                id=check_id,
                name=check_name,
                type=check_type,
                command=v.get("command"),
                target_path=v.get("target_path"),
                pattern=v.get("pattern"),
                max_lines=v.get("max_lines"),
                weight=float(v.get("weight", 1.0)),
                required=bool(v.get("required", True)),
                timeout_seconds=int(v.get("timeout_seconds", 60)),
            )
        )

    # Parse rubrics
    raw_rubrics: List[Dict[str, Any]] = []
    if rubric_dimensions_json.strip():
        try:
            raw_rubrics = json_loads_sanitized(rubric_dimensions_json)
        except Exception:
            pass

    dimensions: List[RubricDimension] = [
        RubricDimension(
            id=r.get("id", f"rubric_{i+1}"),
            name=r.get("name", f"Dimension {i+1}"),
            description=r.get("description", ""),
            weight=float(r.get("weight", 1.0)),
        )
        for i, r in enumerate(raw_rubrics)
    ]

    task_spec = TaskSpec(
        api_version="harnessforge/v1",
        kind="TaskSpec",
        id=clean_id,
        name=name.strip(),
        description=description.strip(),
        prompt=prompt.strip(),
        workspace_source=workspace_source.strip() if workspace_source.strip() else "tasks/sample_repos/auth_service",
        verifiers=checks,
        rubric=dimensions,
    )

    saved_task, yaml_str, target_path = save_task(task_spec)
    return json.dumps(
        {
            "status": "success",
            "task_id": saved_task.id,
            "name": saved_task.name,
            "file_path": str(target_path),
            "verifiers_count": len(saved_task.verifiers),
            "rubrics_count": len(saved_task.rubric),
        },
        indent=2,
    )


@mcp_server.tool()
def run_benchmark_task(
    blueprint_id: str,
    task_id: str,
    harness: str = "antigravity",
    mode: str = "simulated_benchmark",
    custom_prompt_override: str = "",
) -> str:
    """Execute a benchmark task on a specific agent architecture.

    Runs in an isolated sandbox or target workspace, records telemetry, and triggers evaluation.

    Args:
        blueprint_id: Architecture blueprint ID.
        task_id: Benchmark task ID.
        harness: Target harness ('antigravity', 'claude_code', 'opencode', or 'opencode_v2').
        mode: Execution mode ('simulated_benchmark', 'headless', 'interactive').
        custom_prompt_override: Optional override for the benchmark task prompt.

    Returns:
        JSON string with run ID, status, and sandbox path.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(blueprint_id, "blueprint")
        clean_task_id = validate_safe_slug_id(task_id, "task")
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    found_bp = _storage_get_blueprint(clean_bp_id)
    if not found_bp:
        return json.dumps({"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."})
    found_task = get_task(clean_task_id)
    if not found_task:
        return json.dumps({"status": "error", "message": f"Task `{clean_task_id}` not found."})

    harness_val = harness if harness in ["antigravity", "claude_code", "opencode", "opencode_v2"] else "antigravity"
    mode_val = mode if mode in ["simulated_benchmark", "headless", "interactive"] else "simulated_benchmark"

    try:
        run_record = asyncio.run(
            start_execution_run(
                architecture_id=clean_bp_id,
                task_id=clean_task_id,
                harness=harness_val,  # type: ignore
                mode=mode_val,  # type: ignore
                custom_prompt_override=custom_prompt_override or None,
            )
        )
        return json.dumps(
            {
                "status": "success",
                "run_id": run_record.id,
                "run_status": run_record.status,
                "harness": run_record.harness,
                "sandbox_path": run_record.sandbox_path,
            },
            indent=2,
        )
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Execution failed: {exc}"})


@mcp_server.tool()
def evaluate_workspace_deliverables(
    target_workspace_dir: str,
    task_id: str = "",
    external_docs_dir: str = "",
) -> str:
    """Evaluate deliverables generated in a project directory against a benchmark task's verifiers.

    Computes deterministic verifier results (pytest, files, INVEST, markdown sections),
    analyzes telemetry, and returns a 4-layer evaluation scorecard.

    Args:
        target_workspace_dir: The project folder containing the generated deliverables.
        task_id: Optional benchmark task ID containing the test assertions and verifiers.
        external_docs_dir: Optional path to external governance or workshop documentation.

    Returns:
        JSON scorecard including overall composite score, pass/fail status per check, and metrics.
    """
    _ensure_backend_ready()
    from app.api.runs import EvaluateDirectoryRequest, api_evaluate_deployed_directory

    ws_path = Path(target_workspace_dir)
    if not ws_path.exists():
        return json.dumps({"status": "error", "message": f"Directory `{target_workspace_dir}` does not exist."})

    req = EvaluateDirectoryRequest(
        project_directory=str(ws_path),
        task_id=task_id or None,
        external_docs_directory=external_docs_dir or None,
    )

    try:
        run_record = asyncio.run(api_evaluate_deployed_directory(req))
        report = run_record.evaluation
        if not report:
            return json.dumps({"status": "partial", "run_id": run_record.id, "message": "Evaluated without report."})

        return json.dumps(
            {
                "status": "success",
                "run_id": run_record.id,
                "overall_composite_score": report.overall_composite_score,
                "deterministic_score": report.deterministic_score,
                "topology_adherence_pct": report.topology_adherence_pct,
                "efficiency_pct": report.efficiency_pct,
                "judge_score": report.judge_score,
                "verifiers": [
                    {
                        "name": vr.name,
                        "passed": vr.passed,
                        "weight": vr.weight,
                        "output": vr.output.strip() if vr.output else "",
                    }
                    for vr in report.verifier_results
                ],
            },
            indent=2,
        )
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Evaluation failed: {exc}"})


@mcp_server.tool()
def get_advisor_recommendations(run_id: str) -> str:
    """Get AI Architecture Advisor improvement diagnoses and v2 YAML diff upgrades for an evaluation run.

    Args:
        run_id: The ID of an evaluated run.

    Returns:
        JSON string containing diagnoses, recommendations, and suggested blueprint modifications.
    """
    _ensure_backend_ready()
    try:
        sug = generate_advisor_suggestion(run_id)
        return json.dumps(
            {
                "status": "success",
                "run_id": run_id,
                "proposed_version": sug.proposed_version,
                "summary": sug.summary,
                "diagnoses": [
                    {
                        "target_component": d.target_component,
                        "severity": d.severity,
                        "finding": d.finding,
                        "recommendation": d.recommendation,
                    }
                    for d in sug.diagnoses
                ],
                "proposed_yaml": sug.proposed_yaml,
            },
            indent=2,
        )
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Failed to generate advisor suggestions: {exc}"})


@mcp_server.tool()
def import_skill_directory(
    architecture_id: str,
    source_dir: str,
    embed_files: bool = True,
    link_source_dir: bool = False,
    assign_to_agents: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Load a multi-file skill folder (SKILL.md + references/, scripts/, assets/, resources/) and upsert it into a blueprint.

    Args:
        architecture_id: Saved target blueprint ID.
        source_dir: Path to the local skill folder containing SKILL.md and supporting files.
        embed_files: When True (default), embed supporting files portably inside SkillSpec.files.
        link_source_dir: When True, keep source_dir linked on disk in addition to any embedded files.
        assign_to_agents: Optional list of orchestrator/subagent IDs to bind to this skill via skill edges.

    Returns:
        Structured dictionary with status, skill_id, embedded_file_count, counts, skipped_files, and warnings.
    """
    _ensure_backend_ready()
    try:
        clean_bp_id = validate_safe_slug_id(architecture_id, "blueprint")
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}

    found = _storage_get_blueprint(clean_bp_id)
    if not found:
        return {"status": "error", "message": f"Blueprint `{clean_bp_id}` not found."}

    bp = found[0].model_copy(deep=True)
    try:
        inspected = inspect_skill_directory(source_dir, include_contents=embed_files)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

    skill_id = str(inspected["id"]).strip()
    embedded: List[SkillFileSpec] = (
        [SkillFileSpec.model_validate(item) for item in inspected.get("bundle_files", [])]
        if embed_files
        else []
    )
    new_skill = SkillSpec(
        id=skill_id,
        name=str(inspected["name"]),
        description=str(inspected["description"]),
        instructions=str(inspected.get("instructions") or inspected.get("instructions_preview") or ""),
        source_dir=str(inspected["source_dir"]) if link_source_dir else None,
        files=embedded,
    )

    existing_idx = next((idx for idx, s in enumerate(bp.skills) if s.id == skill_id), None)
    action = "updated" if existing_idx is not None else "added"
    if existing_idx is not None:
        bp.skills[existing_idx] = new_skill
    else:
        bp.skills.append(new_skill)

    valid_agent_ids = {bp.orchestrator.id} | {sa.id for sa in bp.subagents}
    assigned_ok: List[str] = []
    unknown_agents: List[str] = []
    existing_skill_edges = {(e.source, e.target) for e in bp.topology.edges}
    next_order = max((e.order for e in bp.topology.edges), default=0) + 1

    for raw_ag in assign_to_agents or []:
        ag_id = str(raw_ag).strip()
        if not ag_id:
            continue
        if ag_id not in valid_agent_ids:
            unknown_agents.append(ag_id)
            continue
        assigned_ok.append(ag_id)
        if (ag_id, skill_id) not in existing_skill_edges:
            bp.topology.edges.append(
                TopologyEdge(
                    id=f"e_{ag_id}_{skill_id}",
                    source=ag_id,
                    target=skill_id,
                    condition=f"Applies /{skill_id}",
                    order=next_order,
                    required=False,
                    max_loops=1,
                )
            )
            existing_skill_edges.add((ag_id, skill_id))
            next_order += 1

    saved_bp, _yaml, _path = _storage_save_blueprint(bp)
    warnings = _collect_blueprint_warnings(saved_bp)
    warnings.extend(inspected.get("skipped_files") or [])
    if unknown_agents:
        warnings.append(f"Ignored unknown agent ID(s) in assign_to_agents: {', '.join(unknown_agents)}")

    return {
        "status": "success",
        "action": action,
        "architecture_id": saved_bp.metadata.id,
        "skill_id": skill_id,
        "embedded_file_count": len(embedded),
        "source_dir": new_skill.source_dir,
        "assigned_agents": assigned_ok,
        "counts": inspected.get("counts", {}),
        "skipped_files": inspected.get("skipped_files", []),
        "warnings": warnings,
    }


def main() -> None:
    """CLI Entry point for the HarnessForge MCP server."""
    import sys

    transport = "stdio"
    for arg in sys.argv[1:]:
        if arg.startswith("--transport="):
            transport = arg.split("=", 1)[1]
        elif arg == "--sse":
            transport = "sse"

    # Run the MCP server
    mcp_server.run(transport=transport)  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
