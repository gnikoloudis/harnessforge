import React, { useMemo } from "react";
import { Check, ExternalLink, ShieldOff, Sparkles } from "lucide-react";
import type { AgentArchitecture, BuiltinCommandSpec } from "../types";
import {
  DEFAULT_BUILTIN_COMMANDS,
  isCommandAssignedToAgent,
  resolveEffectiveCommands,
  toggleAgentCommandAssignment,
} from "../utils/commandScope";

interface AgentCommandsConfigPanelProps {
  blueprint: AgentArchitecture;
  agentId: string;
  builtinCommands: BuiltinCommandSpec[];
  onUpdateBlueprint: (next: AgentArchitecture) => void;
  onOpenCommandsTab: () => void;
  onNotify?: (msg: string) => void;
}

export const AgentCommandsConfigPanel: React.FC<AgentCommandsConfigPanelProps> = ({
  blueprint,
  agentId,
  builtinCommands,
  onUpdateBlueprint,
  onOpenCommandsTab,
  onNotify,
}) => {
  const effectiveCatalog =
    builtinCommands.length > 0 ? builtinCommands : DEFAULT_BUILTIN_COMMANDS;

  const enabledCommands = useMemo(
    () =>
      resolveEffectiveCommands(blueprint, effectiveCatalog, {
        includeDisabled: false,
      }),
    [blueprint, effectiveCatalog]
  );

  const explicitlyAssignedCount = useMemo(
    () => enabledCommands.filter((cmd) => isCommandAssignedToAgent(cmd, agentId)).length,
    [enabledCommands, agentId]
  );

  const handleToggle = (cmdId: string) => {
    const nextCommands = toggleAgentCommandAssignment(
      blueprint,
      cmdId,
      agentId,
      effectiveCatalog
    );
    onUpdateBlueprint({ ...blueprint, commands: nextCommands });
    onNotify?.(`Updated /${cmdId} assignment for ${agentId}.`);
  };

  return (
    <div className="pt-3 border-t border-slate-800 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-amber-300">
          <Sparkles className="w-3.5 h-3.5" />
          Assigned Slash Commands ({explicitlyAssignedCount})
        </div>
        <button
          type="button"
          onClick={onOpenCommandsTab}
          className="inline-flex items-center gap-1 text-[10px] text-cyan-300 hover:text-cyan-200 cursor-pointer"
        >
          Manage <ExternalLink className="w-2.5 h-2.5" />
        </button>
      </div>

      {enabledCommands.length === 0 ? (
        <div className="p-2 rounded-lg bg-slate-950/70 border border-slate-800 text-[10px] text-slate-500">
          All slash commands are currently disabled. Enable or create commands in the Cmds tab.
        </div>
      ) : (
        <div className="space-y-1.5">
          {enabledCommands.map((cmd) => {
            const isAssigned = isCommandAssignedToAgent(cmd, agentId);
            const isPrimary = cmd.agent === agentId;
            const isWorkspaceWide = !cmd.agent && cmd.assigned_agents.length === 0;
            const assignedElsewhere = !isAssigned && !isWorkspaceWide;

            return (
              <div
                key={cmd.id}
                className={`p-2 rounded-lg border transition-colors ${
                  isAssigned
                    ? "bg-amber-950/25 border-amber-700/60"
                    : "bg-slate-950/70 border-slate-800"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => handleToggle(cmd.id)}
                      className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-mono font-semibold cursor-pointer ${
                        isAssigned
                          ? "bg-amber-600/25 border-amber-500 text-amber-200"
                          : "bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500"
                      }`}
                    >
                      {isAssigned && <Check className="w-2.5 h-2.5 text-amber-300" />}
                      /{cmd.id}
                    </button>
                    <span
                      className={`px-1 py-0.5 rounded text-[9px] font-semibold ${
                        cmd.is_builtin
                          ? "bg-amber-950/80 text-amber-300"
                          : "bg-indigo-950/80 text-indigo-300"
                      }`}
                    >
                      {cmd.is_builtin ? "Built-in" : "Custom"}
                    </span>
                    {isPrimary && (
                      <span className="px-1 py-0.5 rounded bg-indigo-900/70 text-indigo-200 text-[9px] font-semibold">
                        Primary
                      </span>
                    )}
                    {cmd.bypass_stop_gates && (
                      <ShieldOff
                        className="w-3 h-3 text-emerald-400 shrink-0"
                        aria-label="Stop-gate bypass enabled"
                      />
                    )}
                  </div>
                  <span className="text-[9px] text-slate-400 shrink-0">
                    {isAssigned
                      ? "Explicitly assigned"
                      : isWorkspaceWide
                        ? "Workspace-wide"
                        : "Other agents"}
                  </span>
                </div>
                {assignedElsewhere && (
                  <div className="text-[9px] text-slate-500 mt-1">
                    Assigned to:{" "}
                    {[
                      ...(cmd.agent ? [cmd.agent] : []),
                      ...cmd.assigned_agents.filter((a) => a !== cmd.agent),
                    ].join(", ")}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
