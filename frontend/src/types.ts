export type HarnessType = "claude_code" | "antigravity" | "opencode" | "opencode_v2";
export type ModelHarnessFamily = "claude_code" | "antigravity" | "opencode";
export function canonicalModelHarness(h: HarnessType): ModelHarnessFamily {
  return h === "opencode_v2" ? "opencode" : h;
}
export type RunMode = "headless" | "interactive" | "simulated_benchmark";

export interface AgentPermissions {
  allow_shell: boolean;
  allow_write: boolean;
  allow_network: boolean;
  allowed_commands: string[];
  blocked_commands: string[];
}

export interface ExecutionBudgets {
  max_turns: number;
  max_cost_usd: number;
  timeout_seconds: number;
  context_compaction_threshold_pct: number;
}

export type MemoryBackend = "file" | "native" | "mcp";
export type MemoryKind = "semantic" | "episodic" | "working" | "procedural";
export type MemoryLifetime = "persistent" | "session";
export type MemoryAccessMode = "read" | "read_write";
export type MemoryFileFormat = "markdown" | "json";
export type NativeMemoryScope = "project" | "user" | "local";
export type MemoryFlowType = "promote" | "summarize" | "sync" | "archive";
export type MemoryFlowTrigger = "on_stop_or_compact" | "on_stop" | "on_compact" | "on_demand";

export interface MemoryStoreSpec {
  id: string;
  name: string;
  description: string;
  backend: MemoryBackend;
  kind: MemoryKind;
  lifetime: MemoryLifetime;
  path?: string | null;
  format: MemoryFileFormat;
  track_in_git: boolean;
  seed_content: string;
  preload_in_context?: boolean | null;
  native_scope?: NativeMemoryScope | null;
  auto_memory_enabled?: boolean | null;
  mcp_server_id?: string | null;
  mcp_server?: MCPServerSpec | null;
  mcp_write_scope?: string | null;
  max_entries?: number | null;
  retention_policy?: string | null;
  flush_on_compact: boolean;
  flush_on_stop: boolean;
  auto_generate_skills: boolean;
}

export interface MemoryFlowSpec {
  id: string;
  source_memory_id: string;
  target_memory_id: string;
  flow_type: MemoryFlowType;
  trigger: MemoryFlowTrigger;
  executor_agent_id?: string | null;
  require_target_write_on_stop: boolean;
  instructions: string;
}

export interface AgentMemoryBinding {
  memory_id: string;
  access: MemoryAccessMode;
  instructions: string;
}

export interface OrchestratorSpec {
  id: string;
  name: string;
  role: string;
  model: string;
  harness_models?: Record<string, string>;
  system_prompt: string;
  tools: string[];
  mcp_servers?: string[];
  embedded_mcp_servers?: MCPServerSpec[];
  memory_access?: AgentMemoryBinding[];
  private_memory?: MemoryStoreSpec[];
  native_memory_scope?: NativeMemoryScope | null;
  permissions: AgentPermissions;
  budgets: ExecutionBudgets;
}

export interface RoleSpec {
  id: string;
  name: string;
  description: string;
  instructions: string;
  default_model?: string | null;
  default_tools?: string[] | null;
  default_permissions?: AgentPermissions | null;
}

export interface SubagentSpec {
  id: string;
  name: string;
  role_id?: string | null;
  role: string;
  model: string;
  harness_models?: Record<string, string>;
  system_prompt: string;
  tools: string[];
  mcp_servers?: string[];
  embedded_mcp_servers?: MCPServerSpec[];
  memory_access?: AgentMemoryBinding[];
  private_memory?: MemoryStoreSpec[];
  native_memory_scope?: NativeMemoryScope | null;
  permissions: AgentPermissions;
  max_turns: number;
}

export interface EnterpriseProviderConfig {
  id: string;
  name: string;
  protocol: "openai_compatible";
  base_url: string;
  api_key_env: string;
  headers?: Record<string, string>;
  models: Array<{ id: string; name: string; tier?: string }>;
  enabled?: boolean;
}

export interface HarnessModelsConfig {
  tier_map: Record<ModelHarnessFamily, Record<string, string>>;
  native_models: Record<ModelHarnessFamily, Array<{ id: string; label: string; tier: string }>>;
  custom_providers?: EnterpriseProviderConfig[];
  best_practices: Record<string, string>;
}

export type SkillFileEncoding = "utf-8" | "base64";

export interface SkillFileSpec {
  path: string;
  content: string;
  encoding?: SkillFileEncoding;
  executable?: boolean | null;
}

export interface SkillSpec {
  id: string;
  name: string;
  description: string;
  instructions: string;
  source_dir?: string | null;
  trigger_command?: string | null;
  files?: SkillFileSpec[];
}

export interface CommandSpec {
  id: string;
  description: string;
  prompt: string;
  agent?: string | null;
  assigned_agents?: string[];
  enabled?: boolean;
  bypass_stop_gates?: boolean | null;
}

export interface BuiltinCommandSpec {
  id: string;
  description: string;
  prompt: string;
  default_agent?: string | null;
  default_assigned_agents: string[];
  default_enabled: boolean;
  default_bypass_stop_gates: boolean;
}

export interface CommandTemplateVariable {
  token: string;
  name: string;
  description: string;
  example: string;
}

export interface BuiltinCommandsCatalogResponse {
  commands: BuiltinCommandSpec[];
  template_variables: CommandTemplateVariable[];
}

export interface ResolvedCommand {
  id: string;
  description: string;
  prompt: string;
  agent: string | null;
  assigned_agents: string[];
  enabled: boolean;
  bypass_stop_gates: boolean;
  source: "builtin" | "custom";
  is_builtin: boolean;
  is_customized: boolean;
}

export interface HookSpec {
  id: string;
  event: "PreToolUse" | "PostToolUse" | "SubagentStop" | "Stop" | "UserPromptSubmit";
  matcher: string;
  target_agent: string;
  action: "allow" | "block" | "run_command" | "warn";
  command?: string | null;
  message: string;
}

export interface MCPServerSpec {
  id: string;
  description?: string;
  transport: "stdio" | "sse" | "http";
  command?: string | null;
  args: string[];
  cwd?: string | null;
  url?: string | null;
  headers?: Record<string, string>;
  env: Record<string, string>;
  timeout?: number | null;
}

export interface MCPCatalogItem extends MCPServerSpec {
  source?: "preset" | "host";
}

export interface MCPCatalogResponse {
  mcp_servers: MCPCatalogItem[];
  presets_count: number;
  host_detected_count: number;
}

export type TopologyPattern =
  | "solo"
  | "sequential-pipeline"
  | "generator-verifier-loop"
  | "parallel-swarm"
  | "router-dispatcher"
  | "hierarchical-custom"
  | "orchestrator-workers"
  | "gated-verification"
  | "planner-worker"
  | "artifact-only-pipeline"
  | "swarm-p2p"
  | "debate-consensus"
  | "neuro-symbolic";

export type EdgeType =
  | "handoff"
  | "return"
  | "loopback"
  | "peer"
  | "gate_pass"
  | "gate_escalate"
  | "artifact"
  | "tool_signal";

export interface PatternConfig {
  parallel_dispatch?: boolean;
  aggregation_strategy?: string;
  return_channel?: string;
  score_threshold?: number;
  max_iterations?: number;
  escalation_target?: string;
  deterministic_checks?: string[];
  verification_commands?: string[];
  run_deterministic_gate?: boolean;
  context_bounded_trees?: boolean;
  tree_node_types?: string[];
  max_tree_depth?: number;
  isolated_worker_context?: boolean;
  strict_schema_handoff?: boolean;
  no_shared_history?: boolean;
  artifact_schemas?: Record<string, string>;
  decentralized_entry?: boolean;
  blackboard_enabled?: boolean;
  blackboard_path?: string;
  max_peer_handoffs?: number;
  deadlock_guard?: boolean;
  max_debate_rounds?: number;
  consensus_rule?: "judge_verdict" | "majority" | "unanimous";
  require_adversarial_challenge?: boolean;
  max_repair_cycles?: number;
  signal_types?: string[];
}

export interface PatternDefinition {
  id: TopologyPattern;
  name: string;
  category: "canonical" | "legacy";
  tagline: string;
  summary: string;
  control_topology: string;
  communication_mechanism: string;
  core_strength: string;
  key_tradeoff: string;
  mermaid_diagram: string;
  capability_pills: string[];
  default_pattern_config: PatternConfig;
}

export interface PatternsCatalogResponse {
  patterns: PatternDefinition[];
  legacy_patterns: PatternDefinition[];
  total: number;
}

export interface TopologyEdge {
  id: string;
  source: string;
  target: string;
  condition: string;
  order: number;
  required: boolean;
  max_loops: number;
  edge_type?: EdgeType;
  artifact_schema?: string | null;
}

export interface TopologySpec {
  pattern: TopologyPattern;
  enforcement_mode: "prompt" | "hook" | "dual";
  entry_node: string;
  edges: TopologyEdge[];
  pattern_config?: PatternConfig;
}

export interface AgentArchitecture {
  api_version: string;
  kind: "AgentArchitecture";
  metadata: {
    id: string;
    name: string;
    version: string;
    description: string;
    tags: string[];
    author: string;
  };
  orchestrator: OrchestratorSpec;
  subagents: SubagentSpec[];
  roles?: RoleSpec[];
  skills: SkillSpec[];
  commands?: CommandSpec[];
  hooks: HookSpec[];
  mcp_servers: MCPServerSpec[];
  memory_stores?: MemoryStoreSpec[];
  memory_flows?: MemoryFlowSpec[];
  auto_generate_memory_skills?: boolean;
  topology: TopologySpec;
  visual_layout: {
    nodes: Record<string, { x: number; y: number }>;
  };
}

export interface CompiledFile {
  relative_path: string;
  content: string;
  description: string;
  executable: boolean;
  preserve_if_exists?: boolean;
  encoding?: SkillFileEncoding;
}

export interface CompilationResult {
  architecture_id: string;
  architecture_version: string;
  harness: HarnessType;
  files: CompiledFile[];
  cli_preview_command: string;
  interactive_launch_command: string;
  notes: string[];
  memory_excludes?: string[];
  skipped_global_mcps?: string[];
}

export type VerificationCheckType =
  | "command_exit_code"
  | "pytest_pass"
  | "file_exists"
  | "file_contains_regex"
  | "file_not_contains_regex"
  | "git_diff_contains"
  | "git_diff_max_lines"
  | "user_story_invest_check"
  | "markdown_sections_present"
  | "mermaid_diagram_valid"
  | "memory_updated";

export interface VerificationCheck {
  id: string;
  name: string;
  type: VerificationCheckType;
  command?: string | null;
  target_path?: string | null;
  pattern?: string | null;
  max_lines?: number | null;
  weight: number;
  required: boolean;
  timeout_seconds: number;
}

export interface TaskSpec {
  id: string;
  name: string;
  category: string;
  difficulty: "easy" | "medium" | "hard";
  description: string;
  prompt: string;
  workspace_source: string;
  expected_subagents: string[];
  verifiers: VerificationCheck[];
  tags: string[];
}

export interface TelemetryEvent {
  id?: number;
  run_id: string;
  timestamp: string;
  source: "hook" | "transcript" | "runner";
  event_type:
    | "SessionStart"
    | "SubagentStart"
    | "PreToolUse"
    | "PostToolUse"
    | "TopologyViolation"
    | "SubagentStop"
    | "PreCompact"
    | "SessionStop"
    | "AssistantThinking"
    | "AssistantMessage"
    | "CommandOutput"
    | "Error";
  agent_id: string;
  tool_name?: string | null;
  tool_input?: Record<string, unknown> | null;
  tool_output?: string | null;
  status: "ok" | "blocked" | "error" | "info";
  duration_ms: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cost_usd: number;
  message?: string | null;
}

export interface VerifierCheckResult {
  check_id: string;
  name: string;
  type: string;
  passed: boolean;
  required: boolean;
  weight: number;
  exit_code?: number | null;
  output: string;
  duration_ms: number;
}

export interface NodeMetricsBreakdown {
  node_id: string;
  node_name: string;
  node_role: string;
  invocations: number;
  tool_calls: number;
  failed_tool_calls: number;
  blocked_tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  total_tokens: number;
  cost_usd: number;
  duration_ms: number;
  token_share_pct: number;
  time_share_pct: number;
}

export interface TrajectoryMetrics {
  total_duration_ms: number;
  total_turns: number;
  total_tool_calls: number;
  failed_tool_calls: number;
  tool_retry_rate_pct: number;
  redundant_reads_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cache_read_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  handoffs_count: number;
  expected_edges_total: number;
  expected_edges_traversed: number;
  unplanned_transitions: number;
  topology_violations_blocked: number;
  loop_iterations: number;
  topology_adherence_score: number;
  efficiency_score: number;
  per_node_breakdown: NodeMetricsBreakdown[];
  traversed_edges: Array<{ source: string; target: string; timestamp: string; message: string }>;
  bottleneck_warnings: string[];
  memory_reads_count?: number;
  memory_writes_count?: number;
  memory_blocked_writes_count?: number;
}

export interface JudgeDimensionScore {
  dimension_id: string;
  name: string;
  score: number;
  weight: number;
  rationale: string;
}

export interface JudgeEvaluation {
  provider_used: string;
  model_used: string;
  overall_judge_score: number;
  dimension_scores: JudgeDimensionScore[];
  executive_summary: string;
  strengths: string[];
  weaknesses: string[];
  human_rating?: number | null;
  human_notes?: string | null;
}

export interface EvaluationReport {
  run_id: string;
  architecture_id: string;
  architecture_name: string;
  task_id: string;
  task_name: string;
  harness: HarnessType;
  evaluated_at: string;
  overall_composite_score: number;
  deterministic_score: number;
  topology_adherence_pct: number;
  efficiency_pct: number;
  judge_score: number;
  all_required_verifiers_passed: boolean;
  verifier_results: VerifierCheckResult[];
  trajectory: TrajectoryMetrics;
  judge: JudgeEvaluation;
  git_diff: string;
  changed_files: string[];
}

export interface RunRecord {
  id: string;
  architecture_id: string;
  architecture_name: string;
  architecture_version: string;
  task_id: string;
  task_name: string;
  harness: HarnessType;
  mode: RunMode;
  status: string;
  sandbox_path: string;
  cli_command: string;
  started_at: string;
  completed_at?: string | null;
  git_diff: string;
  changed_files: string[];
  evaluation?: EvaluationReport | null;
  error_message?: string | null;
}

export interface AdvisorSuggestion {
  run_id: string;
  architecture_id: string;
  base_version: string;
  proposed_version: string;
  generated_at: string;
  provider_used: string;
  summary: string;
  diagnoses: Array<{
    severity: "critical" | "warning" | "optimization";
    target_component: string;
    finding: string;
    recommendation: string;
  }>;
  changes_made: string[];
  proposed_blueprint: AgentArchitecture;
  unified_yaml_diff: string;
}

export interface ABComparisonResponse {
  run_ids: string[];
  runs: RunRecord[];
  winner_run_id?: string | null;
  comparison_matrix: Record<string, Record<string, unknown>>;
  key_takeaways: string[];
}

export interface PreflightCheckItem {
  id: string;
  name: string;
  status: "pass" | "warn" | "fail";
  message: string;
  detail?: string | null;
}

export interface PreflightCheckResponse {
  ready: boolean;
  checks: PreflightCheckItem[];
  active_run_id?: string | null;
  stale_run_count: number;
}

export interface ActiveRunStatusResponse {
  has_active_run: boolean;
  active_run?: RunRecord | null;
}

export interface ClearStaleRunsResponse {
  cleared_count: number;
  cleared_run_ids: string[];
  removed_orphan_sandboxes: number;
}

export interface TokenPriceRate {
  input_per_1m: number;
  output_per_1m: number;
  cache_read_per_1m: number;
}

export interface TokenPricingConfig {
  providers: Record<string, Record<string, TokenPriceRate>>;
  model_overrides: Record<string, TokenPriceRate>;
}

export interface AppUserConfig {
  target_harness: HarnessType;
  harness_locked: boolean;
  token_pricing: TokenPricingConfig;
}

export type ImportHarnessOption = "auto" | "antigravity" | "claude_code" | "opencode" | "opencode_v2" | "generic";

export interface DetectedPluginInfo {
  id: string;
  name: string;
  version: string;
  description: string;
  plugin_dir: string;
  has_topology_config: boolean;
}

export interface RedactedSecretEntry {
  mcp_id: string;
  field: "env" | "headers";
  key: string;
  replacement: string;
}

export interface DirectoryImportDiagnostics {
  source_directory: string;
  detected_harnesses: string[];
  selected_harness: "antigravity" | "claude_code" | "opencode" | "opencode_v2" | "generic";
  available_plugins: DetectedPluginInfo[];
  selected_plugin?: string | null;
  used_topology_config: boolean;
  inferred_pattern_reason: string;
  discovered_files: string[];
  redacted_secrets: RedactedSecretEntry[];
  warnings: string[];
}

export interface DirectoryImportPreviewResponse {
  blueprint: AgentArchitecture;
  raw_yaml: string;
  already_exists: boolean;
  existing_blueprint_path?: string | null;
  diagnostics: DirectoryImportDiagnostics;
}

export interface DirectoryImportCommitResponse {
  blueprint: AgentArchitecture;
  raw_yaml: string;
  file_path: string;
  action: "created" | "updated" | "preview";
  diagnostics: DirectoryImportDiagnostics;
}
