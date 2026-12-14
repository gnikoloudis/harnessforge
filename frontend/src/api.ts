import type {
  ABComparisonResponse,
  ActiveRunStatusResponse,
  AdvisorSuggestion,
  AgentArchitecture,
  AppUserConfig,
  BuiltinCommandsCatalogResponse,
  ClearStaleRunsResponse,
  CompilationResult,
  DirectoryImportCommitResponse,
  DirectoryImportPreviewResponse,
  EvaluationReport,
  HarnessModelsConfig,
  HarnessType,
  ImportHarnessOption,
  MCPCatalogResponse,
  PatternConfig,
  PatternsCatalogResponse,
  PreflightCheckResponse,
  RunMode,
  RunRecord,
  TaskSpec,
  TelemetryEvent,
  TopologyPattern,
} from "./types";

const API_BASE = "/api";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export const api = {
  getAppConfig: () => request<AppUserConfig>("/config"),
  updateAppConfig: (cfg: AppUserConfig) =>
    request<AppUserConfig>("/config", {
      method: "PUT",
      body: JSON.stringify(cfg),
    }),
  resetTokenPricing: () =>
    request<AppUserConfig>("/config/reset-pricing", {
      method: "POST",
    }),

  listBlueprints: () => request<AgentArchitecture[]>("/blueprints"),
  listPatterns: (includeLegacy = false) =>
    request<PatternsCatalogResponse>(`/blueprints/patterns?include_legacy=${includeLegacy}`),
  createBlueprintFromPattern: (payload: {
    pattern_id: TopologyPattern;
    id?: string;
    name?: string;
    description?: string;
    target_harness?: HarnessType;
    pattern_config?: Partial<PatternConfig>;
    save?: boolean;
    existing_blueprint?: AgentArchitecture;
    apply_mode?: "config_only" | "rewire_topology" | "full_scaffold";
  }) =>
    request<{ blueprint: AgentArchitecture; raw_yaml: string; file_path: string }>(
      "/blueprints/from-pattern",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  previewImportDirectory: (payload: {
    directory_path: string;
    harness?: ImportHarnessOption;
    plugin_id?: string | null;
    blueprint_id?: string | null;
    name?: string | null;
    redact_secrets?: boolean;
    link_skill_source_dirs?: boolean;
  }) =>
    request<DirectoryImportPreviewResponse>("/blueprints/import-directory/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importDirectory: (payload: {
    directory_path: string;
    harness?: ImportHarnessOption;
    plugin_id?: string | null;
    blueprint_id?: string | null;
    name?: string | null;
    overwrite?: boolean;
    redact_secrets?: boolean;
    link_skill_source_dirs?: boolean;
  }) =>
    request<DirectoryImportCommitResponse>("/blueprints/import-directory", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getMcpCatalog: (workspaceDir?: string) =>
    request<MCPCatalogResponse>(
      workspaceDir
        ? `/blueprints/mcp-catalog?workspace_dir=${encodeURIComponent(workspaceDir)}`
        : "/blueprints/mcp-catalog"
    ),
  getBuiltinCommands: () =>
    request<BuiltinCommandsCatalogResponse>("/blueprints/builtin-commands"),
  getBlueprint: (id: string) =>
    request<{ blueprint: AgentArchitecture; raw_yaml: string; file_path: string }>(`/blueprints/${id}`),
  saveBlueprint: (payload: {
    blueprint?: AgentArchitecture;
    raw_yaml?: string;
    previous_id?: string;
  }) =>
    request<{ blueprint: AgentArchitecture; raw_yaml: string; file_path: string }>("/blueprints", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteBlueprint: (id: string) =>
    request<{ deleted: boolean; id: string }>(`/blueprints/${id}`, {
      method: "DELETE",
    }),
  convertYaml: (payload: { blueprint?: AgentArchitecture; raw_yaml?: string }) =>
    request<{ blueprint: AgentArchitecture; raw_yaml: string }>("/blueprints/convert-yaml", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  inspectSkillDir: (sourceDir: string, includeContents = true) =>
    request<{
      source_dir: string;
      has_skill_md: boolean;
      id: string;
      name: string;
      description: string;
      instructions?: string;
      instructions_preview: string;
      files: string[];
      bundle_files?: import("./types").SkillFileSpec[];
      skipped_files?: string[];
      counts: { references: number; scripts: number; assets: number; resources: number; other: number };
    }>("/blueprints/inspect-skill-dir", {
      method: "POST",
      body: JSON.stringify({ source_dir: sourceDir, include_contents: includeContents }),
    }),
  parseSkillUpload: (files: import("./types").SkillFileSpec[], fallbackName?: string) =>
    request<{
      has_skill_md: boolean;
      id: string;
      name: string;
      description: string;
      instructions: string;
      instructions_preview: string;
      files: string[];
      bundle_files: import("./types").SkillFileSpec[];
      skipped_files: string[];
      counts: { references: number; scripts: number; assets: number; resources: number; other: number };
    }>("/blueprints/parse-skill-upload", {
      method: "POST",
      body: JSON.stringify({ files, fallback_name: fallbackName }),
    }),
  compilePreview: (
    architectureId: string,
    harness: HarnessType,
    skipGlobalMcpDuplicates = true
  ) =>
    request<CompilationResult>(
      `/blueprints/${architectureId}/compile/${harness}?skip_global_mcp_duplicates=${skipGlobalMcpDuplicates}`
    ),
  compilePreviewInline: (
    blueprint: AgentArchitecture,
    harness: HarnessType,
    skipGlobalMcpDuplicates = true
  ) =>
    request<CompilationResult>("/blueprints/compile-preview", {
      method: "POST",
      body: JSON.stringify({
        blueprint,
        harness,
        skip_global_mcp_duplicates: skipGlobalMcpDuplicates,
      }),
    }),
  exportBlueprint: (
    architectureId: string,
    harness: HarnessType,
    targetDirectory: string,
    taskId?: string,
    docsDirectory?: string,
    skipGlobalMcpDuplicates = true,
    preserveExistingMemory = true
  ) =>
    request<{
      exported: boolean;
      run_id: string;
      architecture_id?: string;
      harness?: HarnessType;
      target_directory: string;
      docs_directory?: string | null;
      discovered_docs: string[];
      installed_agents: string[];
      installed_commands: string[];
      preserve_existing_memory?: boolean;
      files_written: string[];
      preserved_memory_files?: string[];
      purged_memory_files?: string[];
      launch_command: string;
      skipped_global_mcps?: string[];
      notes?: string[];
    }>(`/blueprints/${architectureId}/export`, {
      method: "POST",
      body: JSON.stringify({
        harness,
        target_directory: targetDirectory,
        docs_directory: docsDirectory || null,
        task_id: taskId || null,
        skip_global_mcp_duplicates: skipGlobalMcpDuplicates,
        preserve_existing_memory: preserveExistingMemory,
      }),
    }),
  evaluateDeployedDirectory: (payload: {
    project_directory: string;
    task_id?: string;
    architecture_id?: string;
    harness?: HarnessType;
  }) =>
    request<RunRecord>("/runs/evaluate-directory", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listTasks: () => request<TaskSpec[]>("/tasks"),
  getTask: (id: string) =>
    request<{ task: TaskSpec; raw_yaml: string; file_path: string }>(`/tasks/${id}`),
  saveTask: (payload: { task?: TaskSpec; raw_yaml?: string; previous_id?: string }) =>
    request<{ task: TaskSpec; raw_yaml: string; file_path: string }>("/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteTask: (id: string) =>
    request<{ deleted: boolean; id: string }>(`/tasks/${id}`, {
      method: "DELETE",
    }),

  getHarnessStatus: () =>
    request<Record<HarnessType, { available: boolean; binary: string }>>("/runs/harnesses/status"),
  getHarnessModels: () => request<HarnessModelsConfig>("/runs/harnesses/models"),
  updateHarnessModels: (payload: Partial<HarnessModelsConfig>) =>
    request<HarnessModelsConfig>("/runs/harnesses/models", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  syncHarnessModelsFromCli: () =>
    request<HarnessModelsConfig>("/runs/harnesses/models/sync", { method: "POST" }),
  listRuns: () => request<RunRecord[]>("/runs"),
  getActiveRun: () => request<ActiveRunStatusResponse>("/runs/active"),
  runPreflightChecks: (payload: {
    architecture_id: string;
    task_id: string;
    harness: HarnessType;
    mode: RunMode;
  }) =>
    request<PreflightCheckResponse>("/runs/preflight", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  clearStaleRuns: () => request<ClearStaleRunsResponse>("/runs/stale", { method: "DELETE" }),
  getRun: (runId: string) => request<RunRecord>(`/runs/${runId}`),
  startRun: (payload: {
    architecture_id: string;
    task_id: string;
    harness: HarnessType;
    mode: RunMode;
    custom_prompt_override?: string;
    auto_evaluate?: boolean;
  }) =>
    request<RunRecord>("/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  completeInteractiveRun: (runId: string) =>
    request<RunRecord>(`/runs/${runId}/complete-interactive`, { method: "POST" }),
  stopRun: (runId: string, evaluate = true) =>
    request<RunRecord>(`/runs/${runId}/stop?evaluate=${evaluate}`, { method: "POST" }),
  getTelemetryEvents: (runId: string) => request<TelemetryEvent[]>(`/runs/${runId}/telemetry`),
  getRunLog: (runId: string) => request<{ run_id: string; log: string }>(`/runs/${runId}/log`),
  deleteRun: (runId: string) =>
    request<{ deleted: boolean; already_missing?: boolean; id: string }>(`/runs/${runId}`, { method: "DELETE" }),
  deleteAllRuns: () => request<{ deleted_all: boolean; deleted_count: number }>("/runs", { method: "DELETE" }),

  triggerEvaluation: (runId: string) =>
    request<EvaluationReport>(`/evaluations/runs/${runId}/evaluate`, { method: "POST" }),
  saveHumanGrade: (runId: string, rating: number, notes: string) =>
    request<EvaluationReport>(`/evaluations/runs/${runId}/human-grade`, {
      method: "POST",
      body: JSON.stringify({ rating, notes }),
    }),
  compareRuns: (runIds: string[]) =>
    request<ABComparisonResponse>("/evaluations/compare", {
      method: "POST",
      body: JSON.stringify({ run_ids: runIds }),
    }),
  getAdvisorSuggestion: (runId: string, regenerate = false) =>
    request<AdvisorSuggestion>(`/evaluations/runs/${runId}/advisor?regenerate=${regenerate}`),
  applyAdvisorSuggestion: (runId: string, saveAsNewId?: string) =>
    request<AgentArchitecture>(`/evaluations/runs/${runId}/advisor/apply`, {
      method: "POST",
      body: JSON.stringify({ save_as_new_id: saveAsNewId || null }),
    }),
};
