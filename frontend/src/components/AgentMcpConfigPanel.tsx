import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  Code2,
  Crosshair,
  Database,
  Link2,
  Plus,
  Search,
  Trash2,
  Wrench,
} from "lucide-react";
import type { AgentArchitecture, MCPCatalogItem, MCPServerSpec } from "../types";
import { formatMcpServersJson, parseMcpServersPayload } from "../utils/mcpJson";
import {
  cloneIndependentMcpToEmbedded,
  computeUniqueMcpId,
  createIndependentMcpNearAgent,
  getAgentEmbeddedMcps,
  getAgentsConnectedToIndependentMcp,
  moveIndependentMcpToEmbedded,
  promoteEmbeddedMcpToIndependent,
  removeEmbeddedMcpFromAgent,
  renameEmbeddedMcpOnAgent,
  toggleIndependentMcpForAgent,
  upsertEmbeddedMcpOnAgent,
} from "../utils/mcpScope";

interface Props {
  blueprint: AgentArchitecture;
  agentKind: "orchestrator" | "subagent";
  agentId: string;
  assignedMcpIds: string[];
  catalogMcps: MCPCatalogItem[];
  focusedMcpId?: string | null;
  onClearFocusedMcp?: () => void;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
  onFocusMcpNode: (mcpId: string) => void;
  onOpenJsonModalForAgent?: (agentId: string) => void;
  onNotify?: (text: string, type?: "ok" | "err") => void;
}

export const AgentMcpConfigPanel: React.FC<Props> = ({
  blueprint,
  agentKind,
  agentId,
  assignedMcpIds,
  catalogMcps,
  focusedMcpId,
  onClearFocusedMcp,
  onUpdateBlueprint,
  onFocusMcpNode,
  onNotify,
}) => {
  const [expandedMcpId, setExpandedMcpId] = useState<string | null>(null);
  const [editTab, setEditTab] = useState<"form" | "json">("form");
  const [showCatalogPicker, setShowCatalogPicker] = useState<boolean>(false);
  const [catalogSearch, setCatalogSearch] = useState<string>("");

  const [showEmbeddedJsonDrawer, setShowEmbeddedJsonDrawer] = useState<boolean>(false);
  const [embeddedJsonInput, setEmbeddedJsonInput] = useState<string>(
    `{\n  "mcpServers": {\n    "private-mcp": {\n      "command": "python",\n      "args": ["server.py"]\n    }\n  }\n}`
  );
  const [embeddedJsonAutoPlaceholder, setEmbeddedJsonAutoPlaceholder] =
    useState<boolean>(false);
  const [embeddedJsonError, setEmbeddedJsonError] = useState<string | null>(null);

  const [envDraft, setEnvDraft] = useState<string>("");
  const [headersDraft, setHeadersDraft] = useState<string>("");
  const [jsonDraft, setJsonDraft] = useState<string>("");
  const [jsonDirty, setJsonDirty] = useState<boolean>(false);
  const [jsonError, setJsonError] = useState<string | null>(null);
  const jsonDirtyRef = useRef<boolean>(false);
  const prevAgentRef = useRef<string>(`${agentKind}:${agentId}`);

  const embeddedMcps = useMemo(
    () => getAgentEmbeddedMcps(blueprint, agentKind, agentId),
    [blueprint, agentKind, agentId]
  );
  const embeddedMcpIds = useMemo(
    () => new Set(embeddedMcps.map((m) => m.id)),
    [embeddedMcps]
  );

  const blueprintMcps = blueprint.mcp_servers || [];
  const blueprintMcpIds = useMemo(
    () => new Set(blueprintMcps.map((m) => m.id)),
    [blueprintMcps]
  );
  const unresolvedIds = useMemo(
    () => assignedMcpIds.filter((id) => !blueprintMcpIds.has(id)),
    [assignedMcpIds, blueprintMcpIds]
  );

  const expandedMcp = useMemo(
    () => embeddedMcps.find((m) => m.id === expandedMcpId) || null,
    [embeddedMcps, expandedMcpId]
  );

  // Sync focus / reset expansion cleanly when switching between agents
  useEffect(() => {
    const nextAgentKey = `${agentKind}:${agentId}`;
    const agentChanged = prevAgentRef.current !== nextAgentKey;
    prevAgentRef.current = nextAgentKey;

    if (focusedMcpId) {
      setExpandedMcpId(focusedMcpId);
      setEditTab("form");
      if (agentChanged) {
        setShowEmbeddedJsonDrawer(false);
        setShowCatalogPicker(false);
        setEmbeddedJsonError(null);
      }
      onClearFocusedMcp?.();
    } else if (agentChanged) {
      setExpandedMcpId(null);
      setShowEmbeddedJsonDrawer(false);
      setShowCatalogPicker(false);
      setEmbeddedJsonError(null);
    }
  }, [agentKind, agentId, focusedMcpId, onClearFocusedMcp]);

  // Auto-collapse only when an embedded MCP is removed/promoted from THIS agent
  useEffect(() => {
    if (expandedMcpId && !embeddedMcpIds.has(expandedMcpId)) {
      setExpandedMcpId(null);
    }
  }, [expandedMcpId, embeddedMcpIds]);

  const expandedEnvKey = JSON.stringify(expandedMcp?.env || {});
  const expandedHeadersKey = JSON.stringify(expandedMcp?.headers || {});
  const computedJson = useMemo(
    () => (expandedMcp ? formatMcpServersJson([expandedMcp]) : ""),
    [expandedMcp]
  );

  useEffect(() => {
    setEnvDraft(
      Object.entries(expandedMcp?.env || {})
        .map(([k, v]) => `${k}=${v}`)
        .join("\n")
    );
  }, [expandedMcp?.id, expandedEnvKey]);

  useEffect(() => {
    setHeadersDraft(
      Object.entries(expandedMcp?.headers || {})
        .map(([k, v]) => `${k}: ${v}`)
        .join("\n")
    );
  }, [expandedMcp?.id, expandedHeadersKey]);

  useEffect(() => {
    jsonDirtyRef.current = false;
    setJsonDirty(false);
    setJsonError(null);
    setJsonDraft(computedJson);
  }, [expandedMcp?.id]);

  useEffect(() => {
    if (!jsonDirtyRef.current) {
      setJsonDraft(computedJson);
    }
  }, [computedJson]);

  const updateEmbeddedSpec = (
    mcpId: string,
    updater: (srv: MCPServerSpec) => MCPServerSpec
  ) => {
    const target = embeddedMcps.find((m) => m.id === mcpId);
    if (!target) return;
    onUpdateBlueprint(
      upsertEmbeddedMcpOnAgent(blueprint, agentKind, agentId, updater(target))
    );
  };

  const handleRenameEmbeddedMcp = (oldId: string, rawNewId: string) => {
    const res = renameEmbeddedMcpOnAgent(blueprint, agentKind, agentId, oldId, rawNewId);
    if (res.error) {
      onNotify?.(res.error, "err");
      return;
    }
    if (res.newId !== oldId) {
      onUpdateBlueprint(res.blueprint);
      setExpandedMcpId(res.newId);
      onNotify?.(`Renamed embedded MCP '${oldId}' → '${res.newId}'`);
    }
  };

  const handleAddCustomEmbeddedMcp = () => {
    const newId = computeUniqueMcpId(
      embeddedMcpIds,
      `mcp_server_${embeddedMcps.length + 1}`
    );
    const newSpec: MCPServerSpec = {
      id: newId,
      description: `Private MCP server embedded inside ${agentId}`,
      transport: "stdio",
      command: "npx",
      args: ["-y", "@modelcontextprotocol/server-filesystem", "."],
      cwd: null,
      url: null,
      headers: {},
      env: {},
    };
    onUpdateBlueprint(
      upsertEmbeddedMcpOnAgent(blueprint, agentKind, agentId, newSpec)
    );
    setExpandedMcpId(newId);
    setEditTab("form");
    onNotify?.(`Added private embedded MCP '${newId}' inside '${agentId}'`);
  };

  const handlePickCatalogForEmbedded = (item: MCPCatalogItem) => {
    const cleanSpec: MCPServerSpec = {
      id: item.id,
      description: item.description || `Catalog MCP server: ${item.id}`,
      transport: item.transport,
      command: item.command ?? null,
      args: [...(item.args || [])],
      cwd: item.cwd ?? null,
      url: item.url ?? null,
      headers: { ...(item.headers || {}) },
      env: { ...(item.env || {}) },
    };
    onUpdateBlueprint(
      upsertEmbeddedMcpOnAgent(blueprint, agentKind, agentId, cleanSpec)
    );
    setExpandedMcpId(cleanSpec.id);
    setEditTab("form");
    setShowCatalogPicker(false);
    onNotify?.(`Embedded catalog MCP '${cleanSpec.id}' inside '${agentId}'`);
  };

  const handleApplyEmbeddedJsonDrawer = () => {
    setEmbeddedJsonError(null);
    try {
      const parsed = parseMcpServersPayload(embeddedJsonInput, {
        autoReplacePathPlaceholder: embeddedJsonAutoPlaceholder,
      });
      let nextBp = blueprint;
      const addedIds: string[] = [];
      for (const { _hasExplicitDescription: _, ...spec } of parsed) {
        nextBp = upsertEmbeddedMcpOnAgent(nextBp, agentKind, agentId, spec);
        addedIds.push(spec.id);
      }
      onUpdateBlueprint(nextBp);
      setShowEmbeddedJsonDrawer(false);
      if (addedIds[0]) {
        setExpandedMcpId(addedIds[0]);
        setEditTab("form");
      }
      onNotify?.(
        `Embedded ${addedIds.length} private MCP(s) in '${agentId}': ${addedIds.join(", ")}`
      );
    } catch (err: unknown) {
      setEmbeddedJsonError(
        err instanceof Error ? err.message : "Invalid MCP JSON payload"
      );
    }
  };

  const handleApplyInlineEmbeddedJson = (sourceMcp: MCPServerSpec) => {
    setJsonError(null);
    try {
      const parsed = parseMcpServersPayload(jsonDraft, {
        autoReplacePathPlaceholder: false,
        fallbackServerId: sourceMcp.id,
      });
      const incoming = parsed.map(({ _hasExplicitDescription, ...rest }) => {
        if (
          !_hasExplicitDescription &&
          rest.id === sourceMcp.id &&
          sourceMcp.description
        ) {
          return { ...rest, description: sourceMcp.description };
        }
        return rest;
      });
      const incomingIds = incoming.map((s) => s.id);
      const incomingIdSet = new Set(incomingIds);

      const sourceIdx = embeddedMcps.findIndex((m) => m.id === sourceMcp.id);
      const before = embeddedMcps
        .slice(0, Math.max(0, sourceIdx))
        .filter((m) => !incomingIdSet.has(m.id));
      const after = embeddedMcps
        .slice(Math.max(0, sourceIdx) + 1)
        .filter((m) => !incomingIdSet.has(m.id));
      const nextEmbedded = [...before, ...incoming, ...after];

      const nextBp: AgentArchitecture =
        agentKind === "orchestrator"
          ? {
              ...blueprint,
              orchestrator: {
                ...blueprint.orchestrator,
                embedded_mcp_servers: nextEmbedded,
              },
            }
          : {
              ...blueprint,
              subagents: blueprint.subagents.map((sa) =>
                sa.id === agentId
                  ? { ...sa, embedded_mcp_servers: nextEmbedded }
                  : sa
              ),
            };

      onUpdateBlueprint(nextBp);
      jsonDirtyRef.current = false;
      setJsonDirty(false);
      setJsonError(null);
      setExpandedMcpId(incomingIds[0]);
      onNotify?.(`Updated embedded MCP JSON (${incomingIds.join(", ")})`);
    } catch (err: unknown) {
      setJsonError(err instanceof Error ? err.message : "Invalid MCP JSON");
    }
  };

  const handlePromoteEmbedded = (mcpId: string) => {
    const res = promoteEmbeddedMcpToIndependent(
      blueprint,
      agentKind,
      agentId,
      mcpId
    );
    if (!res) return;
    onUpdateBlueprint(res.blueprint);
    if (expandedMcpId === mcpId) {
      setExpandedMcpId(null);
    }
    onNotify?.(
      res.collided
        ? `Promoted '${mcpId}' to Independent canvas node '${res.promotedId}' (disambiguated on collision)`
        : `Promoted '${res.promotedId}' to Independent canvas node`
    );
  };

  const handleDeleteEmbedded = (mcpId: string) => {
    onUpdateBlueprint(
      removeEmbeddedMcpFromAgent(blueprint, agentKind, agentId, mcpId)
    );
    if (expandedMcpId === mcpId) {
      setExpandedMcpId(null);
    }
    onNotify?.(`Removed private embedded MCP '${mcpId}' from '${agentId}'`);
  };

  const handleNewIndependentNearAgent = () => {
    const res = createIndependentMcpNearAgent(blueprint, agentKind, agentId);
    onUpdateBlueprint(res.blueprint);
    onNotify?.(
      `Created Independent MCP '${res.createdId}' on canvas and linked to '${agentId}'`
    );
  };

  const handleCreateMissingIndependent = (missingId: string) => {
    const matched = catalogMcps.find((c) => c.id === missingId);
    const seed: Partial<MCPServerSpec> = matched
      ? {
          id: missingId,
          description: matched.description || `Catalog MCP server: ${missingId}`,
          transport: matched.transport,
          command: matched.command ?? null,
          args: [...(matched.args || [])],
          cwd: matched.cwd ?? null,
          url: matched.url ?? null,
          headers: { ...(matched.headers || {}) },
          env: { ...(matched.env || {}) },
        }
      : {
          id: missingId,
          description: `Custom MCP server (${missingId})`,
          transport: "stdio",
          command: "npx",
          args: [],
          cwd: null,
          url: null,
          headers: {},
          env: {},
        };
    const res = createIndependentMcpNearAgent(blueprint, agentKind, agentId, seed);
    onUpdateBlueprint(res.blueprint);
    onNotify?.(`Created Independent canvas node for '${res.createdId}'`);
  };

  const handleMoveOrCloneIndependent = (srv: MCPServerSpec, isMoveOnly: boolean) => {
    if (isMoveOnly) {
      const res = moveIndependentMcpToEmbedded(
        blueprint,
        srv.id,
        agentKind,
        agentId
      );
      onUpdateBlueprint(res.blueprint);
      setExpandedMcpId(res.embeddedId);
      setEditTab("form");
      onNotify?.(
        res.collided
          ? `Moved '${srv.id}' into '${agentId}' as private embedded '${res.embeddedId}'`
          : `Moved Independent MCP '${srv.id}' into '${agentId}' (Embedded)`
      );
    } else {
      const res = cloneIndependentMcpToEmbedded(
        blueprint,
        srv.id,
        agentKind,
        agentId
      );
      onUpdateBlueprint(res.blueprint);
      setExpandedMcpId(res.embeddedId);
      setEditTab("form");
      onNotify?.(
        `Cloned '${srv.id}' into '${agentId}' as '${res.embeddedId}' (shared canvas node kept for other agents)`
      );
    }
  };

  const filteredCatalog = useMemo(() => {
    const q = catalogSearch.trim().toLowerCase();
    if (!q) return catalogMcps;
    return catalogMcps.filter(
      (c) =>
        c.id.toLowerCase().includes(q) ||
        (c.description || "").toLowerCase().includes(q) ||
        (c.command || "").toLowerCase().includes(q)
    );
  }, [catalogMcps, catalogSearch]);

  return (
    <div className="space-y-3">
      {/* SECTION A — Embedded MCPs (Private to this Agent) */}
      <div className="p-2.5 rounded-xl bg-slate-950 border border-purple-700/60 space-y-2.5">
        <div className="flex items-center justify-between gap-1.5 flex-wrap">
          <span className="text-[10px] font-bold uppercase tracking-wider text-purple-300 flex items-center gap-1">
            <Wrench className="w-3 h-3" />
            Embedded MCPs (Private to {agentId}) ({embeddedMcps.length})
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => {
                setShowCatalogPicker((v) => !v);
                setShowEmbeddedJsonDrawer(false);
              }}
              className="px-1.5 py-0.5 rounded bg-indigo-950/90 hover:bg-indigo-900 border border-indigo-700/60 text-indigo-200 text-[10px] font-semibold cursor-pointer inline-flex items-center gap-1"
              title="Browse presets and host-detected MCPs to embed privately inside this agent"
            >
              <Database className="w-2.5 h-2.5" />
              Catalog ({catalogMcps.length})
            </button>
            <button
              type="button"
              onClick={() => {
                setShowEmbeddedJsonDrawer((v) => !v);
                setShowCatalogPicker(false);
                setEmbeddedJsonError(null);
              }}
              className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-purple-200 text-[10px] font-semibold cursor-pointer inline-flex items-center gap-1"
              title={`Paste mcpServers JSON directly into ${agentId}'s private embedded MCPs`}
            >
              <Code2 className="w-2.5 h-2.5" />
              + Paste JSON
            </button>
            <button
              type="button"
              onClick={handleAddCustomEmbeddedMcp}
              className="px-2 py-0.5 rounded bg-purple-700 hover:bg-purple-600 text-white text-[10px] font-semibold cursor-pointer inline-flex items-center gap-0.5"
            >
              <Plus className="w-2.5 h-2.5" />
              Custom Embedded
            </button>
          </div>
        </div>

        {/* Inline Catalog Picker for Embedded MCPs */}
        {showCatalogPicker && (
          <div className="p-2 rounded-lg bg-slate-900 border border-indigo-700/50 space-y-2">
            <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-800 rounded px-2 py-1">
              <Search className="w-3 h-3 text-slate-400 shrink-0" />
              <input
                value={catalogSearch}
                onChange={(e) => setCatalogSearch(e.target.value)}
                placeholder="Filter presets & host MCPs to embed privately..."
                className="w-full bg-transparent text-[11px] text-slate-200 focus:outline-none"
              />
            </div>
            <div className="max-h-40 overflow-y-auto space-y-1">
              {filteredCatalog.length === 0 ? (
                <div className="text-[10px] text-slate-400 px-1 py-2 text-center">
                  No catalog MCPs match &ldquo;{catalogSearch}&rdquo;.
                </div>
              ) : (
                filteredCatalog.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handlePickCatalogForEmbedded(item)}
                    className="w-full text-left px-2 py-1.5 rounded bg-slate-950/90 hover:bg-indigo-950/60 border border-slate-800 hover:border-indigo-500/60 cursor-pointer"
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[11px] font-semibold text-purple-200">
                        {item.id}
                      </span>
                      <div className="flex items-center gap-1">
                        <span
                          className={`text-[9px] font-bold uppercase px-1.5 py-0.2 rounded ${
                            item.source === "host"
                              ? "bg-emerald-950 text-emerald-300 border border-emerald-700/60"
                              : "bg-indigo-950 text-indigo-300 border border-indigo-700/60"
                          }`}
                        >
                          {item.source === "host" ? "HOST" : "PRESET"}
                        </span>
                        <span className="text-[9px] font-mono text-slate-400 uppercase">
                          {item.transport}
                        </span>
                      </div>
                    </div>
                    {item.description && (
                      <div className="text-[10px] text-slate-400 truncate mt-0.5">
                        {item.description}
                      </div>
                    )}
                  </button>
                ))
              )}
            </div>
          </div>
        )}

        {/* Inline Paste JSON Drawer scoped strictly to this agent's embedded_mcp_servers */}
        {showEmbeddedJsonDrawer && (
          <div className="p-2 rounded-lg bg-slate-900 border border-purple-700/50 space-y-2">
            <div className="text-[10px] text-purple-200 font-semibold">
              Paste Private Embedded MCP JSON (saved only inside <code>{agentId}</code>)
            </div>
            <textarea
              rows={6}
              spellCheck={false}
              value={embeddedJsonInput}
              onChange={(e) => {
                setEmbeddedJsonInput(e.target.value);
                setEmbeddedJsonError(null);
              }}
              className="w-full bg-slate-950 border border-slate-800 rounded p-2 font-mono text-[10px] text-emerald-300 leading-relaxed focus:outline-none focus:border-purple-500"
            />
            <label className="flex items-center gap-1.5 text-[10px] text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={embeddedJsonAutoPlaceholder}
                onChange={(e) => setEmbeddedJsonAutoPlaceholder(e.target.checked)}
                className="accent-purple-500"
              />
              Auto-replace <code>/path/to/directory</code> with{" "}
              <code>{"${WORKSPACE}"}</code>
            </label>
            {embeddedJsonError && (
              <div className="p-1.5 rounded bg-rose-950/70 border border-rose-700/70 text-rose-200 text-[10px]">
                {embeddedJsonError}
              </div>
            )}
            <div className="flex items-center justify-end gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setShowEmbeddedJsonDrawer(false);
                  setEmbeddedJsonError(null);
                }}
                className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[10px] cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleApplyEmbeddedJsonDrawer}
                className="px-2.5 py-0.5 rounded bg-purple-600 hover:bg-purple-500 text-white text-[10px] font-semibold cursor-pointer"
              >
                Embed in {agentId}
              </button>
            </div>
          </div>
        )}

        {/* Private Embedded MCP List */}
        {embeddedMcps.length === 0 ? (
          <div className="text-[10px] text-slate-400">
            No private embedded MCPs on <code>{agentId}</code>. Embedded MCPs live inside this
            agent card (never shared unless promoted).
          </div>
        ) : (
          <div className="space-y-1.5">
            {embeddedMcps.map((srv) => {
              const isExpanded = expandedMcpId === srv.id;
              return (
                <div
                  key={srv.id}
                  className={`rounded-lg border transition-colors ${
                    isExpanded
                      ? "bg-slate-900 border-purple-500/70"
                      : "bg-slate-900/90 border-purple-800/50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5 px-2 py-1.5">
                    <div className="flex items-center gap-1.5 min-w-0 flex-1">
                      <span className="font-mono text-[11px] font-semibold text-purple-200 truncate">
                        {srv.id}
                      </span>
                      <span className="text-[9px] px-1.5 py-0.2 rounded bg-purple-950 text-purple-300 border border-purple-700/50 uppercase shrink-0">
                        {srv.transport}
                      </span>
                      <span className="text-[9px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-300 border border-slate-700 shrink-0">
                        Private
                      </span>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => setExpandedMcpId(isExpanded ? null : srv.id)}
                        className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-purple-900/70 text-slate-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
                      >
                        {isExpanded ? (
                          <ChevronDown className="w-3 h-3" />
                        ) : (
                          <ChevronRight className="w-3 h-3" />
                        )}
                        {isExpanded ? "Close" : "Configure"}
                      </button>
                      <button
                        type="button"
                        onClick={() => handlePromoteEmbedded(srv.id)}
                        className="px-1.5 py-0.5 rounded bg-indigo-950/90 hover:bg-indigo-900 border border-indigo-700/60 text-indigo-200 text-[10px] font-medium cursor-pointer inline-flex items-center gap-0.5"
                        title="Promote to an Independent shared node on the canvas"
                      >
                        <ArrowUpRight className="w-3 h-3" />
                        Promote
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteEmbedded(srv.id)}
                        className="p-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                        title={`Delete private embedded MCP '${srv.id}' from '${agentId}'`}
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>

                  {/* Inline Configurator for Private Embedded MCP */}
                  {isExpanded && expandedMcp && (
                    <div className="px-2.5 pb-2.5 pt-2 border-t border-slate-800 space-y-2 text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[10px] font-semibold text-purple-300">
                          Private Embedded Config: <code className="text-white">{expandedMcp.id}</code>
                        </span>
                        <div className="inline-flex rounded bg-slate-950 border border-slate-800 p-0.5 text-[10px]">
                          <button
                            type="button"
                            onClick={() => setEditTab("form")}
                            className={`px-2 py-0.5 rounded cursor-pointer ${
                              editTab === "form"
                                ? "bg-purple-600 text-white font-semibold"
                                : "text-slate-400 hover:text-slate-200"
                            }`}
                          >
                            Form
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditTab("json")}
                            className={`px-2 py-0.5 rounded cursor-pointer ${
                              editTab === "json"
                                ? "bg-purple-600 text-white font-semibold"
                                : "text-slate-400 hover:text-slate-200"
                            }`}
                          >
                            Standard JSON
                          </button>
                        </div>
                      </div>

                      {editTab === "form" ? (
                        <div className="space-y-2">
                          <div className="grid grid-cols-3 gap-2">
                            <div className="col-span-2">
                              <label className="block text-[10px] text-slate-400 mb-0.5">
                                MCP Server ID <span className="text-slate-500">(Enter/blur)</span>
                              </label>
                              <input
                                key={`emb-id-${agentKind}-${agentId}-${expandedMcp.id}`}
                                defaultValue={expandedMcp.id}
                                onBlur={(e) => {
                                  if (
                                    e.target.value.trim() &&
                                    e.target.value.trim() !== expandedMcp.id
                                  ) {
                                    handleRenameEmbeddedMcp(expandedMcp.id, e.target.value);
                                  }
                                }}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    const val = (e.target as HTMLInputElement).value;
                                    if (val.trim() && val.trim() !== expandedMcp.id) {
                                      handleRenameEmbeddedMcp(expandedMcp.id, val);
                                    }
                                  }
                                }}
                                className="w-full bg-slate-950 border border-purple-700/60 rounded px-2 py-1 font-mono text-[10px] text-purple-200"
                              />
                            </div>
                            <div>
                              <label className="block text-[10px] text-slate-400 mb-0.5">
                                Transport
                              </label>
                              <select
                                value={expandedMcp.transport}
                                onChange={(e) =>
                                  updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                    ...m,
                                    transport: e.target.value as "stdio" | "sse" | "http",
                                  }))
                                }
                                className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px]"
                              >
                                <option value="stdio">stdio</option>
                                <option value="http">http</option>
                                <option value="sse">sse</option>
                              </select>
                            </div>
                          </div>

                          <div>
                            <label className="block text-[10px] text-slate-400 mb-0.5">
                              Description
                            </label>
                            <input
                              value={expandedMcp.description || ""}
                              onChange={(e) =>
                                updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                  ...m,
                                  description: e.target.value,
                                }))
                              }
                              placeholder="Tools exposed by this private MCP"
                              className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-[10px]"
                            />
                          </div>

                          {expandedMcp.transport === "stdio" ? (
                            <>
                              <div className="grid grid-cols-3 gap-2">
                                <div>
                                  <label className="block text-[10px] text-slate-400 mb-0.5">
                                    Command
                                  </label>
                                  <input
                                    value={expandedMcp.command || ""}
                                    onChange={(e) =>
                                      updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                        ...m,
                                        command: e.target.value,
                                      }))
                                    }
                                    placeholder={"npx, python, or ${WORKSPACE}/.venv/Scripts/python.exe"}
                                    title="Executable command or path (supports ${WORKSPACE})"
                                    className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px]"
                                  />
                                </div>
                                <div className="col-span-2">
                                  <div className="flex items-center justify-between mb-0.5">
                                    <label className="text-[10px] text-slate-400">
                                      Working Dir (<code>cwd</code>)
                                    </label>
                                    <button
                                      type="button"
                                      onClick={() =>
                                        updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                          ...m,
                                          cwd: "${WORKSPACE}",
                                        }))
                                      }
                                      className="px-1 py-0.2 rounded bg-purple-950 hover:bg-purple-900 border border-purple-700/60 text-purple-200 text-[9px] font-mono cursor-pointer"
                                    >
                                      + {"${WORKSPACE}"}
                                    </button>
                                  </div>
                                  <input
                                    value={expandedMcp.cwd || ""}
                                    onChange={(e) =>
                                      updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                        ...m,
                                        cwd: e.target.value.trim() ? e.target.value : undefined,
                                      }))
                                    }
                                    onBlur={(e) => {
                                      const trimmed = e.target.value.trim();
                                      if ((expandedMcp.cwd || "") !== trimmed) {
                                        updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                          ...m,
                                          cwd: trimmed || undefined,
                                        }));
                                      }
                                    }}
                                    placeholder={"D:\\Projects\\App or ${WORKSPACE}"}
                                    className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px]"
                                  />
                                </div>
                              </div>
                              <div>
                                <label className="block text-[10px] text-slate-400 mb-0.5">
                                  Arguments (one per line)
                                </label>
                                <textarea
                                  rows={3}
                                  value={(expandedMcp.args || []).join("\n")}
                                  onChange={(e) =>
                                    updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                      ...m,
                                      args: e.target.value
                                        .split("\n")
                                        .map((l) => l.trim())
                                        .filter((l) => l.length > 0),
                                    }))
                                  }
                                  placeholder={"-y\n@modelcontextprotocol/server-filesystem\n${WORKSPACE}"}
                                  className="w-full bg-slate-950 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
                                />
                              </div>
                            </>
                          ) : (
                            <>
                              <div>
                                <label className="block text-[10px] text-slate-400 mb-0.5">
                                  Endpoint URL
                                </label>
                                <input
                                  value={expandedMcp.url || ""}
                                  onChange={(e) =>
                                    updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                      ...m,
                                      url: e.target.value,
                                    }))
                                  }
                                  placeholder="https://mcp.internal.company.com/sse"
                                  className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono text-[10px] text-purple-200"
                                />
                              </div>
                              <div>
                                <label className="block text-[10px] text-slate-400 mb-0.5">
                                  HTTP Headers (<code>Header-Name: value</code>)
                                </label>
                                <textarea
                                  rows={2}
                                  value={headersDraft}
                                  onChange={(e) => setHeadersDraft(e.target.value)}
                                  onBlur={(e) => {
                                    const nextHeaders: Record<string, string> = {};
                                    e.target.value.split("\n").forEach((line) => {
                                      const colonIdx = line.indexOf(":");
                                      const eqIdx = line.indexOf("=");
                                      const idx =
                                        colonIdx > 0 && (eqIdx < 0 || colonIdx < eqIdx)
                                          ? colonIdx
                                          : eqIdx;
                                      if (idx > 0) {
                                        const k = line.slice(0, idx).trim();
                                        const v = line.slice(idx + 1).trim();
                                        if (k) nextHeaders[k] = v;
                                      }
                                    });
                                    updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                      ...m,
                                      headers: nextHeaders,
                                    }));
                                  }}
                                  placeholder={"Authorization: Bearer ${API_TOKEN}"}
                                  className="w-full bg-slate-950 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
                                />
                              </div>
                            </>
                          )}

                          <div>
                            <label className="block text-[10px] text-slate-400 mb-0.5">
                              Environment Variables (<code>KEY=VALUE</code>)
                            </label>
                            <textarea
                              rows={2}
                              value={envDraft}
                              onChange={(e) => setEnvDraft(e.target.value)}
                              onBlur={(e) => {
                                const nextEnv: Record<string, string> = {};
                                e.target.value.split("\n").forEach((line) => {
                                  const idx = line.indexOf("=");
                                  if (idx > 0) {
                                    const k = line.slice(0, idx).trim();
                                    const v = line.slice(idx + 1).trim();
                                    if (k) nextEnv[k] = v;
                                  }
                                });
                                updateEmbeddedSpec(expandedMcp.id, (m) => ({
                                  ...m,
                                  env: nextEnv,
                                }));
                              }}
                              placeholder={"PYTHONUNBUFFERED=1"}
                              className="w-full bg-slate-950 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
                            />
                          </div>
                        </div>
                      ) : (
                        <div className="space-y-1.5">
                          <textarea
                            rows={8}
                            spellCheck={false}
                            value={jsonDraft}
                            onChange={(e) => {
                              jsonDirtyRef.current = true;
                              setJsonDraft(e.target.value);
                              setJsonDirty(true);
                              setJsonError(null);
                            }}
                            className="w-full bg-slate-950 border border-slate-800 focus:border-purple-500 rounded p-2 font-mono text-[10px] text-emerald-300 leading-relaxed focus:outline-none"
                          />
                          {jsonError && (
                            <div className="p-1.5 rounded bg-rose-950/70 border border-rose-700/70 text-rose-200 text-[10px]">
                              {jsonError}
                            </div>
                          )}
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                jsonDirtyRef.current = false;
                                setJsonDraft(computedJson);
                                setJsonDirty(false);
                                setJsonError(null);
                              }}
                              disabled={!jsonDirty && !jsonError}
                              className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-300 text-[10px] cursor-pointer"
                            >
                              Revert
                            </button>
                            <button
                              type="button"
                              onClick={() => handleApplyInlineEmbeddedJson(expandedMcp)}
                              className="px-2.5 py-0.5 rounded bg-purple-600 hover:bg-purple-500 text-white text-[10px] font-semibold cursor-pointer"
                            >
                              Apply JSON
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* SECTION B — Connected Independent MCPs (Shared Canvas Nodes) */}
      <div className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2.5">
        <div className="flex items-center justify-between gap-1.5 flex-wrap">
          <span className="text-[10px] font-bold uppercase tracking-wider text-cyan-300 flex items-center gap-1">
            <Link2 className="w-3 h-3" />
            Connected Independent MCPs ({assignedMcpIds.length}/{blueprintMcps.length})
          </span>
          <button
            type="button"
            onClick={handleNewIndependentNearAgent}
            className="px-2 py-0.5 rounded bg-slate-800 hover:bg-purple-900/60 border border-purple-700/50 text-purple-200 text-[10px] font-semibold cursor-pointer inline-flex items-center gap-0.5"
            title="Create a new shared Independent MCP node on the canvas beside this agent and link it"
          >
            <Plus className="w-2.5 h-2.5" />
            New Independent MCP
          </button>
        </div>

        {/* Unresolved Shared MCP IDs Warning Banner */}
        {unresolvedIds.length > 0 && (
          <div className="p-2 rounded-lg bg-amber-950/50 border border-amber-600/60 space-y-1.5">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-amber-300">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
              Unresolved independent MCP reference{unresolvedIds.length > 1 ? "s" : ""}:
            </div>
            {unresolvedIds.map((uid) => (
              <div
                key={uid}
                className="flex items-center justify-between gap-2 bg-slate-950/80 border border-amber-800/50 rounded px-2 py-1"
              >
                <span className="font-mono text-[11px] text-amber-200 truncate">{uid}</span>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleCreateMissingIndependent(uid)}
                    className="px-2 py-0.5 rounded bg-amber-600 hover:bg-amber-500 text-white text-[10px] font-semibold cursor-pointer"
                  >
                    Create Independent
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      onUpdateBlueprint(
                        toggleIndependentMcpForAgent(blueprint, agentKind, agentId, uid)
                      )
                    }
                    className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[10px] cursor-pointer"
                  >
                    Unassign
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {blueprintMcps.length === 0 ? (
          <div className="text-[10px] text-slate-400">
            No Independent MCP nodes on the canvas yet. Click{" "}
            <strong>+ New Independent MCP</strong> above or promote a private embedded MCP.
          </div>
        ) : (
          <div className="space-y-1.5">
            {blueprintMcps.map((srv) => {
              const assigned = assignedMcpIds.includes(srv.id);
              const connectedAgents = getAgentsConnectedToIndependentMcp(blueprint, srv.id);
              const isMoveOnly =
                connectedAgents.length === 0 ||
                (connectedAgents.length === 1 && connectedAgents[0].id === agentId);
              return (
                <div
                  key={srv.id}
                  className={`rounded-lg border px-2 py-1.5 flex items-center justify-between gap-1.5 transition-colors ${
                    assigned
                      ? "bg-slate-900/90 border-cyan-700/50"
                      : "bg-slate-900/50 border-slate-800"
                  }`}
                >
                  <label className="flex items-center gap-2 cursor-pointer min-w-0 flex-1">
                    <input
                      type="checkbox"
                      checked={assigned}
                      onChange={() =>
                        onUpdateBlueprint(
                          toggleIndependentMcpForAgent(blueprint, agentKind, agentId, srv.id)
                        )
                      }
                      className="accent-purple-500"
                    />
                    <span className="font-mono text-[11px] text-purple-200 truncate">
                      {srv.id}
                    </span>
                    <span
                      className={`text-[9px] px-1.5 py-0.2 rounded border shrink-0 ${
                        connectedAgents.length >= 2
                          ? "bg-purple-950/80 text-purple-200 border-purple-600/60"
                          : connectedAgents.length === 1
                            ? "bg-cyan-950/70 text-cyan-200 border-cyan-700/60"
                            : "bg-slate-800 text-slate-400 border-slate-700"
                      }`}
                    >
                      {connectedAgents.length >= 2
                        ? `Shared ×${connectedAgents.length}`
                        : connectedAgents.length === 1
                          ? "1 agent"
                          : "Unassigned"}
                    </span>
                  </label>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() => onFocusMcpNode(srv.id)}
                      className="p-1 text-slate-400 hover:text-cyan-300 cursor-pointer"
                      title={`Select Independent MCP node '${srv.id}' on canvas`}
                    >
                      <Crosshair className="w-3 h-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleMoveOrCloneIndependent(srv, isMoveOnly)}
                      className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-purple-900/70 border border-slate-700 hover:border-purple-500/60 text-purple-200 text-[10px] font-medium cursor-pointer"
                      title={
                        isMoveOnly
                          ? `Move '${srv.id}' off the canvas into '${agentId}' as a private embedded MCP`
                          : `Clone '${srv.id}' into '${agentId}' as private embedded and unlink here (keeps shared node for other agents)`
                      }
                    >
                      {isMoveOnly ? "Move & Embed" : "Detach & Clone"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
