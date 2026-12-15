import React, { useEffect, useMemo, useState } from "react";
import { Bot, Code2, Database, Plus, Search, Wrench, X } from "lucide-react";
import type {
  AgentArchitecture,
  HarnessModelsConfig,
  HarnessType,
  MCPCatalogItem,
  MCPServerSpec,
  RoleSpec,
  SubagentSpec,
} from "../types";
import { canonicalModelHarness } from "../types";
import { parseMcpServersPayload } from "../utils/mcpJson";
import { AVAILABLE_AGENT_TOOLS } from "../utils/roles";
import { ShellCommandsPolicyEditor } from "./ShellCommandsPolicyEditor";

interface Props {
  isOpen: boolean;
  blueprint: AgentArchitecture;
  targetHarness: HarnessType;
  harnessModels: HarnessModelsConfig | null;
  catalogMcps: MCPCatalogItem[];
  onClose: () => void;
  onCreateAgent: (params: {
    subagent: SubagentSpec;
    newIndependentMcps: MCPServerSpec[];
    connectFromOrchestrator: boolean;
  }) => void;
}

type StagedMcpItem = {
  spec: MCPServerSpec;
  scope: "embedded" | "independent";
};

const slugifyAgentId = (raw: string) =>
  raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^[_-]+|[_-]+$/g, "");

export const CreateAgentModal: React.FC<Props> = ({
  isOpen,
  blueprint,
  targetHarness,
  harnessModels,
  catalogMcps,
  onClose,
  onCreateAgent,
}) => {
  const [name, setName] = useState<string>("");
  const [agentId, setAgentId] = useState<string>("");
  const [idTouched, setIdTouched] = useState<boolean>(false);
  const [selectedRoleId, setSelectedRoleId] = useState<string>("");
  const [role, setRole] = useState<string>(
    "Executes specialized tasks with dedicated MCP tool integrations."
  );
  const [model, setModel] = useState<string>("coding");
  const [maxTurns, setMaxTurns] = useState<number>(15);
  const [tools, setTools] = useState<string[]>(["read", "write", "edit", "grep", "glob", "bash"]);
  const [allowWrite, setAllowWrite] = useState<boolean>(true);
  const [allowShell, setAllowShell] = useState<boolean>(true);
  const [allowNetwork, setAllowNetwork] = useState<boolean>(false);
  const [allowedCommands, setAllowedCommands] = useState<string[]>([]);
  const [blockedCommands, setBlockedCommands] = useState<string[]>(["rm -rf /"]);
  const [systemPrompt, setSystemPrompt] = useState<string>("");
  const [connectFromOrchestrator, setConnectFromOrchestrator] = useState<boolean>(true);

  const [selectedExistingMcpIds, setSelectedExistingMcpIds] = useState<string[]>([]);
  const [newMcpScope, setNewMcpScope] = useState<"embedded" | "independent">("embedded");
  const [stagedMcps, setStagedMcps] = useState<StagedMcpItem[]>([]);
  const [mcpTab, setMcpTab] = useState<"catalog" | "form" | "json">("form");
  const [catalogFilter, setCatalogFilter] = useState<string>("");

  // Quick Form state
  const [customId, setCustomId] = useState<string>("");
  const [customTransport, setCustomTransport] = useState<"stdio" | "sse" | "http">("stdio");
  const [customDesc, setCustomDesc] = useState<string>("");
  const [customCommand, setCustomCommand] = useState<string>("python");
  const [customArgsText, setCustomArgsText] = useState<string>("");
  const [customCwd, setCustomCwd] = useState<string>("");
  const [customUrl, setCustomUrl] = useState<string>("");
  const [customHeadersText, setCustomHeadersText] = useState<string>("");
  const [customEnvText, setCustomEnvText] = useState<string>("");

  // Paste JSON state
  const [mcpJsonInput, setMcpJsonInput] = useState<string>("");
  const [autoReplacePlaceholder, setAutoReplacePlaceholder] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    const nextIdx = blueprint.subagents.length + 1;
    const defaultName = `Specialist Agent ${nextIdx}`;
    setName(defaultName);
    setAgentId(`specialist_${nextIdx}`);
    setIdTouched(false);
    setSelectedRoleId("");
    setRole("Executes specialized tasks with dedicated MCP tool integrations.");
    setModel("coding");
    setMaxTurns(15);
    setTools(["read", "write", "edit", "grep", "glob", "bash"]);
    setAllowWrite(true);
    setAllowShell(true);
    setAllowNetwork(false);
    setAllowedCommands([]);
    setBlockedCommands(["rm -rf /"]);
    setSystemPrompt("");
    setConnectFromOrchestrator(true);
    setSelectedExistingMcpIds([]);
    setNewMcpScope("embedded");
    setStagedMcps([]);
    setMcpTab("form");
    setCatalogFilter("");
    setCustomId("");
    setCustomTransport("stdio");
    setCustomDesc("");
    setCustomCommand("python");
    setCustomArgsText("");
    setCustomCwd("");
    setCustomUrl("");
    setCustomHeadersText("");
    setCustomEnvText("");
    setMcpJsonInput("");
    setAutoReplacePlaceholder(false);
    setErrorMsg(null);
  }, [isOpen, blueprint.subagents.length]);

  const blueprintRoles: RoleSpec[] = blueprint.roles || [];
  const selectedRole = useMemo(
    () => blueprintRoles.find((r) => r.id === selectedRoleId) || null,
    [blueprintRoles, selectedRoleId]
  );

  const handleRolePickerChange = (nextRoleId: string) => {
    setSelectedRoleId(nextRoleId);
    const matched = blueprintRoles.find((r) => r.id === nextRoleId);
    if (!matched) return;
    if (matched.default_model && matched.default_model.trim()) {
      setModel(matched.default_model.trim());
    }
    if (
      matched.default_tools !== null &&
      matched.default_tools !== undefined
    ) {
      setTools([...matched.default_tools]);
    }
    if (matched.default_permissions) {
      setAllowWrite(Boolean(matched.default_permissions.allow_write));
      setAllowShell(Boolean(matched.default_permissions.allow_shell));
      setAllowNetwork(Boolean(matched.default_permissions.allow_network));
      setAllowedCommands([...(matched.default_permissions.allowed_commands ?? [])]);
      setBlockedCommands([
        ...(matched.default_permissions.blocked_commands ?? ["rm -rf /"]),
      ]);
    }
  };

  const filteredCatalog = useMemo(() => {
    const q = catalogFilter.trim().toLowerCase();
    if (!q) return catalogMcps;
    return catalogMcps.filter(
      (c) =>
        c.id.toLowerCase().includes(q) ||
        (c.description || "").toLowerCase().includes(q) ||
        (c.command || "").toLowerCase().includes(q)
    );
  }, [catalogMcps, catalogFilter]);

  if (!isOpen) return null;

  const parseQuickFormMcp = (): MCPServerSpec | null => {
    const cleanMcpId = customId.trim().replace(/\s+/g, "-");
    if (!cleanMcpId) return null;

    const args = customArgsText
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l.length > 0);

    const env: Record<string, string> = {};
    customEnvText.split("\n").forEach((line) => {
      const idx = line.indexOf("=");
      if (idx > 0) {
        const k = line.slice(0, idx).trim();
        const v = line.slice(idx + 1).trim();
        if (k) env[k] = v;
      }
    });

    const headers: Record<string, string> = {};
    customHeadersText.split("\n").forEach((line) => {
      const colonIdx = line.indexOf(":");
      const eqIdx = line.indexOf("=");
      const idx = colonIdx > 0 && (eqIdx < 0 || colonIdx < eqIdx) ? colonIdx : eqIdx;
      if (idx > 0) {
        const k = line.slice(0, idx).trim();
        const v = line.slice(idx + 1).trim();
        if (k) headers[k] = v;
      }
    });

    return {
      id: cleanMcpId,
      description:
        customDesc.trim() ||
        (customTransport === "stdio"
          ? `Stdio MCP server (${customCommand.trim() || "npx"} ${args.slice(0, 2).join(" ")})`.trim()
          : `Remote MCP server (${customUrl.trim() || customTransport})`),
      transport: customTransport,
      command: customTransport === "stdio" ? customCommand.trim() || "npx" : undefined,
      args: customTransport === "stdio" ? args : [],
      cwd: customTransport === "stdio" && customCwd.trim() ? customCwd.trim() : null,
      url: customTransport !== "stdio" ? customUrl.trim() : null,
      headers: customTransport !== "stdio" ? headers : {},
      env,
    };
  };

  const upsertStagedMcps = (
    incoming: MCPServerSpec[],
    scope: "embedded" | "independent" = newMcpScope
  ) => {
    setStagedMcps((prev) => {
      const map = new Map(prev.map((entry) => [`${entry.scope}:${entry.spec.id}`, entry]));
      incoming.forEach((srv) => map.set(`${scope}:${srv.id}`, { spec: srv, scope }));
      return Array.from(map.values());
    });
  };

  const handleToggleStagedScope = (entry: StagedMcpItem) => {
    const nextScope: "embedded" | "independent" =
      entry.scope === "embedded" ? "independent" : "embedded";
    setStagedMcps((prev) => {
      const filtered = prev.filter(
        (m) =>
          !(m.scope === entry.scope && m.spec.id === entry.spec.id) &&
          !(m.scope === nextScope && m.spec.id === entry.spec.id)
      );
      return [...filtered, { spec: entry.spec, scope: nextScope }];
    });
  };

  const handleStageQuickForm = () => {
    setErrorMsg(null);
    const spec = parseQuickFormMcp();
    if (!spec) {
      setErrorMsg("Enter a custom MCP Server ID before staging.");
      return;
    }
    if (spec.transport !== "stdio" && !spec.url) {
      setErrorMsg("Enter an Endpoint URL for remote sse/http MCP servers.");
      return;
    }
    upsertStagedMcps([spec], newMcpScope);
    setCustomId("");
    setCustomDesc("");
    setCustomArgsText("");
    setCustomCwd("");
    setCustomUrl("");
    setCustomHeadersText("");
    setCustomEnvText("");
  };

  const handleStageJson = () => {
    setErrorMsg(null);
    try {
      const parsed = parseMcpServersPayload(mcpJsonInput, {
        autoReplacePathPlaceholder: autoReplacePlaceholder,
      });
      const specs = parsed.map(({ _hasExplicitDescription, ...rest }) => rest);
      upsertStagedMcps(specs, newMcpScope);
      setMcpJsonInput("");
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Invalid MCP JSON");
    }
  };

  const handleToggleCatalogItem = (item: MCPCatalogItem) => {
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
    const isAlreadyStagedInScope = stagedMcps.some(
      (m) => m.spec.id === item.id && m.scope === newMcpScope
    );
    if (isAlreadyStagedInScope) {
      setStagedMcps((prev) =>
        prev.filter((m) => !(m.spec.id === item.id && m.scope === newMcpScope))
      );
    } else {
      upsertStagedMcps([cleanSpec], newMcpScope);
    }
  };

  const handleSubmit = () => {
    setErrorMsg(null);
    const cleanName = name.trim();
    const cleanId = slugifyAgentId(agentId || cleanName);
    if (!cleanName || !cleanId) {
      setErrorMsg("Please enter a valid Agent Name and Agent ID.");
      return;
    }

    const collidingAgentNodes = new Set([
      blueprint.orchestrator.id,
      ...blueprint.subagents.map((s) => s.id),
      ...blueprint.skills.map((sk) => sk.id),
      ...blueprint.hooks.map((h) => h.id),
    ]);
    if (collidingAgentNodes.has(cleanId)) {
      setErrorMsg(
        `Agent ID '${cleanId}' is already used by an orchestrator, subagent, skill, or hook. (Sharing an ID with an MCP server is allowed.)`
      );
      return;
    }

    let finalStaged: StagedMcpItem[] = [...stagedMcps];
    // Auto-stage pending Quick Form or JSON input if user filled it out without clicking Stage
    if (mcpTab === "form" && customId.trim()) {
      const pending = parseQuickFormMcp();
      if (pending) {
        if (pending.transport !== "stdio" && !pending.url) {
          setErrorMsg("Enter an Endpoint URL for the custom remote MCP server.");
          return;
        }
        const map = new Map(finalStaged.map((m) => [`${m.scope}:${m.spec.id}`, m]));
        map.set(`${newMcpScope}:${pending.id}`, { spec: pending, scope: newMcpScope });
        finalStaged = Array.from(map.values());
      }
    } else if (mcpTab === "json" && mcpJsonInput.trim()) {
      try {
        const parsed = parseMcpServersPayload(mcpJsonInput, {
          autoReplacePathPlaceholder: autoReplacePlaceholder,
        });
        const map = new Map(finalStaged.map((m) => [`${m.scope}:${m.spec.id}`, m]));
        parsed.forEach(({ _hasExplicitDescription, ...rest }) =>
          map.set(`${newMcpScope}:${rest.id}`, { spec: rest, scope: newMcpScope })
        );
        finalStaged = Array.from(map.values());
      } catch (err: unknown) {
        setErrorMsg(err instanceof Error ? err.message : "Invalid MCP JSON");
        return;
      }
    }

    const embeddedMap = new Map<string, MCPServerSpec>();
    const independentMap = new Map<string, MCPServerSpec>();
    for (const item of finalStaged) {
      if (item.scope === "embedded") {
        embeddedMap.set(item.spec.id, item.spec);
      } else {
        independentMap.set(item.spec.id, item.spec);
      }
    }
    const embeddedSpecs = Array.from(embeddedMap.values());
    const newIndependentMcps = Array.from(independentMap.values());

    const allAssignedIndependentIds = Array.from(
      new Set([...selectedExistingMcpIds, ...newIndependentMcps.map((m) => m.id)])
    );

    const newSubagent: SubagentSpec = {
      id: cleanId,
      name: cleanName,
      role_id: selectedRole ? selectedRole.id : null,
      role: selectedRole
        ? ""
        : role.trim() || `Handles ${cleanName} responsibilities`,
      model,
      system_prompt:
        systemPrompt.trim() ||
        `You are ${cleanId} (${cleanName}). Execute your delegated responsibility cleanly and return a concise summary.`,
      tools,
      mcp_servers: allAssignedIndependentIds,
      embedded_mcp_servers: embeddedSpecs,
      permissions: {
        allow_write: allowWrite,
        allow_shell: allowShell,
        allow_network: allowNetwork,
        allowed_commands: [...allowedCommands],
        blocked_commands: [...blockedCommands],
      },
      max_turns: Math.max(1, Number(maxTurns) || 15),
    };

    onCreateAgent({
      subagent: newSubagent,
      newIndependentMcps,
      connectFromOrchestrator,
    });
  };

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-4xl max-h-[90vh] flex flex-col rounded-2xl bg-slate-900 border border-cyan-700/60 shadow-2xl text-xs overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between bg-slate-950/60">
          <div>
            <div className="text-sm font-bold text-white flex items-center gap-2">
              <Bot className="w-4 h-4 text-cyan-400" />
              Create Subagent + MCP Integration
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              Configure a new subagent, tools, permissions, and attached MCP servers in one step (agent IDs can match MCP IDs like <code>ted-executor</code>).
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-white p-1 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 grid grid-cols-1 md:grid-cols-2 gap-5">
          {/* Left Column: Agent Configuration */}
          <div className="space-y-3">
            <div className="text-[11px] font-bold uppercase tracking-wider text-cyan-300 flex items-center gap-1.5">
              <Bot className="w-3.5 h-3.5" />
              1. Agent Configuration
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-slate-400 mb-1">Agent Name *</label>
                <input
                  value={name}
                  onChange={(e) => {
                    const next = e.target.value;
                    setName(next);
                    if (!idTouched) {
                      setAgentId(slugifyAgentId(next));
                    }
                  }}
                  placeholder="TED Executor Agent"
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Agent ID / Slug *</label>
                <input
                  value={agentId}
                  onChange={(e) => {
                    setIdTouched(true);
                    setAgentId(e.target.value);
                  }}
                  placeholder="ted-executor"
                  className="w-full bg-slate-950 border border-cyan-700/60 rounded-lg px-2.5 py-1.5 font-mono text-cyan-300"
                />
              </div>
            </div>

            <div>
              <label className="block text-slate-400 mb-1">
                Reusable Role (Optional)
              </label>
              <select
                value={selectedRoleId}
                onChange={(e) => handleRolePickerChange(e.target.value)}
                className="w-full bg-slate-950 border border-teal-800/60 rounded-lg px-2.5 py-1.5 text-[11px] text-teal-200 focus:outline-none focus:border-teal-500"
              >
                <option value="">Custom (Unlinked free-text role)</option>
                {blueprintRoles.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.id})
                  </option>
                ))}
              </select>
            </div>

            {selectedRole ? (
              <div className="p-2.5 rounded-lg bg-teal-950/35 border border-teal-700/50 space-y-1">
                <div className="flex items-center justify-between text-[10px]">
                  <span className="font-bold uppercase tracking-wider text-teal-300">
                    Linked Role Preview
                  </span>
                  <span className="font-mono text-teal-200">
                    {selectedRole.id}
                  </span>
                </div>
                <div className="text-[11px] text-slate-200">
                  {selectedRole.description?.trim() ? (
                    selectedRole.description
                  ) : (
                    <span className="text-slate-400 italic">
                      No routing description configured on this Role.
                    </span>
                  )}
                </div>
              </div>
            ) : (
              <div>
                <label className="block text-slate-400 mb-1">
                  Role / Specialty
                </label>
                <input
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  placeholder="Executes TED queries via ted-executor MCP"
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5"
                />
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-slate-400 mb-1">Model Tier / Native Model</label>
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2 py-1.5 font-mono text-cyan-300 text-[11px]"
                >
                  <optgroup label="Abstract Tiers">
                    {(["reasoning", "coding", "fast", "default"] as const).map((tier) => (
                      <option key={tier} value={tier}>
                        {tier} → {harnessModels?.tier_map?.[canonicalModelHarness(targetHarness)]?.[tier] || tier}
                      </option>
                    ))}
                  </optgroup>
                  <optgroup label="Native Models">
                    {(harnessModels?.native_models?.[canonicalModelHarness(targetHarness)] || []).map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label}
                      </option>
                    ))}
                  </optgroup>
                </select>
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Max Turns</label>
                <input
                  type="number"
                  min={1}
                  value={maxTurns}
                  onChange={(e) => setMaxTurns(Number(e.target.value) || 15)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5"
                />
              </div>
            </div>

            <div>
              <label className="block text-slate-400 mb-1">Allowed Tools</label>
              <div className="flex flex-wrap gap-1.5">
                {AVAILABLE_AGENT_TOOLS.map((t) => {
                  const active = tools.includes(t);
                  return (
                    <button
                      key={t}
                      type="button"
                      onClick={() =>
                        setTools((prev) =>
                          prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]
                        )
                      }
                      className={`px-2 py-0.5 rounded border font-mono text-[10px] cursor-pointer ${
                        active
                          ? "bg-cyan-950/80 border-cyan-500 text-cyan-200 font-semibold"
                          : "bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700"
                      }`}
                    >
                      {t}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex items-center flex-wrap gap-4 pt-1">
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowWrite}
                  onChange={(e) => setAllowWrite(e.target.checked)}
                />
                <span>Allow Write</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowShell}
                  onChange={(e) => setAllowShell(e.target.checked)}
                />
                <span>Allow Shell</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowNetwork}
                  onChange={(e) => setAllowNetwork(e.target.checked)}
                />
                <span>Allow Network</span>
              </label>
            </div>

            <ShellCommandsPolicyEditor
              allowedCommands={allowedCommands}
              blockedCommands={blockedCommands}
              allowShell={allowShell}
              accent="cyan"
              compact
              onChange={({ allowed_commands, blocked_commands }) => {
                setAllowedCommands(allowed_commands);
                setBlockedCommands(blocked_commands);
              }}
            />

            <div>
              <label className="block text-slate-400 mb-1">System Prompt</label>
              <textarea
                rows={4}
                value={systemPrompt}
                onChange={(e) => setSystemPrompt(e.target.value)}
                placeholder="Instructions for this subagent..."
                className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 font-mono text-[11px]"
              />
            </div>

            <label className="flex items-center gap-2 cursor-pointer p-2 rounded-lg bg-slate-950 border border-slate-800">
              <input
                type="checkbox"
                checked={connectFromOrchestrator}
                onChange={(e) => setConnectFromOrchestrator(e.target.checked)}
              />
              <span>
                Connect workflow handoff edge from{" "}
                <code className="text-indigo-300">{blueprint.orchestrator.id}</code>
              </span>
            </label>
          </div>

          {/* Right Column: MCP Server Configuration */}
          <div className="space-y-3">
            <div className="text-[11px] font-bold uppercase tracking-wider text-purple-300 flex items-center gap-1.5">
              <Wrench className="w-3.5 h-3.5" />
              2. MCP Server Configuration
            </div>

            {/* Existing Blueprint Independent MCPs */}
            {(blueprint.mcp_servers || []).length > 0 && (
              <div className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 space-y-1.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Existing Independent MCPs (Shared Canvas Nodes)
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(blueprint.mcp_servers || []).map((srv) => {
                    const checked = selectedExistingMcpIds.includes(srv.id);
                    return (
                      <label
                        key={srv.id}
                        className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-md border cursor-pointer font-mono text-[10px] ${
                          checked
                            ? "bg-purple-950/70 border-purple-500 text-purple-200"
                            : "bg-slate-900 border-slate-800 text-slate-300"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setSelectedExistingMcpIds((prev) =>
                              prev.includes(srv.id)
                                ? prev.filter((x) => x !== srv.id)
                                : [...prev, srv.id]
                            )
                          }
                          className="accent-purple-500"
                        />
                        {srv.id}
                        <span className="text-[9px] text-slate-400 uppercase">{srv.transport}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Add / Pick MCP Tabs with Scope Toggle */}
            <div className="p-3 rounded-xl bg-slate-950 border border-purple-800/50 space-y-2.5">
              <div className="space-y-1">
                <div className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                  Target MCP Scope for Added Servers
                </div>
                <div className="grid grid-cols-2 gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800">
                  <button
                    type="button"
                    onClick={() => setNewMcpScope("embedded")}
                    className={`py-1 px-2 rounded text-[10px] font-semibold cursor-pointer transition-colors ${
                      newMcpScope === "embedded"
                        ? "bg-purple-600 text-white"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Embedded (Private to this Agent)
                  </button>
                  <button
                    type="button"
                    onClick={() => setNewMcpScope("independent")}
                    className={`py-1 px-2 rounded text-[10px] font-semibold cursor-pointer transition-colors ${
                      newMcpScope === "independent"
                        ? "bg-cyan-600 text-white"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Independent (Shared Canvas Node)
                  </button>
                </div>
              </div>

              <div className="flex items-center gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800">
                <button
                  type="button"
                  onClick={() => setMcpTab("form")}
                  className={`flex-1 py-1 rounded text-[11px] font-semibold cursor-pointer flex items-center justify-center gap-1 ${
                    mcpTab === "form"
                      ? "bg-purple-600 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Plus className="w-3 h-3" /> Quick Form
                </button>
                <button
                  type="button"
                  onClick={() => setMcpTab("json")}
                  className={`flex-1 py-1 rounded text-[11px] font-semibold cursor-pointer flex items-center justify-center gap-1 ${
                    mcpTab === "json"
                      ? "bg-purple-600 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Code2 className="w-3 h-3" /> Paste JSON
                </button>
                <button
                  type="button"
                  onClick={() => setMcpTab("catalog")}
                  className={`flex-1 py-1 rounded text-[11px] font-semibold cursor-pointer flex items-center justify-center gap-1 ${
                    mcpTab === "catalog"
                      ? "bg-purple-600 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Database className="w-3 h-3" /> Catalog ({catalogMcps.length})
                </button>
              </div>

              {mcpTab === "catalog" && (
                <div className="space-y-2">
                  <div className="flex items-center gap-1.5 bg-slate-900 border border-slate-800 rounded px-2 py-1">
                    <Search className="w-3 h-3 text-slate-400" />
                    <input
                      value={catalogFilter}
                      onChange={(e) => setCatalogFilter(e.target.value)}
                      placeholder="Filter presets & host-detected MCPs..."
                      className="w-full bg-transparent text-[11px] focus:outline-none"
                    />
                  </div>
                  <div className="max-h-52 overflow-y-auto space-y-1">
                    {filteredCatalog.map((item) => {
                      const staged = stagedMcps.some(
                        (m) => m.spec.id === item.id && m.scope === newMcpScope
                      );
                      return (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() => handleToggleCatalogItem(item)}
                          className={`w-full text-left px-2 py-1.5 rounded border cursor-pointer ${
                            staged
                              ? "bg-purple-950/70 border-purple-500"
                              : "bg-slate-900 border-slate-800 hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <span className="font-mono text-[11px] text-purple-200 font-semibold">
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
                      );
                    })}
                  </div>
                </div>
              )}

              {mcpTab === "form" && (
                <div className="space-y-2">
                  <div className="grid grid-cols-3 gap-2">
                    <div className="col-span-2">
                      <label className="block text-[10px] text-slate-400 mb-0.5">
                        MCP Server ID
                      </label>
                      <input
                        value={customId}
                        onChange={(e) => setCustomId(e.target.value)}
                        placeholder="ted-executor"
                        className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px] text-purple-200"
                      />
                    </div>
                    <div>
                      <label className="block text-[10px] text-slate-400 mb-0.5">Transport</label>
                      <select
                        value={customTransport}
                        onChange={(e) =>
                          setCustomTransport(e.target.value as "stdio" | "sse" | "http")
                        }
                        className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px]"
                      >
                        <option value="stdio">stdio</option>
                        <option value="http">http</option>
                        <option value="sse">sse</option>
                      </select>
                    </div>
                  </div>
                  <div>
                    <label className="block text-[10px] text-slate-400 mb-0.5">Description</label>
                    <input
                      value={customDesc}
                      onChange={(e) => setCustomDesc(e.target.value)}
                      placeholder="Optional description"
                      className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 text-[11px]"
                    />
                  </div>
                  {customTransport === "stdio" ? (
                    <>
                      <div className="grid grid-cols-3 gap-2">
                        <div>
                          <label className="block text-[10px] text-slate-400 mb-0.5">Command</label>
                          <input
                            value={customCommand}
                            onChange={(e) => setCustomCommand(e.target.value)}
                            placeholder={"npx, python, or ${WORKSPACE}/.venv/Scripts/python.exe"}
                            title="Executable command or path (supports ${WORKSPACE})"
                            className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px]"
                          />
                        </div>
                        <div className="col-span-2">
                          <div className="flex items-center justify-between mb-0.5">
                            <label className="text-[10px] text-slate-400">
                              Working Directory (<code>cwd</code>)
                            </label>
                            <button
                              type="button"
                              onClick={() => setCustomCwd("${WORKSPACE}")}
                              className="px-1 py-0.2 rounded bg-purple-950 hover:bg-purple-900 border border-purple-700/60 text-purple-200 text-[9px] font-mono cursor-pointer"
                            >
                              + {"${WORKSPACE}"}
                            </button>
                          </div>
                          <input
                            value={customCwd}
                            onChange={(e) => setCustomCwd(e.target.value)}
                            placeholder={"D:\\Python_Projects\\App or ${WORKSPACE}"}
                            className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px]"
                          />
                        </div>
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-400 mb-0.5">
                          Arguments (one per line)
                        </label>
                        <textarea
                          rows={3}
                          value={customArgsText}
                          onChange={(e) => setCustomArgsText(e.target.value)}
                          placeholder={"D:\\Python_Projects\\App\\mcp_server.py"}
                          className="w-full bg-slate-900 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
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
                          value={customUrl}
                          onChange={(e) => setCustomUrl(e.target.value)}
                          placeholder="https://mcp.internal.company.com/sse"
                          className="w-full bg-slate-900 border border-slate-800 rounded px-2 py-1 font-mono text-[11px]"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-400 mb-0.5">
                          HTTP Headers (<code>Header-Name: value</code>)
                        </label>
                        <textarea
                          rows={2}
                          value={customHeadersText}
                          onChange={(e) => setCustomHeadersText(e.target.value)}
                          placeholder={"Authorization: Bearer ${TOKEN}"}
                          className="w-full bg-slate-900 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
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
                      value={customEnvText}
                      onChange={(e) => setCustomEnvText(e.target.value)}
                      placeholder={"PYTHONUNBUFFERED=1"}
                      className="w-full bg-slate-900 border border-slate-800 rounded p-1.5 font-mono text-[10px]"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={handleStageQuickForm}
                    className="w-full py-1.5 rounded-lg bg-purple-700 hover:bg-purple-600 text-white font-semibold text-[11px] cursor-pointer"
                  >
                    + Stage Custom MCP
                  </button>
                </div>
              )}

              {mcpTab === "json" && (
                <div className="space-y-2">
                  <textarea
                    rows={8}
                    spellCheck={false}
                    value={mcpJsonInput}
                    onChange={(e) => {
                      setMcpJsonInput(e.target.value);
                      setErrorMsg(null);
                    }}
                    placeholder={`{\n  "mcpServers": {\n    "ted-executor": {\n      "command": "python",\n      "args": ["D:\\\\Python_Projects\\\\..."],\n      "cwd": "D:\\\\Python_Projects\\\\..."\n    }\n  }\n}`}
                    className="w-full bg-slate-900 border border-slate-800 rounded-lg p-2.5 font-mono text-[10px] text-emerald-300 leading-relaxed focus:outline-none focus:border-purple-500"
                  />
                  <label className="flex items-center gap-2 text-[10px] text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={autoReplacePlaceholder}
                      onChange={(e) => setAutoReplacePlaceholder(e.target.checked)}
                      className="accent-purple-500"
                    />
                    Auto-replace <code>/path/to/directory</code> placeholders with{" "}
                    <code>{"${WORKSPACE}"}</code>
                  </label>
                  <button
                    type="button"
                    onClick={handleStageJson}
                    className="w-full py-1.5 rounded-lg bg-purple-700 hover:bg-purple-600 text-white font-semibold text-[11px] cursor-pointer"
                  >
                    Parse &amp; Stage MCP(s)
                  </button>
                </div>
              )}
            </div>

            {/* Staged / Selected Summary */}
            <div className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 space-y-1.5">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Staged New MCPs ({stagedMcps.length})
              </div>
              {stagedMcps.length === 0 ? (
                <div className="text-[10px] text-slate-500">
                  No new MCPs staged yet (any fields left in Quick Form / JSON tab will also be staged with the active scope on submit).
                </div>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {stagedMcps.map((entry) => (
                    <span
                      key={`${entry.scope}:${entry.spec.id}`}
                      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md border font-mono text-[10px] ${
                        entry.scope === "embedded"
                          ? "bg-purple-950/80 border-purple-500/60 text-purple-200"
                          : "bg-cyan-950/70 border-cyan-500/60 text-cyan-200"
                      }`}
                    >
                      {entry.spec.id}
                      <button
                        type="button"
                        onClick={() => handleToggleStagedScope(entry)}
                        title="Click to toggle between Embedded (Private) and Independent (Shared)"
                        className={`text-[9px] font-sans font-bold px-1 rounded cursor-pointer ${
                          entry.scope === "embedded"
                            ? "bg-purple-700/80 text-white hover:bg-purple-600"
                            : "bg-cyan-700/80 text-white hover:bg-cyan-600"
                        }`}
                      >
                        {entry.scope === "embedded" ? "Embedded" : "Independent"}
                      </button>
                      <span className="text-[9px] text-slate-300 uppercase">
                        {entry.spec.transport}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setStagedMcps((prev) =>
                            prev.filter(
                              (x) =>
                                !(
                                  x.scope === entry.scope &&
                                  x.spec.id === entry.spec.id
                                )
                            )
                          )
                        }
                        className="text-slate-400 hover:text-rose-300 cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        {errorMsg && (
          <div className="mx-5 mb-3 p-2.5 rounded-lg bg-rose-950/70 border border-rose-700/70 text-rose-200 text-[11px]">
            {errorMsg}
          </div>
        )}

        <div className="px-5 py-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="px-3.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            className="px-4 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-semibold cursor-pointer inline-flex items-center gap-1.5"
          >
            <Plus className="w-3.5 h-3.5" />
            Create Agent + MCP
          </button>
        </div>
      </div>
    </div>
  );
};
