import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Database,
  ExternalLink,
  Plus,
  Trash2,
} from "lucide-react";
import type {
  AgentArchitecture,
  MCPServerSpec,
  MemoryStoreSpec,
  NativeMemoryScope,
} from "../types";
import {
  createDefaultMemoryStore,
  defaultResolvedMemoryPath,
  findSharedMemoryPosition,
  getAgentMemoryBinding,
  getAgentPrivateMemories,
  getEffectiveMemoryMcpId,
  getMemoryStorageBadgeLabel,
  getUniqueMemoryId,
  promotePrivateMemoryToShared,
  removePrivateMemoryFromAgent,
  renamePrivateMemoryOnAgent,
  setAgentMemoryAccess,
  upsertPrivateMemoryOnAgent,
} from "../utils/memoryScope";
import type { AgentKind } from "../utils/mcpScope";
import { MemoryStoreFieldsEditor } from "./MemoryManagerPanel";

interface Props {
  blueprint: AgentArchitecture;
  agentKind: AgentKind;
  agentId: string;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onFocusMemoryNode: (memoryId: string) => void;
  onOpenMemoryTab?: () => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const AgentMemoryConfigPanel: React.FC<Props> = ({
  blueprint,
  agentKind,
  agentId,
  onUpdateBlueprint,
  onFocusMemoryNode,
  onOpenMemoryTab,
  onNotify,
}) => {
  const [panelOpen, setPanelOpen] = useState<boolean>(true);
  const [expandedPrivateId, setExpandedPrivateId] = useState<string | null>(null);
  const prevAgentRef = useRef<string>(`${agentKind}:${agentId}`);

  const agentSpec = useMemo(() => {
    if (agentKind === "orchestrator") return blueprint.orchestrator;
    return blueprint.subagents.find((s) => s.id === agentId) || null;
  }, [blueprint, agentKind, agentId]);

  const sharedStores = blueprint.memory_stores || [];
  const privateMemories = useMemo(
    () => getAgentPrivateMemories(blueprint, agentKind, agentId),
    [blueprint, agentKind, agentId]
  );

  const privateIds = useMemo(
    () => new Set(privateMemories.map((pm) => pm.id)),
    [privateMemories]
  );
  const sharedIds = useMemo(
    () => new Set(sharedStores.map((m) => m.id)),
    [sharedStores]
  );

  const agentBindings = agentSpec?.memory_access || [];
  const unresolvedMemoryIds = useMemo(
    () =>
      agentBindings
        .map((b) => b.memory_id)
        .filter((id) => !sharedIds.has(id) && !privateIds.has(id)),
    [agentBindings, sharedIds, privateIds]
  );

  const activeSharedBindingsCount = useMemo(
    () =>
      agentBindings.filter(
        (b) => sharedIds.has(b.memory_id) && !privateIds.has(b.memory_id)
      ).length,
    [agentBindings, sharedIds, privateIds]
  );

  useEffect(() => {
    const nextKey = `${agentKind}:${agentId}`;
    if (prevAgentRef.current !== nextKey) {
      prevAgentRef.current = nextKey;
      setExpandedPrivateId(null);
    }
  }, [agentKind, agentId]);

  useEffect(() => {
    if (expandedPrivateId && !privateIds.has(expandedPrivateId)) {
      setExpandedPrivateId(null);
    }
  }, [expandedPrivateId, privateIds]);

  const nativeScope = agentSpec?.native_memory_scope || "";

  const handleNativeScopeChange = (rawVal: string) => {
    const nextScope = (rawVal || null) as NativeMemoryScope | null;
    if (agentKind === "orchestrator") {
      onUpdateBlueprint({
        ...blueprint,
        orchestrator: {
          ...blueprint.orchestrator,
          native_memory_scope: nextScope,
        },
      });
    } else {
      onUpdateBlueprint({
        ...blueprint,
        subagents: blueprint.subagents.map((sa) =>
          sa.id === agentId ? { ...sa, native_memory_scope: nextScope } : sa
        ),
      });
    }
  };

  const handleCreateMissingSharedStore = (missingId: string) => {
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
    const pos = findSharedMemoryPosition(blueprint, agentId);
    onUpdateBlueprint({
      ...blueprint,
      memory_stores: [...sharedStores, newStore],
      visual_layout: {
        nodes: {
          ...(blueprint.visual_layout?.nodes || {}),
          [`memory:${missingId}`]: pos,
        },
      },
    });
    onNotify?.(`Created shared memory store '${missingId}' on canvas`);
  };

  const handleAddPrivateMemory = () => {
    const newId = getUniqueMemoryId(
      privateIds,
      `${agentId}-notes`
    );
    const newStore = createDefaultMemoryStore(newId, {
      name: `${agentId} Notes`,
      description: `Private memory store scoped exclusively to ${agentId}`,
      backend: "file",
      kind: "working",
      lifetime: "session",
      format: "markdown",
      seed_content: `# ${agentId} Private Notes\n\n`,
    });
    onUpdateBlueprint(
      upsertPrivateMemoryOnAgent(blueprint, agentKind, agentId, newStore)
    );
    setPanelOpen(true);
    setExpandedPrivateId(newId);
    onNotify?.(`Added private memory '${newId}' inside '${agentId}'`);
  };

  const handlePromotePrivate = (memoryId: string) => {
    const res = promotePrivateMemoryToShared(
      blueprint,
      agentKind,
      agentId,
      memoryId
    );
    if (!res) return;
    onUpdateBlueprint(res.blueprint);
    if (expandedPrivateId === memoryId) {
      setExpandedPrivateId(null);
    }
    onNotify?.(
      res.collided
        ? `Promoted '${memoryId}' to shared canvas store '${res.promotedId}' (disambiguated on collision)`
        : `Promoted private memory '${res.promotedId}' to shared canvas store`
    );
  };

  const handleDeletePrivate = (memoryId: string) => {
    onUpdateBlueprint(
      removePrivateMemoryFromAgent(blueprint, agentKind, agentId, memoryId)
    );
    if (expandedPrivateId === memoryId) {
      setExpandedPrivateId(null);
    }
    onNotify?.(`Deleted private memory '${memoryId}' from '${agentId}'`);
  };

  const handleEmbedLegacyMcpForPrivate = (storeId: string) => {
    const target = privateMemories.find((pm) => pm.id === storeId);
    const legacyId = target?.mcp_server_id?.trim();
    if (!target || target.mcp_server || !legacyId) return;
    const matchSrv = (blueprint.mcp_servers || []).find((m) => m.id === legacyId);
    if (!matchSrv) return;
    onUpdateBlueprint(
      upsertPrivateMemoryOnAgent(blueprint, agentKind, agentId, {
        ...target,
        mcp_server: {
          ...matchSrv,
          args: [...(matchSrv.args || [])],
          env: { ...(matchSrv.env || {}) },
          headers: { ...(matchSrv.headers || {}) },
        },
        mcp_server_id: matchSrv.id,
      })
    );
    onNotify?.(`Embedded '${matchSrv.id}' inline inside private store '${storeId}'`);
  };

  return (
    <div className="p-2.5 rounded-xl bg-slate-950 border border-rose-700/60 space-y-2.5">
      {/* Collapsible Header */}
      <div className="flex items-center justify-between gap-1.5 flex-wrap">
        <button
          type="button"
          onClick={() => setPanelOpen((v) => !v)}
          className="text-[10px] font-bold uppercase tracking-wider text-rose-300 flex items-center gap-1 cursor-pointer hover:text-rose-200"
        >
          {panelOpen ? (
            <ChevronDown className="w-3.5 h-3.5" />
          ) : (
            <ChevronRight className="w-3.5 h-3.5" />
          )}
          <Database className="w-3 h-3" />
          <span>Memory Config</span>
          <span className="font-mono text-[9px] px-1.5 py-0.2 rounded bg-rose-950/90 text-rose-200 border border-rose-700/60">
            {activeSharedBindingsCount} shared · {privateMemories.length} private
            {nativeScope ? ` · ${nativeScope}` : ""}
          </span>
        </button>

        {onOpenMemoryTab && (
          <button
            type="button"
            onClick={onOpenMemoryTab}
            className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-rose-200 text-[10px] font-semibold cursor-pointer inline-flex items-center gap-1"
            title="Open Blueprint Memory Stores panel"
          >
            <ExternalLink className="w-2.5 h-2.5" />
            Manage All
          </button>
        )}
      </div>

      {panelOpen && (
        <div className="space-y-3 pt-1">
          {/* Native Memory Scope Selector */}
          <div>
            <label className="block text-[10px] text-slate-400 mb-0.5">
              Native Harness Memory Scope
            </label>
            <select
              value={nativeScope}
              onChange={(e) => handleNativeScopeChange(e.target.value)}
              className="w-full bg-slate-900 border border-slate-800 rounded-lg px-2 py-1.5 text-[11px] text-rose-200 focus:outline-none focus:border-rose-500"
            >
              <option value="">None (Disabled / Unset)</option>
              <option value="project">project (Workspace-shared native memory)</option>
              <option value="user">user (User-level cross-project native memory)</option>
              <option value="local">local (Gitignored local machine memory)</option>
            </select>
          </div>

          {/* Unresolved memory_id Quick-Fix Banner */}
          {unresolvedMemoryIds.length > 0 && (
            <div className="p-2 rounded-lg bg-amber-950/50 border border-amber-600/60 space-y-1.5">
              <div className="flex items-center gap-1.5 text-[10px] font-semibold text-amber-300">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                Unresolved memory reference{unresolvedMemoryIds.length > 1 ? "s" : ""}:
              </div>
              {unresolvedMemoryIds.map((uid) => (
                <div
                  key={uid}
                  className="flex items-center justify-between gap-2 bg-slate-950/80 border border-amber-800/50 rounded px-2 py-1"
                >
                  <span className="font-mono text-[11px] text-amber-200 truncate">
                    {uid}
                  </span>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() => handleCreateMissingSharedStore(uid)}
                      className="px-2 py-0.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-semibold cursor-pointer"
                    >
                      Create Missing Store
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateBlueprint(
                          setAgentMemoryAccess(
                            blueprint,
                            agentKind,
                            agentId,
                            uid,
                            "none"
                          )
                        )
                      }
                      className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[10px] cursor-pointer"
                    >
                      Remove Stale Binding
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Shared Blueprint Memory Stores */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
                Shared Blueprint Memory Stores ({activeSharedBindingsCount}/
                {sharedStores.length})
              </span>
            </div>

            {sharedStores.length === 0 ? (
              <div className="text-[10px] text-slate-400">
                No shared memory stores in this blueprint yet. Add one from the{" "}
                <strong>Memory</strong> tab or left sidebar.
              </div>
            ) : (
              <div className="space-y-1.5">
                {sharedStores.map((store) => {
                  const shadowedByPrivate = privateIds.has(store.id);
                  const binding = shadowedByPrivate
                    ? null
                    : getAgentMemoryBinding(blueprint, agentKind, agentId, store.id);
                  const currentAccess = binding ? binding.access : "none";

                  return (
                    <div
                      key={store.id}
                      className={`rounded-lg border px-2 py-1.5 space-y-1.5 transition-colors ${
                        binding
                          ? "bg-slate-900/90 border-rose-600/50"
                          : "bg-slate-900/50 border-slate-800"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-mono text-[11px] font-semibold text-rose-200 truncate">
                              {store.id}
                            </span>
                            <span className="text-[9px] px-1 py-0.2 rounded bg-slate-800 text-slate-300 border border-slate-700">
                              {getMemoryStorageBadgeLabel(store)}
                            </span>
                            <span className="text-[9px] font-mono text-slate-400">
                              {store.kind} · {store.lifetime}
                              {store.backend === "mcp" && store.mcp_write_scope
                                ? ` · writes: ${store.mcp_write_scope}/`
                                : ""}
                            </span>
                          </div>
                          {shadowedByPrivate && (
                            <div className="text-[9px] text-amber-300">
                              Shadowed by private memory with same ID
                            </div>
                          )}
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => onFocusMemoryNode(store.id)}
                            className="p-1 text-slate-400 hover:text-rose-300 cursor-pointer"
                            title={`Jump to Memory node '${store.id}' on canvas`}
                          >
                            <Crosshair className="w-3 h-3" />
                          </button>
                          <div
                            className="inline-flex rounded-md bg-slate-950 border border-slate-800 p-0.5 text-[10px]"
                            role="group"
                            aria-label={`Access to ${store.id}`}
                          >
                            {(
                              [
                                { id: "none", label: "None", title: "No access" },
                                { id: "read", label: "R", title: "Read (R)" },
                                {
                                  id: "read_write",
                                  label: "RW",
                                  title: "Read/Write (RW)",
                                },
                              ] as const
                            ).map((opt) => {
                              const active = currentAccess === opt.id;
                              return (
                                <button
                                  key={opt.id}
                                  type="button"
                                  disabled={shadowedByPrivate}
                                  title={opt.title}
                                  onClick={() =>
                                    onUpdateBlueprint(
                                      setAgentMemoryAccess(
                                        blueprint,
                                        agentKind,
                                        agentId,
                                        store.id,
                                        opt.id
                                      )
                                    )
                                  }
                                  className={`px-1.5 py-0.5 rounded font-semibold cursor-pointer disabled:opacity-40 transition-colors ${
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
                      </div>

                      {binding && (
                        <input
                          value={binding.instructions || ""}
                          onChange={(e) =>
                            onUpdateBlueprint(
                              setAgentMemoryAccess(
                                blueprint,
                                agentKind,
                                agentId,
                                store.id,
                                binding.access,
                                e.target.value
                              )
                            )
                          }
                          placeholder={`Optional binding instructions for ${agentId} on '${store.id}'...`}
                          className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px] text-slate-200 focus:outline-none focus:border-rose-500"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Agent Private Memory CRUD */}
          <div className="pt-2 border-t border-slate-800/80 space-y-2">
            <div className="flex items-center justify-between gap-1.5">
              <span className="text-[10px] font-bold uppercase tracking-wider text-rose-300">
                Agent Private Memory ({privateMemories.length})
              </span>
              <button
                type="button"
                onClick={handleAddPrivateMemory}
                className="px-2 py-0.5 rounded bg-rose-700 hover:bg-rose-600 text-white text-[10px] font-semibold cursor-pointer inline-flex items-center gap-0.5"
              >
                <Plus className="w-2.5 h-2.5" />
                New Private Memory
              </button>
            </div>

            {privateMemories.length === 0 ? (
              <div className="text-[10px] text-slate-400">
                No private memory stores on <code>{agentId}</code>. Private stores
                are isolated to this agent unless promoted to Shared.
              </div>
            ) : (
              <div className="space-y-1.5">
                {privateMemories.map((pm) => {
                  const isExpanded = expandedPrivateId === pm.id;
                  const resolvedPrivPath = defaultResolvedMemoryPath(pm, agentId);
                  const explicitBinding = getAgentMemoryBinding(
                    blueprint,
                    agentKind,
                    agentId,
                    pm.id
                  );

                  return (
                    <div
                      key={pm.id}
                      className={`rounded-lg border transition-colors ${
                        isExpanded
                          ? "bg-slate-900 border-rose-500/70"
                          : "bg-slate-900/90 border-rose-800/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5 px-2 py-1.5">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-mono text-[11px] font-semibold text-rose-200 truncate">
                              {pm.id}
                            </span>
                            <span className="text-[9px] px-1 py-0.2 rounded bg-rose-950 text-rose-300 border border-rose-700/50 shrink-0">
                              {getMemoryStorageBadgeLabel(pm)}
                            </span>
                            <span className="text-[9px] px-1 py-0.2 rounded bg-slate-800 text-slate-300 border border-slate-700 shrink-0">
                              {pm.kind} · {pm.lifetime}
                            </span>
                            {pm.backend === "mcp" && !pm.mcp_server && getEffectiveMemoryMcpId(pm) && (
                              <span className="text-[9px] font-mono px-1 py-0.2 rounded bg-purple-950/80 text-purple-200 border border-purple-700/60 shrink-0">
                                legacy mcp: {getEffectiveMemoryMcpId(pm)}
                              </span>
                            )}
                            {pm.backend === "mcp" && pm.mcp_write_scope && (
                              <span className="text-[9px] font-mono px-1 py-0.2 rounded bg-emerald-950/70 text-emerald-200 border border-emerald-700/60 shrink-0">
                                writes: {pm.mcp_write_scope}/
                              </span>
                            )}
                          </div>
                          {resolvedPrivPath && (
                            <div className="font-mono text-[9px] text-slate-400 truncate mt-0.5">
                              {resolvedPrivPath}
                            </div>
                          )}
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedPrivateId(isExpanded ? null : pm.id)
                            }
                            className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-rose-900/70 text-slate-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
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
                            onClick={() => handlePromotePrivate(pm.id)}
                            className="px-1.5 py-0.5 rounded bg-indigo-950/90 hover:bg-indigo-900 border border-indigo-700/60 text-indigo-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
                            title="Promote to a Shared Memory Store node on the canvas"
                          >
                            <ArrowUpRight className="w-3 h-3" />
                            Promote to Shared
                          </button>
                          <button
                            type="button"
                            onClick={() => handleDeletePrivate(pm.id)}
                            className="p-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                            title={`Delete private memory '${pm.id}' from '${agentId}'`}
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      </div>

                      {isExpanded && (
                        <div className="px-2.5 pb-2.5 pt-2 border-t border-slate-800 space-y-2.5">
                          <MemoryStoreFieldsEditor
                            store={pm}
                            blueprint={blueprint}
                            scope="private"
                            ownerAgentKind={agentKind}
                            ownerAgentId={agentId}
                            onChangeStore={(updater: (curr: MemoryStoreSpec) => MemoryStoreSpec) =>
                              onUpdateBlueprint(
                                upsertPrivateMemoryOnAgent(
                                  blueprint,
                                  agentKind,
                                  agentId,
                                  updater(pm)
                                )
                              )
                            }
                            onRenameStoreId={(oldId, rawNewId) => {
                              const res = renamePrivateMemoryOnAgent(
                                blueprint,
                                agentKind,
                                agentId,
                                oldId,
                                rawNewId
                              );
                              if (!res.error && res.newId !== oldId) {
                                onUpdateBlueprint(res.blueprint);
                                setExpandedPrivateId(res.newId);
                                onNotify?.(
                                  `Renamed private memory '${oldId}' -> '${res.newId}'`
                                );
                              }
                              return { newId: res.newId, error: res.error };
                            }}
                            onEmbedLegacyMcp={() => handleEmbedLegacyMcpForPrivate(pm.id)}
                            onNotify={onNotify}
                          />

                          {/* Optional Private Access & Instructions */}
                          <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1.5">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[10px] text-slate-400">
                                Effective Access &amp; Guidance
                              </span>
                              <div className="inline-flex rounded bg-slate-900 border border-slate-800 p-0.5 text-[10px]">
                                {(
                                  [
                                    { id: "read_write", label: "RW (Default)" },
                                    { id: "read", label: "R (Read-Only)" },
                                  ] as const
                                ).map((opt) => {
                                  const effective =
                                    explicitBinding?.access || "read_write";
                                  const active = effective === opt.id;
                                  return (
                                    <button
                                      key={opt.id}
                                      type="button"
                                      onClick={() =>
                                        onUpdateBlueprint(
                                          setAgentMemoryAccess(
                                            blueprint,
                                            agentKind,
                                            agentId,
                                            pm.id,
                                            opt.id,
                                            explicitBinding?.instructions || ""
                                          )
                                        )
                                      }
                                      className={`px-1.5 py-0.5 rounded font-semibold cursor-pointer ${
                                        active
                                          ? opt.id === "read"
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
                            <input
                              value={explicitBinding?.instructions || ""}
                              onChange={(e) =>
                                onUpdateBlueprint(
                                  setAgentMemoryAccess(
                                    blueprint,
                                    agentKind,
                                    agentId,
                                    pm.id,
                                    explicitBinding?.access || "read_write",
                                    e.target.value
                                  )
                                )
                              }
                              placeholder="Optional private memory instructions for this agent..."
                              className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 text-[10px] text-slate-200"
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
