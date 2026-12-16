"""Claude Code Harness Adapter.

Compiles AgentArchitecture into:
- CLAUDE.md
- .claude/agents/<id>.md
- .claude/skills/<id>/SKILL.md
- .claude/commands/<id>.md
- .claude/settings.local.json
- .mcp.json
- .harness-eval/*
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.compilers.base import HarnessAdapter
from app.compilers.hook_templates import generate_harness_eval_bundle
from app.config import settings
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    CompiledFile,
    HarnessType,
    resolve_effective_memory_path,
    should_preload_memory_store,
)


CLAUDE_TOOL_NAME_MAP: Dict[str, str] = {
    "read": "Read",
    "write": "Write",
    "edit": "Edit",
    "grep": "Grep",
    "glob": "Glob",
    "bash": "Bash",
    "subagent": "Task",
}


class ClaudeCodeAdapter(HarnessAdapter):
    harness_type: HarnessType = "claude_code"

    def _map_tools(self, tools: List[str], allow_write: bool, allow_shell: bool) -> List[str]:
        mapped: List[str] = []
        for t in tools:
            canonical = CLAUDE_TOOL_NAME_MAP.get(t.lower(), t)
            if canonical in ("Write", "Edit", "MultiEdit") and not allow_write:
                continue
            if canonical == "Bash" and not allow_shell:
                continue
            if canonical not in mapped:
                mapped.append(canonical)
        return mapped

    def compile(
        self,
        blueprint: AgentArchitecture,
        run_id: str = "preview-run",
        server_url: str = "http://127.0.0.1:8765",
        workspace_dir: Optional[str] = None,
        skip_global_mcp_duplicates: bool = True,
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
            normalize_single_line,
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

        # 1. CLAUDE.md (Root Orchestrator & Topology Routing Contract)
        claude_md_content = self.render_routing_contract_markdown(blueprint, compiled_registry=registry)
        # Gate CLAUDE.md @ imports via should_preload_memory_store() so JSON/working/session/oversized seeds
        # stay on-demand via /recall instead of bloating startup context.
        claude_import_paths: List[str] = []
        memory_preload_notes: List[str] = []
        for m in blueprint.memory_stores:
            eff_p = resolve_effective_memory_path(m)
            if not eff_p or m.backend != "file":
                continue
            preload, preload_note = should_preload_memory_store(m)
            if preload_note and preload_note not in memory_preload_notes:
                memory_preload_notes.append(preload_note)
            if preload and eff_p not in claude_import_paths:
                claude_import_paths.append(eff_p)
        if claude_import_paths:
            import_lines = "\n".join(f"@{p}" for p in claude_import_paths)
            claude_md_content = (
                claude_md_content.rstrip()
                + "\n\n<!-- HarnessForge Memory Imports -->\n"
                + import_lines
                + "\n"
            )
        files.append(
            CompiledFile(
                relative_path="CLAUDE.md",
                content=claude_md_content,
                description="Claude Code root project memory & multi-agent topology routing contract",
            )
        )

        # 2. Subagents -> .claude/agents/<id>.md
        for sa in blueprint.subagents:
            sa_tools = self._map_tools(sa.tools, sa.permissions.allow_write, sa.permissions.allow_shell)
            for mcp_id in registry.agent_compiled_ids(sa.id):
                mcp_tool_glob = f"mcp__{mcp_id}__*"
                if mcp_tool_glob not in sa_tools:
                    sa_tools.append(mcp_tool_glob)
            tools_str = ", ".join(sa_tools)
            model_id = self.resolve_agent_model(sa)
            sa_role_desc = normalize_single_line(blueprint.effective_role_description(sa))
            sa_prompt_body = render_subagent_system_prompt_body(
                blueprint, sa, model_id, compiled_registry=registry, harness="claude_code"
            )
            memory_fm = f"memory: {sa.native_memory_scope}\n" if sa.native_memory_scope else ""
            subagent_md = (
                "---\n"
                f"name: {sa.id}\n"
                f"description: {sa_role_desc}\n"
                f"tools: {tools_str}\n"
                f"model: {model_id}\n"
                f"max_turns: {sa.max_turns}\n"
                f"{memory_fm}"
                "---\n\n"
                f"# {sa.name} (`{sa.id}`)\n\n"
                f"{sa_prompt_body}"
            )
            files.append(
                CompiledFile(
                    relative_path=f".claude/agents/{sa.id}.md",
                    content=subagent_md,
                    description=f"Claude Code native subagent definition for `{sa.id}`",
                )
            )

        # 3. Skills & Slash Commands -> .claude/skills/<slug>/** (including references/scripts/assets) and .claude/commands/<slug>.md

        skill_notes: List[str] = []
        for sk in effective_skills:
            slug = resolve_effective_skill_slug(sk)
            bundle_files, effective_body = load_skill_bundle_files(sk, f".claude/skills/{slug}")
            files.extend(bundle_files)
            missing_refs = find_missing_skill_references(bundle_files, effective_body)
            if missing_refs:
                skill_notes.append(
                    f"Warning: skill `{slug}` references missing bundled file(s): {', '.join(missing_refs)}"
                )
            files.append(
                CompiledFile(
                    relative_path=f".claude/commands/{slug}.md",
                    content=f"{effective_body.strip()}\n",
                    description=f"Claude Code slash command `/{slug}`",
                )
            )

        # 3b. Unified Built-In & Custom Slash Commands -> .claude/commands/<c_slug>.md
        # Run after skill mirrors via upsert_compiled_file so explicit commands override colliding skills cleanly.
        effective_commands = resolve_effective_commands(blueprint, include_disabled=False)
        for cmd in effective_commands:
            c_slug = sanitize_command_slug(cmd.id)
            rendered_desc = render_command_template(
                cmd.description,
                blueprint,
                "claude_code",
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            rendered_prompt = render_command_template(
                cmd.prompt,
                blueprint,
                "claude_code",
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            callout_lines: List[str] = []
            primary_agent = (cmd.agent or "").strip()
            if primary_agent:
                callout_lines.append(f"> Primary Agent: `{primary_agent}`")
            if cmd.assigned_agents:
                assigned_fmt = ", ".join(f"`{a}`" for a in cmd.assigned_agents)
                callout_lines.append(f"> Assigned Agents: {assigned_fmt}")
            callout_block = "\n".join(callout_lines) + "\n\n" if callout_lines else ""
            cmd_content = (
                "---\n"
                f"description: {json.dumps(rendered_desc)}\n"
                "---\n\n"
                f"{callout_block}"
                f"{rendered_prompt.strip()}\n"
            )
            cmd_label = "built-in" if cmd.is_builtin else "user-defined"
            upsert_compiled_file(
                files,
                CompiledFile(
                    relative_path=f".claude/commands/{c_slug}.md",
                    content=cmd_content,
                    description=f"Claude Code {cmd_label} slash command `/{c_slug}`",
                ),
            )

        # 4. Hooks & Permissions -> .claude/settings.local.json (derived from blueprint canvas permissions)
        allow_rules: List[str] = []
        deny_rules: List[str] = []

        def _add_unique(lst: List[str], item: str) -> None:
            if item and item not in lst:
                lst.append(item)

        for t in self._map_tools(
            blueprint.orchestrator.tools,
            blueprint.orchestrator.permissions.allow_write,
            blueprint.orchestrator.permissions.allow_shell,
        ):
            if t != "Bash":
                _add_unique(allow_rules, t)
        for sa in blueprint.subagents:
            for t in self._map_tools(sa.tools, sa.permissions.allow_write, sa.permissions.allow_shell):
                if t != "Bash":
                    _add_unique(allow_rules, t)

        all_agents = [blueprint.orchestrator, *blueprint.subagents]
        any_shell = any(ag.permissions.allow_shell for ag in all_agents)
        custom_allowed_cmds = [c for ag in all_agents for c in ag.permissions.allowed_commands if c.strip()]
        if custom_allowed_cmds:
            for cmd in custom_allowed_cmds:
                _add_unique(allow_rules, f"Bash({cmd}*)")
        elif any_shell:
            for default_cmd in ("pytest", "python", "git status", "git diff"):
                _add_unique(allow_rules, f"Bash({default_cmd}*)")

        if (
            blueprint.topology.pattern in ("gated-verification", "neuro-symbolic")
            and blueprint.topology.pattern_config.run_deterministic_gate
        ):
            for v_cmd in blueprint.topology.pattern_config.verification_commands:
                tokens = (v_cmd or "").strip().split()
                if tokens:
                    _add_unique(allow_rules, f"Bash({tokens[0]}*)")

        for srv in registry.all_compiled_specs:
            _add_unique(allow_rules, f"mcp__{srv.id}__*")

        for ag in all_agents:
            for blocked in ag.permissions.blocked_commands:
                if blocked.strip():
                    _add_unique(deny_rules, f"Bash({blocked.strip()}*)")

        hooks_payload: Dict[str, Any] = {
            "PreToolUse": [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py PreToolUse",
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py PostToolUse",
                        }
                    ],
                }
            ],
            "SubagentStop": [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py SubagentStop",
                        }
                    ],
                }
            ],
            "Stop": [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py Stop",
                        }
                    ],
                }
            ],
        }
        settings_payload: Dict[str, Any] = {
            "permissions": {
                "allow": allow_rules,
                "deny": deny_rules,
            },
            "hooks": hooks_payload,
        }
        if blueprint.has_memory_configuration():
            explicit_auto_vals = [
                m.auto_memory_enabled
                for m in blueprint.memory_stores
                if m.auto_memory_enabled is not None
            ] + [
                pm.auto_memory_enabled
                for ag in all_agents
                for pm in ag.private_memory
                if pm.auto_memory_enabled is not None
            ]
            settings_payload["autoMemoryEnabled"] = (
                bool(explicit_auto_vals[0]) if explicit_auto_vals else True
            )
            hooks_payload["SessionStart"] = [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py SessionStart",
                        }
                    ],
                }
            ]
            hooks_payload["PreCompact"] = [
                {
                    "matcher": ".*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python .harness-eval/hook_runner.py PreCompact",
                        }
                    ],
                }
            ]
        files.append(
            CompiledFile(
                relative_path=".claude/settings.local.json",
                content=json.dumps(settings_payload, indent=2),
                description="Claude Code permissions & lifecycle telemetry/guardrail hooks",
            )
        )

        # 5. MCP Servers -> .mcp.json (supports stdio, sse, and http transports)
        if registry.all_compiled_specs:
            mcp_servers_map = build_standard_mcp_servers_map(
                registry.all_compiled_specs,
                workspace_dir=workspace_dir,
                include_remote_type=True,
            )
            mcp_payload = {"mcpServers": mcp_servers_map}
            files.append(
                CompiledFile(
                    relative_path=".mcp.json",
                    content=json.dumps(mcp_payload, indent=2),
                    description="Claude Code project MCP server bindings",
                )
            )

        # 6. Runtime topology state machine & telemetry emitter -> .harness-eval/*
        eval_files, memory_excludes = generate_harness_eval_bundle(
            blueprint, "claude_code", run_id, server_url
        )
        files.extend(eval_files)

        orch_model = self.resolve_agent_model(blueprint.orchestrator)
        return CompilationResult(
            architecture_id=blueprint.metadata.id,
            architecture_version=blueprint.metadata.version,
            harness="claude_code",
            files=files,
            cli_preview_command=(
                f'{settings.claude_binary} -p "<TASK_PROMPT>" --model {orch_model} '
                f"--output-format stream-json --verbose --max-turns {blueprint.orchestrator.budgets.max_turns}"
            ),
            interactive_launch_command=f"{settings.claude_binary}",
            notes=[
                "Compiled root orchestrator and topology matrix into CLAUDE.md",
                f"Generated {len(blueprint.subagents)} subagent(s) under .claude/agents/",
                "Injected dual-mode PreToolUse/PostToolUse/SubagentStop/Stop hooks in .claude/settings.local.json",
                *skill_notes,
                *memory_preload_notes,
            ],
            memory_excludes=memory_excludes,
        )
