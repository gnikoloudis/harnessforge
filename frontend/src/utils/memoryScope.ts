import type {
  AgentArchitecture,
  AgentMemoryBinding,
  MCPServerSpec,
  MemoryAccessMode,
  MemoryFlowSpec,
  MemoryFlowTrigger,
  MemoryFlowType,
  MemoryStoreSpec,
} from "../types";
import {
  findIndependentMcpPositionNearAgent,
  getSafeMcpLayoutKey,
  type AgentKind,
} from "./mcpScope";

// Mirrors backend MEMORY_PRELOAD_MAX_SEED_BYTES and should_preload_memory_store() in backend/app/schemas/blueprint.py.
export const MEMORY_PRELOAD_MAX_SEED_BYTES = 65536;

export function shouldPreloadMemoryStore(store: MemoryStoreSpec): boolean {
  if (store.backend !== "file") return false;
  if (store.preload_in_context === false) return false;
  if (store.preload_in_context === true) return true;
  if (store.format === "json") return false;
  if (store.kind === "working" || store.lifetime === "session") return false;
  const seedBytes = new TextEncoder().encode(store.seed_content || "").length;
  return seedBytes <= MEMORY_PRELOAD_MAX_SEED_BYTES;
}

export interface MemoryTemplatePreset {
  templateId:
    | "project-knowledge"
    | "episodic-lessons"
    | "session-scratchpad"
    | "knowledge-graph-mcp"
    | "obsidian-vault-mcp";
  label: string;
  shortDesc: string;
  requiresMemoryKgMcp?: boolean;
  requiredMcpPreset?: MCPServerSpec;
  spec: MemoryStoreSpec;
}

export function cloneMcpServerSpec(srv: MCPServerSpec): MCPServerSpec {
  return {
    id: srv.id,
    description: srv.description || "",
    transport: srv.transport || "stdio",
    command: srv.command ?? null,
    args: [...(srv.args || [])],
    cwd: srv.cwd ?? null,
    url: srv.url ?? null,
    headers: { ...(srv.headers || {}) },
    env: { ...(srv.env || {}) },
  };
}

export const MEMORY_KG_MCP_PRESET: MCPServerSpec = {
  id: "memory-kg",
  description:
    "Knowledge Graph Memory Server. Persists entities, relations, and semantic observations across sessions.",
  transport: "stdio",
  command: "npx",
  args: ["-y", "@modelcontextprotocol/server-memory"],
  cwd: null,
  url: null,
  headers: {},
  env: {},
};

export const MEMORY_SQLITE_MCP_PRESET: MCPServerSpec = {
  id: "memory-sqlite",
  description:
    "SQLite Persistent Memory Server. Stores structured episodic logs and architectural state in local SQLite.",
  transport: "stdio",
  command: "uvx",
  args: ["mcp-server-sqlite", "--db-path", ".harness-eval/memory.db"],
  cwd: null,
  url: null,
  headers: {},
  env: {},
};

export const MEMORY_MEM0_MCP_PRESET: MCPServerSpec = {
  id: "memory-mem0",
  description:
    "Mem0 Vector Memory Server. Semantic recall and long-term cross-session memory retrieval.",
  transport: "stdio",
  command: "uvx",
  args: ["mem0-mcp-server"],
  cwd: null,
  url: null,
  headers: {},
  env: { MEM0_API_KEY: "" },
};

export const MEMORY_OBSIDIAN_VAULT_MCP_PRESET: MCPServerSpec = {
  id: "memory-obsidian-vault",
  description:
    "Obsidian Vault Direct Filesystem Memory Server (MCPVault). Reads and writes Markdown notes, frontmatter, and wikilinks directly in a local Obsidian vault without requiring the Obsidian desktop app to be open.",
  transport: "stdio",
  command: "npx",
  args: ["-y", "@bitbonsai/mcpvault@latest", "${OBSIDIAN_VAULT_PATH}"],
  cwd: null,
  url: null,
  headers: {},
  env: { OBSIDIAN_VAULT_PATH: "" },
};

export const MEMORY_OBSIDIAN_REST_MCP_PRESET: MCPServerSpec = {
  id: "memory-obsidian-rest",
  description:
    "Obsidian Local REST API Memory Server (mcp-obsidian). Connects to a running Obsidian desktop vault via the Local REST API community plugin for live search, notes, and frontmatter access.",
  transport: "stdio",
  command: "uvx",
  args: ["mcp-obsidian"],
  cwd: null,
  url: null,
  headers: {},
  env: {
    OBSIDIAN_API_KEY: "",
    OBSIDIAN_HOST: "127.0.0.1",
    OBSIDIAN_PORT: "27124",
  },
};

export type MemoryStorageTypeId =
  | "file_markdown"
  | "file_json"
  | "native"
  | "mcp_obsidian_vault"
  | "mcp_obsidian_rest"
  | "mcp_kg"
  | "mcp_sqlite"
  | "mcp_mem0"
  | "mcp_custom";

export interface MemoryStorageTypeOption {
  id: MemoryStorageTypeId;
  label: string;
  pill: string;
  shortDesc: string;
}

export const MEMORY_STORAGE_TYPE_OPTIONS: MemoryStorageTypeOption[] = [
  {
    id: "file_markdown",
    label: "Workspace Markdown File",
    pill: "File · MD",
    shortDesc: "Project-relative Markdown file tracked or seeded in workspace",
  },
  {
    id: "file_json",
    label: "Workspace JSON File",
    pill: "File · JSON",
    shortDesc: "Structured JSON file (ideal for session scratchpads and state logs)",
  },
  {
    id: "native",
    label: "Harness Native Memory",
    pill: "Native",
    shortDesc: "Compiled harness-native memory scope (e.g. CLAUDE.md / GEMINI.md)",
  },
  {
    id: "mcp_obsidian_vault",
    label: "Obsidian Vault (MCPVault)",
    pill: "Obsidian Vault",
    shortDesc: "Single-box inline MCP reading/writing local Obsidian Markdown vault",
  },
  {
    id: "mcp_obsidian_rest",
    label: "Obsidian Local REST API (MCP)",
    pill: "Obsidian REST",
    shortDesc: "Single-box inline MCP connected to running Obsidian Local REST plugin",
  },
  {
    id: "mcp_kg",
    label: "Knowledge Graph (MCP)",
    pill: "Knowledge Graph",
    shortDesc: "Single-box inline MCP (@modelcontextprotocol/server-memory)",
  },
  {
    id: "mcp_sqlite",
    label: "SQLite Database (MCP)",
    pill: "SQLite MCP",
    shortDesc: "Single-box inline MCP (mcp-server-sqlite)",
  },
  {
    id: "mcp_mem0",
    label: "Mem0 Vector Store (MCP)",
    pill: "Mem0",
    shortDesc: "Single-box inline MCP semantic vector memory server",
  },
  {
    id: "mcp_custom",
    label: "Custom MCP Memory Server",
    pill: "Custom MCP",
    shortDesc: "Single-box inline MCP with custom command, args, and environment",
  },
];

export function getEffectiveMemoryMcpId(
  store: Pick<MemoryStoreSpec, "mcp_server" | "mcp_server_id">
): string | null {
  const inlineId = store.mcp_server?.id?.trim();
  if (inlineId) return inlineId;
  const legacyId = store.mcp_server_id?.trim();
  return legacyId || null;
}

export function detectMemoryStorageType(store: MemoryStoreSpec): MemoryStorageTypeId {
  if (store.backend === "file") {
    return store.format === "json" ? "file_json" : "file_markdown";
  }
  if (store.backend === "native") {
    return "native";
  }
  const srv = store.mcp_server;
  const mcpId = (srv?.id || store.mcp_server_id || "").toLowerCase();
  const cmdArgs = `${srv?.command || ""} ${(srv?.args || []).join(" ")}`.toLowerCase();
  const envKeys = Object.keys(srv?.env || {}).map((k) => k.toUpperCase());

  if (
    mcpId.includes("obsidian-rest") ||
    cmdArgs.includes("mcp-obsidian") ||
    envKeys.includes("OBSIDIAN_API_KEY")
  ) {
    return "mcp_obsidian_rest";
  }
  if (
    mcpId.includes("obsidian") ||
    cmdArgs.includes("mcpvault") ||
    envKeys.includes("OBSIDIAN_VAULT_PATH")
  ) {
    return "mcp_obsidian_vault";
  }
  if (
    mcpId.includes("memory-kg") ||
    mcpId === "kg" ||
    cmdArgs.includes("server-memory")
  ) {
    return "mcp_kg";
  }
  if (mcpId.includes("sqlite") || cmdArgs.includes("mcp-server-sqlite")) {
    return "mcp_sqlite";
  }
  if (
    mcpId.includes("mem0") ||
    cmdArgs.includes("mem0") ||
    envKeys.includes("MEM0_API_KEY")
  ) {
    return "mcp_mem0";
  }
  return "mcp_custom";
}

export function getMemoryStorageBadgeLabel(store: MemoryStoreSpec): string {
  const typeId = detectMemoryStorageType(store);
  return (
    MEMORY_STORAGE_TYPE_OPTIONS.find((opt) => opt.id === typeId)?.pill ||
    store.backend
  );
}

export function applyMemoryStorageType(
  store: MemoryStoreSpec,
  typeId: MemoryStorageTypeId
): MemoryStoreSpec {
  if (typeId === "file_markdown") {
    return {
      ...store,
      backend: "file",
      format: "markdown",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server: null,
      mcp_server_id: null,
      mcp_write_scope: null,
    };
  }
  if (typeId === "file_json") {
    return {
      ...store,
      backend: "file",
      format: "json",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server: null,
      mcp_server_id: null,
      mcp_write_scope: null,
    };
  }
  if (typeId === "native") {
    return {
      ...store,
      backend: "native",
      native_scope: store.native_scope || "project",
      mcp_server: null,
      mcp_server_id: null,
      mcp_write_scope: null,
    };
  }
  const presetMap: Partial<Record<MemoryStorageTypeId, MCPServerSpec>> = {
    mcp_obsidian_vault: MEMORY_OBSIDIAN_VAULT_MCP_PRESET,
    mcp_obsidian_rest: MEMORY_OBSIDIAN_REST_MCP_PRESET,
    mcp_kg: MEMORY_KG_MCP_PRESET,
    mcp_sqlite: MEMORY_SQLITE_MCP_PRESET,
    mcp_mem0: MEMORY_MEM0_MCP_PRESET,
  };
  const preset = presetMap[typeId];
  if (preset) {
    const cloned = cloneMcpServerSpec(preset);
    const isObsidian =
      typeId === "mcp_obsidian_vault" || typeId === "mcp_obsidian_rest";
    return {
      ...store,
      backend: "mcp",
      format: typeId === "mcp_kg" || typeId === "mcp_sqlite" ? store.format : "markdown",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server: cloned,
      mcp_server_id: cloned.id,
      mcp_write_scope: isObsidian ? store.mcp_write_scope || "AgentMemory" : null,
    };
  }
  const fallbackSrv: MCPServerSpec = store.mcp_server
    ? cloneMcpServerSpec(store.mcp_server)
    : {
        id: store.mcp_server_id?.trim() || `${store.id || "memory"}-mcp`,
        description: store.description || "Custom MCP memory backend",
        transport: "stdio",
        command: "npx",
        args: [],
        cwd: null,
        url: null,
        headers: {},
        env: {},
      };
  return {
    ...store,
    backend: "mcp",
    native_scope: null,
    auto_memory_enabled: null,
    mcp_server: fallbackSrv,
    mcp_server_id: fallbackSrv.id,
  };
}

export const MEMORY_TEMPLATES: MemoryTemplatePreset[] = [
  {
    templateId: "project-knowledge",
    label: "Project Knowledge",
    shortDesc: "Semantic file store · flushes on compact · /remember & /recall",
    spec: {
      id: "project-knowledge",
      name: "Project Knowledge Base",
      description:
        "Shared semantic knowledge base storing architecture invariants, domain conventions, and verified decisions.",
      backend: "file",
      kind: "semantic",
      lifetime: "persistent",
      path: null,
      format: "markdown",
      track_in_git: false,
      seed_content:
        "# Project Knowledge\n\nRecord durable architectural decisions, domain invariants, and verified findings here.\n",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server_id: null,
      mcp_write_scope: null,
      max_entries: null,
      retention_policy: null,
      flush_on_compact: true,
      flush_on_stop: false,
      auto_generate_skills: true,
    },
  },
  {
    templateId: "episodic-lessons",
    label: "Episodic Lessons",
    shortDesc: "Episodic file store · flushes on session stop",
    spec: {
      id: "episodic-lessons",
      name: "Episodic Lessons & Retrospectives",
      description:
        "Persistent episodic log capturing resolved bugs, root causes, and team lessons at session stop.",
      backend: "file",
      kind: "episodic",
      lifetime: "persistent",
      path: null,
      format: "markdown",
      track_in_git: false,
      seed_content:
        "# Episodic Lessons\n\nSummarize resolved defects, pitfalls avoided, and verification outcomes.\n",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server_id: null,
      mcp_write_scope: null,
      max_entries: null,
      retention_policy: null,
      flush_on_compact: false,
      flush_on_stop: true,
      auto_generate_skills: false,
    },
  },
  {
    templateId: "session-scratchpad",
    label: "Session Scratchpad",
    shortDesc: "Working JSON scratchpad · ephemeral session lifetime",
    spec: {
      id: "session-scratchpad",
      name: "Session Scratchpad",
      description:
        "Working-memory JSON scratchpad for intermediate plans, handoff checklists, and transient findings.",
      backend: "file",
      kind: "working",
      lifetime: "session",
      path: null,
      format: "json",
      track_in_git: false,
      seed_content: "{}\n",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server_id: null,
      mcp_write_scope: null,
      max_entries: null,
      retention_policy: null,
      flush_on_compact: false,
      flush_on_stop: false,
      auto_generate_skills: false,
    },
  },
  {
    templateId: "knowledge-graph-mcp",
    label: "Knowledge Graph MCP",
    shortDesc: "Self-contained MCP semantic graph (inline memory-kg)",
    spec: {
      id: "knowledge-graph-mcp",
      name: "Knowledge Graph Memory (MCP)",
      description:
        "Persistent semantic entity-relation knowledge graph backed by an embedded memory-kg MCP server.",
      backend: "mcp",
      kind: "semantic",
      lifetime: "persistent",
      path: null,
      format: "json",
      track_in_git: false,
      seed_content: "",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server_id: "memory-kg",
      mcp_server: cloneMcpServerSpec(MEMORY_KG_MCP_PRESET),
      mcp_write_scope: null,
      max_entries: null,
      retention_policy: null,
      flush_on_compact: false,
      flush_on_stop: false,
      auto_generate_skills: false,
    },
  },
  {
    templateId: "obsidian-vault-mcp",
    label: "Obsidian Vault MCP",
    shortDesc: "Self-contained Obsidian vault MCP · full reads, scoped writes",
    spec: {
      id: "obsidian-vault",
      name: "Obsidian Vault Memory",
      description:
        "Persistent Obsidian vault memory backed by embedded MCPVault; allows full-vault search/reads while scoping writes to a dedicated folder.",
      backend: "mcp",
      kind: "semantic",
      lifetime: "persistent",
      path: null,
      format: "markdown",
      track_in_git: false,
      seed_content: "",
      native_scope: null,
      auto_memory_enabled: null,
      mcp_server_id: "memory-obsidian-vault",
      mcp_server: cloneMcpServerSpec(MEMORY_OBSIDIAN_VAULT_MCP_PRESET),
      mcp_write_scope: "AgentMemory",
      max_entries: null,
      retention_policy: null,
      flush_on_compact: true,
      flush_on_stop: true,
      auto_generate_skills: true,
    },
  },
];

export function sanitizeMemorySlug(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/\.{2,}/g, "-")
    .replace(/^[._-]+|[._-]+$/g, "");
}

export function cloneMemoryStoreSpec(
  store: MemoryStoreSpec,
  overrideId?: string
): MemoryStoreSpec {
  return {
    id: overrideId !== undefined ? overrideId : store.id,
    name: store.name || (overrideId ?? store.id),
    description: store.description || "",
    backend: store.backend || "file",
    kind: store.kind || "semantic",
    lifetime: store.lifetime || "persistent",
    path: store.path ?? null,
    format: store.format || "markdown",
    track_in_git: Boolean(store.track_in_git),
    seed_content: store.seed_content || "",
    preload_in_context:
      store.preload_in_context === undefined ? null : store.preload_in_context,
    native_scope: store.native_scope ?? null,
    auto_memory_enabled:
      store.auto_memory_enabled === undefined ? null : store.auto_memory_enabled,
    mcp_server_id: store.mcp_server?.id ?? store.mcp_server_id ?? null,
    mcp_server: store.mcp_server ? cloneMcpServerSpec(store.mcp_server) : null,
    mcp_write_scope: store.mcp_write_scope ?? null,
    max_entries: store.max_entries ?? null,
    retention_policy: store.retention_policy ?? null,
    flush_on_compact: Boolean(store.flush_on_compact),
    flush_on_stop: Boolean(store.flush_on_stop),
    auto_generate_skills: Boolean(store.auto_generate_skills),
  };
}

export function createDefaultMemoryStore(
  id: string,
  overrides?: Partial<MemoryStoreSpec>
): MemoryStoreSpec {
  const inlineMcp = overrides?.mcp_server
    ? cloneMcpServerSpec(overrides.mcp_server)
    : null;
  return {
    id,
    name: overrides?.name ?? id,
    description: overrides?.description ?? "",
    backend: overrides?.backend ?? "file",
    kind: overrides?.kind ?? "semantic",
    lifetime: overrides?.lifetime ?? "persistent",
    path: overrides?.path ?? null,
    format: overrides?.format ?? "markdown",
    track_in_git: overrides?.track_in_git ?? false,
    seed_content: overrides?.seed_content ?? "",
    preload_in_context: overrides?.preload_in_context ?? null,
    native_scope: overrides?.native_scope ?? null,
    auto_memory_enabled: overrides?.auto_memory_enabled ?? null,
    mcp_server_id: inlineMcp?.id ?? overrides?.mcp_server_id ?? null,
    mcp_server: inlineMcp,
    mcp_write_scope: overrides?.mcp_write_scope ?? null,
    max_entries: overrides?.max_entries ?? null,
    retention_policy: overrides?.retention_policy ?? null,
    flush_on_compact: overrides?.flush_on_compact ?? false,
    flush_on_stop: overrides?.flush_on_stop ?? false,
    auto_generate_skills: overrides?.auto_generate_skills ?? false,
  };
}

function isBlueprintLike(val: unknown): val is AgentArchitecture {
  return Boolean(
    val &&
      typeof val === "object" &&
      "orchestrator" in val &&
      "subagents" in val
  );
}

/** Generate a unique memory slug against either a Blueprint or an iterable of existing IDs. */
export function getUniqueMemoryId(
  existingOrBlueprint: AgentArchitecture | Iterable<string>,
  preferredId = "memory-store"
): string {
  const taken = new Set<string>();
  if (isBlueprintLike(existingOrBlueprint)) {
    for (const m of existingOrBlueprint.memory_stores || []) taken.add(m.id);
    for (const pm of existingOrBlueprint.orchestrator.private_memory || []) {
      taken.add(pm.id);
    }
    for (const sa of existingOrBlueprint.subagents || []) {
      for (const pm of sa.private_memory || []) taken.add(pm.id);
    }
  } else {
    for (const id of existingOrBlueprint) taken.add(id);
  }

  const base = sanitizeMemorySlug(preferredId) || "memory-store";
  if (!taken.has(base)) return base;
  let suffix = 2;
  while (taken.has(`${base}-${suffix}`)) {
    suffix += 1;
  }
  return `${base}-${suffix}`;
}

/** Resolve the effective project-relative path matching backend `resolve_effective_memory_path`. */
export function defaultResolvedMemoryPath(
  store: Pick<MemoryStoreSpec, "id" | "backend" | "path" | "format">,
  ownerAgentId?: string | null
): string | null {
  if (store.backend === "file") {
    const trimmed = store.path?.trim();
    if (trimmed) return trimmed;
    const ext = store.format === "json" ? "json" : "md";
    const cleanId = store.id?.trim() || "memory";
    if (ownerAgentId?.trim()) {
      return `.harness-eval/memory/${ownerAgentId.trim()}/${cleanId}.${ext}`;
    }
    return `.harness-eval/memory/${cleanId}.${ext}`;
  }
  if (store.backend === "native") {
    const trimmed = store.path?.trim();
    return trimmed || null;
  }
  return null;
}

function updateAgentMemoryAccessList(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  updater: (curr: AgentMemoryBinding[]) => AgentMemoryBinding[]
): AgentArchitecture {
  if (agentKind === "orchestrator") {
    return {
      ...bp,
      orchestrator: {
        ...bp.orchestrator,
        memory_access: updater(bp.orchestrator.memory_access || []),
      },
    };
  }
  return {
    ...bp,
    subagents: bp.subagents.map((sa) =>
      sa.id === agentId
        ? { ...sa, memory_access: updater(sa.memory_access || []) }
        : sa
    ),
  };
}

function updateAgentPrivateMemoryList(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  updater: (curr: MemoryStoreSpec[]) => MemoryStoreSpec[]
): AgentArchitecture {
  if (agentKind === "orchestrator") {
    return {
      ...bp,
      orchestrator: {
        ...bp.orchestrator,
        private_memory: updater(bp.orchestrator.private_memory || []),
      },
    };
  }
  return {
    ...bp,
    subagents: bp.subagents.map((sa) =>
      sa.id === agentId
        ? { ...sa, private_memory: updater(sa.private_memory || []) }
        : sa
    ),
  };
}

export function getAgentPrivateMemories(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string
): MemoryStoreSpec[] {
  if (agentKind === "orchestrator") {
    return bp.orchestrator.private_memory || [];
  }
  return bp.subagents.find((sa) => sa.id === agentId)?.private_memory || [];
}

export function getAgentMemoryBinding(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  memoryId: string
): AgentMemoryBinding | null {
  const bindings =
    agentKind === "orchestrator"
      ? bp.orchestrator.memory_access || []
      : bp.subagents.find((sa) => sa.id === agentId)?.memory_access || [];
  return bindings.find((b) => b.memory_id === memoryId) || null;
}

export function ensureAgentHasSharedMcp(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  mcpServerId: string
): AgentArchitecture {
  const cleanMcpId = mcpServerId.trim();
  if (!cleanMcpId || !(bp.mcp_servers || []).some((m) => m.id === cleanMcpId)) {
    return bp;
  }

  if (agentKind === "orchestrator") {
    const shared = bp.orchestrator.mcp_servers || [];
    const embedded = bp.orchestrator.embedded_mcp_servers || [];
    if (shared.includes(cleanMcpId) || embedded.some((em) => em.id === cleanMcpId)) {
      return bp;
    }
    return {
      ...bp,
      orchestrator: {
        ...bp.orchestrator,
        mcp_servers: [...shared, cleanMcpId],
      },
    };
  }

  const target = (bp.subagents || []).find((sa) => sa.id === agentId);
  if (!target) {
    return bp;
  }
  const shared = target.mcp_servers || [];
  const embedded = target.embedded_mcp_servers || [];
  if (shared.includes(cleanMcpId) || embedded.some((em) => em.id === cleanMcpId)) {
    return bp;
  }
  return {
    ...bp,
    subagents: bp.subagents.map((sa) =>
      sa.id === agentId ? { ...sa, mcp_servers: [...shared, cleanMcpId] } : sa
    ),
  };
}

export function syncBoundAgentsBackingMcp(
  bp: AgentArchitecture,
  memoryId: string,
  mcpServerId: string | null
): AgentArchitecture {
  const cleanMcpId = mcpServerId?.trim() || "";
  if (!cleanMcpId || !(bp.mcp_servers || []).some((m) => m.id === cleanMcpId)) {
    return bp;
  }
  let nextBp = bp;
  for (const agent of getAgentsBoundToMemory(nextBp, memoryId)) {
    nextBp = ensureAgentHasSharedMcp(nextBp, agent.kind, agent.id, cleanMcpId);
  }
  return nextBp;
}

export function syncAllAgentsMcpForServer(
  bp: AgentArchitecture,
  mcpServerId: string
): AgentArchitecture {
  const cleanMcpId = mcpServerId.trim();
  if (!cleanMcpId || !(bp.mcp_servers || []).some((m) => m.id === cleanMcpId)) {
    return bp;
  }
  const matchingSharedIds = new Set(
    (bp.memory_stores || [])
      .filter(
        (s) =>
          s.backend === "mcp" &&
          !s.mcp_server &&
          s.mcp_server_id?.trim() === cleanMcpId
      )
      .map((s) => s.id)
  );

  const agentReferencesServer = (
    bindings: AgentMemoryBinding[] | undefined,
    privateMemories: MemoryStoreSpec[] | undefined
  ): boolean => {
    const privateList = privateMemories || [];
    const privateIds = new Set(privateList.map((pm) => pm.id));
    const usesShared = (bindings || []).some(
      (b) => matchingSharedIds.has(b.memory_id) && !privateIds.has(b.memory_id)
    );
    const usesPrivate = privateList.some(
      (pm) =>
        pm.backend === "mcp" &&
        !pm.mcp_server &&
        pm.mcp_server_id?.trim() === cleanMcpId
    );
    return usesShared || usesPrivate;
  };

  let nextBp = bp;
  if (
    agentReferencesServer(
      nextBp.orchestrator.memory_access,
      nextBp.orchestrator.private_memory
    )
  ) {
    nextBp = ensureAgentHasSharedMcp(
      nextBp,
      "orchestrator",
      nextBp.orchestrator.id,
      cleanMcpId
    );
  }
  for (const sa of nextBp.subagents || []) {
    if (agentReferencesServer(sa.memory_access, sa.private_memory)) {
      nextBp = ensureAgentHasSharedMcp(nextBp, "subagent", sa.id, cleanMcpId);
    }
  }
  return nextBp;
}

export function updateSharedMemoryStore(
  bp: AgentArchitecture,
  storeId: string,
  updater: (store: MemoryStoreSpec) => MemoryStoreSpec
): AgentArchitecture {
  const stores = bp.memory_stores || [];
  const idx = stores.findIndex((m) => m.id === storeId);
  if (idx < 0) return bp;
  const nextStore = updater(stores[idx]);
  const nextBp: AgentArchitecture = {
    ...bp,
    memory_stores: stores.map((m, i) => (i === idx ? nextStore : m)),
  };
  const cleanMcpId = !nextStore.mcp_server ? nextStore.mcp_server_id?.trim() || "" : "";
  if (nextStore.backend === "mcp" && cleanMcpId) {
    return syncBoundAgentsBackingMcp(nextBp, storeId, cleanMcpId);
  }
  return nextBp;
}

export const READONLY_MEMORY_GUIDANCE_RE =
  /\b(?:never\s+(?:mutate|modify|write\s+to)|without\s+modifying|read[- ]only|read\s+graph\s+context\s+only|do\s+not\s+(?:mutate|modify|write\s+to))\b/i;

export const SHARED_MEMORY_READONLY_ROLE_RE =
  /\b(?:read[- ]only\s+shared\s+memory|never\s+modify[^.\n]*shared\s+memory|never\s+mutate[^.\n]*shared\s+memory)\b/i;

const WRITE_MEMORY_GUIDANCE_RE =
  /\b(?:persist|record|promote|append|write|update|add\s+or\s+update)\b/i;

export function setAgentMemoryAccess(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  memoryId: string,
  access: MemoryAccessMode | "none",
  instructions?: string
): AgentArchitecture {
  const store =
    getAgentPrivateMemories(bp, agentKind, agentId).find((pm) => pm.id === memoryId) ||
    (bp.memory_stores || []).find((m) => m.id === memoryId);

  let nextBp = updateAgentMemoryAccessList(bp, agentKind, agentId, (curr) => {
    const existing = curr.find((b) => b.memory_id === memoryId);
    if (access === "none") {
      return curr.filter((b) => b.memory_id !== memoryId);
    }
    let nextInstructions: string;
    if (instructions !== undefined) {
      nextInstructions = instructions;
    } else if (existing) {
      const prevInstr = existing.instructions || "";
      if (
        existing.access === "read" &&
        access === "read_write" &&
        READONLY_MEMORY_GUIDANCE_RE.test(prevInstr)
      ) {
        nextInstructions =
          store?.backend === "mcp"
            ? "Query existing graph/MCP context and record only verified, concise, deduplicated entries."
            : "Recall prior context and persist only verified, concise, deduplicated decisions and findings.";
      } else if (
        existing.access === "read_write" &&
        access === "read" &&
        !READONLY_MEMORY_GUIDANCE_RE.test(prevInstr) &&
        WRITE_MEMORY_GUIDANCE_RE.test(prevInstr)
      ) {
        nextInstructions = "Consult prior context without modifying this read-only store.";
      } else {
        nextInstructions = prevInstr;
      }
    } else {
      nextInstructions = "";
    }
    if (existing) {
      return curr.map((b) =>
        b.memory_id === memoryId
          ? { ...b, access, instructions: nextInstructions }
          : b
      );
    }
    return [...curr, { memory_id: memoryId, access, instructions: nextInstructions }];
  });

  if (access !== "none") {
    const store =
      getAgentPrivateMemories(nextBp, agentKind, agentId).find(
        (pm) => pm.id === memoryId
      ) || (nextBp.memory_stores || []).find((m) => m.id === memoryId);
    const cleanMcpId = store && !store.mcp_server ? store.mcp_server_id?.trim() || "" : "";
    if (store && store.backend === "mcp" && cleanMcpId) {
      nextBp = ensureAgentHasSharedMcp(nextBp, agentKind, agentId, cleanMcpId);
    }
  }

  return nextBp;
}

export function cycleAgentMemoryAccess(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  memoryId: string
): AgentArchitecture {
  const existing = getAgentMemoryBinding(bp, agentKind, agentId, memoryId);
  const nextAccess: MemoryAccessMode | "none" = !existing
    ? "read"
    : existing.access === "read"
    ? "read_write"
    : "none";
  return setAgentMemoryAccess(bp, agentKind, agentId, memoryId, nextAccess);
}

export interface BoundAgentRef {
  kind: AgentKind;
  id: string;
  name: string;
  access: MemoryAccessMode;
  instructions: string;
}

export function getAgentsBoundToMemory(
  bp: AgentArchitecture,
  memoryId: string
): BoundAgentRef[] {
  const refs: BoundAgentRef[] = [];
  const orchHasShadowPrivate = (bp.orchestrator.private_memory || []).some(
    (pm) => pm.id === memoryId
  );
  if (!orchHasShadowPrivate) {
    const orchBinding = (bp.orchestrator.memory_access || []).find(
      (b) => b.memory_id === memoryId
    );
    if (orchBinding) {
      refs.push({
        kind: "orchestrator",
        id: bp.orchestrator.id,
        name: bp.orchestrator.name,
        access: orchBinding.access,
        instructions: orchBinding.instructions || "",
      });
    }
  }
  for (const sa of bp.subagents || []) {
    const hasShadowPrivate = (sa.private_memory || []).some(
      (pm) => pm.id === memoryId
    );
    if (hasShadowPrivate) continue;
    const binding = (sa.memory_access || []).find((b) => b.memory_id === memoryId);
    if (binding) {
      refs.push({
        kind: "subagent",
        id: sa.id,
        name: sa.name,
        access: binding.access,
        instructions: binding.instructions || "",
      });
    }
  }
  return refs;
}

export function findSharedMemoryPosition(
  bp: AgentArchitecture,
  anchorAgentId?: string
): { x: number; y: number } {
  const layout = bp.visual_layout?.nodes || {};
  const existingPositions = (bp.memory_stores || []).map((m, idx) => {
    return (
      layout[`memory:${m.id}`] || {
        x: 680,
        y: 440 + idx * 140,
      }
    );
  });

  let candidate = { x: 680, y: 440 };
  if (anchorAgentId) {
    let agentPos: { x: number; y: number } | undefined;
    if (anchorAgentId === bp.orchestrator.id) {
      agentPos =
        layout[`orchestrator:${anchorAgentId}`] ||
        layout[anchorAgentId] || { x: 380, y: 40 };
    } else {
      const idx = bp.subagents.findIndex((s) => s.id === anchorAgentId);
      agentPos =
        layout[`subagent:${anchorAgentId}`] ||
        layout[anchorAgentId] || {
          x: 100 + Math.max(0, idx) * 290,
          y: 230,
        };
    }
    candidate = {
      x: Math.round(agentPos.x + 310),
      y: Math.round(agentPos.y + 120),
    };
  } else {
    const mcpCount = (bp.mcp_servers || []).length;
    candidate = {
      x: 680,
      y: 300 + mcpCount * 140 + (mcpCount > 0 ? 40 : 0),
    };
  }

  let guard = 0;
  while (
    guard < 50 &&
    existingPositions.some(
      (p) => Math.abs(p.x - candidate.x) < 180 && Math.abs(p.y - candidate.y) < 105
    )
  ) {
    candidate = { x: candidate.x, y: candidate.y + 135 };
    guard += 1;
  }
  return candidate;
}

export function renameSharedMemoryInBlueprint(
  bp: AgentArchitecture,
  oldId: string,
  rawNewId: string
): { blueprint: AgentArchitecture; newId: string; error?: string } {
  const candidate = sanitizeMemorySlug(rawNewId);
  if (!candidate) {
    return {
      blueprint: bp,
      newId: oldId,
      error: "Memory store ID cannot be empty.",
    };
  }
  if (candidate === oldId) {
    return { blueprint: bp, newId: oldId };
  }
  const existing = bp.memory_stores || [];
  if (existing.some((m) => m.id === candidate && m.id !== oldId)) {
    return {
      blueprint: bp,
      newId: oldId,
      error: `Shared memory store '${candidate}' already exists.`,
    };
  }

  const nextLayout = { ...(bp.visual_layout?.nodes || {}) };
  const oldKey = `memory:${oldId}`;
  const newKey = `memory:${candidate}`;
  if (nextLayout[oldKey]) {
    nextLayout[newKey] = nextLayout[oldKey];
    delete nextLayout[oldKey];
  } else if (nextLayout[oldId]) {
    nextLayout[newKey] = nextLayout[oldId];
    const usedElsewhere =
      bp.orchestrator.id === oldId ||
      bp.subagents.some((s) => s.id === oldId) ||
      bp.skills.some((sk) => sk.id === oldId) ||
      bp.hooks.some((h) => h.id === oldId) ||
      (bp.mcp_servers || []).some((m) => m.id === oldId);
    if (!usedElsewhere) {
      delete nextLayout[oldId];
    }
  }

  const rewriteBindings = (
    bindings: AgentMemoryBinding[] | undefined,
    privateList: MemoryStoreSpec[] | undefined
  ): AgentMemoryBinding[] => {
    const privateIds = new Set((privateList || []).map((pm) => pm.id));
    if (privateIds.has(oldId)) {
      return bindings || [];
    }
    return (bindings || []).map((b) =>
      b.memory_id === oldId ? { ...b, memory_id: candidate } : b
    );
  };

  return {
    newId: candidate,
    blueprint: {
      ...bp,
      memory_stores: existing.map((m) =>
        m.id === oldId
          ? {
              ...m,
              id: candidate,
              name: m.name === oldId ? candidate : m.name,
            }
          : m
      ),
      ...(bp.memory_flows !== undefined
        ? {
            memory_flows: bp.memory_flows.map((f) => ({
              ...f,
              source_memory_id:
                f.source_memory_id === oldId ? candidate : f.source_memory_id,
              target_memory_id:
                f.target_memory_id === oldId ? candidate : f.target_memory_id,
            })),
          }
        : {}),
      orchestrator: {
        ...bp.orchestrator,
        memory_access: rewriteBindings(
          bp.orchestrator.memory_access,
          bp.orchestrator.private_memory
        ),
      },
      subagents: bp.subagents.map((sa) => ({
        ...sa,
        memory_access: rewriteBindings(sa.memory_access, sa.private_memory),
      })),
      visual_layout: { nodes: nextLayout },
    },
  };
}

export function removeSharedMemoryStore(
  bp: AgentArchitecture,
  memoryId: string
): AgentArchitecture {
  const nextLayout = { ...(bp.visual_layout?.nodes || {}) };
  delete nextLayout[`memory:${memoryId}`];
  const usedElsewhere =
    bp.orchestrator.id === memoryId ||
    bp.subagents.some((s) => s.id === memoryId) ||
    bp.skills.some((sk) => sk.id === memoryId) ||
    bp.hooks.some((h) => h.id === memoryId) ||
    (bp.mcp_servers || []).some((m) => m.id === memoryId);
  if (!usedElsewhere) {
    delete nextLayout[memoryId];
  }

  const stripBinding = (
    bindings: AgentMemoryBinding[] | undefined,
    privateList: MemoryStoreSpec[] | undefined
  ): AgentMemoryBinding[] => {
    if ((privateList || []).some((pm) => pm.id === memoryId)) {
      return bindings || [];
    }
    return (bindings || []).filter((b) => b.memory_id !== memoryId);
  };

  const remainingPrivateIds = new Set<string>();
  for (const pm of bp.orchestrator.private_memory || []) remainingPrivateIds.add(pm.id);
  for (const sa of bp.subagents || []) {
    for (const pm of sa.private_memory || []) remainingPrivateIds.add(pm.id);
  }

  return {
    ...bp,
    memory_stores: (bp.memory_stores || []).filter((m) => m.id !== memoryId),
    ...(bp.memory_flows !== undefined
      ? {
          memory_flows: bp.memory_flows.filter(
            (f) =>
              remainingPrivateIds.has(memoryId) ||
              (f.source_memory_id !== memoryId && f.target_memory_id !== memoryId)
          ),
        }
      : {}),
    orchestrator: {
      ...bp.orchestrator,
      memory_access: stripBinding(
        bp.orchestrator.memory_access,
        bp.orchestrator.private_memory
      ),
    },
    subagents: bp.subagents.map((sa) => ({
      ...sa,
      memory_access: stripBinding(sa.memory_access, sa.private_memory),
    })),
    visual_layout: { nodes: nextLayout },
  };
}

export function promotePrivateMemoryToShared(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  memoryId: string
): { blueprint: AgentArchitecture; promotedId: string; collided: boolean } | null {
  const privateList = getAgentPrivateMemories(bp, agentKind, agentId);
  const targetStore = privateList.find((pm) => pm.id === memoryId);
  if (!targetStore) return null;

  const existingSharedIds = new Set((bp.memory_stores || []).map((m) => m.id));
  const collided = existingSharedIds.has(targetStore.id);
  const promotedId = collided
    ? getUniqueMemoryId(existingSharedIds, `${targetStore.id}-${agentId}`)
    : targetStore.id;
  const promotedSpec = cloneMemoryStoreSpec(targetStore, promotedId);

  const existingBinding = getAgentMemoryBinding(bp, agentKind, agentId, memoryId);
  let nextBp = updateAgentPrivateMemoryList(bp, agentKind, agentId, (curr) =>
    curr.filter((pm) => pm.id !== memoryId)
  );
  nextBp = updateAgentMemoryAccessList(nextBp, agentKind, agentId, (curr) => {
    const filtered = curr.filter((b) => b.memory_id !== memoryId && b.memory_id !== promotedId);
    return [
      ...filtered,
      {
        memory_id: promotedId,
        access: existingBinding?.access || "read_write",
        instructions: existingBinding?.instructions || "",
      },
    ];
  });

  const pos = findSharedMemoryPosition(nextBp, agentId);
  return {
    promotedId,
    collided,
    blueprint: {
      ...nextBp,
      memory_stores: [...(nextBp.memory_stores || []), promotedSpec],
      visual_layout: {
        nodes: {
          ...(nextBp.visual_layout?.nodes || {}),
          [`memory:${promotedId}`]: pos,
        },
      },
    },
  };
}

export function demoteSharedMemoryToPrivate(
  bp: AgentArchitecture,
  memoryId: string,
  targetKind: AgentKind,
  targetAgentId: string
): { blueprint: AgentArchitecture; privateId: string; collided: boolean } | null {
  const sourceStore = (bp.memory_stores || []).find((m) => m.id === memoryId);
  if (!sourceStore) return null;

  const targetExisting = getAgentPrivateMemories(bp, targetKind, targetAgentId);
  const targetPrivateIds = new Set(targetExisting.map((pm) => pm.id));
  const collided = targetPrivateIds.has(sourceStore.id);
  const privateId = collided
    ? getUniqueMemoryId(targetPrivateIds, sourceStore.id)
    : sourceStore.id;
  const privateSpec = cloneMemoryStoreSpec(sourceStore, privateId);

  const prevBinding = getAgentMemoryBinding(bp, targetKind, targetAgentId, memoryId);
  const strippedBp = removeSharedMemoryStore(bp, memoryId);

  let nextBp = updateAgentPrivateMemoryList(
    strippedBp,
    targetKind,
    targetAgentId,
    (curr) => [...curr, privateSpec]
  );

  if (prevBinding && (prevBinding.access === "read" || prevBinding.instructions.trim())) {
    nextBp = setAgentMemoryAccess(
      nextBp,
      targetKind,
      targetAgentId,
      privateId,
      prevBinding.access,
      prevBinding.instructions
    );
  }

  return {
    blueprint: nextBp,
    privateId,
    collided,
  };
}

export function upsertPrivateMemoryOnAgent(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  store: MemoryStoreSpec
): AgentArchitecture {
  const cleanSpec = cloneMemoryStoreSpec(store, store.id.trim());
  let nextBp = updateAgentPrivateMemoryList(bp, agentKind, agentId, (curr) => {
    const idx = curr.findIndex((m) => m.id === cleanSpec.id);
    if (idx >= 0) {
      return curr.map((m, i) => (i === idx ? cleanSpec : m));
    }
    return [...curr, cleanSpec];
  });
  const cleanMcpId = !cleanSpec.mcp_server
    ? cleanSpec.mcp_server_id?.trim() || ""
    : "";
  if (cleanSpec.backend === "mcp" && cleanMcpId) {
    nextBp = ensureAgentHasSharedMcp(nextBp, agentKind, agentId, cleanMcpId);
  }
  return nextBp;
}

export function getUniqueMemoryFlowId(
  bp: AgentArchitecture,
  preferredId = "promote_memory"
): string {
  const taken = new Set((bp.memory_flows || []).map((f) => f.id));
  const base = sanitizeMemorySlug(preferredId) || "memory-flow";
  if (!taken.has(base)) return base;
  let suffix = 2;
  while (taken.has(`${base}-${suffix}`)) {
    suffix += 1;
  }
  return `${base}-${suffix}`;
}

export function createDefaultMemoryFlow(
  bp: AgentArchitecture,
  sourceId: string,
  targetId: string,
  overrides?: Partial<MemoryFlowSpec>
): MemoryFlowSpec {
  const stores = bp.memory_stores || [];
  const srcStore = stores.find((m) => m.id === sourceId);
  const tgtStore = stores.find((m) => m.id === targetId);
  const defaultType: MemoryFlowType =
    overrides?.flow_type ??
    (srcStore?.kind === "working" && tgtStore?.kind === "semantic"
      ? "promote"
      : "promote");
  const defaultTrigger: MemoryFlowTrigger =
    overrides?.trigger ??
    (srcStore?.lifetime === "session" && tgtStore?.lifetime === "persistent"
      ? "on_stop_or_compact"
      : "on_stop_or_compact");
  const defaultExecutor =
    overrides?.executor_agent_id !== undefined
      ? overrides.executor_agent_id
      : (() => {
          const boundTarget = getAgentsBoundToMemory(bp, targetId);
          const rwSub = boundTarget.find(
            (a) => a.kind === "subagent" && a.access === "read_write"
          );
          if (rwSub) return rwSub.id;
          const rwAny = boundTarget.find((a) => a.access === "read_write");
          if (rwAny) return rwAny.id;
          return bp.subagents[0]?.id ?? null;
        })();

  const preferred =
    overrides?.id || `promote-${sourceId}-to-${targetId}`;
  return {
    id: getUniqueMemoryFlowId(bp, preferred),
    source_memory_id: sourceId,
    target_memory_id: targetId,
    flow_type: defaultType,
    trigger: defaultTrigger,
    executor_agent_id: defaultExecutor,
    require_target_write_on_stop: overrides?.require_target_write_on_stop ?? false,
    instructions:
      overrides?.instructions ??
      (srcStore?.lifetime === "session" && tgtStore?.lifetime === "persistent"
        ? `Promote verified findings from ${sourceId} into ${targetId} before context compaction or session stop.`
        : ""),
  };
}

export function upsertMemoryFlow(
  bp: AgentArchitecture,
  flow: MemoryFlowSpec
): AgentArchitecture {
  const existing = bp.memory_flows || [];
  const idx = existing.findIndex((f) => f.id === flow.id);
  const nextFlows =
    idx >= 0
      ? existing.map((f, i) => (i === idx ? { ...flow } : f))
      : [...existing, { ...flow }];
  return {
    ...bp,
    memory_flows: nextFlows,
  };
}

export function removeMemoryFlow(
  bp: AgentArchitecture,
  flowId: string
): AgentArchitecture {
  const nextFlows = (bp.memory_flows || []).filter((f) => f.id !== flowId);
  return {
    ...bp,
    memory_flows: nextFlows,
  };
}

export function embedLegacyMcpIntoMemoryStore(
  bp: AgentArchitecture,
  storeId: string
): AgentArchitecture {
  const store = (bp.memory_stores || []).find((m) => m.id === storeId);
  if (!store || store.mcp_server || !store.mcp_server_id?.trim()) {
    return bp;
  }
  const legacyId = store.mcp_server_id.trim();
  const topSrv = (bp.mcp_servers || []).find((m) => m.id === legacyId);
  if (!topSrv) return bp;

  const inlineCopy = cloneMcpServerSpec(topSrv);
  const stillReferencedBySharedStore = (bp.memory_stores || []).some(
    (m) =>
      m.id !== storeId &&
      !m.mcp_server &&
      m.mcp_server_id?.trim() === legacyId
  );
  const stillReferencedByPrivateStore = [
    bp.orchestrator,
    ...(bp.subagents || []),
  ].some((ag) =>
    (ag.private_memory || []).some(
      (pm) => !pm.mcp_server && pm.mcp_server_id?.trim() === legacyId
    )
  );

  let nextBp: AgentArchitecture = {
    ...bp,
    memory_stores: (bp.memory_stores || []).map((m) =>
      m.id === storeId
        ? { ...m, mcp_server: inlineCopy, mcp_server_id: inlineCopy.id }
        : m
    ),
  };

  if (!stillReferencedBySharedStore && !stillReferencedByPrivateStore) {
    const nextLayout = { ...(nextBp.visual_layout?.nodes || {}) };
    delete nextLayout[`mcp:${legacyId}`];
    nextBp = {
      ...nextBp,
      mcp_servers: (nextBp.mcp_servers || []).filter((m) => m.id !== legacyId),
      orchestrator: {
        ...nextBp.orchestrator,
        mcp_servers: (nextBp.orchestrator.mcp_servers || []).filter(
          (id) => id !== legacyId
        ),
      },
      subagents: (nextBp.subagents || []).map((sa) => ({
        ...sa,
        mcp_servers: (sa.mcp_servers || []).filter((id) => id !== legacyId),
      })),
      visual_layout: { nodes: nextLayout },
    };
  }
  return nextBp;
}

export function removePrivateMemoryFromAgent(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  memoryId: string
): AgentArchitecture {
  let nextBp = updateAgentPrivateMemoryList(bp, agentKind, agentId, (curr) =>
    curr.filter((m) => m.id !== memoryId)
  );
  const isAlsoShared = (nextBp.memory_stores || []).some((m) => m.id === memoryId);
  if (!isAlsoShared) {
    nextBp = updateAgentMemoryAccessList(nextBp, agentKind, agentId, (curr) =>
      curr.filter((b) => b.memory_id !== memoryId)
    );
  }
  return nextBp;
}

export function renamePrivateMemoryOnAgent(
  bp: AgentArchitecture,
  agentKind: AgentKind,
  agentId: string,
  oldId: string,
  rawNewId: string
): { blueprint: AgentArchitecture; newId: string; error?: string } {
  const candidate = sanitizeMemorySlug(rawNewId);
  if (!candidate) {
    return {
      blueprint: bp,
      newId: oldId,
      error: "Private memory store ID cannot be empty.",
    };
  }
  if (candidate === oldId) {
    return { blueprint: bp, newId: oldId };
  }
  const currentPrivate = getAgentPrivateMemories(bp, agentKind, agentId);
  if (currentPrivate.some((m) => m.id === candidate && m.id !== oldId)) {
    return {
      blueprint: bp,
      newId: oldId,
      error: `Private memory '${candidate}' already exists on '${agentId}'.`,
    };
  }

  let nextBp = updateAgentPrivateMemoryList(bp, agentKind, agentId, (curr) =>
    curr.map((m) =>
      m.id === oldId
        ? { ...m, id: candidate, name: m.name === oldId ? candidate : m.name }
        : m
    )
  );
  nextBp = updateAgentMemoryAccessList(nextBp, agentKind, agentId, (curr) =>
    curr.map((b) => (b.memory_id === oldId ? { ...b, memory_id: candidate } : b))
  );
  return { blueprint: nextBp, newId: candidate };
}

export function ensureMemoryMcpPresetInBlueprint(
  bp: AgentArchitecture,
  preset: MCPServerSpec
): {
  blueprint: AgentArchitecture;
  added: boolean;
} {
  const existing = bp.mcp_servers || [];
  if (existing.some((m) => m.id === preset.id)) {
    return {
      blueprint: syncAllAgentsMcpForServer(bp, preset.id),
      added: false,
    };
  }
  const nextBp: AgentArchitecture = {
    ...bp,
    mcp_servers: [
      ...existing,
      {
        ...preset,
        args: [...(preset.args || [])],
        env: { ...(preset.env || {}) },
        headers: { ...(preset.headers || {}) },
      },
    ],
  };
  const layoutKey = getSafeMcpLayoutKey(nextBp, preset.id);
  const pos = findIndependentMcpPositionNearAgent(nextBp, bp.orchestrator.id);
  const resultBp: AgentArchitecture = {
    ...nextBp,
    visual_layout: {
      nodes: {
        ...(nextBp.visual_layout?.nodes || {}),
        [layoutKey]: nextBp.visual_layout?.nodes?.[layoutKey] || pos,
      },
    },
  };
  return {
    added: true,
    blueprint: syncAllAgentsMcpForServer(resultBp, preset.id),
  };
}

export function removeMcpServerFromBlueprint(
  bp: AgentArchitecture,
  mcpId: string
): AgentArchitecture {
  const cleanMcpId = mcpId.trim();
  const clearMatchingMcpRef = (store: MemoryStoreSpec): MemoryStoreSpec =>
    store.mcp_server_id?.trim() === cleanMcpId
      ? { ...store, mcp_server_id: null }
      : store;

  const clearPrivateMemories = (
    privateList: MemoryStoreSpec[] | undefined,
    embeddedList: MCPServerSpec[] | undefined
  ): MemoryStoreSpec[] | undefined => {
    if (!privateList) return privateList;
    const isShadowedByEmbedded = (embeddedList || []).some(
      (em) => em.id === cleanMcpId
    );
    if (isShadowedByEmbedded) return privateList;
    return privateList.map(clearMatchingMcpRef);
  };

  const nextLayout = { ...(bp.visual_layout?.nodes || {}) };
  delete nextLayout[`mcp:${cleanMcpId}`];
  const usedElsewhere =
    bp.orchestrator.id === cleanMcpId ||
    (bp.subagents || []).some((s) => s.id === cleanMcpId) ||
    (bp.skills || []).some((sk) => sk.id === cleanMcpId) ||
    (bp.hooks || []).some((h) => h.id === cleanMcpId) ||
    (bp.memory_stores || []).some((m) => m.id === cleanMcpId);
  if (!usedElsewhere) {
    delete nextLayout[cleanMcpId];
  }

  return {
    ...bp,
    mcp_servers: (bp.mcp_servers || []).filter((m) => m.id !== cleanMcpId),
    ...(bp.memory_stores !== undefined
      ? { memory_stores: bp.memory_stores.map(clearMatchingMcpRef) }
      : {}),
    orchestrator: {
      ...bp.orchestrator,
      mcp_servers: (bp.orchestrator.mcp_servers || []).filter(
        (m) => m !== cleanMcpId
      ),
      ...(bp.orchestrator.private_memory !== undefined
        ? {
            private_memory: clearPrivateMemories(
              bp.orchestrator.private_memory,
              bp.orchestrator.embedded_mcp_servers
            ),
          }
        : {}),
    },
    subagents: (bp.subagents || []).map((sa) => ({
      ...sa,
      mcp_servers: (sa.mcp_servers || []).filter((m) => m !== cleanMcpId),
      ...(sa.private_memory !== undefined
        ? {
            private_memory: clearPrivateMemories(
              sa.private_memory,
              sa.embedded_mcp_servers
            ),
          }
        : {}),
    })),
    visual_layout: { nodes: nextLayout },
  };
}

export function ensureMemoryKgMcpInBlueprint(bp: AgentArchitecture): {
  blueprint: AgentArchitecture;
  added: boolean;
} {
  return ensureMemoryMcpPresetInBlueprint(bp, MEMORY_KG_MCP_PRESET);
}

export interface UnresolvedMemoryReferenceResult {
  missingStores: Array<{
    memoryId: string;
    referencingAgents: Array<{ kind: AgentKind; id: string; name: string }>;
  }>;
  missingMcpServers: Array<{
    mcpServerId: string;
    isEmptyId: boolean;
    referencingStores: Array<{
      scope: "shared" | "private";
      ownerAgentKind?: AgentKind;
      ownerAgentId?: string;
      storeId: string;
    }>;
  }>;
  invalidFlows: Array<{
    flowId: string;
    issue: "missing_source" | "missing_target" | "self_loop";
    storeId: string;
  }>;
}

export function findUnresolvedMemoryReferences(
  bp: AgentArchitecture
): UnresolvedMemoryReferenceResult {
  const sharedIds = new Set((bp.memory_stores || []).map((m) => m.id));
  const topMcpIds = new Set((bp.mcp_servers || []).map((m) => m.id));

  const missingStoreMap = new Map<
    string,
    Array<{ kind: AgentKind; id: string; name: string }>
  >();
  const missingMcpMap = new Map<
    string,
    {
      isEmptyId: boolean;
      referencingStores: Array<{
        scope: "shared" | "private";
        ownerAgentKind?: AgentKind;
        ownerAgentId?: string;
        storeId: string;
      }>;
    }
  >();

  const recordMissingStore = (
    memoryId: string,
    agent: { kind: AgentKind; id: string; name: string }
  ) => {
    const list = missingStoreMap.get(memoryId) || [];
    if (!list.some((a) => a.kind === agent.kind && a.id === agent.id)) {
      list.push(agent);
    }
    missingStoreMap.set(memoryId, list);
  };

  const recordMissingMcp = (
    rawMcpId: string | null | undefined,
    ref: {
      scope: "shared" | "private";
      ownerAgentKind?: AgentKind;
      ownerAgentId?: string;
      storeId: string;
    }
  ) => {
    const cleaned = rawMcpId?.trim() || "";
    const key = cleaned || "__EMPTY__";
    const entry = missingMcpMap.get(key) || {
      isEmptyId: !cleaned,
      referencingStores: [],
    };
    entry.referencingStores.push(ref);
    missingMcpMap.set(key, entry);
  };

  const inspectAgent = (
    kind: AgentKind,
    id: string,
    name: string,
    bindings: AgentMemoryBinding[] | undefined,
    privateMemories: MemoryStoreSpec[] | undefined,
    embeddedMcps: MCPServerSpec[] | undefined
  ) => {
    const privIds = new Set((privateMemories || []).map((pm) => pm.id));
    const embIds = new Set((embeddedMcps || []).map((em) => em.id));
    for (const b of bindings || []) {
      if (!sharedIds.has(b.memory_id) && !privIds.has(b.memory_id)) {
        recordMissingStore(b.memory_id, { kind, id, name });
      }
    }
    for (const pm of privateMemories || []) {
      if (pm.backend === "mcp") {
        if (pm.mcp_server?.id?.trim()) {
          continue;
        }
        const mid = pm.mcp_server_id?.trim() || "";
        if (!mid || (!topMcpIds.has(mid) && !embIds.has(mid))) {
          recordMissingMcp(mid, {
            scope: "private",
            ownerAgentKind: kind,
            ownerAgentId: id,
            storeId: pm.id,
          });
        }
      }
    }
  };

  inspectAgent(
    "orchestrator",
    bp.orchestrator.id,
    bp.orchestrator.name,
    bp.orchestrator.memory_access,
    bp.orchestrator.private_memory,
    bp.orchestrator.embedded_mcp_servers
  );
  for (const sa of bp.subagents || []) {
    inspectAgent(
      "subagent",
      sa.id,
      sa.name,
      sa.memory_access,
      sa.private_memory,
      sa.embedded_mcp_servers
    );
  }

  for (const store of bp.memory_stores || []) {
    if (store.backend === "mcp") {
      if (store.mcp_server?.id?.trim()) {
        continue;
      }
      const mid = store.mcp_server_id?.trim() || "";
      if (!mid || !topMcpIds.has(mid)) {
        recordMissingMcp(mid, { scope: "shared", storeId: store.id });
      }
    }
  }

  const allKnownStoreIds = new Set(sharedIds);
  for (const pm of bp.orchestrator.private_memory || []) allKnownStoreIds.add(pm.id);
  for (const sa of bp.subagents || []) {
    for (const pm of sa.private_memory || []) allKnownStoreIds.add(pm.id);
  }
  const invalidFlows: UnresolvedMemoryReferenceResult["invalidFlows"] = [];
  for (const flow of bp.memory_flows || []) {
    if (flow.source_memory_id === flow.target_memory_id) {
      invalidFlows.push({
        flowId: flow.id,
        issue: "self_loop",
        storeId: flow.source_memory_id,
      });
    } else {
      if (!allKnownStoreIds.has(flow.source_memory_id)) {
        invalidFlows.push({
          flowId: flow.id,
          issue: "missing_source",
          storeId: flow.source_memory_id,
        });
      }
      if (!allKnownStoreIds.has(flow.target_memory_id)) {
        invalidFlows.push({
          flowId: flow.id,
          issue: "missing_target",
          storeId: flow.target_memory_id,
        });
      }
    }
  }

  return {
    missingStores: Array.from(missingStoreMap.entries()).map(
      ([memoryId, referencingAgents]) => ({ memoryId, referencingAgents })
    ),
    missingMcpServers: Array.from(missingMcpMap.entries()).map(
      ([key, data]) => ({
        mcpServerId: data.isEmptyId ? "" : key,
        isEmptyId: data.isEmptyId,
        referencingStores: data.referencingStores,
      })
    ),
    invalidFlows,
  };
}

export function blueprintHasMemoryConfig(bp: AgentArchitecture | null | undefined): boolean {
  if (!bp) return false;
  if (
    (bp.memory_stores || []).length > 0 ||
    (bp.memory_flows || []).length > 0 ||
    bp.auto_generate_memory_skills
  ) {
    return true;
  }
  if (
    (bp.orchestrator.memory_access || []).length > 0 ||
    (bp.orchestrator.private_memory || []).length > 0 ||
    Boolean(bp.orchestrator.native_memory_scope)
  ) {
    return true;
  }
  return (bp.subagents || []).some(
    (sa) =>
      (sa.memory_access || []).length > 0 ||
      (sa.private_memory || []).length > 0 ||
      Boolean(sa.native_memory_scope)
  );
}

export interface MemoryGrantContradiction {
  kind: "binding" | "role_prompt";
  agentId: string;
  storeId?: string;
  message: string;
}

function reconciledWriteGuidanceForStore(store?: MemoryStoreSpec): string {
  return store?.backend === "mcp"
    ? "Query existing graph/MCP context and record only verified, concise, deduplicated entries."
    : "Recall prior context and persist only verified, concise, deduplicated decisions and findings.";
}

export function findMemoryGrantContradictions(
  bp: AgentArchitecture
): MemoryGrantContradiction[] {
  const issues: MemoryGrantContradiction[] = [];
  const sharedById = new Map((bp.memory_stores || []).map((m) => [m.id, m]));
  const roleById = new Map((bp.roles || []).map((r) => [r.id, r]));

  const inspectAgent = (
    agentId: string,
    roleText: string,
    promptText: string,
    bindings: AgentMemoryBinding[] | undefined,
    privateMemories: MemoryStoreSpec[] | undefined
  ) => {
    const privIds = new Set((privateMemories || []).map((pm) => pm.id));
    const rwSharedIds: string[] = [];

    for (const b of bindings || []) {
      if (
        b.access === "read_write" &&
        READONLY_MEMORY_GUIDANCE_RE.test(b.instructions || "")
      ) {
        issues.push({
          kind: "binding",
          agentId,
          storeId: b.memory_id,
          message: `Agent '@${agentId}' has read_write access on '${b.memory_id}' but read-only binding guidance: "${b.instructions}"`,
        });
      }
      if (b.access === "read_write" && !privIds.has(b.memory_id)) {
        rwSharedIds.push(b.memory_id);
      }
    }

    if (rwSharedIds.length > 0) {
      const combined = `${roleText}\n${promptText}`;
      if (SHARED_MEMORY_READONLY_ROLE_RE.test(combined)) {
        issues.push({
          kind: "role_prompt",
          agentId,
          storeId: rwSharedIds[0],
          message: `Agent '@${agentId}' has read_write shared memory grant(s) (${rwSharedIds.join(", ")}) conflicting with read-only shared memory wording in role/prompt.`,
        });
      }
    }
  };

  inspectAgent(
    bp.orchestrator.id,
    bp.orchestrator.role || "",
    bp.orchestrator.system_prompt || "",
    bp.orchestrator.memory_access,
    bp.orchestrator.private_memory
  );

  for (const sa of bp.subagents || []) {
    const roleDesc = (sa.role_id && roleById.get(sa.role_id)?.description) || sa.role || "";
    inspectAgent(
      sa.id,
      `${sa.role || ""}\n${roleDesc}`,
      sa.system_prompt || "",
      sa.memory_access,
      sa.private_memory
    );
  }

  void sharedById;
  return issues;
}

function scrubSharedMemoryReadonlyText(text: string): string {
  return text
    .replace(/\bread[- ]only\s+shared\s+memory\s+access\b/gi, "scoped shared memory access")
    .replace(/\bread[- ]only\s+shared\s+memory\b/gi, "scoped shared memory")
    .replace(
      /\bnever\s+(?:modify|mutate)([^.\n]*)\bshared\s+memory\b/gi,
      "only persist verified findings to authorized$1 shared memory"
    );
}

export function fixMemoryGrantContradictions(
  bp: AgentArchitecture
): AgentArchitecture {
  const sharedById = new Map((bp.memory_stores || []).map((m) => [m.id, m]));

  const fixAgentFields = <
    T extends {
      role: string;
      system_prompt: string;
      memory_access?: AgentMemoryBinding[];
      private_memory?: MemoryStoreSpec[];
    },
  >(
    ag: T
  ): T => {
    const privMap = new Map((ag.private_memory || []).map((pm) => [pm.id, pm]));
    let hasRwShared = false;
    const nextBindings = (ag.memory_access || []).map((b) => {
      if (!privMap.has(b.memory_id) && b.access === "read_write") {
        hasRwShared = true;
      }
      if (
        b.access === "read_write" &&
        READONLY_MEMORY_GUIDANCE_RE.test(b.instructions || "")
      ) {
        const store = privMap.get(b.memory_id) || sharedById.get(b.memory_id);
        return { ...b, instructions: reconciledWriteGuidanceForStore(store) };
      }
      return b;
    });

    const nextRole = hasRwShared ? scrubSharedMemoryReadonlyText(ag.role || "") : ag.role;
    const nextPrompt = hasRwShared
      ? scrubSharedMemoryReadonlyText(ag.system_prompt || "")
      : ag.system_prompt;

    return {
      ...ag,
      role: nextRole,
      system_prompt: nextPrompt,
      memory_access: nextBindings,
    };
  };

  return {
    ...bp,
    orchestrator: fixAgentFields(bp.orchestrator),
    subagents: (bp.subagents || []).map(fixAgentFields),
  };
}
