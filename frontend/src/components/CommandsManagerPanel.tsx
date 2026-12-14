import React, { useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Eye,
  Pencil,
  Plus,
  RotateCcw,
  ShieldOff,
  Sparkles,
  Trash2,
} from "lucide-react";
import type {
  AgentArchitecture,
  BuiltinCommandSpec,
  CommandTemplateVariable,
  HarnessType,
  ResolvedCommand,
} from "../types";
import {
  cloneCommandAsCustom,
  DEFAULT_BUILTIN_COMMANDS,
  DEFAULT_TEMPLATE_VARIABLES,
  deleteCustomCommand,
  normalizeCommandId,
  renderClientCommandPreview,
  resetBuiltinCommand,
  resolveEffectiveCommands,
  resolvePrimaryEntryAgent,
  sanitizeCommandSlug,
  upsertBuiltinCommandOverride,
  upsertCustomCommand,
} from "../utils/commandScope";

interface CommandsManagerPanelProps {
  blueprint: AgentArchitecture;
  builtinCommands: BuiltinCommandSpec[];
  templateVariables: CommandTemplateVariable[];
  activeHarness: HarnessType;
  onUpdateBlueprint: (next: AgentArchitecture) => void;
  onNotify: (msg: string) => void;
}

export const CommandsManagerPanel: React.FC<CommandsManagerPanelProps> = ({
  blueprint,
  builtinCommands,
  templateVariables,
  activeHarness,
  onUpdateBlueprint,
  onNotify,
}) => {
  const effectiveCatalog =
    builtinCommands.length > 0 ? builtinCommands : DEFAULT_BUILTIN_COMMANDS;
  const effectiveVars =
    templateVariables.length > 0 ? templateVariables : DEFAULT_TEMPLATE_VARIABLES;

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingIsBuiltin, setEditingIsBuiltin] = useState<boolean>(false);
  const [draftId, setDraftId] = useState<string>("");
  const [draftDesc, setDraftDesc] = useState<string>("");
  const [draftPrompt, setDraftPrompt] = useState<string>("");
  const [draftPrimaryAgent, setDraftPrimaryAgent] = useState<string>("");
  const [draftAssignedAgents, setDraftAssignedAgents] = useState<string[]>([]);
  const [draftEnabled, setDraftEnabled] = useState<boolean>(true);
  const [draftBypassStopGates, setDraftBypassStopGates] = useState<boolean>(false);
  const [showLivePreview, setShowLivePreview] = useState<boolean>(false);
  const [previewTargetHarness, setPreviewTargetHarness] = useState<HarnessType>(activeHarness);

  const promptTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  const allResolvedCommands = useMemo(
    () =>
      resolveEffectiveCommands(blueprint, effectiveCatalog, {
        includeDisabled: true,
      }),
    [blueprint, effectiveCatalog]
  );

  const builtinResolved = useMemo(
    () => allResolvedCommands.filter((c) => c.is_builtin),
    [allResolvedCommands]
  );
  const customResolved = useMemo(
    () => allResolvedCommands.filter((c) => !c.is_builtin),
    [allResolvedCommands]
  );

  const explicitCommandIds = useMemo(
    () => new Set(allResolvedCommands.filter((c) => c.enabled).map((c) => c.id)),
    [allResolvedCommands]
  );

  const enabledCommandsCount = useMemo(
    () => allResolvedCommands.filter((c) => c.enabled).length,
    [allResolvedCommands]
  );

  const allAgentOptions = useMemo(
    () => [
      { id: blueprint.orchestrator.id, label: `${blueprint.orchestrator.id} (Orchestrator)` },
      ...blueprint.subagents.map((sa) => ({ id: sa.id, label: `${sa.id} (${sa.name})` })),
    ],
    [blueprint.orchestrator.id, blueprint.subagents]
  );

  const resetForm = () => {
    setEditingId(null);
    setEditingIsBuiltin(false);
    setDraftId("");
    setDraftDesc("");
    setDraftPrompt("");
    setDraftPrimaryAgent("");
    setDraftAssignedAgents([]);
    setDraftEnabled(true);
    setDraftBypassStopGates(false);
  };

  const loadCommandIntoEditor = (cmd: ResolvedCommand) => {
    setEditingId(cmd.id);
    setEditingIsBuiltin(cmd.is_builtin);
    setDraftId(cmd.id);
    setDraftDesc(cmd.description);
    setDraftPrompt(cmd.prompt);
    setDraftPrimaryAgent(cmd.agent || "");
    setDraftAssignedAgents([...cmd.assigned_agents]);
    setDraftEnabled(cmd.enabled);
    setDraftBypassStopGates(cmd.bypass_stop_gates);
  };

  const toggleDraftAssignedAgent = (agentId: string) => {
    setDraftAssignedAgents((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  };

  const insertTemplateToken = (token: string) => {
    const el = promptTextareaRef.current;
    if (!el) {
      setDraftPrompt((prev) => (prev ? `${prev}${token}` : token));
      return;
    }
    const start = el.selectionStart ?? draftPrompt.length;
    const end = el.selectionEnd ?? draftPrompt.length;
    const next = draftPrompt.slice(0, start) + token + draftPrompt.slice(end);
    setDraftPrompt(next);
    requestAnimationFrame(() => {
      el.focus();
      const caret = start + token.length;
      el.setSelectionRange(caret, caret);
    });
  };

  const handleSaveCommand = () => {
    const slug = sanitizeCommandSlug(draftId);
    if (!editingIsBuiltin && (!slug || !draftPrompt.trim())) {
      onNotify("Command slug and prompt are required for custom commands.");
      return;
    }

    if (editingIsBuiltin && editingId) {
      const builtinSpec = effectiveCatalog.find(
        (b) => normalizeCommandId(b.id) === normalizeCommandId(editingId)
      );
      if (!builtinSpec) return;
      const nextCommands = upsertBuiltinCommandOverride(blueprint, builtinSpec, {
        description: draftDesc,
        prompt: draftPrompt,
        agent: draftPrimaryAgent.trim() || null,
        assigned_agents: draftAssignedAgents,
        enabled: draftEnabled,
        bypass_stop_gates: draftBypassStopGates,
      });
      onUpdateBlueprint({ ...blueprint, commands: nextCommands });
      onNotify(`Saved built-in override for /${builtinSpec.id}.`);
      resetForm();
      return;
    }

    if (effectiveCatalog.some((b) => normalizeCommandId(b.id) === slug)) {
      onNotify(`/${slug} is a shipped built-in command. Edit it in Built-In Commands below.`);
      return;
    }

    const nextCommands = upsertCustomCommand(
      blueprint,
      {
        id: slug,
        description: draftDesc.trim(),
        prompt: draftPrompt.trim(),
        agent: draftPrimaryAgent.trim() || null,
        assigned_agents: draftAssignedAgents,
        enabled: draftEnabled,
        bypass_stop_gates: draftBypassStopGates,
      },
      editingId
    );
    onUpdateBlueprint({ ...blueprint, commands: nextCommands });
    onNotify(editingId ? `Updated command /${slug}.` : `Added custom command /${slug}.`);
    resetForm();
  };

  const handleToggleEnabled = (cmd: ResolvedCommand) => {
    if (cmd.is_builtin) {
      const builtin = effectiveCatalog.find(
        (b) => normalizeCommandId(b.id) === cmd.id
      );
      if (!builtin) return;
      const nextCommands = upsertBuiltinCommandOverride(blueprint, builtin, {
        enabled: !cmd.enabled,
      });
      onUpdateBlueprint({ ...blueprint, commands: nextCommands });
      onNotify(
        `${!cmd.enabled ? "Enabled" : "Disabled"} built-in command /${cmd.id}.`
      );
      return;
    }

    const nextCommands = upsertCustomCommand(blueprint, {
      id: cmd.id,
      description: cmd.description,
      prompt: cmd.prompt,
      agent: cmd.agent,
      assigned_agents: cmd.assigned_agents,
      enabled: !cmd.enabled,
      bypass_stop_gates: cmd.bypass_stop_gates,
    });
    onUpdateBlueprint({ ...blueprint, commands: nextCommands });
    onNotify(`${!cmd.enabled ? "Enabled" : "Disabled"} custom command /${cmd.id}.`);
  };

  const handleResetBuiltin = (builtinId: string) => {
    const nextCommands = resetBuiltinCommand(blueprint, builtinId);
    onUpdateBlueprint({ ...blueprint, commands: nextCommands });
    if (editingIsBuiltin && editingId === builtinId) {
      resetForm();
    }
    onNotify(`Reset /${builtinId} back to shipped default.`);
  };

  const handleCloneAsCustom = (source: ResolvedCommand) => {
    const existingIds = new Set(allResolvedCommands.map((c) => c.id));
    let candidate = `${source.id}-custom`;
    let suffix = 2;
    while (existingIds.has(candidate)) {
      candidate = `${source.id}-custom-${suffix}`;
      suffix += 1;
    }
    const cloned = cloneCommandAsCustom(source, candidate);
    const nextCommands = upsertCustomCommand(blueprint, cloned);
    onUpdateBlueprint({ ...blueprint, commands: nextCommands });
    loadCommandIntoEditor({
      ...cloned,
      agent: cloned.agent ?? null,
      assigned_agents: cloned.assigned_agents ?? [],
      enabled: cloned.enabled ?? true,
      bypass_stop_gates: Boolean(cloned.bypass_stop_gates),
      source: "custom",
      is_builtin: false,
      is_customized: false,
    });
    onNotify(`Cloned /${source.id} as custom command /${candidate}.`);
  };

  const compiledPreview = useMemo(() => {
    const slug = sanitizeCommandSlug(draftId || "example-cmd");
    const renderedDesc = renderClientCommandPreview(
      draftDesc,
      blueprint,
      previewTargetHarness,
      effectiveCatalog
    );
    const renderedPrompt = renderClientCommandPreview(
      draftPrompt,
      blueprint,
      previewTargetHarness,
      effectiveCatalog
    );
    const primary = resolvePrimaryEntryAgent({
      agent: draftPrimaryAgent.trim() || null,
      assigned_agents: draftAssignedAgents,
    });

    if (previewTargetHarness === "claude_code") {
      const callouts: string[] = [];
      if (draftPrimaryAgent.trim()) {
        callouts.push(`> Primary Agent: \`${draftPrimaryAgent.trim()}\``);
      }
      if (draftAssignedAgents.length > 0) {
        callouts.push(
          `> Assigned Agents: ${draftAssignedAgents.map((a) => `\`${a}\``).join(", ")}`
        );
      }
      const calloutStr = callouts.length > 0 ? callouts.join("\n") + "\n\n" : "";
      return {
        path: `.claude/commands/${slug}.md`,
        content: `---\ndescription: ${JSON.stringify(renderedDesc)}\n---\n\n${calloutStr}${renderedPrompt.trim()}`,
      };
    }

    if (previewTargetHarness === "opencode" || previewTargetHarness === "opencode_v2") {
      const fm = ["---", `description: ${JSON.stringify(renderedDesc)}`];
      if (primary) fm.push(`agent: ${primary}`);
      fm.push("---");
      const showMulti =
        draftAssignedAgents.length > 1 ||
        (draftAssignedAgents.length > 0 &&
          (draftAssignedAgents.length !== 1 || draftAssignedAgents[0] !== primary));
      const callout = showMulti
        ? `> Assigned Agents: ${draftAssignedAgents.map((a) => `\`${a}\``).join(", ")}\n\n`
        : "";
      const cmdDir = previewTargetHarness === "opencode_v2" ? ".opencode/commands" : ".opencode/command";
      return {
        path: `${cmdDir}/${slug}.md`,
        content: `${fm.join("\n")}\n\n${callout}${renderedPrompt.trim()}`,
      };
    }

    const agyCallouts: string[] = [];
    if (draftPrimaryAgent.trim()) {
      agyCallouts.push(`> Target Agent: \`${draftPrimaryAgent.trim()}\``);
    }
    if (draftAssignedAgents.length > 0) {
      agyCallouts.push(
        `> Assigned Agents: ${draftAssignedAgents.map((a) => `\`${a}\``).join(", ")}`
      );
    }
    const agyCalloutStr = agyCallouts.length > 0 ? agyCallouts.join("\n") + "\n\n" : "";
    return {
      path: `.agents/plugins/${blueprint.metadata.id}/skills/${slug}/SKILL.md`,
      content: `---\nname: ${slug}\ndescription: ${JSON.stringify(renderedDesc)}\n---\n\n# Command: /${slug}\n\n${agyCalloutStr}${renderedPrompt.trim()}`,
    };
  }, [
    blueprint,
    draftAssignedAgents,
    draftDesc,
    draftId,
    draftPrimaryAgent,
    draftPrompt,
    effectiveCatalog,
    previewTargetHarness,
  ]);

  const renderAssignmentBadges = (cmd: ResolvedCommand) => (
    <div className="flex flex-wrap items-center gap-1 mt-1">
      {cmd.agent && (
        <span className="px-1.5 py-0.5 rounded bg-indigo-950/90 border border-indigo-700/60 text-indigo-300 text-[10px]">
          Primary: {cmd.agent}
        </span>
      )}
      {cmd.assigned_agents.length > 0 ? (
        cmd.assigned_agents.map((ag) => (
          <span
            key={ag}
            className="px-1.5 py-0.5 rounded bg-cyan-950/80 border border-cyan-700/50 text-cyan-300 text-[10px] font-mono"
          >
            @{ag}
          </span>
        ))
      ) : !cmd.agent ? (
        <span className="px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-400 text-[10px]">
          Available to all agents
        </span>
      ) : null}
      {cmd.bypass_stop_gates && (
        <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-emerald-950/80 border border-emerald-700/60 text-emerald-300 text-[10px]">
          <ShieldOff className="w-2.5 h-2.5" />
          Stop-gate bypass
        </span>
      )}
    </div>
  );

  return (
    <div className="flex-1 flex flex-col p-4 overflow-y-auto space-y-4 text-xs">
      {/* Header */}
      <div>
        <div className="font-bold text-white text-sm flex items-center gap-1.5">
          <Sparkles className="w-4 h-4 text-amber-400" />
          Slash Commands ({enabledCommandsCount} active + {blueprint.skills.length} skill-derived)
        </div>
        <div className="text-[11px] text-slate-400 mt-0.5">
          Manage built-in and custom slash commands compiled into{" "}
          <code className="text-cyan-300">.claude/commands/</code>,{" "}
          <code className="text-cyan-300">.opencode/command(s)/</code>, and{" "}
          <code className="text-cyan-300">.agents/plugins/*/skills/</code>.
        </div>
      </div>

      {/* Unified Top Editor */}
      <div className="p-3 rounded-xl bg-slate-950 border border-indigo-800/60 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[11px] font-bold uppercase tracking-wider text-indigo-300 flex items-center gap-1.5">
            {editingId
              ? editingIsBuiltin
                ? `Edit Built-In: /${editingId}`
                : `Edit Custom Command: /${editingId}`
              : "+ Add Custom Command"}
            {editingIsBuiltin && (
              <span className="px-1.5 py-0.5 rounded bg-amber-950/90 border border-amber-700/60 text-amber-300 text-[9px] font-semibold normal-case">
                Built-in
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {editingIsBuiltin && editingId && (
              <button
                type="button"
                onClick={() => handleResetBuiltin(editingId)}
                className="inline-flex items-center gap-1 text-[10px] text-amber-300 hover:text-amber-200 cursor-pointer"
                title="Remove overrides and revert to shipped built-in template"
              >
                <RotateCcw className="w-3 h-3" /> Reset Default
              </button>
            )}
            {editingId && (
              <button
                type="button"
                onClick={resetForm}
                className="text-[10px] text-slate-400 hover:text-slate-200 underline cursor-pointer"
              >
                Cancel Edit
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">
              Command Slug <span className="text-slate-500">(/...)</span>
            </label>
            <input
              value={draftId}
              disabled={editingIsBuiltin}
              onChange={(e) => setDraftId(e.target.value)}
              placeholder="audit-security"
              className="w-full px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100 font-mono disabled:opacity-60 disabled:cursor-not-allowed"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">
              Primary Execution Agent (optional)
            </label>
            <select
              value={draftPrimaryAgent}
              onChange={(e) => setDraftPrimaryAgent(e.target.value)}
              className="w-full px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100"
            >
              <option value="">Auto / All Agents</option>
              {allAgentOptions.map((ag) => (
                <option key={ag.id} value={ag.id}>
                  {ag.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Assigned Agents Multi-Select */}
        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="text-[10px] text-slate-400">
              Assigned Agents <span className="text-slate-500">(empty = available to all agents)</span>
            </label>
            {draftAssignedAgents.length > 0 && (
              <button
                type="button"
                onClick={() => setDraftAssignedAgents([])}
                className="text-[10px] text-slate-400 hover:text-slate-200 underline cursor-pointer"
              >
                Clear ({draftAssignedAgents.length})
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {allAgentOptions.map((ag) => {
              const selected = draftAssignedAgents.includes(ag.id);
              return (
                <button
                  key={ag.id}
                  type="button"
                  onClick={() => toggleDraftAssignedAgent(ag.id)}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-mono transition-colors cursor-pointer ${
                    selected
                      ? "bg-cyan-950/90 border-cyan-500 text-cyan-200"
                      : "bg-slate-900 border-slate-700 text-slate-400 hover:border-slate-500"
                  }`}
                >
                  {selected && <Check className="w-2.5 h-2.5 text-cyan-400" />}
                  {ag.id}
                </button>
              );
            })}
          </div>
        </div>

        {/* Description */}
        <div>
          <label className="block text-[10px] text-slate-400 mb-1">Short Description</label>
          <input
            value={draftDesc}
            onChange={(e) => setDraftDesc(e.target.value)}
            placeholder="Summarize what this slash command does..."
            className="w-full px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100"
          />
        </div>

        {/* Template Variables Bar + Prompt */}
        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="text-[10px] text-slate-400">Prompt Instructions</label>
            <span className="text-[10px] text-slate-500">Click variable to insert</span>
          </div>
          <div className="flex flex-wrap gap-1 mb-1.5">
            {effectiveVars.map((tv) => (
              <button
                key={tv.token}
                type="button"
                title={`${tv.description} (e.g. ${tv.example})`}
                onClick={() => insertTemplateToken(tv.token)}
                className="px-1.5 py-0.5 rounded bg-slate-900 hover:bg-indigo-950/80 border border-slate-700 hover:border-indigo-500/70 text-[10px] font-mono text-indigo-300 cursor-pointer"
              >
                {tv.token}
              </button>
            ))}
          </div>
          <textarea
            ref={promptTextareaRef}
            rows={5}
            value={draftPrompt}
            onChange={(e) => setDraftPrompt(e.target.value)}
            placeholder="Describe step-by-step instructions. Use {{config_file}}, {{orchestrator}}, {{subagents}}, and $ARGUMENTS..."
            className="w-full px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100 font-mono text-[11px]"
          />
        </div>

        {/* Behavior Toggles */}
        <div className="flex flex-wrap items-center gap-4 pt-0.5 text-[11px]">
          <label className="inline-flex items-center gap-1.5 text-slate-200 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={draftEnabled}
              onChange={(e) => setDraftEnabled(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-indigo-500"
            />
            Enabled in Compilation
          </label>
          <label
            className="inline-flex items-center gap-1.5 text-slate-200 cursor-pointer select-none"
            title="When enabled, Stop hooks allow completion without requiring full workflow subagent visitation"
          >
            <input
              type="checkbox"
              checked={draftBypassStopGates}
              onChange={(e) => setDraftBypassStopGates(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-emerald-500"
            />
            Bypass Stop Workflow Gates
          </label>
        </div>

        {/* Collapsible Live Compiled Preview */}
        <div className="rounded-lg border border-slate-800 bg-slate-900/70">
          <button
            type="button"
            onClick={() => setShowLivePreview((prev) => !prev)}
            className="w-full px-2.5 py-1.5 flex items-center justify-between text-[11px] font-semibold text-slate-300 hover:text-white cursor-pointer"
          >
            <span className="inline-flex items-center gap-1.5">
              <Eye className="w-3.5 h-3.5 text-cyan-400" />
              Live Compiled Preview
            </span>
            {showLivePreview ? (
              <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
            )}
          </button>
          {showLivePreview && (
            <div className="px-2.5 pb-2.5 space-y-2 border-t border-slate-800 pt-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1">
                  {(["claude_code", "opencode", "opencode_v2", "antigravity"] as HarnessType[]).map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setPreviewTargetHarness(h)}
                      className={`px-2 py-0.5 rounded text-[10px] font-semibold cursor-pointer ${
                        previewTargetHarness === h
                          ? "bg-indigo-600 text-white"
                          : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                      }`}
                    >
                      {h === "claude_code"
                        ? "Claude Code"
                        : h === "opencode"
                          ? "OpenCode v1"
                          : h === "opencode_v2"
                            ? "OpenCode v2"
                            : "Antigravity"}
                    </button>
                  ))}
                </div>
                <span className="font-mono text-[10px] text-cyan-300 truncate">
                  {compiledPreview.path}
                </span>
              </div>
              <pre className="p-2 rounded bg-slate-950 border border-slate-800 text-[10px] font-mono text-slate-300 whitespace-pre-wrap max-h-44 overflow-y-auto">
                {compiledPreview.content}
              </pre>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={handleSaveCommand}
          className="w-full py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold cursor-pointer inline-flex items-center justify-center gap-1.5"
        >
          {editingId ? (
            editingIsBuiltin ? (
              "Save Built-In Override"
            ) : (
              "Update Custom Command"
            )
          ) : (
            <>
              <Plus className="w-3.5 h-3.5" /> Add Custom Command
            </>
          )}
        </button>
      </div>

      {/* Section 1: Built-In Commands */}
      <div className="space-y-2">
        <div className="text-[11px] font-bold uppercase tracking-wider text-amber-300">
          Built-In Commands ({builtinResolved.length})
        </div>
        {builtinResolved.map((cmd) => {
          const renderedDesc = renderClientCommandPreview(
            cmd.description,
            blueprint,
            activeHarness,
            effectiveCatalog
          );
          return (
            <div
              key={cmd.id}
              className={`p-2.5 rounded-xl bg-slate-950 border space-y-1.5 ${
                cmd.enabled ? "border-amber-800/50" : "border-slate-800 opacity-70"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center flex-wrap gap-1.5">
                    <span className="font-mono font-bold text-amber-300">/{cmd.id}</span>
                    <span className="px-1.5 py-0.5 rounded bg-amber-950/90 border border-amber-700/60 text-amber-200 text-[9px] font-semibold">
                      Built-in
                    </span>
                    {cmd.is_customized && (
                      <span className="px-1.5 py-0.5 rounded bg-indigo-950/90 border border-indigo-700/60 text-indigo-200 text-[9px] font-semibold">
                        Customized
                      </span>
                    )}
                    {!cmd.enabled && (
                      <span className="px-1.5 py-0.5 rounded bg-rose-950/90 border border-rose-700/60 text-rose-200 text-[9px] font-semibold">
                        Disabled
                      </span>
                    )}
                  </div>
                  {renderAssignmentBadges(cmd)}
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleToggleEnabled(cmd)}
                    className={`px-1.5 py-0.5 rounded text-[10px] font-semibold cursor-pointer ${
                      cmd.enabled
                        ? "bg-emerald-950/80 text-emerald-300 border border-emerald-700/60 hover:bg-emerald-900/70"
                        : "bg-slate-800 text-slate-300 border border-slate-700 hover:bg-slate-700"
                    }`}
                  >
                    {cmd.enabled ? "Enabled" : "Disabled"}
                  </button>
                  <button
                    type="button"
                    onClick={() => loadCommandIntoEditor(cmd)}
                    className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-indigo-300 cursor-pointer"
                    title="Customize built-in command"
                  >
                    <Pencil className="w-3 h-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleCloneAsCustom(cmd)}
                    className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-cyan-300 cursor-pointer"
                    title="Clone as custom command"
                  >
                    <Copy className="w-3 h-3" />
                  </button>
                  {cmd.is_customized && (
                    <button
                      type="button"
                      onClick={() => handleResetBuiltin(cmd.id)}
                      className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-amber-300 cursor-pointer"
                      title="Reset to shipped default"
                    >
                      <RotateCcw className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </div>
              <div className="text-slate-300 text-[11px]">{renderedDesc}</div>
            </div>
          );
        })}
      </div>

      {/* Section 2: Custom Commands */}
      <div className="space-y-2">
        <div className="text-[11px] font-bold uppercase tracking-wider text-indigo-300">
          Custom Commands ({customResolved.length})
        </div>
        {customResolved.length === 0 ? (
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/80 text-[11px] text-slate-500">
            No custom commands configured yet. Use the form above or clone a built-in command.
          </div>
        ) : (
          customResolved.map((cmd) => {
            const renderedDesc = renderClientCommandPreview(
              cmd.description,
              blueprint,
              activeHarness,
              effectiveCatalog
            );
            const invokeText =
              activeHarness === "antigravity" ? `Run /${cmd.id}` : `/${cmd.id}`;
            return (
              <div
                key={cmd.id}
                className={`p-2.5 rounded-xl bg-slate-950 border space-y-1.5 ${
                  cmd.enabled ? "border-slate-800" : "border-slate-800/60 opacity-70"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center flex-wrap gap-1.5">
                      <span className="font-mono font-bold text-indigo-300">/{cmd.id}</span>
                      <span className="px-1.5 py-0.5 rounded bg-indigo-950/80 border border-indigo-800/60 text-indigo-200 text-[9px] font-semibold">
                        Custom
                      </span>
                      {!cmd.enabled && (
                        <span className="px-1.5 py-0.5 rounded bg-rose-950/90 border border-rose-700/60 text-rose-200 text-[9px] font-semibold">
                          Disabled
                        </span>
                      )}
                    </div>
                    {renderAssignmentBadges(cmd)}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() => handleToggleEnabled(cmd)}
                      className={`px-1.5 py-0.5 rounded text-[10px] font-semibold cursor-pointer ${
                        cmd.enabled
                          ? "bg-emerald-950/80 text-emerald-300 border border-emerald-700/60 hover:bg-emerald-900/70"
                          : "bg-slate-800 text-slate-300 border border-slate-700 hover:bg-slate-700"
                      }`}
                    >
                      {cmd.enabled ? "Enabled" : "Disabled"}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard.writeText(invokeText);
                        onNotify(`Copied '${invokeText}' to clipboard!`);
                      }}
                      className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
                      title={`Copy '${invokeText}'`}
                    >
                      <Copy className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => loadCommandIntoEditor(cmd)}
                      className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-indigo-300 cursor-pointer"
                      title="Edit custom command"
                    >
                      <Pencil className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const nextCommands = deleteCustomCommand(blueprint, cmd.id);
                        onUpdateBlueprint({ ...blueprint, commands: nextCommands });
                        if (editingId === cmd.id && !editingIsBuiltin) {
                          resetForm();
                        }
                        onNotify(`Deleted custom command /${cmd.id}.`);
                      }}
                      className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-rose-400 cursor-pointer"
                      title="Delete custom command"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                </div>
                {renderedDesc && (
                  <div className="text-slate-300 text-[11px]">{renderedDesc}</div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Section 3: Skill-Derived Commands */}
      <div className="space-y-2">
        <div className="text-[11px] font-bold uppercase tracking-wider text-emerald-300">
          Skill-Derived Commands ({blueprint.skills.length})
        </div>
        {blueprint.skills.length === 0 ? (
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/80 text-[11px] text-slate-500">
            No skill-derived slash commands. Add Skill nodes on the canvas to generate skill mirrors.
          </div>
        ) : (
          blueprint.skills.map((sk) => {
            const slug = sanitizeCommandSlug(sk.trigger_command || sk.id);
            const overridden = explicitCommandIds.has(slug);
            const invokeText =
              activeHarness === "antigravity" ? `Run the ${slug} skill` : `/${slug}`;
            return (
              <div
                key={sk.id}
                className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="flex items-center flex-wrap gap-1.5">
                    <span className="font-mono font-semibold text-emerald-300">/{slug}</span>
                    <span className="text-[10px] text-slate-400">({sk.name})</span>
                    {overridden && (
                      <span className="px-1.5 py-0.5 rounded bg-indigo-950/80 border border-indigo-700/60 text-indigo-300 text-[9px]">
                        Overridden by explicit command
                      </span>
                    )}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate mt-0.5">
                    {sk.description}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard.writeText(invokeText);
                    onNotify(`Copied '${invokeText}' to clipboard!`);
                  }}
                  className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[10px] cursor-pointer shrink-0"
                >
                  Copy
                </button>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
