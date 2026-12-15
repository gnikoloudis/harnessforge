import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Plus,
  Trash2,
  UserCheck,
} from "lucide-react";
import type {
  AgentArchitecture,
  HarnessModelsConfig,
  HarnessType,
  RoleSpec,
} from "../types";
import {
  createRoleFromMissingIdInBlueprint,
  deleteRoleInBlueprint,
  getUniqueRoleId,
  getUnresolvedRoleIds,
  unlinkRoleFromSubagentInBlueprint,
} from "../utils/roles";
import { RoleEditorForm } from "./RoleEditorForm";

interface Props {
  blueprint: AgentArchitecture;
  targetHarness: HarnessType;
  harnessModels: HarnessModelsConfig | null;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onSelectSubagent: (subagentId: string) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const RolesManagerPanel: React.FC<Props> = ({
  blueprint,
  targetHarness,
  harnessModels,
  onUpdateBlueprint,
  onSelectSubagent,
  onNotify,
}) => {
  const [expandedRoleId, setExpandedRoleId] = useState<string | null>(null);

  const roles = blueprint.roles || [];
  const unresolvedIds = getUnresolvedRoleIds(blueprint);

  useEffect(() => {
    if (expandedRoleId && !roles.some((r) => r.id === expandedRoleId)) {
      setExpandedRoleId(null);
    }
  }, [expandedRoleId, roles]);

  const handleAddRole = () => {
    const newId = getUniqueRoleId(blueprint, `role-${roles.length + 1}`);
    const newRole: RoleSpec = {
      id: newId,
      name: `Role ${roles.length + 1}`,
      description: "",
      instructions: "",
      default_model: null,
      default_tools: null,
      default_permissions: null,
    };
    onUpdateBlueprint({
      ...blueprint,
      roles: [...roles, newRole],
    });
    setExpandedRoleId(newId);
    onNotify?.(`Created Role '${newId}'`);
  };

  const handleCreateMissingRole = (missingId: string) => {
    const referencing = blueprint.subagents.filter(
      (sa) => sa.role_id?.trim() === missingId
    );
    const seedDesc = referencing.find((sa) => sa.role?.trim())?.role || "";
    const res = createRoleFromMissingIdInBlueprint(
      blueprint,
      missingId,
      seedDesc
    );
    onUpdateBlueprint(res.blueprint);
    setExpandedRoleId(res.role.id);
    onNotify?.(`Created missing Role '${res.role.id}'`);
  };

  const handleUnlinkMissingRole = (missingId: string) => {
    let nextBp = blueprint;
    for (const sa of blueprint.subagents) {
      if (sa.role_id?.trim() === missingId) {
        nextBp = unlinkRoleFromSubagentInBlueprint(nextBp, sa.id);
      }
    }
    onUpdateBlueprint(nextBp);
    onNotify?.(`Unlinked unresolved role_id '${missingId}' from referencing subagents`);
  };

  return (
    <div className="flex-1 flex flex-col p-4 overflow-y-auto space-y-4 text-xs">
      {/* Header */}
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-bold text-white text-sm flex items-center gap-1.5">
            <UserCheck className="w-4 h-4 text-teal-400" />
            Reusable Subagent Roles ({roles.length})
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            Define shared role descriptions, instructions (
            <code className="text-teal-300">## Role Definition</code>), and
            archetype defaults once, then link subagents across the blueprint.
          </div>
        </div>
        <button
          type="button"
          onClick={handleAddRole}
          className="px-2.5 py-1.5 rounded-lg bg-teal-600 hover:bg-teal-500 text-white text-[11px] font-semibold cursor-pointer inline-flex items-center gap-1 shrink-0"
        >
          <Plus className="w-3.5 h-3.5" />
          New Role
        </button>
      </div>

      {/* Unresolved role_id Quick-Fix Banner */}
      {unresolvedIds.length > 0 && (
        <div className="p-2.5 rounded-xl bg-amber-950/50 border border-amber-600/60 space-y-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            Unresolved subagent role_id reference
            {unresolvedIds.length > 1 ? "s" : ""}:
          </div>
          {unresolvedIds.map((missingId) => {
            const refs = blueprint.subagents.filter(
              (sa) => sa.role_id?.trim() === missingId
            );
            return (
              <div
                key={missingId}
                className="flex items-center justify-between gap-2 bg-slate-950/85 border border-amber-800/50 rounded-lg px-2.5 py-1.5"
              >
                <div className="min-w-0">
                  <div className="font-mono text-[11px] text-amber-200 truncate">
                    {missingId}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate">
                    Referenced by:{" "}
                    {refs.map((sa) => `@${sa.id}`).join(", ")}
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleCreateMissingRole(missingId)}
                    className="px-2 py-0.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    Create Role
                  </button>
                  <button
                    type="button"
                    onClick={() => handleUnlinkMissingRole(missingId)}
                    className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[10px] cursor-pointer"
                  >
                    Unlink
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Role Cards List */}
      {roles.length === 0 ? (
        <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-slate-400 text-[11px] leading-relaxed">
          No reusable Roles defined in this blueprint yet. Click{" "}
          <strong className="text-teal-300">+ New Role</strong> above or{" "}
          <strong className="text-teal-300">Extract as Reusable Role</strong>{" "}
          inside any subagent&apos;s Inspector to create one.
        </div>
      ) : (
        <div className="space-y-2.5">
          {roles.map((role) => {
            const isExpanded = expandedRoleId === role.id;
            const assignedSubagents = blueprint.subagents.filter(
              (sa) => sa.role_id?.trim() === role.id
            );
            const hasModel = Boolean(role.default_model?.trim());
            const hasTools =
              role.default_tools !== null && role.default_tools !== undefined;
            const hasPerms = Boolean(role.default_permissions);

            return (
              <div
                key={role.id}
                className={`rounded-xl border transition-colors ${
                  isExpanded
                    ? "bg-slate-900 border-teal-500/70"
                    : "bg-slate-950 border-slate-800 hover:border-teal-800/70"
                }`}
              >
                <div className="p-3 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="font-semibold text-xs text-white truncate">
                          {role.name}
                        </span>
                        <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-teal-950/90 text-teal-200 border border-teal-700/60">
                          {role.id}
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                          {assignedSubagents.length} assigned
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-300 mt-1 leading-relaxed">
                        {role.description?.trim() ? (
                          role.description
                        ) : (
                          <span className="text-slate-500 italic">
                            No routing description
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedRoleId(isExpanded ? null : role.id)
                        }
                        className="px-2 py-1 rounded bg-slate-800 hover:bg-teal-900/70 text-slate-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
                      >
                        {isExpanded ? (
                          <ChevronDown className="w-3 h-3" />
                        ) : (
                          <ChevronRight className="w-3 h-3" />
                        )}
                        {isExpanded ? "Close" : "Edit"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onUpdateBlueprint(
                            deleteRoleInBlueprint(blueprint, role.id)
                          );
                          if (expandedRoleId === role.id) {
                            setExpandedRoleId(null);
                          }
                          onNotify?.(`Deleted Role '${role.id}'`);
                        }}
                        className="p-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                        title={`Delete Role '${role.id}'`}
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Default Badges */}
                  {(hasModel || hasTools || hasPerms) && (
                    <div className="flex items-center flex-wrap gap-1.5">
                      {hasModel && (
                        <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-cyan-950/80 text-cyan-200 border border-cyan-800/60">
                          model: {role.default_model}
                        </span>
                      )}
                      {hasTools && (
                        <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-200 border border-slate-700">
                          tools: {(role.default_tools || []).length}
                        </span>
                      )}
                      {hasPerms && role.default_permissions && (
                        <>
                          <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-indigo-950/80 text-indigo-200 border border-indigo-800/60">
                            perms: W={role.default_permissions.allow_write ? "1" : "0"} S=
                            {role.default_permissions.allow_shell ? "1" : "0"} N=
                            {role.default_permissions.allow_network ? "1" : "0"}
                          </span>
                          {(role.default_permissions.allowed_commands || []).length > 0 && (
                            <span
                              title={`Allowed shell commands:\n${(role.default_permissions.allowed_commands || []).join("\n")}`}
                              className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-emerald-950/80 text-emerald-300 border border-emerald-800/60"
                            >
                              allow: {(role.default_permissions.allowed_commands || []).length}
                            </span>
                          )}
                          {(role.default_permissions.blocked_commands || []).length > 0 && (
                            <span
                              title={`Blocked shell commands:\n${(role.default_permissions.blocked_commands || []).join("\n")}`}
                              className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-rose-950/80 text-rose-300 border border-rose-800/60"
                            >
                              block: {(role.default_permissions.blocked_commands || []).length}
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  )}

                  {/* Assigned Subagent Clickable Chips */}
                  {assignedSubagents.length > 0 && (
                    <div className="flex items-center flex-wrap gap-1 pt-0.5">
                      <span className="text-[10px] text-slate-500 mr-0.5">
                        Subagents:
                      </span>
                      {assignedSubagents.map((sa) => (
                        <button
                          key={sa.id}
                          type="button"
                          onClick={() => onSelectSubagent(sa.id)}
                          className="px-1.5 py-0.5 rounded bg-cyan-950/70 hover:bg-cyan-900 border border-cyan-800/60 text-cyan-200 font-mono text-[10px] cursor-pointer"
                          title={`Inspect subagent '${sa.id}'`}
                        >
                          @{sa.id}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {isExpanded && (
                  <div className="px-3 pb-3 pt-2.5 border-t border-slate-800">
                    <RoleEditorForm
                      role={role}
                      blueprint={blueprint}
                      targetHarness={targetHarness}
                      harnessModels={harnessModels}
                      onUpdateBlueprint={onUpdateBlueprint}
                      onRenamedRoleId={(_, newId) => setExpandedRoleId(newId)}
                      onDeletedRole={() => setExpandedRoleId(null)}
                      onNotify={onNotify}
                    />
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
