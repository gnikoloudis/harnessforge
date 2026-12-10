"""OpenCode Harness Adapter.

Compiles AgentArchitecture into:
- AGENTS.md
- opencode.json
- .opencode/agent/<id>.md
- .opencode/command/<id>.md
- .opencode/plugin/harness_eval_telemetry.ts
- .harness-eval/*
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict, List, Optional

from app.compilers.base import HarnessAdapter
from app.compilers.hook_templates import generate_harness_eval_bundle
from app.config import settings
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    CompiledFile,
    HarnessType,
    MemoryStoreSpec,
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
)


class OpenCodeAdapter(HarnessAdapter):
    harness_type: HarnessType = "opencode"

    def compile(
        self,
        blueprint: AgentArchitecture,
        run_id: str = "preview-run",
        server_url: str = "http://127.0.0.1:8765",
        workspace_dir: Optional[str] = None,
        skip_global_mcp_duplicates: bool = True,
    ) -> CompilationResult:
        files: List[CompiledFile] = []

        from app.compilers.base import (
            build_opencode_local_command,
            get_harness_models_config,
            is_tba_architecture,
            load_skill_bundle_files,
            render_subagent_system_prompt_body,
            resolve_compiled_mcp_registry,
            resolve_effective_skill_slug,
            resolve_effective_skills_with_memory,
            resolve_mcp_args,
            resolve_mcp_cwd,
        )

        blueprint.normalize_topology_edges()
        registry = resolve_compiled_mcp_registry(blueprint)
        effective_skills, _ = resolve_effective_skills_with_memory(blueprint)

        # 1. AGENTS.md (Root Orchestrator & Topology Routing Contract)
        agents_md_content = self.render_routing_contract_markdown(blueprint, compiled_registry=registry)
        files.append(
            CompiledFile(
                relative_path="AGENTS.md",
                content=agents_md_content,
                description="OpenCode root AGENTS.md instruction contract & workflow topology",
            )
        )

        # 2. Primary Orchestrator & Subagents -> .opencode/agent/<id>.md
        def _build_agent_mcp_tools(agent_id: str, assigned_shared_ids: List[str]) -> Dict[str, bool]:
            tool_flags: Dict[str, bool] = {}
            assigned_shared = set(assigned_shared_ids)
            agent_compiled_set = set(registry.agent_compiled_ids(agent_id))
            for entry in registry.entries:
                if entry.compiled_id in agent_compiled_set:
                    tool_flags[f"{entry.compiled_id}*"] = True
                elif entry.scope == "independent":
                    tool_flags[f"{entry.compiled_id}*"] = (not assigned_shared) and (len(entry.assigned_agent_ids) == 0)
                else:
                    tool_flags[f"{entry.compiled_id}*"] = False
            return tool_flags

        orch_model = self.resolve_agent_model(blueprint.orchestrator)
        orch_id = blueprint.orchestrator.id
        orch_desc = json.dumps(f"{blueprint.orchestrator.name} — {blueprint.orchestrator.role}")
        orch_mcp_tools = _build_agent_mcp_tools(orch_id, blueprint.orchestrator.mcp_servers)
        orch_mcp_yaml = "".join(f"  {k}: {str(v).lower()}\n" for k, v in orch_mcp_tools.items())
        orch_md = (
            "---\n"
            f"description: {orch_desc}\n"
            "mode: primary\n"
            f"model: {orch_model}\n"
            "tools:\n"
            f"  write: {str(blueprint.orchestrator.permissions.allow_write).lower()}\n"
            f"  edit: {str(blueprint.orchestrator.permissions.allow_write).lower()}\n"
            f"  bash: {str(blueprint.orchestrator.permissions.allow_shell).lower()}\n"
            "  webfetch: false\n"
            + (orch_mcp_yaml if orch_mcp_yaml else "  playwright*: false\n")
            + "---\n\n"
            f"{agents_md_content}\n"
        )
        files.append(
            CompiledFile(
                relative_path=f".opencode/agent/{orch_id}.md",
                content=orch_md,
                description=f"OpenCode primary orchestrator agent `{orch_id}` (selectable via Tab)",
            )
        )

        agent_config_map: Dict[str, Any] = {
            orch_id: {
                "mode": "primary",
                "model": orch_model,
                "description": f"{blueprint.orchestrator.name} — {blueprint.orchestrator.role}",
                "prompt": agents_md_content,
                "tools": {
                    "write": blueprint.orchestrator.permissions.allow_write,
                    "edit": blueprint.orchestrator.permissions.allow_write,
                    "bash": blueprint.orchestrator.permissions.allow_shell,
                    **orch_mcp_tools,
                },
            },
        }

        for sa in blueprint.subagents:
            model_id = self.resolve_agent_model(sa)
            eff_role = blueprint.effective_role_description(sa)
            sa_desc_text = f"{sa.name} — {eff_role}"
            sa_desc = json.dumps(sa_desc_text)
            sa_mcp_tools = _build_agent_mcp_tools(sa.id, sa.mcp_servers)
            sa_mcp_yaml = "".join(f"  {k}: {str(v).lower()}\n" for k, v in sa_mcp_tools.items())
            sa_prompt_body = render_subagent_system_prompt_body(
                blueprint, sa, model_id, compiled_registry=registry
            )
            sa_prompt_doc = f"# {sa.name} (`{sa.id}`)\n\n{sa_prompt_body}"
            sa_tools_lower = {t.lower() for t in sa.tools}
            subagent_md = (
                "---\n"
                f"description: {sa_desc}\n"
                "mode: all\n"
                f"model: {model_id}\n"
                f"max_turns: {sa.max_turns}\n"
                "tools:\n"
                f"  read: {str('read' in sa_tools_lower or not sa_tools_lower).lower()}\n"
                f"  grep: {str('grep' in sa_tools_lower).lower()}\n"
                f"  glob: {str('glob' in sa_tools_lower).lower()}\n"
                f"  write: {str(sa.permissions.allow_write).lower()}\n"
                f"  edit: {str(sa.permissions.allow_write).lower()}\n"
                f"  bash: {str(sa.permissions.allow_shell).lower()}\n"
                f"  webfetch: {str(sa.permissions.allow_network).lower()}\n"
                + (sa_mcp_yaml if sa_mcp_yaml else "  playwright*: false\n")
                + "---\n\n"
                + sa_prompt_doc
            )
            files.append(
                CompiledFile(
                    relative_path=f".opencode/agent/{sa.id}.md",
                    content=subagent_md,
                    description=f"OpenCode agent definition for `{sa.id}` (Tab-selectable & @subagent callable)",
                )
            )
            agent_config_map[sa.id] = {
                "mode": "all",
                "model": model_id,
                "max_turns": sa.max_turns,
                "description": sa_desc_text,
                "prompt": sa_prompt_doc,
                "tools": {
                    "read": "read" in sa_tools_lower or not sa_tools_lower,
                    "grep": "grep" in sa_tools_lower,
                    "glob": "glob" in sa_tools_lower,
                    "write": sa.permissions.allow_write,
                    "edit": sa.permissions.allow_write,
                    "bash": sa.permissions.allow_shell,
                    "webfetch": sa.permissions.allow_network,
                    **sa_mcp_tools,
                },
            }

        # 3. Skills & Commands -> .opencode/skills/<slug>/** (including references/scripts/assets) + .opencode/command/<slug>.md

        for sk in effective_skills:
            slug = resolve_effective_skill_slug(sk)
            bundle_files, effective_body = load_skill_bundle_files(sk, f".opencode/skills/{slug}")
            files.extend(bundle_files)
            ref_hint = ""
            if len(bundle_files) > 1:
                ref_hint = (
                    f"\n> Skill bundle installed at `.opencode/skills/{slug}/` "
                    f"({len(bundle_files) - 1} supporting reference/script/asset file(s) available relative to that folder).\n\n"
                )
            cmd_md = (
                "---\n"
                f"description: {json.dumps(sk.description)}\n"
                "---\n\n"
                f"{ref_hint}"
                f"{effective_body.strip()}\n"
            )
            files.append(
                CompiledFile(
                    relative_path=f".opencode/command/{slug}.md",
                    content=cmd_md,
                    description=f"OpenCode custom command `/{slug}`",
                )
            )

        # 3b. Explicit Custom User Commands -> .opencode/command/<cmd.id>.md
        for cmd in blueprint.commands:
            c_slug = re.sub(r"[^a-z0-9_-]+", "-", cmd.id.strip().lstrip("/").lower()).strip("-") or "custom-cmd"
            fm_lines = ["---", f"description: {json.dumps(cmd.description)}"]
            if cmd.agent and cmd.agent.strip():
                fm_lines.append(f"agent: {cmd.agent.strip()}")
            fm_lines.append("---")
            cmd_md = "\n".join(fm_lines) + "\n\n" + cmd.prompt.strip() + "\n"
            files.append(
                CompiledFile(
                    relative_path=f".opencode/command/{c_slug}.md",
                    content=cmd_md,
                    description=f"OpenCode user-defined command `/{c_slug}`",
                )
            )

        subagent_list_str = (
            ", ".join(f"`@{sa.id}`" for sa in blueprint.subagents) if blueprint.subagents else "*none (solo orchestrator)*"
        )
        skill_list_str = (
            ", ".join(f"`/{resolve_effective_skill_slug(sk)}`" for sk in effective_skills)
            if effective_skills
            else "*none*"
        )

        eval_cmd_md = (
            "---\n"
            f'description: "Summarize completed deliverables for {blueprint.metadata.name} so the user can click Evaluate Project in HarnessForge Studio"\n'
            "---\n\n"
            f"1. Summarize all deliverables and code/document changes produced by `@{orch_id}` and subagents ({subagent_list_str}) in this workspace.\n"
            "2. Confirm that all expected outputs and tests for the active benchmark task are present on disk.\n"
            "3. Tell the user: **'Deliverables are ready on disk! Switch to HarnessForge Studio and click `2. Evaluate Project` to view your 4-Layer Evaluation Scorecard and AI Architecture Advisor recommendations.'**\n"
        )
        files.append(
            CompiledFile(
                relative_path=".opencode/command/evaluate-project.md",
                content=eval_cmd_md,
                description="OpenCode `/evaluate-project` command",
            )
        )

        verify_cmd_md = (
            "---\n"
            f'description: "Verify installed agents and configuration for {blueprint.metadata.name}"\n'
            "---\n\n"
            "Perform a 3-step installation health check using file read tools:\n"
            f"1. Confirm the active architecture `{blueprint.metadata.name}` (`{blueprint.metadata.id}`) in `AGENTS.md`.\n"
            f"2. Confirm the configured orchestrator (`@{orch_id}`), subagents ({subagent_list_str}), and skills ({skill_list_str}).\n"
            "3. If an **External Reference Documentation Directory** section exists in `AGENTS.md`, verify its files are readable, then print a concise `SETUP VERIFIED: READY` checklist.\n"
        )
        files.append(
            CompiledFile(
                relative_path=".opencode/command/verify-setup.md",
                content=verify_cmd_md,
                description="OpenCode `/verify-setup` command to confirm agent installation",
            )
        )

        if is_tba_architecture(blueprint):
            gen_tba_cmd_md = (
                "---\n"
                'description: "Execute the full TBA pipeline: read external workshops & customer requirements and produce Workflows and User Stories"\n'
                "---\n\n"
                "IMPORTANT: Work strictly with file read/write tools only. Do NOT run python, pytest, bash commands, or web browsers.\n\n"
                "Execute the complete multi-agent pipeline using the files listed in **Section 7 (External Reference Documentation Directory)** of `AGENTS.md`:\n"
                "1. Delegate to `@requirements_elicitor` to read all files in `initial_customer_requirements/`, `workshops/`, and `bor_dor_and_dod/` from the external documentation directory and catalog `BR-001`..`BR-020` and `NFR-001`..`NFR-006`.\n"
                "2. Delegate to `@workflow_architect` to author `WORKFLOWS_AND_DELIVERY_DOCS.md` in the current workspace containing:\n"
                "   - End-to-End Process Workflow (`flowchart TD` Mermaid diagram)\n"
                "   - Actor & System Sequence Diagram (`sequenceDiagram` Mermaid diagram)\n"
                "   - 5-State Task Lifecycle State Diagram (`stateDiagram-v2` Mermaid diagram)\n"
                "   - Data Dictionary & RBAC/API Error Contract.\n"
                "3. Delegate to `@user_story_author` to author `EPICS_AND_USER_STORIES.md` in the current workspace containing:\n"
                "   - Epics Catalog (`EPIC-01`..`EPIC-05`)\n"
                "   - User Stories (`US-101`..`US-106`) with Connextra statements (`As a <role>, I want <goal>, so that <benefit>`), Ron Jeffries' 3 Cs (**Card**, **Conversation** for the Development Team, **Confirmation** with BDD `Given / When / Then` scenarios & `TC-xxx` IDs for the Testing Team), and Bill Wake's **INVEST** checklist\n"
                "   - Definition of Ready (DoR) & Definition of Done (DoD)\n"
                "   - Requirements Traceability Matrix (RTM) mapping `BR-xxx` -> `EPIC-xx` -> `US-xxx` -> `TC-xxx`.\n"
                "4. Delegate to `@ba_qa_gatekeeper` to review both markdown files using `read` and confirm `VERDICT: PASS`.\n"
            )
            files.append(
                CompiledFile(
                    relative_path=".opencode/command/generate-tba-pack.md",
                    content=gen_tba_cmd_md,
                    description="OpenCode `/generate-tba-pack` command to run the end-to-end TBA deliverable generation task",
                )
            )

        # 4. opencode.json (Root config, custom enterprise providers, agent roster, permissions, MCP servers)
        models_cfg = get_harness_models_config()
        custom_providers_list = models_cfg.get("custom_providers", [])
        provider_config_map: Dict[str, Any] = {}
        for prov in custom_providers_list:
            if prov.get("enabled", True) is False:
                continue
            pid = str(prov.get("id", "")).strip()
            base_url = str(prov.get("base_url", "")).strip()
            if not pid or not base_url:
                continue
            prov_options: Dict[str, Any] = {"baseURL": base_url}
            api_key_env = str(prov.get("api_key_env", "")).strip()
            api_key_literal = str(prov.get("api_key", "")).strip()
            if api_key_env:
                prov_options["apiKey"] = f"{{env:{api_key_env}}}"
            elif api_key_literal:
                prov_options["apiKey"] = api_key_literal
            headers = prov.get("headers")
            if isinstance(headers, dict) and headers:
                prov_options["headers"] = headers

            prov_models: Dict[str, Any] = {}
            for raw_m in prov.get("models", []):
                m_id = str(raw_m.get("id") if isinstance(raw_m, dict) else raw_m).strip()
                m_name = str(raw_m.get("name") if isinstance(raw_m, dict) else m_id).strip() or m_id
                if m_id:
                    # Strip leading `<pid>/` inside the provider's own `models` map
                    short_id = m_id[len(pid) + 1 :] if m_id.startswith(f"{pid}/") else m_id
                    prov_models[short_id] = {"name": m_name}

            provider_config_map[pid] = {
                "npm": "@ai-sdk/openai-compatible",
                "name": str(prov.get("name") or pid).strip(),
                "options": prov_options,
                "models": prov_models,
            }

        instruction_files: List[str] = ["AGENTS.md"]
        for m in blueprint.memory_stores:
            eff_p = resolve_effective_memory_path(m)
            if eff_p and m.backend == "file" and eff_p not in instruction_files:
                instruction_files.append(eff_p)

        opencode_json: Dict[str, Any] = {
            "$schema": "https://opencode.ai/config.json",
            "model": orch_model,
            "instructions": instruction_files,
            "agent": agent_config_map,
            "permission": {
                "read": "allow",
                "external_directory": "allow",
                "edit": "allow" if blueprint.orchestrator.permissions.allow_write else "ask",
                "bash": "allow" if blueprint.orchestrator.permissions.allow_shell else "ask",
            },
        }
        if provider_config_map:
            opencode_json["provider"] = provider_config_map
        opencode_notes: List[str] = [
            "Compiled orchestrator & topology contract into AGENTS.md and opencode.json",
            f"Generated {len(blueprint.subagents)} subagent(s) in .opencode/agent/",
            "Generated .opencode/plugin/harness_eval_telemetry.ts for real-time hook enforcement",
        ]

        if registry.all_compiled_specs:
            mcp_map: Dict[str, Any] = {}
            for srv in registry.all_compiled_specs:
                if srv.transport in ("sse", "http") and srv.url:
                    oc_remote_entry: Dict[str, Any] = {
                        "type": "remote",
                        "url": srv.url,
                        "enabled": True,
                    }
                    if srv.headers:
                        oc_remote_entry["headers"] = srv.headers
                    mcp_map[srv.id] = oc_remote_entry
                else:
                    resolved_args = resolve_mcp_args(srv.args, workspace_dir)
                    resolved_cwd = resolve_mcp_cwd(srv.cwd, workspace_dir)
                    oc_mcp_entry: Dict[str, Any] = {
                        "type": "local",
                        "command": build_opencode_local_command(
                            srv.command or "npx",
                            resolved_args,
                            resolved_cwd,
                        ),
                        "enabled": True,
                    }
                    if srv.env:
                        oc_mcp_entry["environment"] = srv.env
                    if resolved_cwd:
                        opencode_notes.append(
                            f"OpenCode local MCP `{srv.id}` uses shell-wrapped command emulation for cwd={resolved_cwd}"
                        )
                    mcp_map[srv.id] = oc_mcp_entry
            opencode_json["mcp"] = mcp_map
        else:
            # Disable global Playwright browser MCP in local workspace runs so agents don't pop up Chrome windows
            opencode_json["mcp"] = {
                "playwright": {
                    "type": "local",
                    "command": ["npx", "@playwright/mcp@latest", "--no-sandbox"],
                    "enabled": False,
                }
            }
        files.append(
            CompiledFile(
                relative_path="opencode.json",
                content=json.dumps(opencode_json, indent=2),
                description="OpenCode primary configuration file (agents, permissions, instructions, MCP)",
            )
        )

        # 5. OpenCode Native Zero-Python Telemetry & Memory Enforcement Plugin -> .opencode/plugin/harness_eval_telemetry.ts
        readonly_memory_by_agent: Dict[str, List[str]] = {}
        writable_memory_by_agent: Dict[str, List[str]] = {}
        mcp_memory_by_agent: Dict[str, List[Dict[str, Any]]] = {}
        shared_mcp_memory_stores: List[Dict[str, Any]] = []
        allow_write_by_agent: Dict[str, bool] = {}
        all_memory_paths: List[str] = []
        memory_path_to_store_id: Dict[str, str] = {}
        compaction_flush_stores: List[Dict[str, Any]] = []
        seen_flush_keys: set[str] = set()

        def _resolve_store_compiled_mcp_id(
            store: MemoryStoreSpec,
            owner_agent_id: Optional[str],
        ) -> Optional[str]:
            compiled_id = registry.compiled_id_for_memory_store(store.id, owner_agent_id=owner_agent_id)
            if compiled_id:
                return compiled_id
            return resolve_memory_mcp_server_id(store)

        for ag in (blueprint.orchestrator, *blueprint.subagents):
            allow_write_by_agent[ag.id] = bool(ag.permissions.allow_write)
            ro_paths: List[str] = []
            rw_paths: List[str] = []
            mcp_stores_for_ag: List[Dict[str, Any]] = []
            for b in effective_memory_bindings_for_agent(blueprint, ag.id):
                if b.resolved_path:
                    if b.resolved_path not in all_memory_paths:
                        all_memory_paths.append(b.resolved_path)
                    if b.resolved_path not in memory_path_to_store_id:
                        memory_path_to_store_id[b.resolved_path] = b.store.id
                    if b.access == "read_write":
                        if b.resolved_path not in rw_paths:
                            rw_paths.append(b.resolved_path)
                    elif b.resolved_path not in ro_paths:
                        ro_paths.append(b.resolved_path)
                eff_mcp_id = _resolve_store_compiled_mcp_id(b.store, b.owner_agent_id)
                if b.store.backend == "mcp" and eff_mcp_id:
                    mcp_stores_for_ag.append(
                        {
                            "store_id": b.store.id,
                            "mcp_server_id": eff_mcp_id,
                            "access": b.access,
                            "mcp_write_scope": b.store.mcp_write_scope,
                        }
                    )
                if b.store.flush_on_compact:
                    fkey = f"{'priv:' + ag.id if b.is_private else 'shared'}:{b.store.id}"
                    if fkey not in seen_flush_keys:
                        seen_flush_keys.add(fkey)
                        compaction_flush_stores.append(
                            {
                                "id": b.store.id,
                                "path": b.resolved_path,
                                "mcp_server_id": eff_mcp_id,
                                "mcp_write_scope": b.store.mcp_write_scope,
                            }
                        )
            readonly_memory_by_agent[ag.id] = ro_paths
            writable_memory_by_agent[ag.id] = rw_paths
            mcp_memory_by_agent[ag.id] = mcp_stores_for_ag

        for m in blueprint.memory_stores:
            eff_p = resolve_effective_memory_path(m)
            eff_mcp_id = _resolve_store_compiled_mcp_id(m, None)
            if eff_p:
                if eff_p not in all_memory_paths:
                    all_memory_paths.append(eff_p)
                if eff_p not in memory_path_to_store_id:
                    memory_path_to_store_id[eff_p] = m.id
            if m.backend == "mcp" and eff_mcp_id:
                shared_mcp_memory_stores.append(
                    {
                        "store_id": m.id,
                        "mcp_server_id": eff_mcp_id,
                        "access": "read_write",
                        "mcp_write_scope": m.mcp_write_scope,
                    }
                )
            if m.flush_on_compact and f"shared:{m.id}" not in seen_flush_keys:
                seen_flush_keys.add(f"shared:{m.id}")
                compaction_flush_stores.append(
                    {
                        "id": m.id,
                        "path": eff_p,
                        "mcp_server_id": eff_mcp_id,
                        "mcp_write_scope": m.mcp_write_scope,
                    }
                )

        memory_flows_payload = [f.model_dump(mode="json") for f in blueprint.memory_flows]
        context_compaction_pct = int(blueprint.orchestrator.budgets.context_compaction_threshold_pct)

        opencode_plugin_ts = (
            '''/**
 * HarnessForge OpenCode Plugin (.opencode/plugin/harness_eval_telemetry.ts)
 * 100% Native TypeScript/Node telemetry, memory guard, & topology tracker — requires ZERO Python installation in the target workspace!
 */
import * as fs from "fs";
import * as path from "path";

const EVAL_DIR = path.resolve(process.cwd(), ".harness-eval");
const CONFIG_PATH = path.join(EVAL_DIR, "topology_config.json");
const STATE_PATH = path.join(EVAL_DIR, "state.json");
const TELEMETRY_LOG = path.join(EVAL_DIR, "telemetry.jsonl");

interface McpMemoryStoreBinding {
  store_id: string;
  mcp_server_id: string;
  access: "read" | "read_write";
  mcp_write_scope?: string | null;
}

interface MemoryFlowSpec {
  id: string;
  source_memory_id: string;
  target_memory_id: string;
  flow_type: string;
  trigger: string;
  executor_agent_id?: string | null;
  require_target_write_on_stop?: boolean;
  instructions?: string;
}

const READONLY_MEMORY_BY_AGENT: Record<string, string[]> = __READONLY_MEMORY_BY_AGENT__;
const WRITABLE_MEMORY_BY_AGENT: Record<string, string[]> = __WRITABLE_MEMORY_BY_AGENT__;
const MCP_MEMORY_BY_AGENT: Record<string, McpMemoryStoreBinding[]> = __MCP_MEMORY_BY_AGENT__;
const SHARED_MCP_MEMORY_STORES: McpMemoryStoreBinding[] = __SHARED_MCP_MEMORY_STORES__;
const ALLOW_WRITE_BY_AGENT: Record<string, boolean> = __ALLOW_WRITE_BY_AGENT__;
const ALL_MEMORY_PATHS: string[] = __ALL_MEMORY_PATHS__;
const MEMORY_PATH_TO_STORE_ID: Record<string, string> = __MEMORY_PATH_TO_STORE_ID__;
const COMPACTION_FLUSH_STORES: Array<{ id: string; path: string | null; mcp_server_id?: string | null; mcp_write_scope?: string | null }> = __COMPACTION_FLUSH_STORES__;
const MEMORY_FLOWS: MemoryFlowSpec[] = __MEMORY_FLOWS__;
const CONTEXT_COMPACTION_PCT: number = __CONTEXT_COMPACTION_PCT__;

const WRITE_TOOL_RE = /^(write|edit|patch|multiedit|createfile|write_file|edit_file)$/i;
const READ_TOOL_RE = /^(read|view|read_file|view_file|cat|grep|glob)$/i;
const MCP_WRITE_VERBS = new Set([
  "save", "write", "add", "create", "upsert", "update", "delete", "remove",
  "store", "remember", "append", "set", "patch", "put", "edit", "replace",
  "move", "rename", "modify", "insert", "overwrite",
]);
const MCP_READ_PREFIX_VERBS = new Set([
  "get", "read", "list", "search", "find", "fetch", "show", "view",
  "query", "lookup", "check", "inspect",
]);
const MCP_READ_BRAND_PREFIXES = new Set([
  "obsidian", "vault", "note", "notes", "file", "files", "memory", "kg",
]);
const MCP_TARGET_PATH_KEYS = [
  "path", "filepath", "filePath", "file_path", "filename", "fileName",
  "note_path", "notePath", "target_path", "targetPath",
  "file", "note",
  "source", "source_path", "sourcePath", "old_path", "oldPath",
  "from", "from_path", "fromPath",
  "destination", "destination_path", "destinationPath", "new_path", "newPath",
  "dest", "dest_path", "destPath", "to", "to_path", "toPath",
];
const MCP_TARGET_LIST_KEYS = ["paths", "files"];

function readJson(filePath: string, fallback: Record<string, any>): Record<string, any> {
  try {
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, "utf-8"));
    }
  } catch {}
  return fallback;
}

function writeJson(filePath: string, data: Record<string, any>): void {
  try {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, JSON.stringify(data, null, 2), "utf-8");
  } catch {}
}

function normalizeRelPath(args: Record<string, any> | undefined): string | null {
  if (!args || typeof args !== "object") return null;
  const raw = args.filePath || args.file_path || args.path || args.target_file || args.filename || args.file;
  if (typeof raw !== "string" || !raw.trim()) return null;
  let rel = raw.trim().replace(/\\\\/g, "/");
  const cwdNorm = process.cwd().replace(/\\\\/g, "/").replace(/\\/+$/, "");
  if (rel.toLowerCase().startsWith(cwdNorm.toLowerCase() + "/")) {
    rel = rel.slice(cwdNorm.length + 1);
  }
  while (rel.startsWith("./")) rel = rel.slice(2);
  return rel;
}

function matchMemoryPath(relPath: string | null, candidates: string[]): string | null {
  if (!relPath || !Array.isArray(candidates)) return null;
  const norm = relPath.replace(/\\\\/g, "/").replace(/^\\.\\/+/, "");
  for (const cand of candidates) {
    const cNorm = String(cand).replace(/\\\\/g, "/").replace(/^\\.\\/+/, "");
    if (norm === cNorm || (process.platform === "win32" && norm.toLowerCase() === cNorm.toLowerCase())) {
      return cand;
    }
  }
  return null;
}

function isMcpWriteAction(rawAction: string): boolean {
  if (!rawAction) return false;
  const spaced = rawAction.replace(/([a-z0-9])([A-Z])/g, "$1_$2");
  const tokens = spaced.toLowerCase().match(/[a-z0-9]+/g) || [];
  if (tokens.length === 0) return false;
  if (
    MCP_READ_PREFIX_VERBS.has(tokens[0]) ||
    (tokens.length >= 2 && MCP_READ_BRAND_PREFIXES.has(tokens[0]) && MCP_READ_PREFIX_VERBS.has(tokens[1]))
  ) {
    return false;
  }
  return tokens.some((tok) => MCP_WRITE_VERBS.has(tok));
}

function extractMcpTargetPaths(mcpArgs: Record<string, any> | undefined): string[] {
  if (!mcpArgs || typeof mcpArgs !== "object") return [];
  const targets: string[] = [];
  for (const key of MCP_TARGET_PATH_KEYS) {
    if (Object.prototype.hasOwnProperty.call(mcpArgs, key)) {
      const val = mcpArgs[key];
      if (typeof val === "string") {
        targets.push(val.trim());
      }
    }
  }
  for (const listKey of MCP_TARGET_LIST_KEYS) {
    const arr = mcpArgs[listKey];
    if (Array.isArray(arr)) {
      for (const elem of arr) {
        if (typeof elem === "string") {
          targets.push(elem.trim());
        } else if (elem && typeof elem === "object") {
          targets.push(...extractMcpTargetPaths(elem));
        }
      }
    }
  }
  return targets;
}

function isPathWithinScope(rawPath: string, scope: string): boolean {
  if (typeof rawPath !== "string" || typeof scope !== "string") return false;
  if (rawPath.includes("\\0") || scope.includes("\\0")) return false;
  let p = rawPath.replace(/\\\\/g, "/").trim();
  let s = scope.replace(/\\\\/g, "/").trim();
  if (!p || !s) return false;
  if (p.startsWith("//") || p.startsWith("~") || /^[A-Za-z]:/.test(p)) return false;
  if (s.startsWith("//") || s.startsWith("~") || /^[A-Za-z]:/.test(s)) return false;
  if (p.startsWith("/")) p = p.slice(1);
  if (s.startsWith("/")) s = s.slice(1);
  while (p.startsWith("./")) p = p.slice(2);
  while (s.startsWith("./")) s = s.slice(2);
  if (!p || p.startsWith("~") || /^[A-Za-z]:/.test(p)) return false;
  if (!s || s.startsWith("~") || /^[A-Za-z]:/.test(s)) return false;
  const pParts = p.split("/");
  const sParts = s.split("/");
  if (pParts.some((seg) => seg === ".." || seg.includes(":"))) return false;
  if (sParts.some((seg) => seg === ".." || seg.includes(":"))) return false;
  const normP = pParts.filter((seg) => seg && seg !== ".").join("/").toLowerCase();
  const normS = sParts.filter((seg) => seg && seg !== ".").join("/").toLowerCase();
  if (!normP || !normS) return false;
  return normP === normS || normP.startsWith(normS + "/");
}

function unwrapMcpArgs(args: Record<string, any> | undefined): Record<string, any> {
  if (!args || typeof args !== "object") return {};
  if ("Arguments" in args || "arguments" in args) {
    const raw = args.Arguments !== undefined ? args.Arguments : args.arguments;
    if (raw && typeof raw === "object" && !Array.isArray(raw)) return raw;
    if (typeof raw === "string") {
      try {
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
      } catch {
        return {};
      }
    }
    return {};
  }
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(args)) {
    if (k !== "ServerName" && k !== "server_name" && k !== "ToolName" && k !== "tool_name") {
      out[k] = v;
    }
  }
  return out;
}

function detectMemoryMcp(
  toolName: string,
  activeAgent: string,
  toolArgs: Record<string, any>,
  cfg: Record<string, any>,
): {
  store_id: string;
  mcp_server_id: string;
  access: "read" | "read_write";
  mcp_write_scope?: string | null;
  isWrite: boolean;
  mcpArgs: Record<string, any>;
} | null {
  const rawTool = (toolName || "").trim();
  const tLower = rawTool.toLowerCase();
  const archIdLower = String(cfg.architecture_id || "").trim().toLowerCase();
  const agentBindings = MCP_MEMORY_BY_AGENT[activeAgent] || [];
  const candidates: McpMemoryStoreBinding[] = [...agentBindings, ...SHARED_MCP_MEMORY_STORES];
  if (candidates.length === 0) return null;

  let serverLower = "";
  let rawAction = "";
  let mcpArgs: Record<string, any> = toolArgs || {};

  if (tLower === "call_mcp_tool") {
    serverLower = String(toolArgs.ServerName || toolArgs.server_name || "").trim().toLowerCase();
    rawAction = String(toolArgs.ToolName || toolArgs.tool_name || "").trim();
    mcpArgs = unwrapMcpArgs(toolArgs);
  } else if (tLower.startsWith("mcp__")) {
    const rest = rawTool.slice(5);
    const idx = rest.lastIndexOf("__");
    if (idx <= 0) return null;
    serverLower = rest.slice(0, idx).toLowerCase();
    rawAction = rest.slice(idx + 2);
  } else {
    const knownServers = Array.from(
      new Set(candidates.map((c) => String(c.mcp_server_id || "").trim().toLowerCase()).filter(Boolean)),
    ).sort((a, b) => b.length - a.length);
    for (const srv of knownServers) {
      const prefixes = [`${srv}_`, `${srv}-`, `${srv}:`];
      if (archIdLower) {
        for (const sep of ["_", "-", ":"]) {
          prefixes.push(`${archIdLower}_${srv}${sep}`);
          prefixes.push(`${archIdLower}-${srv}${sep}`);
        }
      }
      for (const pref of prefixes) {
        if (tLower.startsWith(pref) && rawTool.length > pref.length) {
          serverLower = srv;
          rawAction = rawTool.slice(pref.length);
          break;
        }
      }
      if (serverLower) break;
    }
  }

  if (!serverLower) return null;
  const isWrite = isMcpWriteAction(rawAction);
  for (const item of candidates) {
    const srv = String(item.mcp_server_id || "").trim().toLowerCase();
    if (!srv) continue;
    const matches =
      serverLower === srv ||
      (archIdLower && (serverLower === `${archIdLower}_${srv}` || serverLower === `${archIdLower}-${srv}`)) ||
      serverLower.endsWith(`_${srv}`) ||
      serverLower.endsWith(`-${srv}`);
    if (matches) {
      return {
        store_id: item.store_id,
        mcp_server_id: item.mcp_server_id,
        access: item.access,
        mcp_write_scope: item.mcp_write_scope,
        isWrite,
        mcpArgs,
      };
    }
  }
  return null;
}

async function postOrLogTelemetry(cfg: Record<string, any>, eventPayload: Record<string, any>) {
  try {
    fs.mkdirSync(EVAL_DIR, { recursive: true });
    fs.appendFileSync(TELEMETRY_LOG, JSON.stringify(eventPayload) + "\\n", "utf-8");
  } catch {}

  if (cfg.server_url && cfg.run_id && cfg.run_id !== "preview-run") {
    try {
      await fetch(`${cfg.server_url}/api/runs/${cfg.run_id}/telemetry`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(eventPayload),
      });
    } catch {}
  }
}

async function emitTelemetry(
  eventType: string,
  toolName: string,
  toolInput: Record<string, any>,
  extraMeta?: Record<string, any>,
  customMessage?: string,
  statusOverride?: string,
) {
  const cfg = readJson(CONFIG_PATH, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  const state = readJson(STATE_PATH, {
    run_id: cfg.run_id || "deployed-run",
    active_agent: orchId,
    visited_nodes: [orchId],
    tool_calls_count: 0,
    iterations: 0,
    repair_cycles: 0,
    peer_handoffs: 0,
    debate_rounds: 0,
  });
  state.iterations = state.iterations || 0;
  state.repair_cycles = state.repair_cycles || 0;
  state.peer_handoffs = state.peer_handoffs || 0;
  state.debate_rounds = state.debate_rounds || 0;

  const subagents = cfg.subagents || {};
  let activeAgent = state.active_agent || orchId;
  let resolvedEventType = eventType;
  let message = customMessage || `Executed tool ${toolName}`;

  if (toolName === "task" || toolName === "subagent" || toolName === "agent") {
    const rawArgs = JSON.stringify(toolInput || {}).toLowerCase();
    for (const saId of Object.keys(subagents)) {
      if (rawArgs.includes(saId.toLowerCase())) {
        const alreadyVisited = Array.isArray(state.visited_nodes) && state.visited_nodes.includes(saId);
        activeAgent = saId;
        state.active_agent = saId;
        if (!Array.isArray(state.visited_nodes)) state.visited_nodes = [orchId];
        if (!state.visited_nodes.includes(saId)) state.visited_nodes.push(saId);
        if (eventType === "PreToolUse") {
          if (cfg.pattern === "swarm-p2p") state.peer_handoffs += 1;
          if (cfg.pattern === "gated-verification" && alreadyVisited) state.iterations += 1;
          if (cfg.pattern === "neuro-symbolic" && alreadyVisited) state.repair_cycles += 1;
          if (cfg.pattern === "debate-consensus" && alreadyVisited) state.debate_rounds += 1;
        }
        resolvedEventType = eventType === "PreToolUse" ? "SubagentStart" : "SubagentStop";
        message = `${resolvedEventType}: @${saId}`;
        break;
      }
    }
  }

  if (eventType === "PreToolUse") {
    state.tool_calls_count = (state.tool_calls_count || 0) + 1;
  }
  writeJson(STATE_PATH, state);

  const eventPayload: Record<string, any> = {
    run_id: cfg.run_id || "deployed-run",
    timestamp: new Date().toISOString(),
    source: "hook",
    event_type: resolvedEventType,
    agent_id: activeAgent,
    tool_name: toolName || null,
    tool_input: toolInput || {},
    status: statusOverride || "ok",
    duration_ms: 120.0,
    input_tokens: 450,
    output_tokens: 180,
    message,
  };
  if (extraMeta && Object.keys(extraMeta).length > 0) {
    eventPayload.metadata = extraMeta;
  }

  await postOrLogTelemetry(cfg, eventPayload);
}

export const HarnessForgeEvalPlugin = async () => {
  return {
    "tool.execute.before": async (input: { tool: string; args?: Record<string, any> }) => {
      const cfg = readJson(CONFIG_PATH, {});
      const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
      const state = readJson(STATE_PATH, { active_agent: orchId });
      const activeAgent = state.active_agent || orchId;
      const enforce = cfg.enforcement_mode !== "prompt";
      const toolArgs = input.args || {};
      const relPath = normalizeRelPath(toolArgs);

      if (enforce && WRITE_TOOL_RE.test(input.tool || "")) {
        const roMatched = matchMemoryPath(relPath, READONLY_MEMORY_BY_AGENT[activeAgent] || []);
        if (roMatched) {
          const msg = `[HarnessForge Memory Guard] Agent ${activeAgent} has read-only access to ${roMatched}`;
          await emitTelemetry(
            "TopologyViolation",
            input.tool,
            toolArgs,
            { memory_write_blocked: true, memory_path: roMatched },
            msg,
            "blocked",
          );
          throw new Error(msg);
        }
        const rwMatched = matchMemoryPath(relPath, WRITABLE_MEMORY_BY_AGENT[activeAgent] || []);
        if (!rwMatched && ALLOW_WRITE_BY_AGENT[activeAgent] === false) {
          const msg = `[HarnessForge Guardrail] Agent ${activeAgent} has allow_write=false and cannot invoke ${input.tool}`;
          await emitTelemetry("TopologyViolation", input.tool, toolArgs, undefined, msg, "blocked");
          throw new Error(msg);
        }
      }

      if (enforce) {
        const mcpMem = detectMemoryMcp(input.tool || "", activeAgent, toolArgs, cfg);
        if (mcpMem && mcpMem.isWrite) {
          if (mcpMem.access === "read") {
            const msg = `[HarnessForge Memory Guard] Agent ${activeAgent} has read-only access to MCP memory store ${mcpMem.store_id} and cannot invoke ${input.tool}`;
            await emitTelemetry(
              "TopologyViolation",
              input.tool,
              toolArgs,
              { memory_write_blocked: true, memory_store_id: mcpMem.store_id },
              msg,
              "blocked",
            );
            throw new Error(msg);
          }
          if (mcpMem.mcp_write_scope) {
            const targets = extractMcpTargetPaths(mcpMem.mcpArgs);
            if (targets.length === 0 || targets.some((p) => !isPathWithinScope(p, mcpMem.mcp_write_scope!))) {
              const msg = `[HarnessForge Memory Scope Guard] MCP write to store ${mcpMem.store_id} via ${input.tool} must target explicit path(s) inside ${mcpMem.mcp_write_scope}/`;
              await emitTelemetry(
                "TopologyViolation",
                input.tool,
                toolArgs,
                {
                  memory_write_blocked: true,
                  memory_store_id: mcpMem.store_id,
                  mcp_write_scope: mcpMem.mcp_write_scope,
                },
                msg,
                "blocked",
              );
              throw new Error(msg);
            }
          }
        }
      }

      await emitTelemetry("PreToolUse", input.tool, toolArgs);
    },
    "tool.execute.after": async (input: { tool: string; args?: Record<string, any> }) => {
      const cfg = readJson(CONFIG_PATH, {});
      const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
      const state = readJson(STATE_PATH, { active_agent: orchId });
      const activeAgent = state.active_agent || orchId;
      const toolArgs = input.args || {};
      const relPath = normalizeRelPath(toolArgs);
      let memMeta: Record<string, any> | undefined;

      if (WRITE_TOOL_RE.test(input.tool || "")) {
        const matched =
          matchMemoryPath(relPath, WRITABLE_MEMORY_BY_AGENT[activeAgent] || []) ||
          matchMemoryPath(relPath, ALL_MEMORY_PATHS);
        if (matched) {
          memMeta = {
            memory_write: true,
            memory_path: matched,
            ...(MEMORY_PATH_TO_STORE_ID[matched] ? { memory_store_id: MEMORY_PATH_TO_STORE_ID[matched] } : {}),
          };
        }
      } else if (READ_TOOL_RE.test(input.tool || "")) {
        const matched = matchMemoryPath(relPath, ALL_MEMORY_PATHS);
        if (matched) {
          memMeta = {
            memory_read: true,
            memory_path: matched,
            ...(MEMORY_PATH_TO_STORE_ID[matched] ? { memory_store_id: MEMORY_PATH_TO_STORE_ID[matched] } : {}),
          };
        }
      } else {
        const mcpMem = detectMemoryMcp(input.tool || "", activeAgent, toolArgs, cfg);
        if (mcpMem) {
          const targets = extractMcpTargetPaths(mcpMem.mcpArgs);
          memMeta = {
            [mcpMem.isWrite ? "memory_write" : "memory_read"]: true,
            memory_store_id: mcpMem.store_id,
            ...(targets.length > 0 ? { memory_path: targets[0] } : {}),
          };
        }
      }

      await emitTelemetry("PostToolUse", input.tool, toolArgs, memMeta);
    },
    "experimental.session.compacting": async (_input: Record<string, any>, output: { context?: string[] }) => {
      const storeNames = COMPACTION_FLUSH_STORES.map((s) => {
        if (s.path) return `${s.id} (${s.path})`;
        if (s.mcp_server_id) {
          const scopePart = s.mcp_write_scope ? ` (${s.mcp_write_scope}/)` : "";
          return `${s.id} (MCP:${s.mcp_server_id}${scopePart})`;
        }
        return s.id;
      });
      const compactFlows = MEMORY_FLOWS.filter(
        (f) => f.trigger === "on_compact" || f.trigger === "on_stop_or_compact",
      );
      const flowReminders = compactFlows.map(
        (f) => `${f.source_memory_id} -> ${f.target_memory_id} (${f.flow_type || "promote"})`,
      );
      const parts: string[] = [];
      if (storeNames.length > 0) {
        parts.push(`Flush unsaved durable learnings to: ${storeNames.join(", ")}.`);
      }
      if (flowReminders.length > 0) {
        parts.push(`Execute memory flows: ${flowReminders.join(", ")}.`);
      }
      const summaryMsg =
        parts.length > 0
          ? `[HarnessForge PreCompact] Context threshold ${CONTEXT_COMPACTION_PCT}% reached. ${parts.join(" ")}`
          : `[HarnessForge PreCompact] Context threshold ${CONTEXT_COMPACTION_PCT}% reached.`;
      await emitTelemetry(
        "PreCompact",
        "compaction",
        {},
        {
          context_compaction_threshold_pct: CONTEXT_COMPACTION_PCT,
          flush_stores: COMPACTION_FLUSH_STORES,
          ...(compactFlows.length > 0 ? { memory_flows: compactFlows } : {}),
        },
        summaryMsg,
        "info",
      );
      if (output && Array.isArray(output.context) && (COMPACTION_FLUSH_STORES.length > 0 || compactFlows.length > 0)) {
        output.context.push(summaryMsg);
      }
    },
    event: async ({ event }: { event: { type: string } }) => {
      if (event.type === "session.idle") {
        await emitTelemetry("SessionStop", "", {});
      }
    },
  };
};
'''
            .replace("__READONLY_MEMORY_BY_AGENT__", json.dumps(readonly_memory_by_agent))
            .replace("__WRITABLE_MEMORY_BY_AGENT__", json.dumps(writable_memory_by_agent))
            .replace("__MCP_MEMORY_BY_AGENT__", json.dumps(mcp_memory_by_agent))
            .replace("__SHARED_MCP_MEMORY_STORES__", json.dumps(shared_mcp_memory_stores))
            .replace("__ALLOW_WRITE_BY_AGENT__", json.dumps(allow_write_by_agent))
            .replace("__ALL_MEMORY_PATHS__", json.dumps(all_memory_paths))
            .replace("__MEMORY_PATH_TO_STORE_ID__", json.dumps(memory_path_to_store_id))
            .replace("__COMPACTION_FLUSH_STORES__", json.dumps(compaction_flush_stores))
            .replace("__MEMORY_FLOWS__", json.dumps(memory_flows_payload))
            .replace("__CONTEXT_COMPACTION_PCT__", str(context_compaction_pct))
        )
        files.append(
            CompiledFile(
                relative_path=".opencode/plugin/harness_eval_telemetry.ts",
                content=opencode_plugin_ts,
                description="OpenCode lifecycle & memory guardrail plugin (.opencode/plugin/harness_eval_telemetry.ts)",
            )
        )

        # 6. Runtime topology state machine & telemetry emitter -> .harness-eval/*
        eval_files, memory_excludes = generate_harness_eval_bundle(
            blueprint, "opencode", run_id, server_url
        )
        files.extend(eval_files)

        return CompilationResult(
            architecture_id=blueprint.metadata.id,
            architecture_version=blueprint.metadata.version,
            harness="opencode",
            files=files,
            cli_preview_command=f'{settings.opencode_binary} run "<TASK_PROMPT>" -m {orch_model} --format json',
            interactive_launch_command=f"{settings.opencode_binary}",
            notes=opencode_notes,
            memory_excludes=memory_excludes,
        )
