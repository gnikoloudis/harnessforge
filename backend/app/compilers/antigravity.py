"""Antigravity (AGY) Harness Adapter.

Compiles AgentArchitecture into official Antigravity pure plugin architecture:
- GEMINI.md (Workspace-root always-on directory rule pointing to the active plugin)
- .agents/plugins/<architecture_id>/
  - plugin.json (Native Antigravity plugin manifest)
  - mcp_config.json (Official Antigravity MCP servers configuration)
  - hooks.json (Official Antigravity lifecycle telemetry & topology guard hooks)
  - rules/AGENTS.md (Consolidated architecture rules & subagent routing contract)
  - agents/<id>.md (Subagent specifications with YAML frontmatter)
  - skills/<id>/SKILL.md (All blueprint and built-in workflow skills)
- .harness-eval/* (Telemetry and topology state machine)
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict, List, Optional, Sequence

from app.compilers.base import HarnessAdapter
from app.compilers.hook_templates import generate_harness_eval_bundle
from app.config import settings
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    CompiledFile,
    HarnessType,
    MCPServerSpec,
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
)


ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN: int = 64
ANTIGRAVITY_RECOMMENDED_MIN_TOOL_BUDGET: int = 24
_ANTIGRAVITY_MCP_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def _known_longest_mcp_tool(srv: MCPServerSpec) -> Optional[str]:
    """Return the longest known tool name for well-known MCP servers, or None for custom servers."""
    sid = (srv.id or "").strip().lower()
    cmd_and_args = " ".join([srv.command or "", *(srv.args or [])]).lower()

    if re.search(r"(?:^|__)harnessforge(?:_\d+)?$", sid) or "app.mcp.server" in cmd_and_args:
        return "evaluate_workspace_deliverables"
    if (
        re.search(r"(?:^|__)(?:task-outcome-memory|tom)(?:_\d+)?$", sid)
        or "app.mcp.memory_mcp_server" in cmd_and_args
    ):
        return "prepare_retry_plan"
    if re.search(r"(?:^|__)playwright(?:_\d+)?$", sid) or "@playwright/mcp" in cmd_and_args:
        return "browser_console_messages"
    if re.search(r"(?:^|__)memory-kg(?:_\d+)?$", sid) or "@modelcontextprotocol/server-memory" in cmd_and_args:
        return "delete_observations"
    if re.search(r"(?:^|__)code-graph(?:_\d+)?$", sid) or "@sdsrs/code-graph" in cmd_and_args:
        return "semantic_code_search"
    if re.search(r"(?:^|__)memory-obsidian-vault(?:_\d+)?$", sid) or "mcpvault" in cmd_and_args:
        return "list_directory_contents"
    return None


def check_antigravity_mcp_tool_name_limits(
    plugin_id: str,
    specs: Sequence[MCPServerSpec],
) -> List[str]:
    """Validate Antigravity qualified MCP tool-name budgets and env timeout placement without renaming IDs."""
    if not specs:
        return []

    warnings: List[str] = []
    for srv in specs:
        base_name = f"mcp_{plugin_id}_{srv.id}"
        if not _ANTIGRAVITY_MCP_NAME_RE.match(base_name):
            warnings.append(
                f"Warning: Antigravity MCP server `{srv.id}` with blueprint ID `{plugin_id}` produces "
                f"invalid qualified tool prefix `{base_name}` (only `[a-zA-Z0-9_-]` characters are valid; "
                "dots `.` or special characters may be rejected). Shorten/sanitize the blueprint ID or MCP "
                "server ID, or configure this server in global `~/.gemini/config/mcp_config.json`."
            )

        prefix = f"{base_name}_"
        prefix_len = len(prefix)
        remaining = ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN - prefix_len
        safe_remaining = max(remaining, 0)

        known_tool = _known_longest_mcp_tool(srv)
        if known_tool is not None:
            total_len = prefix_len + len(known_tool)
            if total_len > ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN:
                warnings.append(
                    f"Warning: Antigravity MCP server `{srv.id}` has qualified tool prefix `{prefix}` "
                    f"({prefix_len} chars, {safe_remaining} chars remaining of {ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN}), "
                    f"so `{known_tool}` reaches {total_len} chars (> {ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN}). "
                    "Shorten the blueprint ID or MCP server ID, or configure this server in global "
                    "`~/.gemini/config/mcp_config.json`."
                )
        elif remaining < ANTIGRAVITY_RECOMMENDED_MIN_TOOL_BUDGET:
            warnings.append(
                f"Warning: Antigravity MCP server `{srv.id}` has qualified tool prefix `{prefix}` "
                f"({prefix_len} chars), leaving only {safe_remaining} chars remaining out of "
                f"{ANTIGRAVITY_MAX_MCP_TOOL_NAME_LEN} (recommended minimum: "
                f"{ANTIGRAVITY_RECOMMENDED_MIN_TOOL_BUDGET} chars). Shorten the blueprint ID or MCP server ID, "
                "or configure this server in global `~/.gemini/config/mcp_config.json`."
            )

        if srv.timeout is None and any(str(k).lower() == "timeout" for k in (srv.env or {})):
            warnings.append(
                f"Warning: Antigravity MCP server `{srv.id}` defines `timeout` inside `env`, where it is "
                "passed as an env var rather than an MCP client timeout. Move it to top-level `timeout` "
                "(integer ms, e.g. 240000)."
            )

    return warnings


class AntigravityAdapter(HarnessAdapter):
    harness_type: HarnessType = "antigravity"

    def _to_agy_subagent_model_enum(self, resolved_model: str, raw_tier: str) -> str:
        """Map a model tier or ID to Antigravity's invoke_subagent Model enum ('inherit', 'flash_lite', 'flash', 'pro')."""
        m = (resolved_model or raw_tier or "").lower()
        if "flash" in m or "fast" in m or "low" in m:
            return "flash"
        if "neon" in m or "opus" in m or "reasoning" in m or "pro" in m or "high" in m:
            return "pro"
        return "inherit"

    def compile(
        self,
        blueprint: AgentArchitecture,
        run_id: str = "preview-run",
        server_url: str = "http://127.0.0.1:8765",
        workspace_dir: Optional[str] = None,
        skip_global_mcp_duplicates: bool = True,
        global_mcp_sources_override: Optional[Dict[str, str]] = None,
    ) -> CompilationResult:
        files: List[CompiledFile] = []

        from app.commands.catalog import (
            render_command_template,
            resolve_effective_commands,
            sanitize_command_slug,
        )
        from app.compilers.base import (
            build_standard_mcp_servers_map,
            find_missing_skill_references,
            load_skill_bundle_files,
            render_subagent_system_prompt_body,
            resolve_compiled_mcp_registry,
            resolve_effective_skill_slug,
            resolve_effective_skills_with_memory,
            upsert_compiled_file,
        )

        blueprint.normalize_topology_edges()
        registry = resolve_compiled_mcp_registry(blueprint)
        effective_skills, _ = resolve_effective_skills_with_memory(
            blueprint, target_harness=self.harness_type
        )
        arch_id = blueprint.metadata.id
        plugin_prefix = f".agents/plugins/{arch_id}"

        any_shell_allowed = blueprint.orchestrator.permissions.allow_shell or any(
            sa.permissions.allow_shell for sa in blueprint.subagents
        )
        shell_guidance = (
            "3. Respect each agent's configured `allow_write`, `allow_shell`, `allowed_commands`, and `blocked_commands` constraints below."
            if any_shell_allowed
            else "3. Work strictly offline using local files only (do NOT launch a browser or run shell commands unless explicitly authorized)."
        )

        # Build explicit Antigravity Subagent Registration & Invocation Contract
        if blueprint.topology.pattern == "swarm-p2p":
            delegation_step = (
                "2. Coordinate dynamically across decentralized peers (and update the shared blackboard) using "
                "`invoke_subagent(TypeName=<Subagent ID>, Role=<Role>, Prompt=<Task>, Model=<Model Enum>)`."
            )
        elif blueprint.topology.pattern in ("orchestrator-workers", "planner-worker", "parallel-swarm"):
            delegation_step = (
                "2. Dispatch parallelizable worker stages concurrently (respecting upstream tree dependencies) using "
                "`invoke_subagent(TypeName=<Subagent ID>, Role=<Role>, Prompt=<Task>, Model=<Model Enum>)`."
            )
        else:
            delegation_step = (
                "2. Delegate each stage in strict topology order using "
                "`invoke_subagent(TypeName=<Subagent ID>, Role=<Role>, Prompt=<Task>, Model=<Model Enum>)`."
            )

        subagent_specs_lines: List[str] = [
            "",
            "## Antigravity Subagent Registration & Invocation Contract",
            "When executing this architecture in Antigravity (`agy` CLI or Antigravity IDE):",
            "1. Register any custom subagent below at the start of the task using `define_subagent` (if not already registered in this conversation).",
            delegation_step,
            shell_guidance,
            "",
        ]
        for sa in blueprint.subagents:
            resolved_m = self.resolve_agent_model(sa)
            agy_enum = self._to_agy_subagent_model_enum(resolved_m, sa.model)
            eff_role = blueprint.effective_role_description(sa)
            sa_prompt_body = render_subagent_system_prompt_body(
                blueprint, sa, resolved_m, compiled_registry=registry, harness="antigravity"
            ).strip()
            enable_write_or_shell = sa.permissions.allow_write or sa.permissions.allow_shell
            sa_mcp_ids = registry.agent_compiled_ids(sa.id)
            subagent_specs_lines.extend(
                [
                    f"### Subagent `{sa.id}` — {sa.name}",
                    "- **`define_subagent` Parameters**:",
                    f"  - `Name`: `\"{sa.id}\"`",
                    f"  - `Description`: {json.dumps(eff_role)}",
                    f"  - `EnableWriteTools`: `{str(enable_write_or_shell).lower()}` (Write: `{sa.permissions.allow_write}`, Shell: `{sa.permissions.allow_shell}`)",
                    f"  - `EnableMCPTools`: `{str(len(sa_mcp_ids) > 0).lower()}`"
                    + (
                        f" (Assigned MCP Servers: {', '.join(f'`{m}`' for m in sa_mcp_ids)})"
                        if sa_mcp_ids
                        else ""
                    ),
                    f"- **`invoke_subagent` Model**: `\"{agy_enum}\"` (Configured Model: `{resolved_m}`, Max Turns: `{sa.max_turns}`)",
                    "- **`SystemPrompt`**:",
                    "```markdown",
                    sa_prompt_body,
                    "```",
                    "",
                ]
            )

        agy_contract_body = (
            self.render_routing_contract_markdown(blueprint, compiled_registry=registry)
            + "\n"
            + "\n".join(subagent_specs_lines)
        )

        # 1. Root GEMINI.md (Official workspace-root always-on directory rule)
        root_gemini_content = (
            f"# Architecture: {blueprint.metadata.name} (v{blueprint.metadata.version})\n\n"
            f"> **Active Antigravity Plugin**: `{plugin_prefix}/`\n"
            f"> **Plugin Manifest**: [`plugin.json`]({plugin_prefix}/plugin.json)\n\n"
            f"{agy_contract_body}"
        )
        files.append(
            CompiledFile(
                relative_path="GEMINI.md",
                content=root_gemini_content,
                description="Antigravity workspace-root GEMINI.md rule (always active for directory scope)",
            )
        )

        # 2. Native Plugin Manifest (plugin.json)
        plugin_manifest = {
            "name": arch_id,
            "version": blueprint.metadata.version or "1.0.0",
            "description": blueprint.metadata.description or f"HarnessForge agentic system plugin for {blueprint.metadata.name}",
            "author": "HarnessForge",
        }
        files.append(
            CompiledFile(
                relative_path=f"{plugin_prefix}/plugin.json",
                content=json.dumps(plugin_manifest, indent=2),
                description=f"Antigravity native plugin manifest for `{arch_id}`",
            )
        )

        # 3. Consolidated Plugin Rules (rules/AGENTS.md)
        files.append(
            CompiledFile(
                relative_path=f"{plugin_prefix}/rules/AGENTS.md",
                content=agy_contract_body,
                description=f"Antigravity plugin consolidated rules for `{arch_id}`",
            )
        )

        # 3b. Dedicated Plugin Memory Rule (rules/MEMORY.md) when memory is configured
        if blueprint.has_memory_configuration():
            from app.compilers.base import _is_obsidian_mcp_store

            has_obsidian_any = any(_is_obsidian_mcp_store(m, blueprint) for m in blueprint.memory_stores) or any(
                _is_obsidian_mcp_store(pm, blueprint)
                for ag in (blueprint.orchestrator, *blueprint.subagents)
                for pm in ag.private_memory
            )
            mem_lines: List[str] = [
                f"# Memory Architecture Rules — {blueprint.metadata.name}",
                "",
                f"- **Context Compaction Threshold**: `{blueprint.orchestrator.budgets.context_compaction_threshold_pct}%`",
                f"- **Auto-Generated Memory Skills**: `{'Enabled (/recall, /remember)' if blueprint.auto_generate_memory_skills else 'Disabled'}`",
                "",
            ]
            if blueprint.memory_stores:
                mem_lines.append("## Shared Memory Stores")
                for store in blueprint.memory_stores:
                    eff_p = resolve_effective_memory_path(store)
                    eff_mcp_id = resolve_memory_mcp_server_id(store)
                    if eff_p:
                        loc = f"`{eff_p}`"
                    elif store.backend == "mcp":
                        scope_part = (
                            f" (writes scoped to `{store.mcp_write_scope}/`)"
                            if store.mcp_write_scope
                            else ""
                        )
                        loc = f"MCP server `{eff_mcp_id or 'unassigned'}`{scope_part}"
                    else:
                        loc = f"native `{store.native_scope or 'project'}`"
                    mem_lines.append(
                        f"- **`{store.id}`** (`{store.backend}`, `{store.kind}`, `{store.lifetime}`): {loc} "
                        f"| flush_on_compact=`{store.flush_on_compact}` | flush_on_stop=`{store.flush_on_stop}` | track_in_git=`{store.track_in_git}`"
                    )
                    if store.description.strip():
                        mem_lines.append(f"  - {store.description.strip()}")
                    if store.backend == "mcp" and store.mcp_write_scope:
                        mem_lines.append(
                            f"  - **Scoped MCP Policy**: Full-store reads are allowed across `{eff_mcp_id or 'unassigned'}`, "
                            f"while all writes/edits/moves must stay inside `{store.mcp_write_scope}/` (never use pathless active-file write tools)."
                        )
                mem_lines.append("")

            mem_lines.append("## Agent Memory Permissions & Private Stores")
            for ag in (blueprint.orchestrator, *blueprint.subagents):
                bindings = effective_memory_bindings_for_agent(blueprint, ag.id)
                if not bindings and not ag.native_memory_scope:
                    continue
                mem_lines.append(f"### `{ag.id}`")
                if ag.native_memory_scope:
                    mem_lines.append(f"- Native scope: `{ag.native_memory_scope}`")
                for b in bindings:
                    scope_tag = "private" if b.is_private else "shared"
                    if b.resolved_path:
                        loc = f"`{b.resolved_path}`"
                    elif b.store.backend == "mcp":
                        b_mcp_id = resolve_memory_mcp_server_id(b.store)
                        scope_part = (
                            f" (writes scoped to `{b.store.mcp_write_scope}/`)"
                            if b.store.mcp_write_scope
                            else ""
                        )
                        loc = f"MCP server `{b_mcp_id or 'unassigned'}`{scope_part}"
                    else:
                        loc = b.store.backend
                    mem_lines.append(f"- `{b.store.id}` (`{b.access}`, {scope_tag}) -> {loc}")
            if blueprint.memory_flows:
                mem_lines.extend(["", "## Memory-to-Memory Flows"])
                for flow in blueprint.memory_flows:
                    exec_part = f", executor: `{flow.executor_agent_id}`" if flow.executor_agent_id else ""
                    gate_part = ", GATE: target write required on Stop" if flow.require_target_write_on_stop else ""
                    instr_part = f" — {flow.instructions.strip()}" if flow.instructions.strip() else ""
                    mem_lines.append(
                        f"- **`{flow.id}`** (`{flow.source_memory_id}` -> `{flow.target_memory_id}`, "
                        f"`{flow.flow_type}`, `{flow.trigger}`{exec_part}{gate_part}){instr_part}"
                    )
            if has_obsidian_any:
                mem_lines.extend(
                    [
                        "",
                        "## Obsidian Vault Conventions",
                        "- Structure vault notes with YAML frontmatter (`tags`, `updated`, `author`) and `[[wikilinks]]`.",
                        "- Full-vault reads and searches are allowed; all writes, edits, appends, deletions, and moves/renames must stay inside any configured `mcp_write_scope/` folder (never use pathless active-file write tools).",
                    ]
                )
            files.append(
                CompiledFile(
                    relative_path=f"{plugin_prefix}/rules/MEMORY.md",
                    content="\n".join(mem_lines).rstrip() + "\n",
                    description=f"Antigravity plugin memory access rules for `{arch_id}`",
                )
            )

        # 4. Subagents -> .agents/plugins/<arch_id>/agents/<id>.md
        for sa in blueprint.subagents:
            model_tier = self.resolve_agent_model(sa)
            eff_role = blueprint.effective_role_description(sa)
            sa_desc = json.dumps(f"{sa.name} — {eff_role}")
            sa_mcp_ids = registry.agent_compiled_ids(sa.id)
            enable_mcp = len(sa_mcp_ids) > 0
            sa_prompt_body = render_subagent_system_prompt_body(
                blueprint, sa, model_tier, compiled_registry=registry, harness="antigravity"
            )
            tools_str = ", ".join(sa.tools)
            subagent_md = (
                "---\n"
                f"name: {sa.id}\n"
                f"description: {sa_desc}\n"
                f"model: {model_tier}\n"
                f"tools: {tools_str}\n"
                f"max_turns: {sa.max_turns}\n"
                f"enable_write_tools: {str(sa.permissions.allow_write).lower()}\n"
                f"allow_shell: {str(sa.permissions.allow_shell).lower()}\n"
                f"allow_network: {str(sa.permissions.allow_network).lower()}\n"
                f"enable_mcp_tools: {str(enable_mcp).lower()}\n"
                "---\n\n"
                f"# {sa.name} (`{sa.id}`)\n\n"
                f"{sa_prompt_body}"
            )
            files.append(
                CompiledFile(
                    relative_path=f"{plugin_prefix}/agents/{sa.id}.md",
                    content=subagent_md,
                    description=f"Antigravity subagent definition for `{sa.id}` in plugin agents/",
                )
            )

        # 5. Blueprint Skills -> .agents/plugins/<arch_id>/skills/<slug>/**
        skill_notes: List[str] = []
        for sk in effective_skills:
            slug = resolve_effective_skill_slug(sk)
            bundle_files, effective_body = load_skill_bundle_files(sk, f"{plugin_prefix}/skills/{slug}")
            files.extend(bundle_files)
            missing_refs = find_missing_skill_references(bundle_files, effective_body)
            if missing_refs:
                skill_notes.append(
                    f"Warning: skill `{slug}` references missing bundled file(s): {', '.join(missing_refs)}"
                )

        # 5b. Unified Built-In & Custom Slash Commands -> .agents/plugins/<arch_id>/skills/<c_slug>/SKILL.md
        effective_commands = resolve_effective_commands(blueprint, include_disabled=False)
        for cmd in effective_commands:
            c_slug = sanitize_command_slug(cmd.id)
            rendered_desc = render_command_template(
                cmd.description,
                blueprint,
                "antigravity",
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            rendered_prompt = render_command_template(
                cmd.prompt,
                blueprint,
                "antigravity",
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            callout_lines: List[str] = []
            primary_agent = (cmd.agent or "").strip()
            if primary_agent:
                callout_lines.append(f"> Target Agent: `{primary_agent}`")
            if cmd.assigned_agents:
                assigned_fmt = ", ".join(f"`{a}`" for a in cmd.assigned_agents)
                callout_lines.append(f"> Assigned Agents: {assigned_fmt}")
            callout_block = "\n".join(callout_lines) + "\n\n" if callout_lines else ""

            cmd_skill_md = (
                "---\n"
                f"name: {c_slug}\n"
                f"description: {json.dumps(rendered_desc)}\n"
                "---\n\n"
                f"# Command: /{c_slug}\n\n"
                f"{callout_block}"
                f"{rendered_prompt.strip()}\n"
            )
            cmd_label = "built-in" if cmd.is_builtin else "custom"
            upsert_compiled_file(
                files,
                CompiledFile(
                    relative_path=f"{plugin_prefix}/skills/{c_slug}/SKILL.md",
                    content=cmd_skill_md,
                    description=f"Antigravity {cmd_label} command skill `/{c_slug}`",
                ),
            )

        # 6. Lifecycle Hooks -> .agents/plugins/<arch_id>/hooks.json
        py_exec = sys.executable.replace("\\", "/")
        official_hooks_json: Dict[str, Any] = {
            "harnessforge-telemetry": {
                "enabled": True,
                "SessionStart": [
                    {
                        "type": "command",
                        "command": f'"{py_exec}" .harness-eval/hook_runner.py SessionStart',
                        "timeout": 5,
                    }
                ],
                "PreToolUse": [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'"{py_exec}" .harness-eval/hook_runner.py PreToolUse',
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "PostToolUse": [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f'"{py_exec}" .harness-eval/hook_runner.py PostToolUse',
                                "timeout": 5,
                            }
                        ],
                    }
                ],
                "Stop": [
                    {
                        "type": "command",
                        "command": f'"{py_exec}" .harness-eval/hook_runner.py Stop',
                        "timeout": 5,
                    }
                ],
            }
        }
        files.append(
            CompiledFile(
                relative_path=f"{plugin_prefix}/hooks.json",
                content=json.dumps(official_hooks_json, indent=2),
                description=f"Antigravity plugin hooks.json for `{arch_id}`",
            )
        )

        # 7. MCP Servers -> .agents/plugins/<arch_id>/mcp_config.json (official Antigravity location)
        from app.mcp.catalog import get_antigravity_global_mcp_sources

        notes: List[str] = [
            "Compiled always-on workspace rule & subagent orchestration contract into GEMINI.md",
            f"Generated {len(blueprint.subagents)} subagent definition(s) under {plugin_prefix}/agents/",
            f"Generated native plugin manifest in {plugin_prefix}/plugin.json + skills",
            *skill_notes,
        ]
        skipped_global_mcps: List[str] = []
        specs_to_emit = list(registry.all_compiled_specs)

        if skip_global_mcp_duplicates and registry.entries:
            global_sources = (
                global_mcp_sources_override
                if global_mcp_sources_override is not None
                else get_antigravity_global_mcp_sources()
            )
            filtered_specs = []
            reused_descriptions: List[str] = []
            for entry in registry.entries:
                matched_source: Optional[str] = None
                if entry.compiled_id in global_sources:
                    matched_source = global_sources[entry.compiled_id]
                elif entry.raw_id in global_sources:
                    matched_source = global_sources[entry.raw_id]

                if matched_source is not None:
                    skipped_global_mcps.append(entry.compiled_id)
                    if entry.compiled_id != entry.raw_id:
                        reused_descriptions.append(
                            f"{entry.compiled_id} (from {entry.raw_id} in {matched_source})"
                        )
                    else:
                        reused_descriptions.append(f"{entry.compiled_id} ({matched_source})")
                else:
                    filtered_specs.append(entry.spec)

            specs_to_emit = filtered_specs
            if skipped_global_mcps:
                notes.append(
                    "Reused global Antigravity MCP server(s) without duplicating in plugin mcp_config.json: "
                    + ", ".join(reused_descriptions)
                )

        if specs_to_emit:
            notes.extend(check_antigravity_mcp_tool_name_limits(arch_id, specs_to_emit))
            mcp_servers_map = build_standard_mcp_servers_map(
                specs_to_emit,
                workspace_dir=workspace_dir,
                include_remote_type=False,
            )
            mcp_payload = {"mcpServers": mcp_servers_map}
            files.append(
                CompiledFile(
                    relative_path=f"{plugin_prefix}/mcp_config.json",
                    content=json.dumps(mcp_payload, indent=2),
                    description=f"Official Antigravity plugin MCP configuration for `{arch_id}`",
                )
            )

        # 8. Runtime topology state machine & telemetry emitter -> `.harness-eval/*` (workspace root)
        # AND `{plugin_prefix}/.harness-eval/*` for runtime hook files so hook commands resolve regardless of CWD
        # (keeping `.harness-eval/blackboard.md` in a single canonical workspace location)
        eval_files, memory_excludes = generate_harness_eval_bundle(
            blueprint, "antigravity", run_id, server_url
        )
        files.extend(eval_files)
        runtime_hook_paths = {
            ".harness-eval/hook_runner.py",
            ".harness-eval/topology_config.json",
            ".harness-eval/state.json",
        }
        for ef in eval_files:
            if ef.relative_path in runtime_hook_paths:
                files.append(
                    CompiledFile(
                        relative_path=f"{plugin_prefix}/{ef.relative_path}",
                        content=ef.content,
                        description=f"Plugin-local copy of {ef.relative_path}",
                    )
                )

        orch_model = self.resolve_agent_model(blueprint.orchestrator)
        model_flag = f"--model {orch_model} " if orch_model not in ("inherit", "default", "pro", "flash") else ""
        return CompilationResult(
            architecture_id=blueprint.metadata.id,
            architecture_version=blueprint.metadata.version,
            harness="antigravity",
            files=files,
            cli_preview_command=(
                f'{settings.antigravity_binary} -p "<TASK_PROMPT>" {model_flag}'
                "--output-format stream-json --dangerously-skip-permissions"
            ),
            interactive_launch_command=f"{settings.antigravity_binary}",
            notes=notes,
            memory_excludes=memory_excludes,
            skipped_global_mcps=skipped_global_mcps,
        )
