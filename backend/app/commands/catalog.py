"""Built-in slash command catalog, template renderer, and command scope resolver."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, FrozenSet, Iterable, List, Literal, Optional, Sequence

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.schemas.blueprint import AgentArchitecture, CommandSpec, SkillSpec


_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def normalize_command_id(raw_id: str) -> str:
    """Normalize a slash command identifier by trimming whitespace and leading slashes."""
    return (raw_id or "").strip().lstrip("/")


def sanitize_command_slug(raw_id: str) -> str:
    """Sanitize a command identifier into a filesystem-safe lowercase command slug."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", normalize_command_id(raw_id).lower()).strip("-")
    return cleaned or "custom-cmd"


def _normalize_agent_ids(raw_agents: Optional[Iterable[str]]) -> List[str]:
    """Strip and deduplicate an agent ID sequence while preserving order."""
    seen: set[str] = set()
    result: List[str] = []
    if not raw_agents:
        return result
    for item in raw_agents:
        cleaned = (item or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


class BuiltinCommandSpec(BaseModel):
    """Definition of a HarnessForge shipped built-in slash command."""

    id: str
    description: str
    prompt: str
    default_agent: Optional[str] = None
    default_assigned_agents: List[str] = Field(default_factory=list)
    default_enabled: bool = True
    default_bypass_stop_gates: bool = True


class CommandTemplateVariable(BaseModel):
    """Metadata describing a supported template variable for slash commands."""

    token: str
    name: str
    description: str
    example: str


class ResolvedCommand(BaseModel):
    """Effective runtime representation of a built-in or custom slash command."""

    id: str
    description: str
    prompt: str
    agent: Optional[str] = None
    assigned_agents: List[str] = Field(default_factory=list)
    enabled: bool = True
    bypass_stop_gates: bool = False
    source: Literal["builtin", "custom"]
    is_builtin: bool
    is_customized: bool = False


TEMPLATE_VARIABLES: List[CommandTemplateVariable] = [
    CommandTemplateVariable(
        token="{{architecture_name}}",
        name="architecture_name",
        description="Human-readable name of the architecture blueprint",
        example="SDLC Multi-Agent Harness",
    ),
    CommandTemplateVariable(
        token="{{architecture_id}}",
        name="architecture_id",
        description="URL-safe architecture identifier slug",
        example="sdlc-multi-agent",
    ),
    CommandTemplateVariable(
        token="{{orchestrator}}",
        name="orchestrator",
        description="Orchestrator agent ID (prefixed with @ for OpenCode)",
        example="`root_orchestrator`",
    ),
    CommandTemplateVariable(
        token="{{subagents}}",
        name="subagents",
        description="Comma-separated list of subagent IDs or solo-orchestrator indicator",
        example="`planner`, `coder`, `verifier`",
    ),
    CommandTemplateVariable(
        token="{{skills}}",
        name="skills",
        description="Comma-separated list of effective slash-prefixed skill slugs",
        example="`/recall`, `/remember`",
    ),
    CommandTemplateVariable(
        token="{{commands}}",
        name="commands",
        description="Comma-separated list of enabled effective slash commands",
        example="`/verify-setup`, `/evaluate-project`",
    ),
    CommandTemplateVariable(
        token="{{config_file}}",
        name="config_file",
        description="Primary harness instruction file (CLAUDE.md, GEMINI.md, or AGENTS.md)",
        example="CLAUDE.md",
    ),
    CommandTemplateVariable(
        token="{{plugin_prefix}}",
        name="plugin_prefix",
        description="Compiled configuration root directory (.claude, .opencode, or .agents/plugins/<id>)",
        example=".claude",
    ),
    CommandTemplateVariable(
        token="{{plugin_manifest_note}}",
        name="plugin_manifest_note",
        description="Antigravity plugin.json reference when targeting antigravity; empty otherwise",
        example=" and plugin manifest in `.agents/plugins/demo/plugin.json`",
    ),
    CommandTemplateVariable(
        token="{{mcp_config_note}}",
        name="mcp_config_note",
        description="Authoritative MCP config location note (for OpenCode, flags orphan root mcp.json as stale/conflicting)",
        example=" (authoritative MCP config in `.mcp.json`)",
    ),
    CommandTemplateVariable(
        token="{{harness}}",
        name="harness",
        description="Target compiler identifier (claude_code, opencode, opencode_v2, or antigravity)",
        example="claude_code",
    ),
    CommandTemplateVariable(
        token="{{agents_dir}}",
        name="agents_dir",
        description="Compiled subagent directory for the target harness",
        example=".claude/agents/",
    ),
    CommandTemplateVariable(
        token="{{commands_dir}}",
        name="commands_dir",
        description="Compiled slash-command directory for the target harness",
        example=".claude/commands/",
    ),
    CommandTemplateVariable(
        token="{{plugins_dir}}",
        name="plugins_dir",
        description="Compiled plugins or hooks directory for the target harness",
        example=".claude/",
    ),
    CommandTemplateVariable(
        token="$ARGUMENTS",
        name="ARGUMENTS",
        description="Pass-through CLI placeholder substituted at invocation time with user arguments",
        example="$ARGUMENTS",
    ),
]


BUILTIN_COMMANDS: List[BuiltinCommandSpec] = [
    BuiltinCommandSpec(
        id="verify-setup",
        description=(
            "Verify that {{architecture_name}} is properly configured and its subagents, "
            "skills, commands, and hooks are intact"
        ),
        prompt=(
            "Perform a read-only harness health verification for **{{architecture_name}}** "
            "(`{{architecture_id}}`) compiled for `{{harness}}`, separating **Configuration Integrity** "
            "from **Workspace Environment Preconditions**:\n\n"
            "### Configuration Integrity\n"
            "1. Inspect `{{config_file}}`{{plugin_manifest_note}} and verify that all configuration "
            "files under `{{plugin_prefix}}/` (agents in `{{agents_dir}}`, commands in `{{commands_dir}}`, "
            "plugins/hooks in `{{plugins_dir}}`) exist cleanly and match the declared architecture.\n"
            "2. Confirm that orchestrator {{orchestrator}} and all configured subagents "
            "({{subagents}}) have valid role instructions, tool permissions, and model bindings.\n"
            "3. Confirm that effective skills ({{skills}}) and enabled commands ({{commands}}) "
            "are present on disk without malformed frontmatter.\n"
            "4. Check that runtime hooks and MCP configuration validate cleanly{{mcp_config_note}} without executing "
            "destructive actions or mutating source files.\n\n"
            "### Workspace Environment Preconditions\n"
            "5. Separately verify workspace execution preconditions (do NOT fail configuration integrity checks "
            "on an empty/non-git workspace; report missing preconditions explicitly as `WARN`):\n"
            "   - Git readiness: run `git rev-parse --is-inside-work-tree` before assuming `git diff`/`git status` are available.\n"
            "   - Test collection readiness: run `pytest --collect-only` (or `python -m pytest --collect-only`) if Python tests are expected, "
            "and explicitly report exit code `5` (no tests collected) as a `WARN` precondition gap.\n\n"
            "### Summary\n"
            "6. Print concise PASS/FAIL/WARN checklist tables separating **Configuration Integrity** from "
            "**Workspace Environment Preconditions**, along with any remediation steps.\n\n"
            "Optional focus scope: $ARGUMENTS"
        ),
        default_agent=None,
        default_assigned_agents=[],
        default_enabled=True,
        default_bypass_stop_gates=True,
    ),
    BuiltinCommandSpec(
        id="evaluate-project",
        description="Perform a diagnostic evaluation of the current workspace for {{architecture_name}}",
        prompt=(
            "Conduct a structured diagnostic evaluation of this workspace for "
            "**{{architecture_name}}** (`{{architecture_id}}`) under `{{harness}}`.\n\n"
            "Reference configuration in `{{config_file}}`{{plugin_manifest_note}} (assets under "
            "`{{plugin_prefix}}/`: agents in `{{agents_dir}}`, commands in `{{commands_dir}}`, "
            "plugins in `{{plugins_dir}}`), orchestrator {{orchestrator}}, subagents {{subagents}}, "
            "skills {{skills}}, and commands {{commands}}.\n\n"
            "Inspect repository layout, active rules/hooks, test readiness, and open risks, then "
            "summarize prioritized findings and recommended next actions cleanly without modifying "
            "application source files.\n\n"
            "Evaluation target / scope (optional): $ARGUMENTS"
        ),
        default_agent=None,
        default_assigned_agents=[],
        default_enabled=True,
        default_bypass_stop_gates=True,
    ),
]


BUILTIN_COMMANDS_BY_ID: Dict[str, BuiltinCommandSpec] = {
    cmd.id: cmd for cmd in BUILTIN_COMMANDS
}
BUILTIN_COMMAND_IDS: FrozenSet[str] = frozenset(BUILTIN_COMMANDS_BY_ID.keys())


def is_command_override_default(
    cmd: CommandSpec,
    *,
    rendered_description: Optional[str] = None,
    rendered_prompt: Optional[str] = None,
) -> bool:
    """Return True if a CommandSpec override is semantically identical to the shipped built-in default."""
    cid = normalize_command_id(cmd.id)
    builtin = BUILTIN_COMMANDS_BY_ID.get(cid)
    if builtin is None:
        return False

    raw_desc = (cmd.description or "").strip()
    valid_descs = {"", builtin.description.strip()}
    if rendered_description is not None:
        valid_descs.add(rendered_description.strip())
    if raw_desc not in valid_descs:
        return False

    raw_prompt = (cmd.prompt or "").strip()
    valid_prompts = {"", builtin.prompt.strip()}
    if rendered_prompt is not None:
        valid_prompts.add(rendered_prompt.strip())
    if raw_prompt not in valid_prompts:
        return False

    agent = cmd.agent.strip() if cmd.agent and cmd.agent.strip() else None
    if agent != builtin.default_agent:
        return False

    assigned = _normalize_agent_ids(cmd.assigned_agents)
    if assigned != list(builtin.default_assigned_agents):
        return False

    if bool(cmd.enabled) != bool(builtin.default_enabled):
        return False

    if (
        cmd.bypass_stop_gates is not None
        and bool(cmd.bypass_stop_gates) != bool(builtin.default_bypass_stop_gates)
    ):
        return False

    return True


def resolve_effective_commands(
    bp: AgentArchitecture,
    *,
    include_disabled: bool = False,
) -> List[ResolvedCommand]:
    """Merge shipped built-ins with blueprint overrides and custom commands in deterministic order."""
    overrides_by_id: Dict[str, CommandSpec] = {}
    for cmd in bp.commands or []:
        cid = normalize_command_id(cmd.id)
        if cid and cid not in overrides_by_id:
            overrides_by_id[cid] = cmd

    resolved: List[ResolvedCommand] = []

    for builtin in BUILTIN_COMMANDS:
        override = overrides_by_id.get(builtin.id)
        if override is not None:
            desc = (
                override.description
                if (override.description or "").strip()
                else builtin.description
            )
            prompt = (
                override.prompt
                if (override.prompt or "").strip()
                else builtin.prompt
            )
            agent = (
                override.agent.strip()
                if override.agent and override.agent.strip()
                else builtin.default_agent
            )
            assigned_agents = _normalize_agent_ids(override.assigned_agents)
            if not assigned_agents and builtin.default_assigned_agents:
                assigned_agents = list(builtin.default_assigned_agents)
            enabled = bool(override.enabled)
            bypass = (
                bool(override.bypass_stop_gates)
                if override.bypass_stop_gates is not None
                else bool(builtin.default_bypass_stop_gates)
            )
            is_customized = not is_command_override_default(override)
        else:
            desc = builtin.description
            prompt = builtin.prompt
            agent = builtin.default_agent
            assigned_agents = list(builtin.default_assigned_agents)
            enabled = bool(builtin.default_enabled)
            bypass = bool(builtin.default_bypass_stop_gates)
            is_customized = False

        if include_disabled or enabled:
            resolved.append(
                ResolvedCommand(
                    id=builtin.id,
                    description=desc,
                    prompt=prompt,
                    agent=agent,
                    assigned_agents=assigned_agents,
                    enabled=enabled,
                    bypass_stop_gates=bypass,
                    source="builtin",
                    is_builtin=True,
                    is_customized=is_customized,
                )
            )

    seen_custom: set[str] = set()
    for cmd in bp.commands or []:
        cid = normalize_command_id(cmd.id)
        if not cid or cid in BUILTIN_COMMANDS_BY_ID or cid in seen_custom:
            continue
        seen_custom.add(cid)
        enabled = bool(cmd.enabled)
        if not include_disabled and not enabled:
            continue
        agent = cmd.agent.strip() if cmd.agent and cmd.agent.strip() else None
        resolved.append(
            ResolvedCommand(
                id=cid,
                description=cmd.description or "",
                prompt=cmd.prompt or "",
                agent=agent,
                assigned_agents=_normalize_agent_ids(cmd.assigned_agents),
                enabled=enabled,
                bypass_stop_gates=(
                    bool(cmd.bypass_stop_gates)
                    if cmd.bypass_stop_gates is not None
                    else False
                ),
                source="custom",
                is_builtin=False,
                is_customized=False,
            )
        )

    return resolved


def is_command_assigned_to_agent(cmd: ResolvedCommand | CommandSpec, agent_id: str) -> bool:
    """Return True if `agent_id` is explicitly in `assigned_agents` or matches primary `agent`."""
    target = (agent_id or "").strip()
    if not target:
        return False
    assigned = getattr(cmd, "assigned_agents", None) or []
    primary = (getattr(cmd, "agent", None) or "").strip()
    return target in assigned or primary == target


def resolve_commands_for_agent(
    bp: AgentArchitecture,
    agent_id: str,
    *,
    include_disabled: bool = False,
) -> List[ResolvedCommand]:
    """Return effective commands assigned to the specified agent ID."""
    return [
        cmd
        for cmd in resolve_effective_commands(bp, include_disabled=include_disabled)
        if is_command_assigned_to_agent(cmd, agent_id)
    ]


def resolve_primary_entry_agent(cmd: ResolvedCommand | CommandSpec) -> Optional[str]:
    """Determine the single primary execution agent for harnesses supporting one entry agent."""
    primary = (getattr(cmd, "agent", None) or "").strip()
    if primary:
        return primary
    assigned = _normalize_agent_ids(getattr(cmd, "assigned_agents", None))
    if len(assigned) == 1:
        return assigned[0]
    return None


def resolve_bypass_stop_gate_commands(bp: AgentArchitecture) -> List[str]:
    """Return enabled command slugs that bypass Stop workflow-gate enforcement."""
    return [
        cmd.id
        for cmd in resolve_effective_commands(bp, include_disabled=False)
        if cmd.bypass_stop_gates
    ]


def render_command_template(
    text: str,
    blueprint: AgentArchitecture,
    harness: str,
    *,
    effective_commands: Optional[Sequence[ResolvedCommand]] = None,
    effective_skills: Optional[Sequence[SkillSpec]] = None,
) -> str:
    """Interpolate known `{{var}}` tokens in a single pass while keeping `$ARGUMENTS` and braces untouched."""
    if not text:
        return ""

    harness_norm = (harness or "").strip().lower()
    arch_id = (blueprint.metadata.id or "").strip()
    arch_name = (blueprint.metadata.name or arch_id or "this architecture").strip()

    config_file_map = {
        "claude_code": "CLAUDE.md",
        "antigravity": "GEMINI.md",
        "opencode": "AGENTS.md",
        "opencode_v2": "AGENTS.md",
    }
    config_file = config_file_map.get(harness_norm, "AGENTS.md")

    if harness_norm == "antigravity":
        plugin_prefix = f".agents/plugins/{arch_id}"
        plugin_manifest_note = f" and plugin manifest in `{plugin_prefix}/plugin.json`"
        mcp_config_note = f" (authoritative plugin MCP config in `{plugin_prefix}/mcp_config.json`)"
        agents_dir = f"{plugin_prefix}/agents/"
        commands_dir = f"{plugin_prefix}/skills/"
        plugins_dir = f"{plugin_prefix}/"
    elif harness_norm == "opencode_v2":
        plugin_prefix = ".opencode"
        plugin_manifest_note = ""
        mcp_config_note = (
            " (for OpenCode, `opencode.json` is the sole authoritative MCP configuration — "
            "flag any orphan root `mcp.json` as stale/conflicting)"
        )
        agents_dir = ".opencode/agents/"
        commands_dir = ".opencode/commands/"
        plugins_dir = ".opencode/plugins/"
    elif harness_norm == "opencode":
        plugin_prefix = ".opencode"
        plugin_manifest_note = ""
        mcp_config_note = (
            " (for OpenCode, `opencode.json` is the sole authoritative MCP configuration — "
            "flag any orphan root `mcp.json` as stale/conflicting)"
        )
        agents_dir = ".opencode/agent/"
        commands_dir = ".opencode/command/"
        plugins_dir = ".opencode/plugin/"
    else:
        plugin_prefix = ".claude"
        plugin_manifest_note = ""
        mcp_config_note = " (authoritative MCP config in `.mcp.json`)"
        agents_dir = ".claude/agents/"
        commands_dir = ".claude/commands/"
        plugins_dir = ".claude/"

    orch_id = (blueprint.orchestrator.id or "root_orchestrator").strip()
    is_oc = harness_norm in ("opencode", "opencode_v2")
    orchestrator_str = f"`@{orch_id}`" if is_oc else f"`{orch_id}`"

    if blueprint.subagents:
        subagent_refs = [
            f"`@{sa.id}`" if is_oc else f"`{sa.id}`"
            for sa in blueprint.subagents
        ]
        subagents_str = ", ".join(subagent_refs)
    else:
        subagents_str = "*none (solo orchestrator)*"

    if effective_skills is None:
        from app.compilers.base import (
            resolve_effective_skill_slug,
            resolve_effective_skills_with_memory,
        )

        valid_target = (
            harness_norm
            if harness_norm in ("claude_code", "antigravity", "opencode", "opencode_v2")
            else None
        )
        eff_skills_list, _ = resolve_effective_skills_with_memory(
            blueprint,
            target_harness=valid_target,  # type: ignore[arg-type]
        )
    else:
        from app.compilers.base import resolve_effective_skill_slug

        eff_skills_list = list(effective_skills)

    if eff_skills_list:
        seen_sk: set[str] = set()
        skill_refs: List[str] = []
        for sk in sorted(eff_skills_list, key=lambda s: resolve_effective_skill_slug(s)):
            slug = resolve_effective_skill_slug(sk)
            if slug and slug not in seen_sk:
                seen_sk.add(slug)
                skill_refs.append(f"`/{slug}`")
        skills_str = ", ".join(skill_refs) if skill_refs else "*none*"
    else:
        skills_str = "*none*"

    if effective_commands is None:
        eff_cmds_list = resolve_effective_commands(blueprint, include_disabled=False)
    else:
        eff_cmds_list = list(effective_commands)

    if eff_cmds_list:
        commands_str = ", ".join(f"`/{cmd.id}`" for cmd in eff_cmds_list)
    else:
        commands_str = "*none*"

    replacements: Dict[str, str] = {
        "architecture_name": arch_name,
        "architecture_id": arch_id,
        "orchestrator": orchestrator_str,
        "subagents": subagents_str,
        "skills": skills_str,
        "commands": commands_str,
        "config_file": config_file,
        "plugin_prefix": plugin_prefix,
        "plugin_manifest_note": plugin_manifest_note,
        "mcp_config_note": mcp_config_note,
        "agents_dir": agents_dir,
        "commands_dir": commands_dir,
        "plugins_dir": plugins_dir,
        "harness": harness_norm or "claude_code",
    }

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return replacements.get(key, match.group(0))

    return _TOKEN_RE.sub(_replace, text)
