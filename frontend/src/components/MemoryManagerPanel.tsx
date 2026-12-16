import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Database,
  Plus,
  Server,
  Sparkles,
  Trash2,
} from "lucide-react";
import type {
  AgentArchitecture,
  MCPServerSpec,
  MemoryFileFormat,
  MemoryFlowSpec,
  MemoryFlowTrigger,
  MemoryFlowType,
  MemoryKind,
  MemoryLifetime,
  MemoryStoreSpec,
  NativeMemoryScope,
} from "../types";
import {
  MEMORY_KG_MCP_PRESET,
  MEMORY_OBSIDIAN_REST_MCP_PRESET,
  MEMORY_OBSIDIAN_VAULT_MCP_PRESET,
  MEMORY_PRELOAD_MAX_SEED_BYTES,
  MEMORY_STORAGE_TYPE_OPTIONS,
  MEMORY_TEMPLATES,
  type MemoryStorageTypeId,
  type MemoryTemplatePreset,
  applyMemoryStorageType,
  cloneMcpServerSpec,
  cloneMemoryStoreSpec,
  createDefaultMemoryFlow,
  createDefaultMemoryStore,
  defaultResolvedMemoryPath,
  demoteSharedMemoryToPrivate,
  detectMemoryStorageType,
  embedLegacyMcpIntoMemoryStore,
  ensureMemoryMcpPresetInBlueprint,
  findMemoryGrantContradictions,
  findSharedMemoryPosition,
  findUnresolvedMemoryReferences,
  fixMemoryGrantContradictions,
  getAgentMemoryBinding,
  getAgentsBoundToMemory,
  getEffectiveMemoryMcpId,
  getMemoryStorageBadgeLabel,
  getUniqueMemoryId,
  removeMemoryFlow,
  removeSharedMemoryStore,
  renameSharedMemoryInBlueprint,
  setAgentMemoryAccess,
  syncAllAgentsMcpForServer,
  updateSharedMemoryStore,
  upsertMemoryFlow,
} from "../utils/memoryScope";
import { findIndependentMcpPositionNearAgent, getSafeMcpLayoutKey, type AgentKind } from "../utils/mcpScope";

export interface MemoryStoreFieldsEditorProps {
  store: MemoryStoreSpec;
  blueprint: AgentArchitecture;
  scope: "shared" | "private";
  ownerAgentKind?: AgentKind;
  ownerAgentId?: string;
  onChangeStore: (updater: (curr: MemoryStoreSpec) => MemoryStoreSpec) => void;
  onRenameStoreId: (oldId: string, rawNewId: string) => { newId: string; error?: string };
  onEnsureMemoryKgMcp?: () => void;
  onEnsureMemoryMcpPreset?: (preset: MCPServerSpec) => void;
  onEmbedLegacyMcp?: () => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const MemoryStoreFieldsEditor: React.FC<MemoryStoreFieldsEditorProps> = ({
  store,
  blueprint,
  scope,
  ownerAgentKind,
  ownerAgentId,
  onChangeStore,
  onRenameStoreId,
  onEnsureMemoryKgMcp,
  onEnsureMemoryMcpPreset,
  onEmbedLegacyMcp,
  onNotify,
}) => {
  const sharedMcps = blueprint.mcp_servers || [];

  const ownerEmbeddedMcps = useMemo(() => {
    if (scope !== "private" || !ownerAgentId) return [];
    if (ownerAgentKind === "orchestrator") {
      return blueprint.orchestrator.embedded_mcp_servers || [];
    }
    return (
      blueprint.subagents.find((s) => s.id === ownerAgentId)
        ?.embedded_mcp_servers || []
    );
  }, [blueprint, scope, ownerAgentKind, ownerAgentId]);

  const storageType = detectMemoryStorageType(store);
  const selectedStorageOpt = MEMORY_STORAGE_TYPE_OPTIONS.find(
    (opt) => opt.id === storageType
  );
  const [showAdvancedMcp, setShowAdvancedMcp] = useState(
    () => storageType === "mcp_custom"
  );

  useEffect(() => {
    if (storageType === "mcp_custom") {
      setShowAdvancedMcp(true);
    }
  }, [storageType]);

  const hasMemoryKg = sharedMcps.some((m) => m.id === MEMORY_KG_MCP_PRESET.id);
  const hasObsidianVault = sharedMcps.some(
    (m) => m.id === MEMORY_OBSIDIAN_VAULT_MCP_PRESET.id
  );
  const hasObsidianRest = sharedMcps.some(
    (m) => m.id === MEMORY_OBSIDIAN_REST_MCP_PRESET.id
  );
  const triggerEnsurePreset = (preset: MCPServerSpec) => {
    if (onEnsureMemoryMcpPreset) {
      onEnsureMemoryMcpPreset(preset);
    } else if (preset.id === MEMORY_KG_MCP_PRESET.id && onEnsureMemoryKgMcp) {
      onEnsureMemoryKgMcp();
    }
  };
  const currentMcpId = store.mcp_server_id?.trim() || "";
  const isSelectedMcpResolved =
    Boolean(store.mcp_server?.id?.trim()) ||
    (Boolean(currentMcpId) &&
      (sharedMcps.some((m) => m.id === currentMcpId) ||
        (scope === "private" &&
          ownerEmbeddedMcps.some((m) => m.id === currentMcpId))));
  const canEmbedFromTop =
    Boolean(!store.mcp_server && currentMcpId) &&
    sharedMcps.some((m) => m.id === currentMcpId) &&
    Boolean(onEmbedLegacyMcp);

  const updateInlineMcp = (
    updater: (currSrv: MCPServerSpec) => MCPServerSpec
  ) => {
    onChangeStore((m) => {
      const base: MCPServerSpec = m.mcp_server
        ? cloneMcpServerSpec(m.mcp_server)
        : {
            id: m.mcp_server_id?.trim() || `${m.id || "memory"}-mcp`,
            description: m.description || "",
            transport: "stdio",
            command: "npx",
            args: [],
            cwd: null,
            url: null,
            headers: {},
            env: {},
          };
      const nextSrv = updater(base);
      return {
        ...m,
        backend: "mcp",
        mcp_server: nextSrv,
        mcp_server_id: nextSrv.id,
      };
    });
  };

  const resolvedDefaultPath = defaultResolvedMemoryPath(
    { ...store, path: null },
    scope === "private" ? ownerAgentId : null
  );
  const effectivePath = defaultResolvedMemoryPath(
    store,
    scope === "private" ? ownerAgentId : null
  );

  const handleIdCommit = (rawValue: string, inputEl: HTMLInputElement) => {
    const trimmed = rawValue.trim();
    if (!trimmed || trimmed === store.id) {
      inputEl.value = store.id;
      return;
    }
    const res = onRenameStoreId(store.id, rawValue);
    if (res.error) {
      inputEl.value = store.id;
      onNotify?.(res.error, "err");
    }
  };

  return (
    <div className="space-y-2.5 text-[11px]">
      {/* ID & Name */}
      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="block text-[10px] text-slate-400 mb-0.5">
            Memory Store ID <span className="text-[9px] text-slate-500">(Enter/blur)</span>
          </label>
          <input
            key={`mem-id-${scope}-${ownerAgentId || "shared"}-${store.id}`}
            defaultValue={store.id}
            onBlur={(e) => handleIdCommit(e.target.value, e.currentTarget)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleIdCommit(e.currentTarget.value, e.currentTarget);
              }
            }}
            placeholder="e.g. project-knowledge"
            className="w-full bg-slate-950 border border-rose-700/60 rounded px-2 py-1 font-mono text-[11px] text-rose-200 focus:outline-none focus:border-rose-400"
          />
        </div>
        <div>
          <label className="block text-[10px] text-slate-400 mb-0.5">
            Display Name
          </label>
          <input
            value={store.name}
            onChange={(e) =>
              onChangeStore((m) => ({ ...m, name: e.target.value }))
            }
            placeholder="Project Knowledge Base"
            className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-rose-500"
          />
        </div>
      </div>

      {/* Description */}
      <div>
        <label className="block text-[10px] text-slate-400 mb-0.5">
          Description (Purpose &amp; Contents)
        </label>
        <input
          value={store.description || ""}
          onChange={(e) =>
            onChangeStore((m) => ({ ...m, description: e.target.value }))
          }
          placeholder="What facts, lessons, or state agents store here..."
          className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-rose-500"
        />
      </div>

      {/* Unified Storage / Memory Type, Kind & Lifetime */}
      <div className="space-y-2">
        <div>
          <label className="block text-[10px] text-slate-400 mb-0.5">
            Storage / Memory Type
          </label>
          <select
            value={storageType}
            onChange={(e) => {
              const nextType = e.target.value as MemoryStorageTypeId;
              onChangeStore((m) => applyMemoryStorageType(m, nextType));
            }}
            className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[11px] font-semibold text-rose-200 focus:outline-none focus:border-rose-500"
          >
            {MEMORY_STORAGE_TYPE_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>
          {selectedStorageOpt && (
            <div className="text-[9px] text-slate-400 mt-0.5 leading-snug">
              {selectedStorageOpt.shortDesc}
            </div>
          )}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Cognitive Kind
            </label>
            <select
              value={store.kind}
              onChange={(e) =>
                onChangeStore((m) => ({
                  ...m,
                  kind: e.target.value as MemoryKind,
                }))
              }
              className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
            >
              <option value="semantic">semantic</option>
              <option value="episodic">episodic</option>
              <option value="working">working</option>
              <option value="procedural">procedural</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Lifetime
            </label>
            <select
              value={store.lifetime}
              onChange={(e) =>
                onChangeStore((m) => ({
                  ...m,
                  lifetime: e.target.value as MemoryLifetime,
                }))
              }
              className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
            >
              <option value="persistent">persistent</option>
              <option value="session">session</option>
            </select>
          </div>
        </div>
      </div>

      {/* Conditional Backend-Specific Options */}
      {store.backend === "file" && (
        <div className="p-2 rounded-lg bg-slate-950/90 border border-rose-900/40 space-y-2">
          <div className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
            File-Backed Store Options
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div className="col-span-2">
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Relative File Path (Optional)
              </label>
              <input
                value={store.path || ""}
                onChange={(e) =>
                  onChangeStore((m) => ({
                    ...m,
                    path: e.target.value ? e.target.value : null,
                  }))
                }
                placeholder={resolvedDefaultPath || ".harness-eval/memory/store.md"}
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
              />
              {effectivePath && (
                <div className="text-[9px] font-mono text-slate-400 mt-0.5 truncate">
                  Resolved: <span className="text-rose-200">{effectivePath}</span>
                </div>
              )}
            </div>
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Format
              </label>
              <select
                value={store.format}
                onChange={(e) =>
                  onChangeStore((m) => ({
                    ...m,
                    format: e.target.value as MemoryFileFormat,
                  }))
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
              >
                <option value="markdown">markdown</option>
                <option value="json">json</option>
              </select>
            </div>
          </div>

          <label className="flex items-center gap-1.5 text-[10px] text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(store.track_in_git)}
              onChange={(e) =>
                onChangeStore((m) => ({ ...m, track_in_git: e.target.checked }))
              }
              className="accent-rose-500"
            />
            <span>
              Track in Git (if unchecked, non-<code>.harness-eval</code> files are
              excluded from benchmark diff scoring)
            </span>
          </label>

          {/* preload_in_context applies only to shared file stores (opencode.json["instructions"] / CLAUDE.md @imports);
              private stores remain agent-scoped and on-demand. */}
          {scope === "shared" ? (
            <div className="space-y-1.5">
              <div>
                <label className="block text-[10px] text-slate-400 mb-0.5">
                  Startup Context Preload
                </label>
                <select
                  value={
                    store.preload_in_context === true
                      ? "true"
                      : store.preload_in_context === false
                      ? "false"
                      : ""
                  }
                  onChange={(e) => {
                    const val = e.target.value;
                    onChangeStore((m) => ({
                      ...m,
                      preload_in_context:
                        val === "true" ? true : val === "false" ? false : null,
                    }));
                  }}
                  className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
                >
                  <option value="">
                    Auto (preload persistent Markdown only; JSON/working on-demand)
                  </option>
                  <option value="false">
                    Never preload (read on-demand via /recall)
                  </option>
                  <option value="true">
                    Always preload in startup instructions
                  </option>
                </select>
              </div>
              {store.preload_in_context === true &&
                (store.format === "json" ||
                  new TextEncoder().encode(store.seed_content || "").length >
                    MEMORY_PRELOAD_MAX_SEED_BYTES) && (
                  <div className="flex items-start gap-1.5 rounded border border-amber-600/60 bg-amber-950/50 px-2 py-1.5 text-[10px] text-amber-200">
                    <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                    <span>
                      Preloading JSON or large (&gt;64 KiB) files into OpenCode/Claude
                      Code startup instructions can overflow LLM context.
                    </span>
                  </div>
                )}
            </div>
          ) : (
            <div className="text-[9px] text-slate-500 italic">
              Private stores are scoped to the owning agent and are never
              preloaded into global startup instructions.
            </div>
          )}

          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Seed Content (Deployed if file does not exist)
            </label>
            <textarea
              rows={3}
              value={store.seed_content || ""}
              onChange={(e) =>
                onChangeStore((m) => ({ ...m, seed_content: e.target.value }))
              }
              placeholder={
                store.format === "json"
                  ? '{"notes": []}'
                  : "# Memory Store\n\nInitial seed guidance..."
              }
              className="w-full bg-slate-900 border border-slate-800 rounded p-2 font-mono text-[10px] text-emerald-200 leading-relaxed focus:outline-none focus:border-rose-500"
            />
          </div>
        </div>
      )}

      {store.backend === "native" && (
        <div className="p-2 rounded-lg bg-slate-950/90 border border-rose-900/40 space-y-2">
          <div className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
            Native Harness Memory Options
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Native Scope
              </label>
              <select
                value={store.native_scope || ""}
                onChange={(e) =>
                  onChangeStore((m) => ({
                    ...m,
                    native_scope: (e.target.value || null) as NativeMemoryScope | null,
                  }))
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
              >
                <option value="">unset (harness default)</option>
                <option value="project">project</option>
                <option value="user">user</option>
                <option value="local">local</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Auto Memory Enabled
              </label>
              <select
                value={
                  store.auto_memory_enabled === true
                    ? "true"
                    : store.auto_memory_enabled === false
                    ? "false"
                    : "unset"
                }
                onChange={(e) => {
                  const val = e.target.value;
                  onChangeStore((m) => ({
                    ...m,
                    auto_memory_enabled:
                      val === "true" ? true : val === "false" ? false : null,
                  }));
                }}
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
              >
                <option value="unset">unset</option>
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            </div>
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Optional Native File Path (e.g. <code>MEMORY.md</code>)
            </label>
            <input
              value={store.path || ""}
              onChange={(e) =>
                onChangeStore((m) => ({
                  ...m,
                  path: e.target.value ? e.target.value : null,
                }))
              }
              placeholder="MEMORY.md (optional)"
              className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
            />
          </div>
        </div>
      )}

      {store.backend === "mcp" && (
        <div className="p-2.5 rounded-lg bg-slate-950/90 border border-rose-900/40 space-y-2">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
              {store.mcp_server
                ? "Embedded MCP Memory Config"
                : "MCP-Backed Memory Config (Legacy External)"}
            </span>
            {store.mcp_server && (
              <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-rose-950/80 text-rose-200 border border-rose-700/50">
                inline: {store.mcp_server.id}
              </span>
            )}
          </div>

          {!store.mcp_server && (
            <div className="p-2 rounded bg-amber-950/40 border border-amber-700/50 space-y-1.5">
              <div className="flex items-center justify-between gap-2 flex-wrap text-[10px] text-amber-200">
                <span>
                  {currentMcpId
                    ? `Using legacy external MCP server '${currentMcpId}'.`
                    : "No inline MCP server configured."}
                </span>
                {canEmbedFromTop && (
                  <button
                    type="button"
                    onClick={onEmbedLegacyMcp}
                    className="px-2 py-0.5 rounded bg-rose-700 hover:bg-rose-600 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    Embed Inside This Store
                  </button>
                )}
              </div>
              {(!currentMcpId || !isSelectedMcpResolved) && (
                <div className="space-y-1">
                  <select
                    value={store.mcp_server_id || ""}
                    onChange={(e) =>
                      onChangeStore((m) => ({
                        ...m,
                        mcp_server_id: e.target.value || null,
                      }))
                    }
                    className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-purple-200"
                  >
                    <option value="">-- Select legacy MCP server --</option>
                    {sharedMcps.map((srv) => (
                      <option key={`shared-${srv.id}`} value={srv.id}>
                        {srv.id} ({srv.transport})
                      </option>
                    ))}
                  </select>
                  <div className="flex items-center gap-1 flex-wrap">
                    {!hasObsidianVault && onEnsureMemoryMcpPreset && (
                      <button
                        type="button"
                        onClick={() => triggerEnsurePreset(MEMORY_OBSIDIAN_VAULT_MCP_PRESET)}
                        className="px-1.5 py-0.5 rounded bg-purple-700 hover:bg-purple-600 text-white text-[9px] font-semibold cursor-pointer"
                      >
                        Link Obsidian Vault
                      </button>
                    )}
                    {!hasObsidianRest && onEnsureMemoryMcpPreset && (
                      <button
                        type="button"
                        onClick={() => triggerEnsurePreset(MEMORY_OBSIDIAN_REST_MCP_PRESET)}
                        className="px-1.5 py-0.5 rounded bg-indigo-700 hover:bg-indigo-600 text-white text-[9px] font-semibold cursor-pointer"
                      >
                        Link Obsidian REST
                      </button>
                    )}
                    {!hasMemoryKg && (onEnsureMemoryMcpPreset || onEnsureMemoryKgMcp) && (
                      <button
                        type="button"
                        onClick={() => triggerEnsurePreset(MEMORY_KG_MCP_PRESET)}
                        className="px-1.5 py-0.5 rounded bg-slate-700 hover:bg-slate-600 text-white text-[9px] font-semibold cursor-pointer"
                      >
                        Link memory-kg
                      </button>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Friendly Preset Settings */}
          {store.mcp_server && storageType === "mcp_obsidian_vault" && (
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Vault Path (<code>OBSIDIAN_VAULT_PATH</code> env, optional override)
              </label>
              <input
                value={store.mcp_server.env?.OBSIDIAN_VAULT_PATH || ""}
                onChange={(e) =>
                  updateInlineMcp((srv) => ({
                    ...srv,
                    env: { ...(srv.env || {}), OBSIDIAN_VAULT_PATH: e.target.value },
                  }))
                }
                placeholder="Leave blank to supply via host OBSIDIAN_VAULT_PATH env"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100 focus:outline-none focus:border-rose-500"
              />
            </div>
          )}

          {store.mcp_server && storageType === "mcp_obsidian_rest" && (
            <div className="grid grid-cols-3 gap-1.5">
              <div className="col-span-3">
                <label className="block text-[10px] text-slate-400 mb-0.5">
                  Obsidian REST API Key (<code>OBSIDIAN_API_KEY</code>)
                </label>
                <input
                  value={store.mcp_server.env?.OBSIDIAN_API_KEY || ""}
                  onChange={(e) =>
                    updateInlineMcp((srv) => ({
                      ...srv,
                      env: { ...(srv.env || {}), OBSIDIAN_API_KEY: e.target.value },
                    }))
                  }
                  placeholder="${OBSIDIAN_API_KEY} or leave blank"
                  className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                />
              </div>
              <div className="col-span-2">
                <label className="block text-[10px] text-slate-400 mb-0.5">
                  Host
                </label>
                <input
                  value={store.mcp_server.env?.OBSIDIAN_HOST || "127.0.0.1"}
                  onChange={(e) =>
                    updateInlineMcp((srv) => ({
                      ...srv,
                      env: { ...(srv.env || {}), OBSIDIAN_HOST: e.target.value },
                    }))
                  }
                  className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                />
              </div>
              <div>
                <label className="block text-[10px] text-slate-400 mb-0.5">
                  Port
                </label>
                <input
                  value={store.mcp_server.env?.OBSIDIAN_PORT || "27124"}
                  onChange={(e) =>
                    updateInlineMcp((srv) => ({
                      ...srv,
                      env: { ...(srv.env || {}), OBSIDIAN_PORT: e.target.value },
                    }))
                  }
                  className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                />
              </div>
            </div>
          )}

          {store.mcp_server && storageType === "mcp_sqlite" && (
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                SQLite Database Path (<code>--db-path</code>)
              </label>
              <input
                value={(() => {
                  const args = store.mcp_server?.args || [];
                  const idx = args.indexOf("--db-path");
                  return idx >= 0 && idx + 1 < args.length
                    ? args[idx + 1]
                    : ".harness-eval/memory.db";
                })()}
                onChange={(e) => {
                  const val = e.target.value || ".harness-eval/memory.db";
                  updateInlineMcp((srv) => ({
                    ...srv,
                    args: ["mcp-server-sqlite", "--db-path", val],
                  }));
                }}
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100 focus:outline-none focus:border-rose-500"
              />
            </div>
          )}

          {store.mcp_server && storageType === "mcp_mem0" && (
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Mem0 API Key (<code>MEM0_API_KEY</code>)
              </label>
              <input
                value={store.mcp_server.env?.MEM0_API_KEY || ""}
                onChange={(e) =>
                  updateInlineMcp((srv) => ({
                    ...srv,
                    env: { ...(srv.env || {}), MEM0_API_KEY: e.target.value },
                  }))
                }
                placeholder="${MEM0_API_KEY}"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100 focus:outline-none focus:border-rose-500"
              />
            </div>
          )}

          {(storageType === "mcp_obsidian_vault" ||
            storageType === "mcp_obsidian_rest" ||
            storageType === "mcp_custom" ||
            Boolean(store.mcp_write_scope)) && (
            <div>
              <label className="block text-[10px] text-slate-400 mb-0.5">
                Write Folder Scope (<code>mcp_write_scope</code>, optional)
              </label>
              <input
                value={store.mcp_write_scope || ""}
                onChange={(e) =>
                  onChangeStore((m) => ({
                    ...m,
                    mcp_write_scope: e.target.value ? e.target.value : null,
                  }))
                }
                placeholder="AgentMemory/MyProject"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-emerald-200 focus:outline-none focus:border-rose-500"
              />
              <div className="text-[9px] text-slate-400 mt-0.5 leading-snug">
                Allows full-vault reads while fail-closed blocking writes, edits, moves, and pathless active-file writes outside this subfolder.
              </div>
            </div>
          )}

          {store.mcp_server && (
            <div className="pt-1 border-t border-slate-800/80">
              <button
                type="button"
                onClick={() => setShowAdvancedMcp((v) => !v)}
                className="text-[10px] text-slate-400 hover:text-rose-200 inline-flex items-center gap-1 cursor-pointer"
              >
                {showAdvancedMcp ? (
                  <ChevronDown className="w-3 h-3" />
                ) : (
                  <ChevronRight className="w-3 h-3" />
                )}
                <Server className="w-2.5 h-2.5" />
                <span>Inline MCP Server Definition ({store.mcp_server.id})</span>
              </button>
              {showAdvancedMcp && (
                <div className="mt-2 space-y-1.5 pl-1 border-l border-rose-800/50">
                  <div className="grid grid-cols-2 gap-1.5">
                    <div>
                      <label className="block text-[9px] text-slate-400 mb-0.5">
                        Compiled MCP ID
                      </label>
                      <input
                        value={store.mcp_server.id}
                        onChange={(e) =>
                          updateInlineMcp((srv) => ({
                            ...srv,
                            id: e.target.value,
                          }))
                        }
                        className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-rose-200"
                      />
                    </div>
                    <div>
                      <label className="block text-[9px] text-slate-400 mb-0.5">
                        Transport
                      </label>
                      <select
                        value={store.mcp_server.transport}
                        onChange={(e) =>
                          updateInlineMcp((srv) => ({
                            ...srv,
                            transport: e.target.value as MCPServerSpec["transport"],
                          }))
                        }
                        className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
                      >
                        <option value="stdio">stdio</option>
                        <option value="sse">sse</option>
                        <option value="http">http</option>
                      </select>
                    </div>
                  </div>
                  {store.mcp_server.transport === "stdio" ? (
                    <div className="grid grid-cols-3 gap-1.5">
                      <div>
                        <label className="block text-[9px] text-slate-400 mb-0.5">
                          Command
                        </label>
                        <input
                          value={store.mcp_server.command || ""}
                          onChange={(e) =>
                            updateInlineMcp((srv) => ({
                              ...srv,
                              command: e.target.value || null,
                            }))
                          }
                          placeholder="npx"
                          className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                        />
                      </div>
                      <div className="col-span-2">
                        <label className="block text-[9px] text-slate-400 mb-0.5">
                          Args (space-separated)
                        </label>
                        <input
                          value={(store.mcp_server.args || []).join(" ")}
                          onChange={(e) =>
                            updateInlineMcp((srv) => ({
                              ...srv,
                              args: e.target.value
                                .split(/\s+/)
                                .map((s) => s.trim())
                                .filter(Boolean),
                            }))
                          }
                          className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                        />
                      </div>
                    </div>
                  ) : (
                    <div>
                      <label className="block text-[9px] text-slate-400 mb-0.5">
                        Remote URL
                      </label>
                      <input
                        value={store.mcp_server.url || ""}
                        onChange={(e) =>
                          updateInlineMcp((srv) => ({
                            ...srv,
                            url: e.target.value || null,
                          }))
                        }
                        placeholder="https://..."
                        className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-100"
                      />
                    </div>
                  )}
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Environment Variables (<code>KEY=VALUE</code> per line)
                    </label>
                    <textarea
                      rows={2}
                      value={Object.entries(store.mcp_server.env || {})
                        .map(([k, v]) => `${k}=${v}`)
                        .join("\n")}
                      onChange={(e) => {
                        const envObj: Record<string, string> = {};
                        for (const line of e.target.value.split("\n")) {
                          const eq = line.indexOf("=");
                          if (eq > 0) {
                            const k = line.slice(0, eq).trim();
                            if (k) envObj[k] = line.slice(eq + 1);
                          }
                        }
                        updateInlineMcp((srv) => ({ ...srv, env: envObj }));
                      }}
                      className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-slate-200"
                    />
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Retention & Lifecycle */}
      <div className="p-2 rounded-lg bg-slate-950/90 border border-slate-800 space-y-2">
        <div className="text-[10px] font-bold uppercase tracking-wider text-slate-300">
          Retention &amp; Lifecycle Flags
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Max Entries (1–10000)
            </label>
            <input
              type="number"
              min={1}
              max={10000}
              value={store.max_entries ?? ""}
              onChange={(e) => {
                const raw = e.target.value.trim();
                const parsed = raw ? Math.max(1, Math.min(10000, Number(raw))) : null;
                onChangeStore((m) => ({
                  ...m,
                  max_entries: Number.isFinite(parsed) ? parsed : null,
                }));
              }}
              placeholder="Unlimited"
              className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px]"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Retention Policy
            </label>
            <input
              value={store.retention_policy || ""}
              onChange={(e) =>
                onChangeStore((m) => ({
                  ...m,
                  retention_policy: e.target.value.trim() ? e.target.value : null,
                }))
              }
              placeholder="e.g. lru, fifo, summarize"
              className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px]"
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1.5 text-[10px] text-slate-300">
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(store.flush_on_compact)}
              onChange={(e) =>
                onChangeStore((m) => ({ ...m, flush_on_compact: e.target.checked }))
              }
              className="accent-rose-500"
            />
            <span>Flush on Compact (PreCompact)</span>
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(store.flush_on_stop)}
              onChange={(e) =>
                onChangeStore((m) => ({ ...m, flush_on_stop: e.target.checked }))
              }
              className="accent-rose-500"
            />
            <span>Flush on Stop</span>
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(store.auto_generate_skills)}
              onChange={(e) =>
                onChangeStore((m) => ({
                  ...m,
                  auto_generate_skills: e.target.checked,
                }))
              }
              className="accent-rose-500"
            />
            <span>Auto-Generate /remember &amp; /recall</span>
          </label>
        </div>
      </div>
    </div>
  );
};

interface MemoryFlowsEditorBlockProps {
  blueprint: AgentArchitecture;
  filterStoreId?: string;
  selectedMemoryFlowId?: string | null;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

const MemoryFlowsEditorBlock: React.FC<MemoryFlowsEditorBlockProps> = ({
  blueprint,
  filterStoreId,
  selectedMemoryFlowId,
  onUpdateBlueprint,
  onNotify,
}) => {
  const sharedStores = blueprint.memory_stores || [];
  const allAgents = [
    blueprint.orchestrator,
    ...(blueprint.subagents || []),
  ];
  const flows = (blueprint.memory_flows || []).filter((f) =>
    filterStoreId
      ? f.source_memory_id === filterStoreId ||
        f.target_memory_id === filterStoreId
      : true
  );

  const handleAddFlow = () => {
    if (sharedStores.length < 2) return;
    const defaultSource =
      filterStoreId ||
      sharedStores.find((s) => s.lifetime === "session")?.id ||
      sharedStores[0].id;
    const defaultTarget =
      sharedStores.find(
        (s) => s.id !== defaultSource && s.lifetime === "persistent"
      )?.id || sharedStores.find((s) => s.id !== defaultSource)?.id;
    if (!defaultSource || !defaultTarget) return;
    const flow = createDefaultMemoryFlow(blueprint, defaultSource, defaultTarget);
    onUpdateBlueprint(upsertMemoryFlow(blueprint, flow));
    onNotify?.(`Added Memory Flow '${flow.source_memory_id} -> ${flow.target_memory_id}'`);
  };

  const updateFlow = (
    flowId: string,
    patch: Partial<MemoryFlowSpec>
  ) => {
    const existing = (blueprint.memory_flows || []).find((f) => f.id === flowId);
    if (!existing) return;
    const next = { ...existing, ...patch };
    if (next.source_memory_id === next.target_memory_id) {
      onNotify?.("Memory flow source and target must be different stores.", "err");
      return;
    }
    onUpdateBlueprint(upsertMemoryFlow(blueprint, next));
  };

  return (
    <div className="p-2.5 rounded-xl bg-slate-950 border border-amber-700/40 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-amber-300 flex items-center gap-1">
          <ArrowRight className="w-3 h-3" />
          {filterStoreId ? "Memory Flows (Memory → Memory)" : "Memory-to-Memory Flows"}
        </span>
        {sharedStores.length >= 2 && (
          <button
            type="button"
            onClick={handleAddFlow}
            className="px-2 py-0.5 rounded bg-amber-700/80 hover:bg-amber-600 text-white text-[10px] font-semibold inline-flex items-center gap-1 cursor-pointer"
          >
            <Plus className="w-2.5 h-2.5" />
            Add Flow
          </button>
        )}
      </div>

      {flows.length === 0 ? (
        <div className="text-[10px] text-slate-400 leading-snug">
          {sharedStores.length < 2
            ? "Add at least two shared Memory Stores to connect promotion, summarization, sync, or archival flows."
            : "No flows connected yet. Click '+ Add Flow' or drag one Memory Store handle to another on the canvas."}
        </div>
      ) : (
        <div className="space-y-2">
          {flows.map((flow) => {
            const isHighlighted = selectedMemoryFlowId === flow.id;
            return (
              <div
                key={flow.id}
                className={`p-2 rounded-lg bg-slate-900/90 border space-y-1.5 ${
                  isHighlighted
                    ? "border-amber-400 ring-1 ring-amber-400/50"
                    : "border-slate-800"
                }`}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span className="font-mono text-[10px] font-semibold text-amber-200 truncate">
                    {flow.id}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      onUpdateBlueprint(removeMemoryFlow(blueprint, flow.id));
                      onNotify?.(`Removed Memory Flow '${flow.id}'`);
                    }}
                    className="p-0.5 text-slate-500 hover:text-rose-400 cursor-pointer shrink-0"
                    title={`Delete Memory Flow '${flow.id}'`}
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-1.5">
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Source Store
                    </label>
                    <select
                      value={flow.source_memory_id}
                      onChange={(e) =>
                        updateFlow(flow.id, { source_memory_id: e.target.value })
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-1 font-mono text-[10px] text-slate-200"
                    >
                      {sharedStores.map((s) => (
                        <option
                          key={s.id}
                          value={s.id}
                          disabled={s.id === flow.target_memory_id}
                        >
                          {s.id}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Target Store
                    </label>
                    <select
                      value={flow.target_memory_id}
                      onChange={(e) =>
                        updateFlow(flow.id, { target_memory_id: e.target.value })
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-1 font-mono text-[10px] text-slate-200"
                    >
                      {sharedStores.map((s) => (
                        <option
                          key={s.id}
                          value={s.id}
                          disabled={s.id === flow.source_memory_id}
                        >
                          {s.id}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-1.5">
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Flow Type
                    </label>
                    <select
                      value={flow.flow_type}
                      onChange={(e) =>
                        updateFlow(flow.id, {
                          flow_type: e.target.value as MemoryFlowType,
                        })
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-1 font-mono text-[10px] text-amber-200"
                    >
                      <option value="promote">promote</option>
                      <option value="summarize">summarize</option>
                      <option value="sync">sync</option>
                      <option value="archive">archive</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Trigger
                    </label>
                    <select
                      value={flow.trigger}
                      onChange={(e) =>
                        updateFlow(flow.id, {
                          trigger: e.target.value as MemoryFlowTrigger,
                        })
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-1 font-mono text-[10px] text-slate-200"
                    >
                      <option value="on_stop_or_compact">on_stop_or_compact</option>
                      <option value="on_stop">on_stop</option>
                      <option value="on_compact">on_compact</option>
                      <option value="on_demand">on_demand</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[9px] text-slate-400 mb-0.5">
                      Executor Agent
                    </label>
                    <select
                      value={flow.executor_agent_id || ""}
                      onChange={(e) =>
                        updateFlow(flow.id, {
                          executor_agent_id: e.target.value || null,
                        })
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-1 font-mono text-[10px] text-cyan-200"
                    >
                      <option value="">Any Bound</option>
                      {allAgents.map((ag) => (
                        <option key={ag.id} value={ag.id}>
                          {ag.id}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <label className="flex items-center gap-1.5 text-[10px] text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(flow.require_target_write_on_stop)}
                    onChange={(e) =>
                      updateFlow(flow.id, {
                        require_target_write_on_stop: e.target.checked,
                      })
                    }
                    className="rounded border-slate-700 bg-slate-950 text-rose-500"
                  />
                  <span>Require target store write before Stop (hard runtime gate)</span>
                </label>

                <input
                  value={flow.instructions || ""}
                  onChange={(e) =>
                    updateFlow(flow.id, { instructions: e.target.value })
                  }
                  placeholder="Optional promotion / summarization guidance for the executor agent..."
                  className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px] text-slate-200 focus:outline-none focus:border-amber-500"
                />
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

export interface MemoryStoreEditorCardProps {
  store: MemoryStoreSpec;
  blueprint: AgentArchitecture;
  isExpanded?: boolean;
  alwaysExpanded?: boolean;
  selectedMemoryFlowId?: string | null;
  onToggleExpand?: () => void;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onRenamedMemoryId?: (oldId: string, newId: string) => void;
  onDeletedMemory?: (memoryId: string) => void;
  onDemotedToPrivate?: (
    agentKind: AgentKind,
    agentId: string,
    privateId: string
  ) => void;
  onSelectAgent?: (agentKind: AgentKind, agentId: string) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const MemoryStoreEditorCard: React.FC<MemoryStoreEditorCardProps> = ({
  store,
  blueprint,
  isExpanded = false,
  alwaysExpanded = false,
  selectedMemoryFlowId = null,
  onToggleExpand,
  onUpdateBlueprint,
  onRenamedMemoryId,
  onDeletedMemory,
  onDemotedToPrivate,
  onSelectAgent,
  onNotify,
}) => {
  const allAgents: Array<{ kind: AgentKind; id: string; name: string }> = useMemo(
    () => [
      {
        kind: "orchestrator",
        id: blueprint.orchestrator.id,
        name: blueprint.orchestrator.name,
      },
      ...(blueprint.subagents || []).map((sa) => ({
        kind: "subagent" as const,
        id: sa.id,
        name: sa.name,
      })),
    ],
    [blueprint.orchestrator.id, blueprint.orchestrator.name, blueprint.subagents]
  );

  const [demoteAgentId, setDemoteAgentId] = useState<string>(
    () => allAgents[0]?.id || blueprint.orchestrator.id
  );

  useEffect(() => {
    if (!allAgents.some((a) => a.id === demoteAgentId)) {
      setDemoteAgentId(allAgents[0]?.id || blueprint.orchestrator.id);
    }
  }, [allAgents, demoteAgentId, blueprint.orchestrator.id]);

  const boundAgents = useMemo(
    () => getAgentsBoundToMemory(blueprint, store.id),
    [blueprint, store.id]
  );

  const updateSharedStore = (
    updater: (curr: MemoryStoreSpec) => MemoryStoreSpec
  ) => {
    onUpdateBlueprint(updateSharedMemoryStore(blueprint, store.id, updater));
  };

  const handleRenameSharedId = (oldId: string, rawNewId: string) => {
    const res = renameSharedMemoryInBlueprint(blueprint, oldId, rawNewId);
    if (!res.error && res.newId !== oldId) {
      onUpdateBlueprint(res.blueprint);
      onRenamedMemoryId?.(oldId, res.newId);
      onNotify?.(`Renamed memory store '${oldId}' -> '${res.newId}'`);
    }
    return { newId: res.newId, error: res.error };
  };

  const handleEnsureMcpPreset = (preset: MCPServerSpec) => {
    const res = ensureMemoryMcpPresetInBlueprint(blueprint, preset);
    const updatedBp = updateSharedMemoryStore(
      res.blueprint,
      store.id,
      (m) => ({ ...m, mcp_server_id: preset.id })
    );
    onUpdateBlueprint(updatedBp);
    onNotify?.(
      res.added
        ? `Added '${preset.id}' MCP server and linked it to '${store.id}'`
        : `Linked '${store.id}' to '${preset.id}' MCP server`
    );
  };

  const handleDelete = () => {
    onUpdateBlueprint(removeSharedMemoryStore(blueprint, store.id));
    onDeletedMemory?.(store.id);
    onNotify?.(`Deleted shared memory store '${store.id}'`);
  };

  const handleDemote = () => {
    const target =
      allAgents.find((a) => a.id === demoteAgentId) || allAgents[0];
    if (!target) return;
    const res = demoteSharedMemoryToPrivate(
      blueprint,
      store.id,
      target.kind,
      target.id
    );
    if (!res) return;
    onUpdateBlueprint(res.blueprint);
    onDemotedToPrivate?.(target.kind, target.id, res.privateId);
    onNotify?.(
      res.collided
        ? `Demoted '${store.id}' to private memory '${res.privateId}' on '${target.id}' (disambiguated on collision)`
        : `Demoted shared memory '${store.id}' into private memory on '${target.id}'`
    );
  };

  const resolvedPath = defaultResolvedMemoryPath(store, null);
  const showBody = alwaysExpanded || isExpanded;

  return (
    <div
      className={`rounded-xl border transition-colors ${
        showBody
          ? "bg-slate-900 border-rose-500/70"
          : "bg-slate-950 border-slate-800 hover:border-rose-800/70"
      }`}
    >
      {!alwaysExpanded && (
        <div className="p-3 space-y-2">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="font-semibold text-xs text-white truncate">
                  {store.name || store.id}
                </span>
                <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-rose-950/90 text-rose-200 border border-rose-700/60">
                  {store.id}
                </span>
                <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-slate-800 text-rose-300 border border-slate-700">
                  {getMemoryStorageBadgeLabel(store)}
                </span>
                <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900 text-slate-300 border border-slate-700">
                  {store.kind}
                </span>
                <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900 text-slate-400 border border-slate-800">
                  {store.lifetime}
                </span>
              </div>
              {store.description?.trim() && (
                <div className="text-[11px] text-slate-300 mt-1 leading-relaxed">
                  {store.description}
                </div>
              )}
              <div className="flex items-center flex-wrap gap-1.5 mt-1.5 text-[10px]">
                {resolvedPath && (
                  <span className="font-mono text-slate-400 bg-slate-900/90 px-1.5 py-0.5 rounded border border-slate-800 truncate max-w-full">
                    {resolvedPath}
                  </span>
                )}
                {store.backend === "mcp" && !store.mcp_server && getEffectiveMemoryMcpId(store) && (
                  <span className="font-mono text-purple-200 bg-purple-950/70 px-1.5 py-0.5 rounded border border-purple-700/50">
                    legacy mcp: {getEffectiveMemoryMcpId(store)}
                  </span>
                )}
                {store.backend === "mcp" && store.mcp_write_scope && (
                  <span className="font-mono text-emerald-200 bg-emerald-950/60 px-1.5 py-0.5 rounded border border-emerald-700/50">
                    writes: {store.mcp_write_scope}/
                  </span>
                )}
                <span
                  className={`px-1.5 py-0.5 rounded border ${
                    boundAgents.length >= 2
                      ? "bg-rose-950/80 text-rose-200 border-rose-600/60"
                      : boundAgents.length === 1
                      ? "bg-cyan-950/70 text-cyan-200 border-cyan-700/60"
                      : "bg-slate-800 text-slate-400 border-slate-700"
                  }`}
                >
                  {boundAgents.length >= 2
                    ? `Shared · ${boundAgents.length} agents`
                    : boundAgents.length === 1
                    ? `1 agent (${boundAgents[0].access === "read" ? "R" : "RW"})`
                    : "Unassigned"}
                </span>
              </div>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                onClick={onToggleExpand}
                className="px-2 py-1 rounded bg-slate-800 hover:bg-rose-900/70 text-slate-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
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
                onClick={handleDelete}
                className="p-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                title={`Delete shared memory store '${store.id}'`}
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      {showBody && (
        <div
          className={`space-y-3 ${
            alwaysExpanded ? "p-3" : "px-3 pb-3 pt-2.5 border-t border-slate-800"
          }`}
        >
          <MemoryStoreFieldsEditor
            store={store}
            blueprint={blueprint}
            scope="shared"
            onChangeStore={updateSharedStore}
            onRenameStoreId={handleRenameSharedId}
            onEnsureMemoryMcpPreset={handleEnsureMcpPreset}
            onEmbedLegacyMcp={() => {
              const nextBp = embedLegacyMcpIntoMemoryStore(blueprint, store.id);
              onUpdateBlueprint(nextBp);
              onNotify?.(`Embedded MCP server inline inside '${store.id}'`);
            }}
            onNotify={onNotify}
          />

          {/* Per-Agent Access Matrix (None | R | RW) */}
          <div className="p-2.5 rounded-xl bg-slate-950 border border-rose-800/50 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
                Per-Agent Access Matrix (None | R | RW)
              </span>
              <span className="text-[10px] text-slate-500">
                Least-privilege read/write guard
              </span>
            </div>
            <div className="space-y-1.5">
              {allAgents.map((ag) => {
                const binding = getAgentMemoryBinding(
                  blueprint,
                  ag.kind,
                  ag.id,
                  store.id
                );
                const currentMode = binding ? binding.access : "none";
                return (
                  <div
                    key={`${ag.kind}-${ag.id}`}
                    className="rounded-lg bg-slate-900/90 border border-slate-800 px-2 py-1.5 space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onSelectAgent?.(ag.kind, ag.id)}
                        className="text-left min-w-0 flex items-center gap-1.5 cursor-pointer hover:underline"
                        title={`Inspect ${ag.id}`}
                      >
                        <span
                          className={`font-mono text-[10px] font-semibold truncate ${
                            ag.kind === "orchestrator"
                              ? "text-indigo-300"
                              : "text-cyan-300"
                          }`}
                        >
                          {ag.id}
                        </span>
                        <span className="text-[10px] text-slate-500 truncate">
                          ({ag.name})
                        </span>
                      </button>

                      <div
                        className="inline-flex rounded-md bg-slate-950 border border-slate-800 p-0.5 text-[10px] shrink-0"
                        role="group"
                        aria-label={`Memory access for ${ag.id}`}
                      >
                        {(
                          [
                            { id: "none", label: "None" },
                            { id: "read", label: "R" },
                            { id: "read_write", label: "RW" },
                          ] as const
                        ).map((opt) => {
                          const active = currentMode === opt.id;
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() =>
                                onUpdateBlueprint(
                                  setAgentMemoryAccess(
                                    blueprint,
                                    ag.kind,
                                    ag.id,
                                    store.id,
                                    opt.id
                                  )
                                )
                              }
                              className={`px-2 py-0.5 rounded font-semibold cursor-pointer transition-colors ${
                                active
                                  ? opt.id === "none"
                                    ? "bg-slate-700 text-white"
                                    : opt.id === "read"
                                    ? "bg-amber-600/80 text-white"
                                    : "bg-rose-600 text-white"
                                  : "text-slate-400 hover:text-slate-200"
                              }`}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    {binding && (
                      <input
                        value={binding.instructions || ""}
                        onChange={(e) =>
                          onUpdateBlueprint(
                            setAgentMemoryAccess(
                              blueprint,
                              ag.kind,
                              ag.id,
                              store.id,
                              binding.access,
                              e.target.value
                            )
                          )
                        }
                        placeholder={`Optional instructions for ${ag.id} when using '${store.id}'...`}
                        className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
                      />
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Memory Flows (Memory -> Memory) */}
          <MemoryFlowsEditorBlock
            blueprint={blueprint}
            filterStoreId={store.id}
            selectedMemoryFlowId={selectedMemoryFlowId}
            onUpdateBlueprint={onUpdateBlueprint}
            onNotify={onNotify}
          />

          {/* Demote to Agent Private & Delete */}
          <div className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-300">
              Scope Conversion (Demote to Private)
            </div>
            <div className="flex items-center gap-1.5">
              <select
                value={demoteAgentId}
                onChange={(e) => setDemoteAgentId(e.target.value)}
                className="flex-1 bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-cyan-200"
              >
                {allAgents.map((ag) => (
                  <option key={ag.id} value={ag.id}>
                    {ag.id} ({ag.kind})
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={handleDemote}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-rose-950/90 border border-slate-700 hover:border-rose-500/70 text-rose-200 text-[10px] font-semibold cursor-pointer inline-flex items-center gap-1 shrink-0"
                title="Move this shared memory store inside a single agent as private memory"
              >
                <ArrowDownLeft className="w-3 h-3" />
                Demote to Agent Private
              </button>
            </div>
          </div>

          <div className="flex justify-end pt-1">
            <button
              type="button"
              onClick={handleDelete}
              className="px-2.5 py-1 rounded bg-rose-950/70 hover:bg-rose-900/80 border border-rose-700/60 text-rose-200 text-[10px] font-semibold inline-flex items-center gap-1 cursor-pointer"
            >
              <Trash2 className="w-3 h-3" />
              Delete Memory Store
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

interface MemoryManagerPanelProps {
  blueprint: AgentArchitecture;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onSelectAgent: (agentKind: AgentKind, agentId: string) => void;
  onFocusMemoryNode?: (memoryId: string) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const MemoryManagerPanel: React.FC<MemoryManagerPanelProps> = ({
  blueprint,
  onUpdateBlueprint,
  onSelectAgent,
  onFocusMemoryNode,
  onNotify,
}) => {
  const [expandedStoreId, setExpandedStoreId] = useState<string | null>(null);
  const memoryStores = blueprint.memory_stores || [];
  const unresolved = useMemo(
    () => findUnresolvedMemoryReferences(blueprint),
    [blueprint]
  );
  const grantContradictions = useMemo(
    () => findMemoryGrantContradictions(blueprint),
    [blueprint]
  );

  useEffect(() => {
    if (
      expandedStoreId &&
      !memoryStores.some((m) => m.id === expandedStoreId)
    ) {
      setExpandedStoreId(null);
    }
  }, [expandedStoreId, memoryStores]);

  const handleAddBlankStore = () => {
    const newId = getUniqueMemoryId(
      blueprint,
      `memory-store-${memoryStores.length + 1}`
    );
    const newStore = createDefaultMemoryStore(newId, {
      name: `Memory Store ${memoryStores.length + 1}`,
      description: "Shared memory store accessible by authorized agents",
      backend: "file",
      kind: "semantic",
      lifetime: "persistent",
      format: "markdown",
      seed_content: `# ${newId}\n\nStore shared notes and findings here.\n`,
    });
    const pos = findSharedMemoryPosition(blueprint);
    onUpdateBlueprint({
      ...blueprint,
      memory_stores: [...memoryStores, newStore],
      visual_layout: {
        nodes: {
          ...(blueprint.visual_layout?.nodes || {}),
          [`memory:${newId}`]: pos,
        },
      },
    });
    setExpandedStoreId(newId);
    onNotify?.(`Created shared memory store '${newId}'`);
  };

  const handleAddTemplate = (preset: MemoryTemplatePreset) => {
    const newId = getUniqueMemoryId(blueprint, preset.spec.id);
    const created = cloneMemoryStoreSpec(preset.spec, newId);
    const pos = findSharedMemoryPosition(blueprint);
    const nextBp: AgentArchitecture = {
      ...blueprint,
      memory_stores: [...(blueprint.memory_stores || []), created],
      visual_layout: {
        nodes: {
          ...(blueprint.visual_layout?.nodes || {}),
          [`memory:${newId}`]: pos,
        },
      },
    };
    onUpdateBlueprint(nextBp);
    setExpandedStoreId(newId);
    onNotify?.(`Added self-contained '${newId}' store from ${preset.label} template`);
  };

  const handleCreateMissingStore = (missingId: string) => {
    const newStore = createDefaultMemoryStore(missingId, {
      name: missingId
        .split(/[-_]+/)
        .filter(Boolean)
        .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
        .join(" "),
      description: `Shared memory store scaffolded for '${missingId}'`,
      backend: "file",
      kind: "semantic",
      lifetime: "persistent",
      format: "markdown",
    });
    const pos = findSharedMemoryPosition(blueprint);
    onUpdateBlueprint({
      ...blueprint,
      memory_stores: [...memoryStores, newStore],
      visual_layout: {
        nodes: {
          ...(blueprint.visual_layout?.nodes || {}),
          [`memory:${missingId}`]: pos,
        },
      },
    });
    setExpandedStoreId(missingId);
    onNotify?.(`Created missing shared memory store '${missingId}'`);
  };

  const handleRemoveStaleBindings = (missingId: string) => {
    let nextBp = blueprint;
    nextBp = setAgentMemoryAccess(
      nextBp,
      "orchestrator",
      nextBp.orchestrator.id,
      missingId,
      "none"
    );
    for (const sa of nextBp.subagents || []) {
      nextBp = setAgentMemoryAccess(nextBp, "subagent", sa.id, missingId, "none");
    }
    onUpdateBlueprint(nextBp);
    onNotify?.(`Removed stale bindings referencing '${missingId}'`);
  };

  const handleQuickAddMcpPreset = (
    preset: MCPServerSpec,
    targetMcpId?: string
  ) => {
    const res = ensureMemoryMcpPresetInBlueprint(blueprint, preset);
    let nextBp = res.blueprint;
    const linkTargets = new Set(
      unresolved.missingMcpServers
        .filter((m) => m.isEmptyId || m.mcpServerId === (targetMcpId || preset.id))
        .flatMap((m) => m.referencingStores.map((r) => `${r.scope}:${r.ownerAgentId || ""}:${r.storeId}`))
    );
    nextBp = {
      ...nextBp,
      memory_stores: (nextBp.memory_stores || []).map((s) =>
        linkTargets.has(`shared::${s.id}`) || (!s.mcp_server_id && s.backend === "mcp")
          ? { ...s, mcp_server_id: preset.id }
          : s
      ),
      orchestrator: {
        ...nextBp.orchestrator,
        private_memory: (nextBp.orchestrator.private_memory || []).map((pm) =>
          linkTargets.has(`private:${nextBp.orchestrator.id}:${pm.id}`) ||
          (!pm.mcp_server_id && pm.backend === "mcp")
            ? { ...pm, mcp_server_id: preset.id }
            : pm
        ),
      },
      subagents: nextBp.subagents.map((sa) => ({
        ...sa,
        private_memory: (sa.private_memory || []).map((pm) =>
          linkTargets.has(`private:${sa.id}:${pm.id}`) ||
          (!pm.mcp_server_id && pm.backend === "mcp")
            ? { ...pm, mcp_server_id: preset.id }
            : pm
        ),
      })),
    };
    nextBp = syncAllAgentsMcpForServer(nextBp, preset.id);
    onUpdateBlueprint(nextBp);
    onNotify?.(`Added '${preset.id}' MCP server to blueprint and linked MCP memory store(s)`);
  };

  const handleCreateCustomMissingMcp = (mcpId: string) => {
    const cleanId = mcpId.trim();
    if (!cleanId) return;
    const existing = blueprint.mcp_servers || [];
    if (existing.some((m) => m.id === cleanId)) return;
    const stub: MCPServerSpec = {
      id: cleanId,
      description: `Memory MCP server (${cleanId})`,
      transport: "stdio",
      command: "npx",
      args: ["-y", "@modelcontextprotocol/server-memory"],
      cwd: null,
      url: null,
      headers: {},
      env: {},
    };
    const nextBp: AgentArchitecture = {
      ...blueprint,
      mcp_servers: [...existing, stub],
    };
    const layoutKey = getSafeMcpLayoutKey(nextBp, cleanId);
    const pos = findIndependentMcpPositionNearAgent(nextBp, blueprint.orchestrator.id);
    onUpdateBlueprint(
      syncAllAgentsMcpForServer(
        {
          ...nextBp,
          visual_layout: {
            nodes: {
              ...(nextBp.visual_layout?.nodes || {}),
              [layoutKey]: pos,
            },
          },
        },
        cleanId
      )
    );
    onNotify?.(`Created Independent MCP server '${cleanId}'`);
  };

  const compactionPct =
    blueprint.orchestrator.budgets?.context_compaction_threshold_pct ?? 80;

  return (
    <div className="flex-1 flex flex-col p-4 overflow-y-auto space-y-4 text-xs">
      {/* Header */}
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="font-bold text-white text-sm flex items-center gap-1.5">
            <Database className="w-4 h-4 text-rose-400" />
            Blueprint Memory Stores ({memoryStores.length})
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            Configure shared persistent/session memory stores, least-privilege{" "}
            <code className="text-rose-300">R / RW</code> access, compaction flush,
            and auto-generated <code className="text-rose-300">/remember</code>{" "}
            &amp; <code className="text-rose-300">/recall</code> skills.
          </div>
        </div>
        <button
          type="button"
          onClick={handleAddBlankStore}
          className="px-2.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-[11px] font-semibold cursor-pointer inline-flex items-center gap-1 shrink-0"
        >
          <Plus className="w-3.5 h-3.5" />
          New Store
        </button>
      </div>

      {/* Global Memory Skills & Compaction Threshold Controls */}
      <div className="p-3 rounded-xl bg-slate-950 border border-rose-800/50 space-y-2.5">
        <div className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
          Global Memory &amp; Context Compaction Settings
        </div>
        <label className="flex items-center justify-between gap-3 cursor-pointer text-[11px] text-slate-200">
          <span>
            Auto-generate <code>/remember</code> &amp; <code>/recall</code>{" "}
            skills for agents with memory bindings
          </span>
          <input
            type="checkbox"
            checked={Boolean(blueprint.auto_generate_memory_skills)}
            onChange={(e) =>
              onUpdateBlueprint({
                ...blueprint,
                auto_generate_memory_skills: e.target.checked,
              })
            }
            className="accent-rose-500"
          />
        </label>
        <div className="flex items-center justify-between gap-3 pt-1 border-t border-slate-800/80">
          <div className="min-w-0">
            <div className="text-[11px] text-slate-200">
              Context Compaction Threshold (%)
            </div>
            <div className="text-[10px] text-slate-400">
              Triggers <code>PreCompact</code> &amp; <code>flush_on_compact</code>{" "}
              memory saves (20–99%)
            </div>
          </div>
          <input
            type="number"
            min={20}
            max={99}
            value={compactionPct}
            onChange={(e) => {
              const raw = Number(e.target.value);
              const clamped = Number.isFinite(raw)
                ? Math.max(20, Math.min(99, Math.round(raw)))
                : 80;
              onUpdateBlueprint({
                ...blueprint,
                orchestrator: {
                  ...blueprint.orchestrator,
                  budgets: {
                    ...blueprint.orchestrator.budgets,
                    context_compaction_threshold_pct: clamped,
                  },
                },
              });
            }}
            className="w-20 bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px] text-rose-200 text-right focus:outline-none focus:border-rose-500"
          />
        </div>
      </div>

      {/* Memory Grant Contradiction Warning Banner */}
      {grantContradictions.length > 0 && (
        <div className="p-2.5 rounded-xl bg-amber-950/50 border border-amber-600/60 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              Memory Grant vs. Wording Contradiction ({grantContradictions.length})
            </div>
            <button
              type="button"
              onClick={() => {
                onUpdateBlueprint(fixMemoryGrantContradictions(blueprint));
                onNotify?.("Reconciled read_write memory binding & role wording.");
              }}
              className="px-2 py-0.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-semibold cursor-pointer shrink-0"
            >
              Fix Wording
            </button>
          </div>
          <ul className="space-y-1 text-[10px] text-amber-100/90 list-disc list-inside">
            {grantContradictions.map((c, idx) => (
              <li key={`${c.kind}-${c.agentId}-${c.storeId || idx}`}>{c.message}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Unresolved Reference Quick-Fix Banner */}
      {(unresolved.missingStores.length > 0 ||
        unresolved.missingMcpServers.length > 0 ||
        unresolved.invalidFlows.length > 0) && (
        <div className="p-2.5 rounded-xl bg-amber-950/50 border border-amber-600/60 space-y-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            Unresolved Memory References Detected
          </div>

          {unresolved.missingStores.map((item) => (
            <div
              key={`missing-store-${item.memoryId}`}
              className="flex items-center justify-between gap-2 bg-slate-950/85 border border-amber-800/50 rounded-lg px-2.5 py-1.5"
            >
              <div className="min-w-0">
                <div className="font-mono text-[11px] text-amber-200 truncate">
                  Missing Store: {item.memoryId}
                </div>
                <div className="text-[10px] text-slate-400 truncate">
                  Referenced by:{" "}
                  {item.referencingAgents.map((a) => `@${a.id}`).join(", ")}
                </div>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => handleCreateMissingStore(item.memoryId)}
                  className="px-2 py-0.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-semibold cursor-pointer"
                >
                  Create Missing Store
                </button>
                <button
                  type="button"
                  onClick={() => handleRemoveStaleBindings(item.memoryId)}
                  className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[10px] cursor-pointer"
                >
                  Remove Stale Binding
                </button>
              </div>
            </div>
          ))}

          {unresolved.missingMcpServers.map((item) => (
            <div
              key={`missing-mcp-${item.mcpServerId || "empty"}`}
              className="flex items-center justify-between gap-2 bg-slate-950/85 border border-amber-800/50 rounded-lg px-2.5 py-1.5"
            >
              <div className="min-w-0">
                <div className="font-mono text-[11px] text-amber-200 truncate">
                  {item.isEmptyId
                    ? "MCP memory store missing mcp_server_id"
                    : `Missing MCP Server: ${item.mcpServerId}`}
                </div>
                <div className="text-[10px] text-slate-400 truncate">
                  Used by:{" "}
                  {item.referencingStores
                    .map((s) =>
                      s.scope === "private"
                        ? `${s.ownerAgentId}:${s.storeId}`
                        : s.storeId
                    )
                    .join(", ")}
                </div>
              </div>
              <div className="flex items-center gap-1 shrink-0 flex-wrap">
                {!item.isEmptyId &&
                  item.mcpServerId !== "memory-kg" &&
                  item.mcpServerId !== "memory-obsidian-vault" &&
                  item.mcpServerId !== "memory-obsidian-rest" && (
                    <button
                      type="button"
                      onClick={() => handleCreateCustomMissingMcp(item.mcpServerId)}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-purple-200 text-[10px] cursor-pointer"
                    >
                      Create {item.mcpServerId}
                    </button>
                  )}
                {(item.isEmptyId || item.mcpServerId === "memory-obsidian-vault") && (
                  <button
                    type="button"
                    onClick={() =>
                      handleQuickAddMcpPreset(
                        MEMORY_OBSIDIAN_VAULT_MCP_PRESET,
                        item.mcpServerId
                      )
                    }
                    className="px-2 py-0.5 rounded bg-purple-600 hover:bg-purple-500 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    + Add memory-obsidian-vault
                  </button>
                )}
                {(item.isEmptyId || item.mcpServerId === "memory-obsidian-rest") && (
                  <button
                    type="button"
                    onClick={() =>
                      handleQuickAddMcpPreset(
                        MEMORY_OBSIDIAN_REST_MCP_PRESET,
                        item.mcpServerId
                      )
                    }
                    className="px-2 py-0.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    + Add memory-obsidian-rest
                  </button>
                )}
                {(item.isEmptyId || item.mcpServerId === "memory-kg") && (
                  <button
                    type="button"
                    onClick={() =>
                      handleQuickAddMcpPreset(MEMORY_KG_MCP_PRESET, item.mcpServerId)
                    }
                    className="px-2 py-0.5 rounded bg-purple-700 hover:bg-purple-600 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    + Add memory-kg MCP
                  </button>
                )}
              </div>
            </div>
          ))}

          {unresolved.invalidFlows.map((item) => (
            <div
              key={`bad-flow-${item.flowId}`}
              className="flex items-center justify-between gap-2 bg-slate-950/85 border border-amber-800/50 rounded-lg px-2.5 py-1.5"
            >
              <div className="min-w-0 font-mono text-[11px] text-amber-200 truncate">
                Broken Flow `{item.flowId}` ({item.issue}: {item.storeId})
              </div>
              <button
                type="button"
                onClick={() => {
                  onUpdateBlueprint(removeMemoryFlow(blueprint, item.flowId));
                  onNotify?.(`Removed broken memory flow '${item.flowId}'`);
                }}
                className="px-2 py-0.5 rounded bg-amber-700 hover:bg-amber-600 text-white text-[10px] font-semibold cursor-pointer shrink-0"
              >
                Remove Flow
              </button>
            </div>
          ))}
        </div>
      )}

      {/* 5 One-Click Presets */}
      <div className="p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
        <div className="text-[10px] font-bold uppercase tracking-wider text-rose-300 flex items-center gap-1">
          <Sparkles className="w-3 h-3" />
          One-Click Memory Presets
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          {MEMORY_TEMPLATES.map((preset) => (
            <button
              key={preset.templateId}
              type="button"
              onClick={() => handleAddTemplate(preset)}
              className="text-left p-2 rounded-lg bg-slate-900 hover:bg-rose-950/60 border border-slate-800 hover:border-rose-500/60 transition-colors cursor-pointer space-y-0.5"
            >
              <div className="font-semibold text-[11px] text-rose-200 flex items-center justify-between gap-1">
                <span>+ {preset.label}</span>
                <span className="font-mono text-[9px] text-slate-400">
                  {getMemoryStorageBadgeLabel(preset.spec)}
                </span>
              </div>
              <div className="text-[10px] text-slate-400 leading-snug">
                {preset.shortDesc}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Memory-to-Memory Flows */}
      {(memoryStores.length >= 2 || (blueprint.memory_flows || []).length > 0) && (
        <MemoryFlowsEditorBlock
          blueprint={blueprint}
          onUpdateBlueprint={onUpdateBlueprint}
          onNotify={onNotify}
        />
      )}

      {/* Shared Memory Store Cards */}
      {memoryStores.length === 0 ? (
        <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-slate-400 text-[11px] leading-relaxed">
          No shared Blueprint Memory Stores defined yet. Click one of the{" "}
          <strong className="text-rose-300">One-Click Presets</strong> above or{" "}
          <strong className="text-rose-300">+ New Store</strong> to add a shared
          memory node on the canvas.
        </div>
      ) : (
        <div className="space-y-2.5">
          {memoryStores.map((store) => (
            <MemoryStoreEditorCard
              key={store.id}
              store={store}
              blueprint={blueprint}
              isExpanded={expandedStoreId === store.id}
              onToggleExpand={() =>
                setExpandedStoreId((curr) =>
                  curr === store.id ? null : store.id
                )
              }
              onUpdateBlueprint={onUpdateBlueprint}
              onRenamedMemoryId={(_, newId) => setExpandedStoreId(newId)}
              onDeletedMemory={() => setExpandedStoreId(null)}
              onSelectAgent={(kind, id) => onSelectAgent(kind, id)}
              onNotify={onNotify}
            />
          ))}

          {unresolved.invalidFlows.map((item) => (
            <div
              key={`bad-flow-${item.flowId}`}
              className="flex items-center justify-between gap-2 bg-slate-950/85 border border-amber-800/50 rounded-lg px-2.5 py-1.5"
            >
              <div className="min-w-0 font-mono text-[11px] text-amber-200 truncate">
                Broken Flow `{item.flowId}` ({item.issue}: {item.storeId})
              </div>
              <button
                type="button"
                onClick={() => {
                  onUpdateBlueprint(removeMemoryFlow(blueprint, item.flowId));
                  onNotify?.(`Removed broken memory flow '${item.flowId}'`);
                }}
                className="px-2 py-0.5 rounded bg-amber-700 hover:bg-amber-600 text-white text-[10px] font-semibold cursor-pointer shrink-0"
              >
                Remove Flow
              </button>
            </div>
          ))}
        </div>
      )}

      {memoryStores.length > 0 && onFocusMemoryNode && (
        <div className="text-[10px] text-slate-500 text-center">
          Tip: Click any{" "}
          <button
            type="button"
            onClick={() => onFocusMemoryNode(memoryStores[0].id)}
            className="text-rose-300 hover:underline cursor-pointer"
          >
            Rose Memory Store node
          </button>{" "}
          on the canvas or drag edges from agents to grant Read/Write access.
        </div>
      )}
    </div>
  );
};
