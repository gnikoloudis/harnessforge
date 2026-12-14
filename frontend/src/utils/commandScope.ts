import type {
  AgentArchitecture,
  BuiltinCommandSpec,
  CommandSpec,
  CommandTemplateVariable,
  HarnessType,
  ResolvedCommand,
} from "../types";

export const DEFAULT_TEMPLATE_VARIABLES: CommandTemplateVariable[] = [
  {
    token: "{{architecture_name}}",
    name: "architecture_name",
    description: "Human-readable name of the architecture blueprint",
    example: "SDLC Multi-Agent Harness",
  },
  {
    token: "{{architecture_id}}",
    name: "architecture_id",
    description: "URL-safe architecture identifier slug",
    example: "sdlc-multi-agent",
  },
  {
    token: "{{orchestrator}}",
    name: "orchestrator",
    description: "Orchestrator agent ID (prefixed with @ for OpenCode)",
    example: "`root_orchestrator`",
  },
  {
    token: "{{subagents}}",
    name: "subagents",
    description: "Comma-separated list of subagent IDs or solo-orchestrator indicator",
    example: "`planner`, `coder`, `verifier`",
  },
  {
    token: "{{skills}}",
    name: "skills",
    description: "Comma-separated list of effective slash-prefixed skill slugs",
    example: "`/recall`, `/remember`",
  },
  {
    token: "{{commands}}",
    name: "commands",
    description: "Comma-separated list of enabled effective slash commands",
    example: "`/verify-setup`, `/evaluate-project`",
  },
  {
    token: "{{config_file}}",
    name: "config_file",
    description: "Primary harness instruction file (CLAUDE.md, GEMINI.md, or AGENTS.md)",
    example: "CLAUDE.md",
  },
  {
    token: "{{plugin_prefix}}",
    name: "plugin_prefix",
    description: "Compiled configuration root directory (.claude, .opencode, or .agents/plugins/<id>)",
    example: ".claude",
  },
  {
    token: "{{plugin_manifest_note}}",
    name: "plugin_manifest_note",
    description: "Antigravity plugin.json reference when targeting antigravity; empty otherwise",
    example: " and plugin manifest in `.agents/plugins/demo/plugin.json`",
  },
  {
    token: "{{harness}}",
    name: "harness",
    description: "Target compiler identifier (claude_code, opencode, opencode_v2, or antigravity)",
    example: "claude_code",
  },
  {
    token: "$ARGUMENTS",
    name: "ARGUMENTS",
    description: "Pass-through CLI placeholder substituted at invocation time with user arguments",
    example: "$ARGUMENTS",
  },
];

export const DEFAULT_BUILTIN_COMMANDS: BuiltinCommandSpec[] = [
  {
    id: "verify-setup",
    description:
      "Verify that {{architecture_name}} is properly configured and its subagents, skills, commands, and hooks are intact",
    prompt:
      "Perform a read-only harness health verification for **{{architecture_name}}** (`{{architecture_id}}`) compiled for `{{harness}}`:\n\n" +
      "1. Inspect `{{config_file}}`{{plugin_manifest_note}} and verify that all configuration files under `{{plugin_prefix}}/` exist cleanly and match the declared architecture.\n" +
      "2. Confirm that orchestrator {{orchestrator}} and all configured subagents ({{subagents}}) have valid role instructions, tool permissions, and model bindings.\n" +
      "3. Confirm that effective skills ({{skills}}) and enabled commands ({{commands}}) are present on disk without malformed frontmatter.\n" +
      "4. Check that runtime hooks and MCP configuration validate cleanly without executing destructive actions or mutating source files.\n" +
      "5. Print a concise PASS/FAIL checklist table covering every check and list any remediation steps.\n\n" +
      "Optional focus scope: $ARGUMENTS",
    default_agent: null,
    default_assigned_agents: [],
    default_enabled: true,
    default_bypass_stop_gates: true,
  },
  {
    id: "evaluate-project",
    description: "Perform a diagnostic evaluation of the current workspace for {{architecture_name}}",
    prompt:
      "Conduct a structured diagnostic evaluation of this workspace for **{{architecture_name}}** (`{{architecture_id}}`) under `{{harness}}`.\n\n" +
      "Reference configuration in `{{config_file}}`{{plugin_manifest_note}} (assets under `{{plugin_prefix}}/`), orchestrator {{orchestrator}}, subagents {{subagents}}, skills {{skills}}, and commands {{commands}}.\n\n" +
      "Inspect repository layout, active rules/hooks, test readiness, and open risks, then summarize prioritized findings and recommended next actions cleanly without modifying application source files.\n\n" +
      "Evaluation target / scope (optional): $ARGUMENTS",
    default_agent: null,
    default_assigned_agents: [],
    default_enabled: true,
    default_bypass_stop_gates: true,
  },
];

export function normalizeCommandId(rawId: string | null | undefined): string {
  return String(rawId || "")
    .trim()
    .replace(/^\/+/, "");
}

export function sanitizeCommandSlug(rawId: string | null | undefined): string {
  const cleaned = normalizeCommandId(rawId)
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return cleaned || "custom-cmd";
}

export function normalizeAgentList(raw: (string | null | undefined)[] | null | undefined): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of raw || []) {
    const cleaned = String(item || "").trim();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      out.push(cleaned);
    }
  }
  return out;
}

function sameStringArray(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  return a.every((val, idx) => val === b[idx]);
}

export function isBuiltinOverrideDefault(
  cmd: CommandSpec,
  builtin: BuiltinCommandSpec
): boolean {
  const desc = (cmd.description || "").trim();
  if (desc !== "" && desc !== builtin.description.trim()) return false;

  const prompt = (cmd.prompt || "").trim();
  if (prompt !== "" && prompt !== builtin.prompt.trim()) return false;

  const agent = cmd.agent && cmd.agent.trim() ? cmd.agent.trim() : null;
  if (agent !== (builtin.default_agent ?? null)) return false;

  const assigned = normalizeAgentList(cmd.assigned_agents);
  if (!sameStringArray(assigned, builtin.default_assigned_agents || [])) return false;

  const enabled = cmd.enabled ?? true;
  if (enabled !== builtin.default_enabled) return false;

  if (
    cmd.bypass_stop_gates !== undefined &&
    cmd.bypass_stop_gates !== null &&
    Boolean(cmd.bypass_stop_gates) !== Boolean(builtin.default_bypass_stop_gates)
  ) {
    return false;
  }

  return true;
}

export function resolveEffectiveCommands(
  bp: AgentArchitecture,
  catalog: BuiltinCommandSpec[] = DEFAULT_BUILTIN_COMMANDS,
  options?: { includeDisabled?: boolean }
): ResolvedCommand[] {
  const includeDisabled = Boolean(options?.includeDisabled);
  const effectiveCatalog = catalog.length > 0 ? catalog : DEFAULT_BUILTIN_COMMANDS;
  const builtinById = new Map<string, BuiltinCommandSpec>();
  for (const b of effectiveCatalog) {
    builtinById.set(normalizeCommandId(b.id), b);
  }

  const overridesById = new Map<string, CommandSpec>();
  for (const c of bp.commands || []) {
    const cid = normalizeCommandId(c.id);
    if (cid && !overridesById.has(cid)) {
      overridesById.set(cid, c);
    }
  }

  const resolved: ResolvedCommand[] = [];

  for (const builtin of effectiveCatalog) {
    const bid = normalizeCommandId(builtin.id);
    const override = overridesById.get(bid);
    if (override) {
      const desc = (override.description || "").trim() ? override.description : builtin.description;
      const prompt = (override.prompt || "").trim() ? override.prompt : builtin.prompt;
      const agent = override.agent && override.agent.trim() ? override.agent.trim() : builtin.default_agent ?? null;
      const overrideAssigned = normalizeAgentList(override.assigned_agents);
      const assigned_agents =
        overrideAssigned.length > 0 ? overrideAssigned : [...(builtin.default_assigned_agents || [])];
      const enabled = override.enabled ?? true;
      const bypass_stop_gates =
        override.bypass_stop_gates !== undefined && override.bypass_stop_gates !== null
          ? Boolean(override.bypass_stop_gates)
          : Boolean(builtin.default_bypass_stop_gates);
      const is_customized = !isBuiltinOverrideDefault(override, builtin);

      if (includeDisabled || enabled) {
        resolved.push({
          id: bid,
          description: desc,
          prompt,
          agent,
          assigned_agents,
          enabled,
          bypass_stop_gates,
          source: "builtin",
          is_builtin: true,
          is_customized,
        });
      }
    } else if (includeDisabled || builtin.default_enabled) {
      resolved.push({
        id: bid,
        description: builtin.description,
        prompt: builtin.prompt,
        agent: builtin.default_agent ?? null,
        assigned_agents: [...(builtin.default_assigned_agents || [])],
        enabled: builtin.default_enabled,
        bypass_stop_gates: Boolean(builtin.default_bypass_stop_gates),
        source: "builtin",
        is_builtin: true,
        is_customized: false,
      });
    }
  }

  const seenCustom = new Set<string>();
  for (const cmd of bp.commands || []) {
    const cid = normalizeCommandId(cmd.id);
    if (!cid || builtinById.has(cid) || seenCustom.has(cid)) continue;
    seenCustom.add(cid);
    const enabled = cmd.enabled ?? true;
    if (!includeDisabled && !enabled) continue;
    resolved.push({
      id: cid,
      description: cmd.description || "",
      prompt: cmd.prompt || "",
      agent: cmd.agent && cmd.agent.trim() ? cmd.agent.trim() : null,
      assigned_agents: normalizeAgentList(cmd.assigned_agents),
      enabled,
      bypass_stop_gates:
        cmd.bypass_stop_gates !== undefined && cmd.bypass_stop_gates !== null
          ? Boolean(cmd.bypass_stop_gates)
          : false,
      source: "custom",
      is_builtin: false,
      is_customized: false,
    });
  }

  return resolved;
}

export function isCommandAssignedToAgent(
  cmd: Pick<ResolvedCommand, "agent" | "assigned_agents">,
  agentId: string
): boolean {
  const target = (agentId || "").trim();
  if (!target) return false;
  return (cmd.assigned_agents || []).includes(target) || (cmd.agent || "").trim() === target;
}

export function getAgentAssignedCommands(
  bp: AgentArchitecture,
  agentId: string,
  catalog: BuiltinCommandSpec[] = DEFAULT_BUILTIN_COMMANDS
): ResolvedCommand[] {
  return resolveEffectiveCommands(bp, catalog, { includeDisabled: false }).filter((cmd) =>
    isCommandAssignedToAgent(cmd, agentId)
  );
}

export function resolvePrimaryEntryAgent(
  cmd: Pick<ResolvedCommand, "agent" | "assigned_agents">
): string | null {
  const explicit = (cmd.agent || "").trim();
  if (explicit) return explicit;
  const assigned = normalizeAgentList(cmd.assigned_agents);
  return assigned.length === 1 ? assigned[0] : null;
}

export function upsertBuiltinCommandOverride(
  bp: AgentArchitecture,
  builtin: BuiltinCommandSpec,
  patch: Partial<CommandSpec>
): CommandSpec[] {
  const bid = normalizeCommandId(builtin.id);
  const existingList = [...(bp.commands || [])];
  const prev = existingList.find((c) => normalizeCommandId(c.id) === bid);

  const rawDesc = patch.description !== undefined ? patch.description : prev?.description ?? "";
  const rawPrompt = patch.prompt !== undefined ? patch.prompt : prev?.prompt ?? "";
  const rawAgent = patch.agent !== undefined ? patch.agent : prev?.agent ?? null;
  const rawAssigned =
    patch.assigned_agents !== undefined ? patch.assigned_agents : prev?.assigned_agents ?? [];
  const rawEnabled = patch.enabled !== undefined ? patch.enabled : prev?.enabled ?? true;
  const rawBypass =
    patch.bypass_stop_gates !== undefined
      ? patch.bypass_stop_gates
      : prev?.bypass_stop_gates ?? null;

  const normalizedDesc =
    rawDesc.trim() === "" || rawDesc.trim() === builtin.description.trim() ? "" : rawDesc;
  const normalizedPrompt =
    rawPrompt.trim() === "" || rawPrompt.trim() === builtin.prompt.trim() ? "" : rawPrompt;
  const normalizedAgent = rawAgent && rawAgent.trim() ? rawAgent.trim() : null;
  const normalizedAssigned = normalizeAgentList(rawAssigned);
  const normalizedBypass =
    rawBypass === undefined ||
    rawBypass === null ||
    Boolean(rawBypass) === Boolean(builtin.default_bypass_stop_gates)
      ? null
      : Boolean(rawBypass);

  const candidate: CommandSpec = {
    id: bid,
    description: normalizedDesc,
    prompt: normalizedPrompt,
    agent: normalizedAgent,
    assigned_agents: normalizedAssigned,
    enabled: Boolean(rawEnabled),
    bypass_stop_gates: normalizedBypass,
  };

  if (isBuiltinOverrideDefault(candidate, builtin)) {
    return existingList.filter((c) => normalizeCommandId(c.id) !== bid);
  }

  const idx = existingList.findIndex((c) => normalizeCommandId(c.id) === bid);
  if (idx >= 0) {
    existingList[idx] = candidate;
    return existingList;
  }
  return [...existingList, candidate];
}

export function resetBuiltinCommand(bp: AgentArchitecture, builtinId: string): CommandSpec[] {
  const bid = normalizeCommandId(builtinId);
  return (bp.commands || []).filter((c) => normalizeCommandId(c.id) !== bid);
}

export function upsertCustomCommand(
  bp: AgentArchitecture,
  next: CommandSpec,
  previousId?: string | null
): CommandSpec[] {
  const nextId = normalizeCommandId(next.id);
  const prevNorm = normalizeCommandId(previousId || nextId);
  const cleaned: CommandSpec = {
    id: nextId,
    description: next.description || "",
    prompt: next.prompt || "",
    agent: next.agent && next.agent.trim() ? next.agent.trim() : null,
    assigned_agents: normalizeAgentList(next.assigned_agents),
    enabled: next.enabled ?? true,
    bypass_stop_gates:
      next.bypass_stop_gates !== undefined && next.bypass_stop_gates !== null
        ? Boolean(next.bypass_stop_gates)
        : false,
  };

  const list = [...(bp.commands || [])];
  const idx = list.findIndex((c) => normalizeCommandId(c.id) === prevNorm);
  if (idx >= 0) {
    // Also remove any separate entry matching nextId when renaming
    return list
      .map((item, i) => (i === idx ? cleaned : item))
      .filter((item, i) => i === idx || normalizeCommandId(item.id) !== nextId);
  }
  const existingSame = list.findIndex((c) => normalizeCommandId(c.id) === nextId);
  if (existingSame >= 0) {
    list[existingSame] = cleaned;
    return list;
  }
  return [...list, cleaned];
}

export function deleteCustomCommand(bp: AgentArchitecture, commandId: string): CommandSpec[] {
  const cid = normalizeCommandId(commandId);
  return (bp.commands || []).filter((c) => normalizeCommandId(c.id) !== cid);
}

export function toggleAgentCommandAssignment(
  bp: AgentArchitecture,
  commandId: string,
  agentId: string,
  catalog: BuiltinCommandSpec[] = DEFAULT_BUILTIN_COMMANDS
): CommandSpec[] {
  const cid = normalizeCommandId(commandId);
  const target = (agentId || "").trim();
  if (!cid || !target) return [...(bp.commands || [])];

  const effectiveCatalog = catalog.length > 0 ? catalog : DEFAULT_BUILTIN_COMMANDS;
  const builtin = effectiveCatalog.find((b) => normalizeCommandId(b.id) === cid);
  const effective = resolveEffectiveCommands(bp, effectiveCatalog, { includeDisabled: true });
  const current = effective.find((c) => c.id === cid);
  if (!current) return [...(bp.commands || [])];

  const wasAssigned = isCommandAssignedToAgent(current, target);
  let nextAssigned = [...current.assigned_agents];
  let nextPrimary = current.agent;

  if (wasAssigned) {
    nextAssigned = nextAssigned.filter((id) => id !== target);
    if (nextPrimary === target) {
      nextPrimary = null;
    }
  } else if (!nextAssigned.includes(target)) {
    nextAssigned.push(target);
  }

  if (builtin) {
    return upsertBuiltinCommandOverride(bp, builtin, {
      agent: nextPrimary,
      assigned_agents: nextAssigned,
    });
  }

  return upsertCustomCommand(bp, {
    id: cid,
    description: current.description,
    prompt: current.prompt,
    agent: nextPrimary,
    assigned_agents: nextAssigned,
    enabled: current.enabled,
    bypass_stop_gates: current.bypass_stop_gates,
  });
}

export function cloneCommandAsCustom(
  source: ResolvedCommand,
  targetId: string
): CommandSpec {
  const cleanedId = sanitizeCommandSlug(targetId);
  return {
    id: cleanedId,
    description: source.description,
    prompt: source.prompt,
    agent: source.agent,
    assigned_agents: [...source.assigned_agents],
    enabled: true,
    bypass_stop_gates: source.bypass_stop_gates,
  };
}

export function renameAgentInCommands(
  commands: CommandSpec[] | undefined,
  oldId: string,
  newId: string
): CommandSpec[] {
  return (commands || []).map((c) => ({
    ...c,
    agent: c.agent === oldId ? newId : c.agent,
    assigned_agents: normalizeAgentList(
      (c.assigned_agents || []).map((ag) => (ag === oldId ? newId : ag))
    ),
  }));
}

export function removeAgentFromCommands(
  commands: CommandSpec[] | undefined,
  deletedIds: Set<string>
): CommandSpec[] {
  return (commands || []).map((c) => ({
    ...c,
    agent: c.agent && deletedIds.has(c.agent) ? null : c.agent,
    assigned_agents: normalizeAgentList(
      (c.assigned_agents || []).filter((ag) => !deletedIds.has(ag))
    ),
  }));
}

function getEffectiveSkillSlugsForPreview(bp: AgentArchitecture): string[] {
  const slugs = new Set<string>();
  for (const sk of bp.skills || []) {
    const raw = (sk.trigger_command || sk.id || "").trim().replace(/^\/+/, "");
    if (raw) slugs.add(raw);
  }
  const hasMemory =
    (bp.memory_stores || []).length > 0 ||
    (bp.orchestrator.memory_access || []).length > 0 ||
    (bp.orchestrator.private_memory || []).length > 0 ||
    (bp.subagents || []).some(
      (sa) => (sa.memory_access || []).length > 0 || (sa.private_memory || []).length > 0
    );
  if (bp.auto_generate_memory_skills && hasMemory) {
    slugs.add("recall");
    slugs.add("remember");
  }
  return Array.from(slugs).sort((a, b) => a.localeCompare(b));
}

export function renderClientCommandPreview(
  text: string,
  bp: AgentArchitecture,
  harness: HarnessType,
  catalog: BuiltinCommandSpec[] = DEFAULT_BUILTIN_COMMANDS
): string {
  if (!text) return "";

  const archId = (bp.metadata.id || "").trim();
  const archName = (bp.metadata.name || archId || "this architecture").trim();
  const configFile =
    harness === "claude_code" ? "CLAUDE.md" : harness === "antigravity" ? "GEMINI.md" : "AGENTS.md";
  const isOc = harness === "opencode" || harness === "opencode_v2";
  const pluginPrefix =
    harness === "claude_code"
      ? ".claude"
      : isOc
        ? ".opencode"
        : `.agents/plugins/${archId}`;
  const pluginManifestNote =
    harness === "antigravity" ? ` and plugin manifest in \`${pluginPrefix}/plugin.json\`` : "";
  const agentsDir =
    harness === "claude_code"
      ? ".claude/agents/"
      : harness === "opencode_v2"
        ? ".opencode/agents/"
        : harness === "opencode"
          ? ".opencode/agent/"
          : `.agents/plugins/${archId}/agents/`;
  const commandsDir =
    harness === "claude_code"
      ? ".claude/commands/"
      : harness === "opencode_v2"
        ? ".opencode/commands/"
        : harness === "opencode"
          ? ".opencode/command/"
          : `.agents/plugins/${archId}/skills/`;
  const pluginsDir =
    harness === "claude_code"
      ? ".claude/"
      : harness === "opencode_v2"
        ? ".opencode/plugins/"
        : harness === "opencode"
          ? ".opencode/plugin/"
          : `.agents/plugins/${archId}/`;

  const orchId = (bp.orchestrator.id || "root_orchestrator").trim();
  const orchestrator = isOc ? `\`@${orchId}\`` : `\`${orchId}\``;
  const subagents =
    (bp.subagents || []).length > 0
      ? bp.subagents.map((sa) => (isOc ? `\`@${sa.id}\`` : `\`${sa.id}\``)).join(", ")
      : "*none (solo orchestrator)*";

  const skillSlugs = getEffectiveSkillSlugsForPreview(bp);
  const skills = skillSlugs.length > 0 ? skillSlugs.map((s) => `\`/${s}\``).join(", ") : "*none*";

  const effCommands = resolveEffectiveCommands(bp, catalog, { includeDisabled: false });
  const commands =
    effCommands.length > 0 ? effCommands.map((c) => `\`/${c.id}\``).join(", ") : "*none*";

  const replacements: Record<string, string> = {
    architecture_name: archName,
    architecture_id: archId,
    orchestrator,
    subagents,
    skills,
    commands,
    config_file: configFile,
    plugin_prefix: pluginPrefix,
    plugin_manifest_note: pluginManifestNote,
    agents_dir: agentsDir,
    commands_dir: commandsDir,
    plugins_dir: pluginsDir,
    harness,
  };

  return text.replace(/\{\{\s*([a-zA-Z0-9_]+)\s*\}\}/g, (full, key: string) =>
    Object.prototype.hasOwnProperty.call(replacements, key) ? replacements[key] : full
  );
}
