import React from "react";
import { Trash2 } from "lucide-react";
import type {
  AgentArchitecture,
  HarnessModelsConfig,
  HarnessType,
  RoleSpec,
} from "../types";
import { canonicalModelHarness } from "../types";
import {
  AVAILABLE_AGENT_TOOLS,
  createDefaultPermissions,
  deleteRoleInBlueprint,
  renameRoleIdInBlueprint,
} from "../utils/roles";
import { ShellCommandsPolicyEditor } from "./ShellCommandsPolicyEditor";

interface Props {
  role: RoleSpec;
  blueprint: AgentArchitecture;
  targetHarness: HarnessType;
  harnessModels: HarnessModelsConfig | null;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onRenamedRoleId?: (oldId: string, newId: string) => void;
  onDeletedRole?: (roleId: string) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const RoleEditorForm: React.FC<Props> = ({
  role,
  blueprint,
  targetHarness,
  harnessModels,
  onUpdateBlueprint,
  onRenamedRoleId,
  onDeletedRole,
  onNotify,
}) => {
  const updateRole = (updater: (curr: RoleSpec) => RoleSpec) => {
    onUpdateBlueprint({
      ...blueprint,
      roles: (blueprint.roles || []).map((r) =>
        r.id === role.id ? updater(r) : r
      ),
    });
  };

  const handleRenameCommit = (rawValue: string, inputEl: HTMLInputElement) => {
    const trimmed = rawValue.trim();
    if (trimmed === role.id) return;
    const res = renameRoleIdInBlueprint(blueprint, role.id, rawValue);
    if (res.error) {
      inputEl.value = role.id;
      onNotify?.(res.error, "err");
      return;
    }
    if (res.newId !== role.id) {
      onUpdateBlueprint(res.blueprint);
      onRenamedRoleId?.(role.id, res.newId);
      onNotify?.(`Renamed Role '${role.id}' -> '${res.newId}'`);
    }
  };

  const handleDelete = () => {
    const updated = deleteRoleInBlueprint(blueprint, role.id);
    onUpdateBlueprint(updated);
    onDeletedRole?.(role.id);
    onNotify?.(`Deleted Role '${role.id}'`);
  };

  const hasModelDefault =
    role.default_model !== null &&
    role.default_model !== undefined &&
    role.default_model.trim() !== "";
  const hasToolsDefault =
    role.default_tools !== null && role.default_tools !== undefined;
  const hasPermsDefault =
    role.default_permissions !== null && role.default_permissions !== undefined;

  return (
    <div className="space-y-2.5 text-[11px]">
      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="block text-[10px] text-slate-400 mb-0.5">
            Role ID / Slug{" "}
            <span className="text-[9px] text-slate-500">(Enter or blur)</span>
          </label>
          <input
            key={`role-id-${role.id}`}
            defaultValue={role.id}
            onBlur={(e) => handleRenameCommit(e.target.value, e.currentTarget)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleRenameCommit(e.currentTarget.value, e.currentTarget);
              }
            }}
            placeholder="e.g. security-auditor"
            className="w-full bg-slate-950 border border-teal-700/60 rounded px-2 py-1 font-mono text-[11px] text-teal-200 focus:outline-none focus:border-teal-400"
          />
        </div>
        <div>
          <label className="block text-[10px] text-slate-400 mb-0.5">
            Role Name
          </label>
          <input
            value={role.name}
            onChange={(e) =>
              updateRole((r) => ({ ...r, name: e.target.value }))
            }
            placeholder="Security Auditor"
            className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-teal-500"
          />
        </div>
      </div>

      <div>
        <label className="block text-[10px] text-slate-400 mb-0.5">
          Routing Description{" "}
          <span className="text-[9px] text-slate-500">
            (Compiled into roster, frontmatter &amp; canvas card)
          </span>
        </label>
        <input
          value={role.description || ""}
          onChange={(e) =>
            updateRole((r) => ({ ...r, description: e.target.value }))
          }
          placeholder="Short summary used by the orchestrator to route tasks"
          className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-teal-500"
        />
      </div>

      <div>
        <label className="block text-[10px] text-slate-400 mb-0.5">
          Role Instructions{" "}
          <span className="text-[9px] text-slate-500">
            (Compiled into ## Role Definition)
          </span>
        </label>
        <textarea
          rows={3}
          value={role.instructions || ""}
          onChange={(e) =>
            updateRole((r) => ({ ...r, instructions: e.target.value }))
          }
          placeholder="Shared responsibilities, checklists, and invariants for subagents with this role..."
          className="w-full bg-slate-950 border border-slate-800 rounded p-2 font-mono text-[10px] text-slate-200 leading-relaxed focus:outline-none focus:border-teal-500"
        />
      </div>

      {/* Optional Archetype Defaults */}
      <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 space-y-2">
        <div className="text-[10px] font-bold uppercase tracking-wider text-teal-300">
          Optional Archetype Defaults
        </div>

        {/* Default Model */}
        <div className="space-y-1">
          <label className="flex items-center gap-1.5 cursor-pointer text-[10px] text-slate-300">
            <input
              type="checkbox"
              checked={hasModelDefault}
              onChange={(e) =>
                updateRole((r) => ({
                  ...r,
                  default_model: e.target.checked ? "coding" : null,
                }))
              }
              className="accent-teal-500"
            />
            <span>Default Model Tier / Native Model</span>
          </label>
          {hasModelDefault && (
            <select
              value={role.default_model || "coding"}
              onChange={(e) =>
                updateRole((r) => ({ ...r, default_model: e.target.value }))
              }
              className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-cyan-300"
            >
              <optgroup label="Abstract Tiers">
                {(["reasoning", "coding", "fast", "default"] as const).map(
                  (tier) => (
                    <option key={tier} value={tier}>
                      {tier} →{" "}
                      {harnessModels?.tier_map?.[canonicalModelHarness(targetHarness)]?.[tier] || tier}
                    </option>
                  )
                )}
              </optgroup>
              <optgroup label="Native Models">
                {(harnessModels?.native_models?.[canonicalModelHarness(targetHarness)] || []).map(
                  (m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  )
                )}
              </optgroup>
            </select>
          )}
        </div>

        {/* Default Tools */}
        <div className="space-y-1">
          <label className="flex items-center gap-1.5 cursor-pointer text-[10px] text-slate-300">
            <input
              type="checkbox"
              checked={hasToolsDefault}
              onChange={(e) =>
                updateRole((r) => ({
                  ...r,
                  default_tools: e.target.checked
                    ? ["read", "write", "edit", "grep", "glob", "bash"]
                    : null,
                }))
              }
              className="accent-teal-500"
            />
            <span>Default Allowed Tools</span>
          </label>
          {hasToolsDefault && (
            <div className="flex flex-wrap gap-1">
              {AVAILABLE_AGENT_TOOLS.map((t) => {
                const curr = role.default_tools || [];
                const active = curr.includes(t);
                return (
                  <button
                    key={t}
                    type="button"
                    onClick={() =>
                      updateRole((r) => ({
                        ...r,
                        default_tools: active
                          ? curr.filter((x) => x !== t)
                          : [...curr, t],
                      }))
                    }
                    className={`px-1.5 py-0.5 rounded border font-mono text-[9px] cursor-pointer ${
                      active
                        ? "bg-teal-950/80 border-teal-500 text-teal-200 font-semibold"
                        : "bg-slate-900 border-slate-800 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    {t}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Default Permissions */}
        <div className="space-y-1">
          <label className="flex items-center gap-1.5 cursor-pointer text-[10px] text-slate-300">
            <input
              type="checkbox"
              checked={hasPermsDefault}
              onChange={(e) =>
                updateRole((r) => ({
                  ...r,
                  default_permissions: e.target.checked
                    ? createDefaultPermissions()
                    : null,
                }))
              }
              className="accent-teal-500"
            />
            <span>Default Permissions</span>
          </label>
          {hasPermsDefault && role.default_permissions && (
            <>
              <div className="flex items-center flex-wrap gap-3 pl-4 text-[10px] text-slate-300">
                <label className="flex items-center gap-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={role.default_permissions.allow_write}
                    onChange={(e) =>
                      updateRole((r) => ({
                        ...r,
                        default_permissions: {
                          ...(r.default_permissions || createDefaultPermissions()),
                          allow_write: e.target.checked,
                        },
                      }))
                    }
                    className="accent-teal-500"
                  />
                  <span>Allow Write</span>
                </label>
                <label className="flex items-center gap-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={role.default_permissions.allow_shell}
                    onChange={(e) =>
                      updateRole((r) => ({
                        ...r,
                        default_permissions: {
                          ...(r.default_permissions || createDefaultPermissions()),
                          allow_shell: e.target.checked,
                        },
                      }))
                    }
                    className="accent-teal-500"
                  />
                  <span>Allow Shell</span>
                </label>
                <label className="flex items-center gap-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={role.default_permissions.allow_network}
                    onChange={(e) =>
                      updateRole((r) => ({
                        ...r,
                        default_permissions: {
                          ...(r.default_permissions || createDefaultPermissions()),
                          allow_network: e.target.checked,
                        },
                      }))
                    }
                    className="accent-teal-500"
                  />
                  <span>Allow Network</span>
                </label>
              </div>
              <div className="pl-4 pt-1">
                <ShellCommandsPolicyEditor
                  key={`role-shell-policy-${role.id}`}
                  allowedCommands={role.default_permissions.allowed_commands || []}
                  blockedCommands={role.default_permissions.blocked_commands || []}
                  allowShell={role.default_permissions.allow_shell}
                  accent="teal"
                  compact
                  onChange={({ allowed_commands, blocked_commands }) =>
                    updateRole((r) => ({
                      ...r,
                      default_permissions: {
                        ...(r.default_permissions || createDefaultPermissions()),
                        allowed_commands,
                        blocked_commands,
                      },
                    }))
                  }
                />
              </div>
            </>
          )}
        </div>
      </div>

      <div className="flex justify-end pt-1">
        <button
          type="button"
          onClick={handleDelete}
          className="px-2 py-1 rounded bg-rose-950/70 hover:bg-rose-900/80 border border-rose-700/60 text-rose-200 text-[10px] font-semibold inline-flex items-center gap-1 cursor-pointer"
        >
          <Trash2 className="w-3 h-3" />
          Delete Role
        </button>
      </div>
    </div>
  );
};
