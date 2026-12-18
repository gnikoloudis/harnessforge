import {
  CANONICAL_PATTERNS,
  DEFAULT_PATTERN_CONFIGS,
  EDGE_TYPE_LABELS,
  PATTERN_META,
  formatPatternCapabilitySummary,
  getEdgeVisualConfig,
} from "../utils/patterns";
import type { EdgeType, PatternConfig, TopologyPattern } from "../types";

export type UserGuideChapterId =
  | "quickstart"
  | "architecture"
  | "tasks"
  | "runner"
  | "evaluation"
  | "compare-advisor"
  | "mcp-cli"
  | "troubleshooting";

export type AudienceMode = "practical" | "technical";

export type GuideTabId =
  | "studio"
  | "tasks"
  | "runner"
  | "evaluation"
  | "compare"
  | "advisor";

export const TAB_TO_GUIDE_CHAPTER: Record<GuideTabId, UserGuideChapterId> = {
  studio: "architecture",
  tasks: "tasks",
  runner: "runner",
  evaluation: "evaluation",
  compare: "compare-advisor",
  advisor: "compare-advisor",
};

export interface GuideCodeSnippet {
  id: string;
  title: string;
  language: string;
  code: string;
  caption?: string;
}

export interface GuideSection {
  id: string;
  title: string;
  practicalSummary: string;
  practicalBullets: string[];
  technicalSummary?: string;
  technicalBullets?: string[];
  codeSnippets?: GuideCodeSnippet[];
}

export interface UserGuideChapter {
  id: UserGuideChapterId;
  order: string;
  title: string;
  shortTitle: string;
  subtitle: string;
  practicalSummary: string;
  technicalSummary: string;
  targetTab?: GuideTabId;
  targetTabLabel?: string;
  sections: GuideSection[];
}

export interface QuickstartPipelineStep {
  stepNumber: number;
  tabId: GuideTabId;
  title: string;
  practicalAction: string;
  technicalAction: string;
}

export interface PatternDecisionOption {
  id: string;
  goalLabel: string;
  constraintHint: string;
  recommendedPattern: TopologyPattern;
  rationalePractical: string;
  rationaleTechnical: string;
  strength: string;
  tradeoff: string;
}

export type GlossaryCategory =
  | "Core"
  | "Topology"
  | "Evaluation"
  | "MCP & Harness";

export interface GlossaryEntry {
  term: string;
  category: GlossaryCategory;
  practicalDefinition: string;
  technicalDefinition: string;
}

export interface CanonicalPatternGuideEntry {
  id: TopologyPattern;
  label: string;
  shortLabel: string;
  accentBadge: string;
  accentBorder: string;
  capabilitySummary: string;
  defaultConfig: PatternConfig;
  controlTopology: string;
  practicalSummary: string;
  technicalSummary: string;
}

export interface EdgeTypeGuideEntry {
  edgeType: EdgeType;
  label: string;
  badgeText: string;
  stroke: string;
  strokeDasharray?: string;
  bidirectional?: boolean;
  practicalUsage: string;
  technicalUsage: string;
}

export const QUICKSTART_PIPELINE_STEPS: QuickstartPipelineStep[] = [
  {
    stepNumber: 1,
    tabId: "studio",
    title: "1. Architecture Studio",
    practicalAction:
      "Pick a starter blueprint or open the Pattern Gallery, arrange agent cards, assign skills & tools, and review Permissions.",
    technicalAction:
      "Author AgentArchitecture YAML (orchestrator, subagents, role_id, PatternConfig, hooks, embedded/independent MCPs) & preview compiled native files.",
  },
  {
    stepNumber: 2,
    tabId: "tasks",
    title: "2. Benchmark Tasks",
    practicalAction:
      "Choose an existing practice assignment or build one from a template with automatic Pass/Fail grading checks.",
    technicalAction:
      "Define TaskSpec YAML (workspace_source, expected_subagents, weighted Verifier checks across 11 deterministic types, and rubric dimensions).",
  },
  {
    stepNumber: 3,
    tabId: "runner",
    title: "3. Execute & Trace",
    practicalAction:
      "Confirm green Pre-Flight Checks, run a fast 5-second Simulation or live AI session, and watch each specialist act in real time.",
    technicalAction:
      "Launch simulated_benchmark, headless, or interactive run in an isolated Git sandbox; stream telemetry & .harness-eval/hook_runner.py events.",
  },
  {
    stepNumber: 4,
    tabId: "evaluation",
    title: "4. Evaluation Scorecard",
    practicalAction:
      "Inspect the 0–100 score, check which team member spent the most time or budget, and add your 1–5 star Human Grade.",
    technicalAction:
      "Audit the 4-layer composite score (45% Deterministic + 20% Topology + 15% Efficiency + 20% Judge), pattern trajectory rules, and git diff.",
  },
  {
    stepNumber: 5,
    tabId: "compare",
    title: "5. A/B Matrix",
    practicalAction:
      "Select 2 or more completed runs to see which team layout or AI platform earned the WINNER badge at the lowest cost.",
    technicalAction:
      "Compare runs side-by-side across composite score, deterministic pass rate, topology adherence, total_tokens, cost_usd, and latency.",
  },
  {
    stepNumber: 6,
    tabId: "advisor",
    title: "6. AI Advisor (v2 Diff)",
    practicalAction:
      "Read plain-English coaching on bottlenecks and click Save as New v2 Blueprint (or Apply & Re-Deploy) to upgrade your team.",
    technicalAction:
      "Inspect trace-driven Critical/Warning/Optimization diagnoses, unified YAML v2 patch diff, and one-click apply + export to project.",
  },
];

export const PATTERN_DECISION_OPTIONS: PatternDecisionOption[] = [
  {
    id: "parallel-fanout",
    goalLabel: "Parallel Specialist Workstreams",
    constraintHint: "Need a lead manager splitting work cleanly across domain specialists",
    recommendedPattern: "orchestrator-workers",
    rationalePractical:
      "Best when one Engagement Lead delegates independent workstreams (e.g. backend, security, docs) in parallel and merges their deliverables.",
    rationaleTechnical:
      "Top-down fan-out via parallel_dispatch with task_ledger return channel and synthesized_merge aggregation.",
    strength: "Central state and deterministic milestone tracking across parallel subagents.",
    tradeoff: "Orchestrator can become a coordination bottleneck on very deep multi-hop tasks.",
  },
  {
    id: "quality-gate",
    goalLabel: "Strict Quality Gate & Bounded Retries",
    constraintHint: "Block regressions until objective checks & critic pass",
    recommendedPattern: "gated-verification",
    rationalePractical:
      "Ideal when drafts must pass a Decision Gate before release — failing work loops back for fixes up to a limit, then escalates to human review.",
    rationaleTechnical:
      "Conditional loop enforcing score_threshold (e.g. >= 0.70), optional command gate, max_iterations cap, and gate_escalate fallback.",
    strength: "Halts quality degradation and guarantees an explicit escalation path.",
    tradeoff: "Added review-loop latency; requires calibrating threshold and verification commands.",
  },
  {
    id: "deep-context-isolation",
    goalLabel: "Large Codebase / Context Isolation",
    constraintHint: "Prevent subagents from overflowing context on multi-part investigations",
    recommendedPattern: "planner-worker",
    rationalePractical:
      "A read-only Planner breaks a big problem into clean sub-goals so focused Workers investigate separate pieces without cluttering each other.",
    rationaleTechnical:
      "Two-phase hierarchy decomposing root goals into isolated AND/OR/LEAF subtrees bounded by max_tree_depth before final synthesis.",
    strength: "Deep parallel exploration without single-window context saturation.",
    tradeoff: "Extra decomposition overhead for simple, single-file tasks.",
  },
  {
    id: "token-lean-pipeline",
    goalLabel: "Lean Token Cost & Strict Role Boundaries",
    constraintHint: "Staged delivery (BA, compliance, SDLC) with ~84% lower token bloat",
    recommendedPattern: "artifact-only-pipeline",
    rationalePractical:
      "Each specialist hands off only a compact deliverable card (like Plan -> Guidelines -> Code -> Audit) instead of passing long chat transcripts.",
    rationaleTechnical:
      "Staged sequential pipeline with strict_schema_handoff, no_shared_history, and per-stage artifact_schemas verified in sequential order.",
    strength: "~84% token savings and zero role drift across sequential stages.",
    tradeoff: "Less flexible for open-ended brainstorming between stages.",
  },
  {
    id: "fluid-p2p",
    goalLabel: "Open-Ended Triage & Peer Collaboration",
    constraintHint: "No fixed script — specialists hand off dynamically as discoveries emerge",
    recommendedPattern: "swarm-p2p",
    rationalePractical:
      "Best for exploratory investigations or incident triage where specialists pass the baton directly and post notes on a shared workspace blackboard.",
    rationaleTechnical:
      "Decentralized peer edges with shared .harness-eval/blackboard.md, max_peer_handoffs cap, deadlock_guard, and ABAB ping-pong detection.",
    strength: "Adapts dynamically to fluid, unpredictable discovery tasks.",
    tradeoff: "Requires max_peer_handoffs and deadlock guards to prevent looping.",
  },
  {
    id: "high-stakes-debate",
    goalLabel: "High-Stakes Security / Architecture Review",
    constraintHint: "Filter hallucinations via adversarial challenge + final judge verdict",
    recommendedPattern: "debate-consensus",
    rationalePractical:
      "Pits a Proposer against an Adversarial Critic across bounded rounds while a Consensus Judge issues the final verdict — great for risk audits.",
    rationaleTechnical:
      "Multi-round deliberation with require_adversarial_challenge, max_debate_rounds, consensus_rule (judge_verdict/majority/unanimous), and judge reach check.",
    strength: "Filters false positives, blind spots, and hallucinations through structured challenge.",
    tradeoff: "Higher token and latency cost per task due to adversarial rounds.",
  },
  {
    id: "compiler-verified-repair",
    goalLabel: "Deterministic Build / Test / SAST Repair Loop",
    constraintHint: "Ground every LLM change in real compiler, pytest, or linter exit codes",
    recommendedPattern: "neuro-symbolic",
    rationalePractical:
      "Pairs an AI thinker with a Deterministic Test/Compiler Harness so every mistake gets real error output until checks pass.",
    rationaleTechnical:
      "Tightly coupled LLM Brain <-> Deterministic Harness tool_signal loop driven by exit_code, stderr, ast_diff, and sast_report with max_repair_cycles.",
    strength: "Guarantees syntax validity and grounded verification against real tools.",
    tradeoff: "Requires runnable CLI verifiers, compilers, or test harnesses in the workspace.",
  },
];

const PATTERN_DETAIL_COPY: Record<
  TopologyPattern,
  { controlTopology: string; practicalSummary: string; technicalSummary: string }
> = {
  "orchestrator-workers": {
    controlTopology: "Centralised Top-Down",
    practicalSummary:
      "One Lead Coordinator breaks down the assignment, dispatches specialists in parallel, and combines their outputs.",
    technicalSummary:
      "Uses parallel_dispatch, aggregation_strategy (synthesized_merge), and task_ledger return channels from workers back to orchestrator.",
  },
  "gated-verification": {
    controlTopology: "Conditional Loop",
    practicalSummary:
      "Draft work passes through a quality Decision Gate; failures bounce back for remediation up to the loop cap before human escalation.",
    technicalSummary:
      "Evaluates score_threshold (default 0.70), optional verification_commands via run_deterministic_gate, max_iterations cap, and escalation_target.",
  },
  "planner-worker": {
    controlTopology: "Two-phase Hierarchy",
    practicalSummary:
      "A read-only Planner splits root goals into isolated work packages so workers stay focused without context overload.",
    technicalSummary:
      "Enforces context_bounded_trees (AND/OR/LEAF), max_tree_depth, and isolated_worker_context before synthesizer merge.",
  },
  "artifact-only-pipeline": {
    controlTopology: "Staged Sequential",
    practicalSummary:
      "Specialists pass strictly formatted deliverable artifacts stage-by-stage without forwarding full chat logs.",
    technicalSummary:
      "Enables strict_schema_handoff and no_shared_history with artifact_schemas; Layer 2 verifies sequential stage execution order.",
  },
  "swarm-p2p": {
    controlTopology: "Decentralised",
    practicalSummary:
      "Peers hand off work directly to each other and coordinate through a shared workspace blackboard with a loop safety cap.",
    technicalSummary:
      "Uses peer edges, .harness-eval/blackboard.md, max_peer_handoffs, and deadlock_guard (plus ABAB ping-pong trajectory checks).",
  },
  "debate-consensus": {
    controlTopology: "Competitive / Deliberative",
    practicalSummary:
      "Proposer and Critic challenge each other's reasoning across capped rounds until a Consensus Judge rules.",
    technicalSummary:
      "Configures max_debate_rounds, consensus_rule, and require_adversarial_challenge; Layer 2 verifies judge reachability.",
  },
  "neuro-symbolic": {
    controlTopology: "Tool-Execution Loop",
    practicalSummary:
      "Pairs creative AI reasoning with real compiler/test feedback until deterministic checks turn green.",
    technicalSummary:
      "Exchanges exit_code, stderr, ast_diff, and sast_report via tool_signal edges up to max_repair_cycles; Layer 2 requires deterministic tool execution.",
  },
  solo: {
    controlTopology: "Single Agent",
    practicalSummary: "One agent handles planning, execution, and checks alone (useful baseline).",
    technicalSummary: "Legacy single-agent baseline without subagents.",
  },
  "sequential-pipeline": {
    controlTopology: "Linear Pipeline",
    practicalSummary: "Fixed step-by-step chain from one specialist to the next.",
    technicalSummary: "Legacy sequential handoff topology.",
  },
  "generator-verifier-loop": {
    controlTopology: "Actor-Critic Loop",
    practicalSummary: "Builder hands off to QA Verifier with bounded retry loop.",
    technicalSummary: "Legacy actor-critic verification loop.",
  },
  "parallel-swarm": {
    controlTopology: "Parallel Fan-Out",
    practicalSummary: "Dispatcher fans work out to parallel subagents.",
    technicalSummary: "Legacy parallel swarm topology.",
  },
  "router-dispatcher": {
    controlTopology: "Intent Router",
    practicalSummary: "Router classifies request and forwards to one specialist.",
    technicalSummary: "Legacy router-dispatcher topology.",
  },
  "hierarchical-custom": {
    controlTopology: "Custom Graph",
    practicalSummary: "Freeform multi-level hierarchy defined by custom edges.",
    technicalSummary: "Legacy custom hierarchical topology.",
  },
};

export const CANONICAL_PATTERN_GUIDE_LIST: CanonicalPatternGuideEntry[] =
  CANONICAL_PATTERNS.map((patternId) => {
    const meta = PATTERN_META[patternId];
    const defaultConfig = DEFAULT_PATTERN_CONFIGS[patternId];
    const detail = PATTERN_DETAIL_COPY[patternId];
    return {
      id: patternId,
      label: meta.label,
      shortLabel: meta.shortLabel,
      accentBadge: meta.accentBadge,
      accentBorder: meta.accentBorder,
      capabilitySummary: formatPatternCapabilitySummary(patternId, defaultConfig),
      defaultConfig,
      controlTopology: detail.controlTopology,
      practicalSummary: detail.practicalSummary,
      technicalSummary: detail.technicalSummary,
    };
  });

const EDGE_USAGE_COPY: Record<
  EdgeType,
  { practicalUsage: string; technicalUsage: string }
> = {
  handoff: {
    practicalUsage: "Standard forward delegation from a lead or upstream specialist to the next agent.",
    technicalUsage: "Directed workflow transition (solid sky/slate line) tracked in required step order.",
  },
  return: {
    practicalUsage: "Worker sends completed results back up to the lead orchestrator or synthesizer.",
    technicalUsage: "Dashed teal return channel (curveOffset 42); allows return edges to orchestrator without unplanned penalty.",
  },
  loopback: {
    practicalUsage: "Reviewer sends work back to the builder for fixes (bounded by max_loops).",
    technicalUsage: "Dashed amber REMEDIATE edge (curveOffset 54); increments loop_iterations against pattern caps.",
  },
  peer: {
    practicalUsage: "Two specialists hand work back and forth directly in a decentralized Swarm.",
    technicalUsage: "Bidirectional violet P2P edge (curveOffset 34); subject to max_peer_handoffs and ABAB ping-pong guard.",
  },
  gate_pass: {
    practicalUsage: "Quality gate approves the deliverable and advances to deployment or completion.",
    technicalUsage: "Solid emerald PASS edge from a Decision Gate node upon meeting score_threshold / command gate.",
  },
  gate_escalate: {
    practicalUsage: "When retry loops exhaust without passing, work escalates to human review.",
    technicalUsage: "Dashed rose ESCALATE edge (curveOffset 56) triggered when loop_iterations exceeds max_iterations.",
  },
  artifact: {
    practicalUsage: "Strict deliverable handoff carrying only a structured schema (no chat history).",
    technicalUsage: "Solid indigo SCHEMA edge carrying optional artifact_schema contract in artifact-only-pipeline.",
  },
  tool_signal: {
    practicalUsage: "Automated test/compiler output feeds exact error diagnostics back to the AI brain.",
    technicalUsage: "Dashed cyan SIGNAL edge (curveOffset 54) returning exit_code, stderr, ast_diff, or sast_report.",
  },
};

export const EDGE_TYPE_GUIDE_LIST: EdgeTypeGuideEntry[] = (
  Object.keys(EDGE_TYPE_LABELS) as EdgeType[]
).map((edgeType) => {
  const visual = getEdgeVisualConfig({
    edge_type: edgeType,
    required: edgeType !== "loopback" && edgeType !== "gate_escalate",
    max_loops: edgeType === "loopback" ? 3 : 1,
  });
  const copy = EDGE_USAGE_COPY[edgeType];
  return {
    edgeType,
    label: EDGE_TYPE_LABELS[edgeType],
    badgeText: visual.badgeText || "HANDOFF",
    stroke: visual.stroke,
    strokeDasharray: visual.strokeDasharray,
    bidirectional: visual.bidirectional,
    practicalUsage: copy.practicalUsage,
    technicalUsage: copy.technicalUsage,
  };
});

export const USER_GUIDE_CHAPTERS: UserGuideChapter[] = [
  {
    id: "quickstart",
    order: "01",
    title: "Quickstart & 6-Step Workflow",
    shortTitle: "Quickstart",
    subtitle: "From blank canvas to verified v2 blueprint in minutes",
    practicalSummary:
      "Think of HarnessForge as an org-chart builder and flight simulator for AI teams: design specialists visually, run safe practice assignments, grade the results objectively, and let the AI Coach upgrade weak spots.",
    technicalSummary:
      "Declarative AgentArchitecture YAML compiles into native Claude Code, Antigravity (AGY), and OpenCode artifacts plus .harness-eval/hook_runner.py runtime guardrails, then benchmarks inside isolated Git sandboxes.",
    targetTab: "studio",
    targetTabLabel: "Open Architecture Studio",
    sections: [
      {
        id: "qs-mental-model",
        title: "The 30-Second Mental Model",
        practicalSummary:
          "Instead of writing one giant prompt for a generalist chatbot, you organize a specialized consulting team with clear roles, playbooks, tool permissions, and quality gates.",
        practicalBullets: [
          "Blueprint = Your AI team's saved org chart, workflow steps, and safety rules.",
          "Root Orchestrator = Engagement Manager who routes tasks in order and never cuts corners.",
          "Subagents = Focused specialists (e.g. Planner, Coder, Verifier, or BA Story Author).",
          "Skills & Hooks = Reusable checklists (playbooks) and compliance rules enforced automatically.",
          "MCP Servers = Plug-in connectors for external apps like GitHub, Figma, Postgres, or CodeGraph.",
        ],
        technicalSummary:
          "HarnessForge separates architecture specification (YAML) from harness-specific file layouts, compiling one canonical spec to three coding harnesses while injecting deterministic state-machine enforcement.",
        technicalBullets: [
          "Single source of truth: AgentArchitecture YAML (blueprints/*.yaml) paired with TaskSpec YAML (tasks/*.yaml).",
          "Multi-harness compiler outputs native directories: .claude/ + CLAUDE.md, .agents/ + GEMINI.md, or .opencode/ + opencode.json + AGENTS.md.",
          "Runtime enforcement injects .harness-eval/hook_runner.py + topology_config.json + state.json to log telemetry.jsonl and block out-of-policy calls.",
          "No external CLI required to start: simulated_benchmark runs full sandbox Git diffs and real Layer 1 verifiers out of the box.",
        ],
        codeSnippets: [
          {
            id: "qs-pipeline-flow",
            title: "Compilation & Runtime Enforcement Pipeline",
            language: "text",
            code: `Blueprint YAML (blueprints/*.yaml)
   └─▶ Harness Compiler (claude_code | antigravity | opencode | opencode_v2)
         ├─▶ Native Agent Prompts, Skills, Commands & mcp.json
         └─▶ .harness-eval/hook_runner.py + topology_config.json
               └─▶ Isolated Git Sandbox (.harness-workspaces/run-*)
                     └─▶ 4-Layer Evaluator -> A/B Matrix -> AI Advisor (v2 diff)`,
          },
        ],
      },
      {
        id: "qs-first-5-min",
        title: "Your First 5-Minute Walkthrough",
        practicalSummary:
          "You can run a complete design-test-improve loop without touching YAML or spending API tokens using Simulated Sandbox Benchmark mode.",
        practicalBullets: [
          "Open Tab 1 (Architecture Studio), select a starter blueprint in the left sidebar, and click nodes on the canvas to inspect Roles and Permissions.",
          "Use the Target Harness dropdown (top-right) to preview how your design compiles for Claude Code, Antigravity, or OpenCode.",
          "Click the green Deploy & Evaluate button in the top bar (or launch from Tab 3) to run a benchmark inside a safe copy of the workspace.",
          "Review your 0–100 score in Tab 4, compare two runs in Tab 5 (A/B Matrix), and generate a v2 upgrade in Tab 6 (AI Advisor).",
        ],
        technicalSummary:
          "Verify your local environment and run end-to-end via the Studio or Typer CLI.",
        technicalBullets: [
          "Press '?' anywhere outside text inputs to toggle this guide; press 'Esc' to close it.",
          "Switch between Practical and Technical modes in the drawer header; your preference persists in localStorage (hf_guide_audience_mode).",
          "Use the contextual '?' icons on each tab header to jump directly to the relevant chapter.",
        ],
        codeSnippets: [
          {
            id: "qs-cli-start",
            title: "Manual Startup (Backend + Frontend)",
            language: "powershell",
            code: `# Terminal 1 — Backend API (http://127.0.0.1:8765)
cd "d:\\Python_Projects\\Harness Evaluation Tool\\backend"
.\\.venv\\Scripts\\harnessforge.exe serve

# Terminal 2 — Studio UI (http://localhost:5173)
cd "d:\\Python_Projects\\Harness Evaluation Tool\\frontend"
npm run dev`,
          },
        ],
      },
    ],
  },
  {
    id: "architecture",
    order: "02",
    title: "Architecture Studio & Patterns",
    shortTitle: "Studio & Patterns",
    subtitle: "Design agents, roles, topology edges, skills, hooks, and MCP servers",
    practicalSummary:
      "Tab 1 is your interactive team whiteboard. Every edit auto-saves automatically (watch for the green Saved badge) while compiling native files for your target AI platform.",
    technicalSummary:
      "Authoring environment with bidirectional canvas <-> YAML sync, 7 canonical topology patterns, reusable RoleSpec definitions, skill bundles, 5 hook lifecycle events, and dual-scope MCP server management.",
    targetTab: "studio",
    targetTabLabel: "Go to Architecture Studio",
    sections: [
      {
        id: "arch-nodes-edges",
        title: "Canvas Primitives: 6 Node Types & 8 Edge Types",
        practicalSummary:
          "Drag cards to organize your diagram, and drag from the bottom dot of one card to the top dot of another to wire workflow handoffs, skill assignments, guardrails, MCP servers, or memory stores.",
        practicalBullets: [
          "Indigo Card — Root Orchestrator: The lead coordinator that delegates work in order.",
          "Cyan Card — Subagent: A focused specialist (Planner, Coder, Verifier, Analyst, etc.).",
          "Emerald Card — Skill: A reusable playbook or checklist attached to specific agents.",
          "Amber Card — Guardrail Hook: An automatic safety or workflow rule enforced at runtime.",
          "Purple Card — Independent MCP Server: A shared external tool node linked to one or more agents.",
          "Rose Card — Shared Memory Store: Persistent or session memory shared across authorized agents with R (Read) or RW (Read/Write) edges.",
        ],
        technicalSummary:
          "Canvas nodes use prefixed keys (orchestrator:, subagent:, skill:, hook:, mcp:, memory:) persisted under visual_layout.nodes. Agent-to-Agent edges support 8 semantic EdgeTypes and prompt/hook/dual enforcement modes; Agent-to-Memory edges derive from agent.memory_access (id: mem-edge::<agentId>::<memoryId>); Memory-to-Memory flow edges derive from blueprint.memory_flows (id: mem-flow-edge::<flowId>).",
        technicalBullets: [
          "enforcement_mode: 'prompt' (system prompt contract only), 'hook' (runtime hook_runner.py blocking only), or 'dual' (recommended: both prompt instructions and runtime enforcement).",
          "Workflow Handoff Edges sort by explicit 1..N order; toggle Required vs. Conditional and configure max_loops per edge.",
          "Skill edges (Agent <-> Skill) normalize directionally to Agent -> Skill and appear sorted by @agent_id in the Inspector.",
          "Memory edges (Agent <-> Memory) derive from agent.memory_access (click an edge to toggle R <-> RW, delete to unbind) without polluting topology.edges.",
          "Memory -> Memory Flow edges (id: mem-flow-edge::<flowId>) represent `blueprint.memory_flows` (`promote`, `summarize`, `sync`, `archive`): drag from one Memory Store handle to another to connect, click any flow arrow to open its Memory Flow Editor in the right panel, or press Delete/Backspace to remove it.",
        ],
      },
      {
        id: "arch-roles-skills-commands",
        title: "Roles Manager, Skills & Slash Commands",
        practicalSummary:
          "Define reusable job descriptions in the Roles tab so multiple specialists can share standard responsibilities without copy-pasting prompts. Attach Skills (checklists) and manage Built-In & Custom Slash Commands in the Cmds panel.",
        practicalBullets: [
          "Roles (RolesManagerPanel): Create a Role once (e.g. 'QA Critic'), set recommended model tier, default tools, and permissions, then link subagents to it via role_id.",
          "Unresolved Role Quick-Fix: If a subagent references a missing role_id, an amber banner offers one-click 'Create Role' or 'Unlink'.",
          "Skills & Multi-File Skill Bundles: Click 'Import Skill' in the left sidebar to upload an entire skill folder (SKILL.md + references/, scripts/, assets/), or edit files & preview images inline in SkillBundleEditor (1-click '+ Create' fills missing referenced files).",
          "Cmds Panel (CommandsManagerPanel): Customize, scope, clone, or disable shipped built-in commands (/verify-setup, /evaluate-project) and author custom blueprint slash commands (such as /generate-tba-pack in TBA presets) with clickable {{var}} / $ARGUMENTS chips, Bypass Stop Workflow Gates, and Live Compiled Preview.",
          "Inspector & Canvas Badges: Toggle per-agent assignments under Assigned Slash Commands in the Node Inspector (AgentCommandsConfigPanel) and see Amber /<slug> badges directly on Orchestrator and Subagent cards, plus bundle counts on Skill cards.",
        ],
        technicalSummary:
          "RoleSpec entries compile into '## Role Definition', SkillSpec supports embedded SkillSpec.files bundles + optional source_dir overlays, and built-in/custom commands resolve via resolve_effective_commands and single-pass render_command_template across all 4 targets.",
        technicalBullets: [
          "SubagentSpec.role_id links to Blueprint.roles[].id; compilers inject '## Role Definition' automatically.",
          "SkillSpec.files stores portable UTF-8 text or base64 binary assets (1 MB/file, 5 MB/bundle, 100 files) uploaded via POST /api/blueprints/parse-skill-upload, inspect_skill_dir, or MCP import_skill_directory; deploy_compiled_files() enforces traversal safety, decodes binaries, sets POSIX 0o755 on scripts, and sweeps stale skill folders across all 4 targets.",
          "Sparse built-in overrides compact cleanly in blueprint_to_yaml; 10 {{var}} tokens + $ARGUMENTS render single-pass into .claude/commands/<id>.md, .opencode/command/<id>.md (V1) or .opencode/commands/<id>.md (V2, with agent: frontmatter), and .agents/plugins/<arch_id>/skills/<id>/SKILL.md via upsert_compiled_file.",
          "Built-in /verify-setup separates Configuration Integrity (flagging orphan root mcp.json on OpenCode) from Workspace Environment Preconditions (git rev-parse --is-inside-work-tree, pytest --collect-only exit code 5 WARN); topology_config.json persists enabled commands & bypass_stop_gate_commands for hook_runner.py.",
        ],
      },
      {
        id: "arch-hooks",
        title: "Guardrail Hooks & Permission Boundaries",
        practicalSummary:
          "Keep your team disciplined by turning off Write access on managers/planners and adding Guardrail Hooks that block unsafe commands or enforce step order.",
        practicalBullets: [
          "Least Privilege Permissions: Leave 'Allow Direct File Write' OFF on Root Orchestrator and read-only Planners/Verifiers; enable it only on Builder/Coder agents.",
          "Lifecycle Events: Trigger rules before a tool runs (PreToolUse), after a tool runs (PostToolUse), when a specialist finishes (SubagentStop), on session end (Stop), or on prompt submit (UserPromptSubmit).",
          "Actions: Allow, Block (halting out-of-policy calls), Run Command (e.g. auto-run linter/tests), or Warn.",
        ],
        technicalSummary:
          "HookSpec entries map to matcher regexes and target_agent ('*' or specific agent ID), compiled into native harness hook configs and .harness-eval/hook_runner.py.",
        technicalBullets: [
          "Supported hook events: PreToolUse | PostToolUse | SubagentStop | Stop | UserPromptSubmit.",
          "Supported hook actions: allow | block | run_command | warn.",
          "PreToolUse blocks emit TopologyViolation telemetry events and feed directly into Layer 2 topology_violations_blocked.",
        ],
        codeSnippets: [
          {
            id: "arch-hook-yaml",
            title: "Example Guardrail Hook & Role Reference in Blueprint YAML",
            language: "yaml",
            code: `roles:
  - id: qa_critic
    name: QA & Verification Critic
    description: Independent verification specialist that never modifies source files.
    instructions: Run tests, inspect diffs, and emit VERDICT: PASS or VERDICT: FAIL.
    default_model: fast
hooks:
  - id: enforce_orchestrator_delegation
    event: PreToolUse
    matcher: "Write|Edit|MultiEdit"
    target_agent: root_orchestrator
    action: block
    message: "Root orchestrator must delegate edits to coder."`,
          },
        ],
      },
      {
        id: "arch-mcp-scopes",
        title: "MCP Servers: Embedded vs. Independent Scope & JSON Importer",
        practicalSummary:
          "Give agents access to external tools using either private Embedded MCPs (owned by one specialist) or shared Independent MCPs (purple canvas cards shared across selected agents).",
        practicalBullets: [
          "Independent MCP (Purple Canvas Card): Best when multiple agents share one tool (like GitHub or CodeGraph). Wire purple edges or check boxes per agent.",
          "Embedded MCP (Private to Agent): Lives inside a specific agent's Inspector panel — keeps the canvas clean when only one specialist needs a private server.",
          "Custom MCP Memory Store (Single-Box Rose Node): Choose 'Custom MCP Memory Server' inside the Memory panel to embed an inline mcp_server (such as TaskOutcomeMemory with id: tom) directly inside a Memory Store.",
          "Import MCP JSON & Request Timeout: Paste any standard {\"mcpServers\": {...}} block; keep Auto-replace '/path/to/directory' with '${WORKSPACE}' checked, and place optional top-level \"timeout\": 240000 (ms) at the server root for slow local LLM MCPs.",
        ],
        technicalSummary:
          "Independent MCPs live in blueprint.mcp_servers[] with agent bindings in agent.mcp_servers[]; Embedded MCPs live in agent.embedded_mcp_servers[]; MemoryStoreSpec.mcp_server embeds inline MCPs directly inside memory stores via resolve_compiled_mcp_registry.",
        technicalBullets: [
          "Supports stdio (command, args, cwd, env) and remote sse / http (url, headers, env) transports, plus optional top-level `timeout` (integer ms >= 1 validated via parse_optional_mcp_timeout).",
          "Top-level `timeout` compiles cleanly across .mcp.json, Antigravity mcp_config.json, and OpenCode v1/v2 opencode.json, compacts None out of blueprint_to_yaml, and round-trips via frontend/src/utils/mcpJson.ts and directory_importer.py.",
          "Placeholder '${WORKSPACE}' expands to the target workspace path during compile_architecture / export, and colliding embedded IDs namespace cleanly (<agent_id>__<mcp_id>).",
        ],
        codeSnippets: [
          {
            id: "arch-mcp-json",
            title: "Standard mcpServers Import JSON with ${WORKSPACE} & Top-Level timeout",
            language: "json",
            code: `{
  "mcpServers": {
    "codegraph": {
      "command": "npx",
      "args": ["-y", "@cartographai/mcp-server-codegraph", "\${WORKSPACE}"],
      "timeout": 240000
    }
  }
}`,
          },
        ],
      },
      {
        id: "arch-blueprint-memory",
        title: "Blueprint Memory: Shared Stores, Private Memory & /remember / /recall",
        practicalSummary:
          "Give your AI team durable project memory or short-lived working scratchpads in the Memory tab or Agent Inspector. Control exactly who can only read (R) versus update (RW), and auto-save key insights before context compaction or session exit.",
        practicalBullets: [
          "3 Memory Backends: 'file' (Markdown/JSON workspace files with optional seed content), 'native' (harness built-in project/user/local memory), and self-contained single-box 'mcp' (`MemoryStoreSpec.mcp_server` inline for Knowledge Graph, Obsidian Vault / REST API, SQLite, Mem0, or custom MCP — no standalone Purple MCP node required).",
          "4 Memory Kinds: 'semantic' (facts & architecture invariants), 'episodic' (session lessons & bug retrospectives), 'working' (ephemeral run scratchpads), and 'procedural' (how-to workflows).",
          "Memory-to-Memory Flows: Drag from one Memory Store handle to another on the canvas (or edit in the Memory tab / Inspector) to define `promote`, `summarize`, `sync`, or `archive` flows with triggers (`on_stop_or_compact`, `on_stop`, `on_compact`, `on_demand`) and optional strict Stop gates (`require_target_write_on_stop`).",
          "Least-Privilege R vs. RW Enforcement & Contradiction Helper: Grant Read-Only (R) to Reviewers/Planners and Read/Write (RW) to Builders/Coordinators. Toggling R <-> RW updates stale guidance automatically, and Memory Manager shows an amber banner with a 1-click 'Fix Wording' button if shared RW grants conflict with read-only role/prompt text.",
          "Automatic Flush Triggers: Enable 'Flush on Compact' (triggers at orchestrator.budgets.context_compaction_threshold_pct via PreCompact) and 'Flush on Stop' so important discoveries aren't lost.",
          "One-Click /remember & /recall Skills: Toggle 'auto_generate_memory_skills' to compile ready-to-use /remember and /recall slash skills from your blueprint's memory bindings and active memory flows.",
          "Startup Context Preload (Auto / Never preload / Always preload): Shared file stores default to Auto — compact (<= 64 KiB) persistent non-working Markdown files preload at startup, while JSON files, working/session scratchpads, private stores, and > 64 KiB seeds load on demand via /recall (forcing Always preload on JSON or > 64 KiB files shows an amber context-overflow warning). For large queryable JSON corpora, prefer the `memory-sqlite` MCP backend or keep a lightweight Markdown index store alongside workspace files.",
          "Shared vs. Agent Private: Shared stores appear as Rose canvas nodes wired to multiple agents; Agent Private stores stay encapsulated inside one agent unless promoted to Shared.",
        ],
        technicalSummary:
          "First-class MemoryStoreSpec definitions live in blueprint.memory_stores[] (shared, canvas key `memory:<id>`) and agent.private_memory[] (private), with optional inline `mcp_server` (`MCPServerSpec`), bound via agent.memory_access[] (`read` | `read_write`, `instructions`), and connected by blueprint.memory_flows[] (`MemoryFlowSpec`).",
        technicalBullets: [
          "File backend resolves default paths to `.harness-eval/memory/<id>.<md|json>` (shared) or `.harness-eval/memory/<agent_id>/<id>.<md|json>` (private); `track_in_git: false` adds non-.harness-eval paths to `CompilationResult.memory_excludes` and preserves existing user files via `preserve_if_exists`.",
          "Startup preload & seed capping: `MemoryStoreSpec.preload_in_context` (`None | true | false`) drives `should_preload_memory_store()` (mirrored by `shouldPreloadMemoryStore()`), gating `CLAUDE.md` `@` imports and `opencode.json['instructions']` with `MEMORY_PRELOAD_MAX_SEED_BYTES` (`65_536` / 64 KiB), while `_serialize_store_for_topology_config()` strips `seed_content` > `TOPOLOGY_CONFIG_MAX_SEED_BYTES` (`8_192` / 8 KiB) in `topology_config.json` without altering deployed seed files or `memory_seed_hashes`.",
          "Runtime guardrails in `.harness-eval/hook_runner.py` enforce `read` vs `read_write` access on PreToolUse writes, track `written_memory_store_ids` in `state.json`, emit `PreCompact` reminders (including active flows), and block or remind on `Stop` for unwritten `memory_flows` targets.",
          "One-click Memory presets scaffold Project Knowledge, Episodic Lessons, Session Scratchpad, Knowledge Graph MCP (inline `memory-kg`), and Obsidian Vault MCP (inline `memory-obsidian-vault` with folder-scoped `mcp_write_scope` writes and full-vault reads) as single-box Rose nodes.",
        ],
        codeSnippets: [
          {
            id: "arch-memory-yaml",
            title: "Blueprint Memory YAML Example (Single-Box Inline MCP + File + Memory Flow)",
            language: "yaml",
            code: `auto_generate_memory_skills: true
memory_stores:
  - id: session_notes
    name: Working Session Scratchpad
    backend: file
    kind: working
    lifetime: session
    path: .harness-eval/memory/session_notes.json
    format: json
    flush_on_compact: true
  - id: obsidian_vault
    name: Obsidian Knowledge Vault
    backend: mcp
    kind: semantic
    lifetime: persistent
    mcp_server:
      id: memory-obsidian-vault
      transport: stdio
      command: npx
      args: ["-y", "@bitbonsai/mcpvault@latest", "\${OBSIDIAN_VAULT_PATH}"]
      env:
        OBSIDIAN_VAULT_PATH: ""
    mcp_write_scope: AgentMemory/Project
    flush_on_compact: true
    flush_on_stop: true
    auto_generate_skills: true
memory_flows:
  - id: promote_session_to_obsidian_vault
    source_memory_id: session_notes
    target_memory_id: obsidian_vault
    flow_type: promote
    trigger: on_stop_or_compact
    executor_agent_id: coder
    require_target_write_on_stop: false
    instructions: "Promote verified conventions and decisions before compact or stop."`,
          },
        ],
      },
      {
        id: "arch-compile-deploy",
        title: "Compiled Files, Deploy & Link Docs, and Model Tiers",
        practicalSummary:
          "Use the Compile panel (Preview Files & Deploy & Evaluate sub-tabs) to inspect every generated file, deploy your team into a real folder with optional external reference docs, and evaluate deliverables anytime.",
        practicalBullets: [
          "Box 0 — Architecture Blueprint: Confirms which team design is being deployed.",
          "Box 1 — Target Project Workspace Folder: Any local folder where generated files and deliverables live.",
          "Box 2 — External Reference Documentation Folder (Optional): Links customer specs or workshops so agents get read access without copying files into your repo.",
          "Box 3 — Evaluation Benchmark Task: Selects the automated verifier checklist used when clicking '2. Evaluate Project'.",
          "Preserve Existing Memory Toggle (preserve_existing_memory): Checked by default to retain persistent workspace memory across re-deploys (while refreshing session-only files); uncheck to purge .harness-eval/memory/ and configured file stores and re-seed defaults (external MCP stores like memory-kg are untouched), with preserved/purged file lists shown in the Deployment Receipt.",
          "Models Sub-Tab: Map simple role tiers (default, reasoning, coding, fast) or register Enterprise OpenAI-compatible gateways for OpenCode.",
        ],
        technicalSummary:
          "CompilationResult generates harness-specific file trees plus .harness-eval/ scripts; '1. Deploy & Link Docs' calls deploy_compiled_files(..., preserve_existing_memory) returning {files_written, preserved_memory_files, purged_memory_files} plus discover_and_inject_external_docs manifests, and '2. Evaluate Project' invokes POST /api/runs/evaluate-directory.",
        technicalBullets: [
          "Claude Code targets: CLAUDE.md, .claude/agents/*.md, .claude/skills/*/SKILL.md, .claude/commands/*.md, .claude/settings.local.json, .mcp.json.",
          "Antigravity (AGY) targets: GEMINI.md, .agents/plugins/<arch_id>/plugin.json, rules/AGENTS.md, rules/MEMORY.md, agents/*.md, skills/*/SKILL.md (incl. /commands), hooks.json, mcp_config.json (omitting global ~/.gemini/config duplicates when skip_global_mcp_duplicates=True; post-dedup check_antigravity_mcp_tool_name_limits() warns on 64-char `mcp_<plugin>_<server>_<tool>` overflows, invalid `[a-zA-Z0-9_-]` chars, `< 24`-char unknown budgets, or misplaced `env.timeout` without silent renaming), and .harness-eval/.",
          "OpenCode v1 (`opencode`) targets: AGENTS.md, opencode.json (`agent`/`permission`/`mcp`), .opencode/agent/*.md, .opencode/skills/**, .opencode/command/*.md, .opencode/plugin/harness_eval_telemetry.ts (`HarnessForgeEvalPlugin`).",
          "OpenCode v2 (`opencode_v2`) targets: AGENTS.md, opencode.json (`default_agent`/`agents`/`permissions` using `shell`/`mcp.servers`), .opencode/agents/*.md, .opencode/skills/**, .opencode/commands/*.md, .opencode/plugins/harness_eval_telemetry.ts (`export default { id, setup(ctx) }`) — with scoped memory write/edit rules, narrowed read-only MCP tool allowlists, hardened shell allowlists, portable root cwd handling, and orphan root mcp.json cleanup.",
        ],
      },
      {
        id: "arch-import-directory",
        title: "Import Architecture from Directory (Import Folder)",
        practicalSummary:
          "Already have an existing AI project folder for Antigravity, Claude Code, OpenCode, or generic AGENTS.md? Click 'Import Folder' in the left Blueprints header to scan, preview, and open it on the visual canvas.",
        practicalBullets: [
          "Step 1 — Scan Directory: Enter a folder path, leave Harness on Auto-Detect (or pick explicitly), and keep Redact MCP Secrets & Link Skill Bundle Folders enabled.",
          "Step 2 — Review & Open: Switch between detected harnesses or Antigravity plugins, inspect the inferred pattern rationale, edit Name/Slug ID (or toggle Overwrite), and click 'Import & Open on Canvas'.",
        ],
        technicalSummary:
          "Reverse-compiler (`app.importers.directory_importer`) invokes POST /api/blueprints/import-directory/preview & /api/blueprints/import-directory with lossless `.harness-eval/topology_config.json` restoration when present or heuristic graph/pattern inference otherwise.",
        technicalBullets: [
          "Separates private embedded MCP servers (<agent_id>__<mcp> or Section 6b scope) from shared blueprint.mcp_servers[], redacts literal env/headers secrets into ${ENV_VAR} placeholders, and auto-detects OpenCode v1 vs. v2 directory layouts (restoring scoped allow_write=False memory permissions, read-only MCP allowlists, and deduplicated allowed_commands).",
          "Preserves embedded SkillSpec.files bundles even when link_skill_source_dirs=False, restores commands losslessly from .harness-eval/topology_config.json (including is_builtin/is_customized reconciliation), and skips OpenCode/Antigravity built-in command skill mirrors during heuristic fallback.",
        ],
      },
    ],
  },
  {
    id: "tasks",
    order: "03",
    title: "Benchmark Tasks & Verifiers",
    shortTitle: "Tasks & Verifiers",
    subtitle: "Define reproducible assignments and all 11 deterministic checks",
    practicalSummary:
      "Tab 2 lets you build reusable practice assignments and objective Pass/Fail checklists — covering both software codebases and no-code Business Analysis / Consulting documents.",
    technicalSummary:
      "Author TaskSpec YAML specifications with isolated workspace_source paths, expected_subagents, weighted Verifier checks (across 11 deterministic grader types), and Judge rubric dimensions.",
    targetTab: "tasks",
    targetTabLabel: "Go to Benchmark Tasks",
    sections: [
      {
        id: "tasks-structure",
        title: "Task Metadata, Workspace Source & Subagent Expectations",
        practicalSummary:
          "Every task pairs a clear prompt (the brief given to your AI team) with a safe input folder and an expected specialist roster.",
        practicalBullets: [
          "Starter Templates: Click '+ New Task' to scaffold a Frontend/React UI, Python Feature, Business Analysis (TBA), Product Management, or Custom task.",
          "Workspace Source: Point to any sample repo or real local folder — HarnessForge always runs inside an isolated copy so your original files stay untouched.",
          "Expected Subagents: Lists which specialists should participate (used for alignment with Layer 2 topology checks).",
        ],
        technicalSummary:
          "TaskSpec fields: api_version ('harnessforge/v1'), kind ('TaskSpec'), id, name, category, difficulty ('easy'|'medium'|'hard'), description, prompt, workspace_source, expected_subagents, verifiers, rubric, and tags.",
        technicalBullets: [
          "Edits made in the visual form sync 2-way with the raw YAML editor (save via 'Save Task YAML').",
          "Rubric dimensions (id, name, description, weight) guide Layer 3 LLM-as-a-Judge scoring.",
        ],
      },
      {
        id: "tasks-10-verifiers",
        title: "All 11 Deterministic Verifier Types (Layer 1 — 45% Weight)",
        practicalSummary:
          "Mix and match code/build checks with no-code document audits. Required checks flag a run as incomplete if they fail, while Weights control each check's share of the 45% Deterministic score.",
        practicalBullets: [
          "command_exit_code: Runs any terminal command (e.g. npm run build, npx tsc -b, ruff check) and checks exit code 0.",
          "pytest_pass: Executes pytest (e.g. pytest -v) inside the sandbox or target project Python venv.",
          "file_exists: Confirms a required deliverable file was created (e.g. EPICS_AND_USER_STORIES.md).",
          "file_contains_regex / file_not_contains_regex: Checks that required rules/IDs appear or placeholder stubs (like TODO / NotImplementedError) are absent.",
          "markdown_sections_present: Confirms all comma-separated Markdown headings exist in the target document.",
          "user_story_invest_check: Audits Connextra stories, Ron Jeffries' 3 Cs (Card, Conversation, Confirmation BDD Given/When/Then & TC-xxx), Bill Wake's INVEST, and DoR/DoD.",
          "mermaid_diagram_valid: Validates fenced ```mermaid blocks (flowchart, sequenceDiagram, stateDiagram-v2, erDiagram).",
          "memory_updated: Verifies that a target (or any seeded) memory store file was updated beyond its initial seed hash (and optionally matches a required regex pattern).",
          "git_diff_contains / git_diff_max_lines: Confirms expected files changed in git diff and patch size stays concise.",
        ],
        technicalSummary:
          "Deterministic checks run via backend/app/evaluator/deterministic.py with automatic project .venv discovery (find_project_python) and weight-normalized pass scoring.",
        technicalBullets: [
          "Each check specifies weight (0.5–5.0), required (boolean), and timeout_seconds (5–300s).",
          "all_required_verifiers_passed flips to false if any check with required: true fails.",
          "One-click buttons in Tab 2 insert pre-configured npm run build, npx tsc -b, pytest -v, User Story INVEST, Required Sections, Mermaid, and Memory Updated verifiers.",
        ],
        codeSnippets: [
          {
            id: "task-yaml-example",
            title: "Complete TaskSpec YAML Example (Code + Docs Verifiers)",
            language: "yaml",
            code: `api_version: harnessforge/v1
kind: TaskSpec
id: custom-feature-eval
name: "Feature Delivery & Verification Benchmark"
category: feature
difficulty: medium
description: "Evaluates planning, implementation, tests, and architecture doc updates."
prompt: |
  Implement the requested endpoint with unit tests and update WORKFLOWS_AND_DELIVERY_DOCS.md.
workspace_source: "tasks/sample_repos/auth_service"
expected_subagents:
  - planner
  - coder
  - verifier
verifiers:
  - id: unit_tests
    name: "Run Pytest Suite"
    type: pytest_pass
    command: "pytest -v"
    weight: 2.0
    required: true
    timeout_seconds: 60
  - id: workflow_diagrams
    name: "Valid Mermaid Diagrams"
    type: mermaid_diagram_valid
    target_path: "WORKFLOWS_AND_DELIVERY_DOCS.md"
    weight: 1.0
    required: false
    timeout_seconds: 15`,
          },
        ],
      },
    ],
  },
  {
    id: "runner",
    order: "04",
    title: "Execution Runner & Live Trace",
    shortTitle: "Runner & Trace",
    subtitle: "Pre-flight checks, 3 execution modes, telemetry stream & hook blocks",
    practicalSummary:
      "Tab 3 runs your team inside a safe isolated sandbox and streams every action live so you can see who did what, how long it took, and whether any guardrail stopped a mistake.",
    technicalSummary:
      "Controls sandboxed execution across simulated_benchmark, headless, and interactive RunModes (plus external evaluate-dir evaluation), gated by Pre-Flight Checks and a single-active-run lock.",
    targetTab: "runner",
    targetTabLabel: "Go to Execute & Trace",
    sections: [
      {
        id: "runner-preflight-lock",
        title: "Pre-Flight Checks, Blocking Run Lock & Target Harness Lock",
        practicalSummary:
          "Before starting, Pre-Flight Checks scan for missing folders or active runs so you never waste a test. Only one evaluation runs at a time to keep scores clean.",
        practicalBullets: [
          "Pre-Flight Statuses: Green Pass = ready; Amber Warn = non-blocking heads-up (e.g. CLI missing, will simulate); Red Fail = must fix before starting.",
          "Blocking Run Lock: While an evaluation runs, launch buttons lock and an amber banner lets you click 'Stop & Evaluate Now' to finish early and grade partial outputs.",
          "Target Harness Lock (Top Bar): Click the padlock next to Claude Code / Antigravity / OpenCode to prevent accidental platform switching.",
          "Clear Stale: Cleans up interrupted, orphaned, or cancelled runs marked STALE while preserving completed scorecards.",
        ],
        technicalSummary:
          "Preflight checks run via GET /api/runs/preflight (status: pass | warn | fail). Active runs lock execution controls across Tab 3 and header Deploy & Evaluate.",
        technicalBullets: [
          "Harness binary auto-detection checks claude, agy, and opencode on PATH (overridable via CLAUDE_BINARY, AGY_BINARY, OPENCODE_BINARY).",
          "Target harness selection & lock persist in .harness-data/app_config.json via AppUserConfig.",
        ],
      },
      {
        id: "runner-modes",
        title: "3 Execution Modes + External Project Workspace Evaluation",
        practicalSummary:
          "Pick Simulation for free 5-second topology tests, Headless for automated real AI runs, Interactive to drive the CLI yourself, or Evaluate Project for work already done in your own folder.",
        practicalBullets: [
          "Simulated Sandbox Benchmark: Fastest way to validate workflow order, permissions, and deterministic tests without calling external AI APIs.",
          "Headless Automated Harness CLI: Launches claude -p, opencode run, or agy automatically inside an isolated Git sandbox and evaluates on exit.",
          "Interactive User Session: Prepares the sandbox and displays a copy-paste terminal command; work live while hooks stream events, then click 'Complete & Evaluate Interactive Session'.",
          "External Project Workspace (evaluate-dir): In Tab 1 -> Compiled -> '2. Evaluate Project' (or CLI `harnessforge evaluate-dir`), ingest real .harness-eval telemetry and deliverables from any deployed folder.",
        ],
        technicalSummary:
          "Executor handles simulated_benchmark, headless, and interactive RunModes in .harness-workspaces/run-<id>, plus external directory ingestion via evaluate_deployed_directory.",
        technicalBullets: [
          "Headless CLI commands: `claude -p <prompt> --output-format stream-json`, `opencode run <prompt> --format json`, `agy chat --prompt <prompt>`.",
          "External Project Workspace mode synthesizes deterministic verifiers automatically when no task_id is specified.",
        ],
      },
      {
        id: "runner-telemetry",
        title: "Live Telemetry Cards, execution.log & TopologyViolation Alerts",
        practicalSummary:
          "Inspect each step as clean timeline cards or switch to Plain-Text Log (`execution.log`) and copy the formatted trace with one click.",
        practicalBullets: [
          "Structured Timeline: Color-coded cards for Subagent handoffs (cyan), tool calls, and blocked guardrail violations (rose).",
          "Plain-Text Log (`execution.log`): Formatted diagnostic transcript with 'Copy Log for Feedback' button.",
          "TopologyViolation Cards: Highlight exact hook blocks (e.g. Root Orchestrator attempted direct file write) so you can tighten prompts or workflow edges.",
        ],
        technicalSummary:
          "Telemetry coalesces .harness-eval/telemetry.jsonl hook emissions and parsed CLI transcripts into SessionStart, SubagentStart, PreToolUse, PostToolUse, PreCompact, TopologyViolation, SubagentStop, and SessionStop events.",
        technicalBullets: [
          "Every PreToolUse/SubagentStart tracks agent_id, tool_name, duration_ms, input_tokens, output_tokens, cache_read_tokens, and cost_usd.",
          "GET /api/runs/{id}/log renders clean execution.log output for feedback or external review.",
        ],
      },
    ],
  },
  {
    id: "evaluation",
    order: "05",
    title: "4-Layer Evaluation & Pricing",
    shortTitle: "Evaluation",
    subtitle: "Composite formula, pattern-aware scoring, LLM Judge & token pricing",
    practicalSummary:
      "Tab 4 turns raw run logs into a balanced 0–100 report card combining objective checks, team workflow discipline, efficiency, AI Judge feedback, and your own 1–5 star rating.",
    technicalSummary:
      "Four-layer grading pipeline combining weighted deterministic verifiers (45%), pattern-aware trajectory & topology adherence (20%), efficiency (15%), and dual-provider Judge rubric scoring (20%).",
    targetTab: "evaluation",
    targetTabLabel: "Go to Evaluation Scorecard",
    sections: [
      {
        id: "eval-formula",
        title: "Composite Score Formula & Layer 1 Auto-Synthesis",
        practicalSummary:
          "Almost half of the score (45%) comes from objective pass/fail checks on actual files and tests, while the remaining 55% grades how cleanly your AI team collaborated.",
        practicalBullets: [
          "45% Deterministic Outcome Checks: Weighted pass rate of pytest, build scripts, file presence, Mermaid diagrams, and User Story INVEST rules.",
          "20% Topology Adherence: Did your team follow required workflow edges and pattern rules without skipping specialists or hitting guardrail blocks?",
          "15% Tool & Turn Efficiency: Penalizes failed tool retries, redundant file reads, and turn-budget overruns.",
          "20% LLM-as-a-Judge: Qualitative 1–5 rubric grading Task Correctness, Code/Doc Quality, and Orchestration Fidelity.",
          "Auto-Synthesized Project Verifiers: When evaluating an external project without a custom task, HarnessForge automatically detects pytest suites, Python compileall checks, npm run build, and BA delivery files.",
        ],
        technicalSummary:
          "Calculated in backend/app/evaluator/advisor.py: `0.45 * deterministic_score + 0.20 * topology_adherence_pct + 0.15 * efficiency_pct + 0.20 * judge_score`.",
        technicalBullets: [
          "synthesize_project_verifiers() inspects tests/, backend/tests/, app/, src/, package.json (build script + node_modules), WORKFLOWS_AND_DELIVERY_DOCS.md, and EPICS_AND_USER_STORIES.md.",
          "bootstrap_project_python_env() can locate or provision .venv interpreters for Python projects.",
        ],
        codeSnippets: [
          {
            id: "eval-composite-formula",
            title: "4-Layer Composite Index Formula",
            language: "text",
            code: `Overall Composite Score (0–100) =
    0.45 * Deterministic Verifiers (%)
  + 0.20 * Topology Adherence (%)
  + 0.15 * Efficiency Score (%)
  + 0.20 * LLM-as-a-Judge Score (0–100)`,
          },
        ],
      },
      {
        id: "eval-pattern-trajectory",
        title: "Layer 2 Pattern-Aware Trajectory Rules & Per-Node Breakdown",
        practicalSummary:
          "Grading automatically adapts to the pattern you chose — checking round caps in Debates, loop limits in Gated Verification, sequential order in Artifact Pipelines, and ping-pong detection in Swarms.",
        practicalBullets: [
          "swarm-p2p: Checks peer handoffs against max_peer_handoffs and flags ABAB ping-pong loops between two peers.",
          "gated-verification: Checks loop iterations against max_iterations and flags when human escalation was needed.",
          "debate-consensus: Confirms the Consensus Judge was reached and debate rounds stayed within max_debate_rounds.",
          "neuro-symbolic: Confirms real deterministic tools/harnesses ran and repair cycles stayed within max_repair_cycles.",
          "artifact-only-pipeline: Confirms required stages ran strictly in sequential order without out-of-order jumps.",
          "Blueprint Memory Telemetry: Displays Memory Reads, Memory Writes, and Blocked RO Writes in Tab 4 and warns if configured memory was never queried or a read-only binding blocked a write.",
          "Per-Node Breakdown: Horizontal bars highlight if one agent consumed >70% of tokens or time.",
        ],
        technicalSummary:
          "analyze_trajectory_and_topology() in backend/app/evaluator/trajectory.py enforces pattern-specific adherence penalties and efficiency deductions alongside bottleneck_warnings and Layer 2 memory telemetry counters.",
        technicalBullets: [
          "swarm-p2p: `handoffs_count > max_peer_handoffs` reduces topology adherence; ABAB sequence (`seq[i] == seq[i+2] && seq[i+1] == seq[i+3]`) deducts 0.12 efficiency.",
          "gated-verification: `loop_iterations > max_iterations` adds adherence penalty and escalation warning.",
          "debate-consensus: Checks `judge_ids & visited_set` reachability and `loop_iterations <= max_debate_rounds`.",
          "neuro-symbolic: Checks `has_deterministic_tool_exec` (shell/verifier activity) and `loop_iterations <= max_repair_cycles`.",
          "artifact-only-pipeline: Compares first-visit indices of `required_subagent_edges` targets for strict monotonic order.",
          "Memory Telemetry: `memory_reads_count`, `memory_writes_count`, and `memory_blocked_writes_count` summarize agent interactions with configured stores.",
        ],
      },
      {
        id: "eval-judge-pricing",
        title: "Layer 3 LLM Judge, Human 1–5 Star Annotation & Token Pricing",
        practicalSummary:
          "Read the AI Judge's executive summary, add your own 1–5 star rating and review notes, and customize token pricing per provider in the Settings gear modal.",
        practicalBullets: [
          "Human Grade & Notes: Save a 1–5 star rating and qualitative comments directly on any evaluated run.",
          "Settings Modal (Gear Icon in Top Bar): Edit USD rates per 1M input, output, and cache-read tokens for Anthropic, Google, OpenCode, and OpenAI.",
          "Model Overrides: Pin custom per-model pricing rates for enterprise or self-hosted models (or reset defaults anytime).",
        ],
        technicalSummary:
          "Judge supports harness_cli, direct api_key (Anthropic/OpenAI/custom base_url), or deterministic heuristic_fallback. TokenPricingConfig persists in .harness-data/app_config.json.",
        technicalBullets: [
          "AppUserConfig.token_pricing stores `providers[provider][tier]` (default, reasoning, coding, fast, free) plus `model_overrides[model_id]`.",
          "Each rate defines `input_per_1m`, `output_per_1m`, and `cache_read_per_1m` in USD.",
        ],
      },
    ],
  },
  {
    id: "compare-advisor",
    order: "06",
    title: "A/B Matrix & AI Advisor (v2 Diff)",
    shortTitle: "Compare & Advisor",
    subtitle: "Benchmark architectures across harnesses and apply trace-driven upgrades",
    practicalSummary:
      "Tabs 5 and 6 close the improvement loop: compare designs or harnesses side-by-side in the A/B Matrix, then let the AI Architecture Advisor turn run telemetry into a ready-to-apply v2 upgrade.",
    technicalSummary:
      "Side-by-side multi-run comparison (compare_runs_ab) and automated telemetry/verifier diagnosis (generate_advisor_suggestion) producing unified YAML diffs and one-click blueprint evolution.",
    targetTab: "compare",
    targetTabLabel: "Go to A/B Matrix",
    sections: [
      {
        id: "comp-ab-matrix",
        title: "Tab 5: Side-by-Side A/B Comparison Matrix",
        practicalSummary:
          "Never guess whether adding a QA Critic or switching from OpenCode to Claude Code helps — check two or more runs and get an instant WINNER badge and plain-English takeaways.",
        practicalBullets: [
          "Cross-Architecture A/B: Compare a Solo baseline against Planner-Coder-Verifier or Debate Consensus on the exact same task.",
          "Cross-Harness A/B: Run the identical blueprint on Claude Code, Antigravity, and OpenCode and compare score, cost, and speed side-by-side.",
          "WINNER Badge & Takeaways: Automatically highlights the top scorer (breaking ties by lower cost) plus Most Cost-Efficient and Lowest Latency callouts.",
        ],
        technicalSummary:
          "compare_runs_ab() ranks evaluated runs by overall_composite_score descending and total_cost_usd ascending, emitting comparison_matrix and key_takeaways.",
        technicalBullets: [
          "Matrix rows: Composite Score, Deterministic Verifiers %, Topology Adherence %, Tool & Turn Efficiency %, LLM Judge Score, Total Tokens, Cost (USD), Duration (ms), and Handoffs.",
        ],
      },
      {
        id: "comp-ai-advisor",
        title: "Tab 6: AI Architecture Advisor & v2 Blueprint Evolution",
        practicalSummary:
          "When a run misses checks or wastes tokens, Tab 6 points out exact root causes (Critical, Warning, or Optimization) and writes an upgraded v2 blueprint you can apply or deploy in one click.",
        practicalBullets: [
          "Severity-Tagged Diagnoses: Critical (missing QA verifier or failed required checks), Warning (blocked hook violations or context bottlenecks), and Optimization (model tier tuning).",
          "Apply Patch: Updates your current blueprint in place to the proposed version (e.g. v1.0.0 -> v1.1.0).",
          "Save as New v2 Blueprint: Keeps v1 intact and saves a separate upgraded copy so you can A/B test v1 vs. v2 in Tab 5.",
          "Apply Patch & Re-Deploy to Project: Applies the v2 patch AND immediately writes the updated native files into your target workspace folder.",
        ],
        technicalSummary:
          "generate_advisor_suggestion(run_id) inspects EvaluationReport verifier failures, trajectory bottleneck warnings, and token concentration to synthesize proposed_blueprint and unified_yaml_diff.",
        technicalBullets: [
          "Supports 'Re-Analyze Trace' regeneration, in-place patch application (`applyAdvisorSuggestion`), new v2 cloning, and chained apply + `exportBlueprint` re-deployment.",
        ],
      },
    ],
  },
  {
    id: "mcp-cli",
    order: "07",
    title: "MCP Server & CLI Reference",
    shortTitle: "MCP & CLI",
    subtitle: "All 21 MCP tools, mcp.json config, harnessforge CLI & harness playbooks",
    practicalSummary:
      "Prefer driving HarnessForge directly from your AI coding assistant or PowerShell? Connect HarnessForge as an MCP Server or use the `harnessforge` command-line tool.",
    technicalSummary:
      "FastMCP server (`harnessforge-mcp` / `app.mcp.server`) exposing 21 architecture/import/MCP/memory/task/evaluation tools over stdio or SSE, paired with the Typer CLI (`harnessforge`) and harness prompt playbooks.",
    targetTab: "studio",
    targetTabLabel: "Return to Studio",
    sections: [
      {
        id: "mcp-config-snippet",
        title: "Connecting HarnessForge as an MCP Server (mcp.json)",
        practicalSummary:
          "Add this block to your Claude Code, Antigravity, or OpenCode MCP config so your AI assistant can design, inspect, deploy, and score HarnessForge blueprints conversationally.",
        practicalBullets: [
          "Works over stdio (default), sse, or streamable-http (`harnessforge mcp start --transport streamable-http --port 8766`).",
          "For standalone semantic retry memory across attempts (`TaskOutcomeMemory`), run `harnessforge mcp memory-start` (or `task-outcome-mcp`).",
          "Set optional top-level \"timeout\": 240000 (ms) at the server root for slow local LLM backends — never inside env.",
        ],
        technicalSummary:
          "Entry points registered in pyproject.toml: `harnessforge-mcp = \"app.mcp.server:main\"` (21 core tools) and `task-outcome-mcp = \"app.mcp.memory_mcp_server:main\"` (3 standalone retry-memory tools).",
        technicalBullets: [
          "Supports dual-mode local storage access directly against blueprints/*.yaml, tasks/*.yaml, and .harness-data/harnessforge.db.",
          "Run `harnessforge mcp list` to inspect all 13 built-in catalog presets and host-detected MCP servers (preserving optional `timeout` in ms).",
        ],
        codeSnippets: [
          {
            id: "mcp-json-snippet",
            title: "Copyable mcp.json Configuration for HarnessForge",
            language: "json",
            code: `{
  "mcpServers": {
    "harnessforge": {
      "command": "d:/Python_Projects/Harness Evaluation Tool/backend/.venv/Scripts/python.exe",
      "args": ["-m", "app.mcp.server"],
      "cwd": "d:/Python_Projects/Harness Evaluation Tool/backend",
      "timeout": 240000
    }
  }
}`,
          },
        ],
      },
      {
        id: "mcp-21-tools",
        title: "All 21 HarnessForge MCP Tools",
        practicalSummary:
          "Your AI assistant gains 21 tools grouped into Discovery, Blueprint Authoring & Directory/Skill Import, MCP Scope Management, Blueprint Memory, Deployment, Benchmarking, Evaluation, and Coaching.",
        practicalBullets: [
          "Discovery (4): list_mcp_catalog, list_architecture_patterns, list_blueprints_and_tasks, inspect_blueprint.",
          "Authoring, CRUD & Import (7): describe_and_build_system, save_blueprint, update_blueprint, delete_blueprint, validate_and_save_blueprint, import_blueprint_from_directory, import_skill_directory.",
          "MCP Scope Management (3): upsert_blueprint_mcp_server, convert_blueprint_mcp_scope, remove_blueprint_mcp_server.",
          "Blueprint Memory (2): upsert_blueprint_memory, remove_blueprint_memory.",
          "Deploy, Benchmark, Evaluate & Advise (5): compile_and_deploy_system, create_benchmark_task, run_benchmark_task, evaluate_workspace_deliverables, get_advisor_recommendations.",
        ],
        technicalSummary:
          "Complete reference of all 21 `@mcp_server.tool()` endpoints in `backend/app/mcp/server.py`:",
        technicalBullets: [
          "1. `list_mcp_catalog(workspace_dir='')` — Lists 13 built-in presets (including `memory-obsidian-vault` & `memory-obsidian-rest`) and host-detected MCP servers (including optional top-level `timeout` in ms).",
          "2. `list_architecture_patterns()` — Returns all 7 canonical patterns, trade-offs, and default_pattern_config.",
          "3. `list_blueprints_and_tasks()` — Summarizes saved blueprints (with MCP bindings) and benchmark tasks.",
          "4. `inspect_blueprint(blueprint_id)` — Returns full YAML, topology, roles, skills, commands, hooks, memory, and MCP summaries.",
          "5. `describe_and_build_system(...)` — Scaffolds or builds full custom AgentArchitecture blueprints (patterns, custom agents/roles/skills with optional `files`/`commands_json`/hooks/edges, `memory_stores_json`, `memory_flows_json`, `auto_generate_memory_skills`, independent & embedded MCPs, `save=True`, emitting memory contradiction & command agent warnings).",
          "6. `save_blueprint(blueprint_yaml, blueprint_spec, ...)` — Creates or upserts a validated blueprint from YAML or JSON.",
          "7. `update_blueprint(blueprint_id, patch_spec, patch_yaml, merge_lists_by_id, ...)` — Deep-merges partial patches onto an existing blueprint.",
          "8. `delete_blueprint(blueprint_id)` — Deletes a saved blueprint YAML file.",
          "9. `validate_and_save_blueprint(...)` — Schema-validates YAML/spec, preserves/populates visual layout, returns authoring warnings (including memory grant contradictions and unknown command `agent` / `assigned_agents` references), and saves.",
          "10. `upsert_blueprint_mcp_server(blueprint_id, mcp_id, scope, owner_agent_id, ...)` — Adds/updates an independent or embedded MCP server (accepting optional top-level `timeout` in integer ms with strict validation).",
          "11. `convert_blueprint_mcp_scope(blueprint_id, mcp_id, target_scope, agent_id, keep_shared_copy)` — Converts MCPs between embedded and independent scopes.",
          "12. `remove_blueprint_mcp_server(blueprint_id, mcp_id, scope, agent_id, detach_only)` — Removes or detaches an MCP server.",
          "13. `compile_and_deploy_system(blueprint_id, harness, target_workspace_dir, external_docs_dir, ..., skip_global_mcp_duplicates=True, preserve_existing_memory=True)` — Compiles & deploys native files for `claude_code`, `antigravity`, `opencode`, or `opencode_v2` + external docs manifests (reusing global Antigravity MCPs and preserving persistent memory files by default).",
          "14. `import_blueprint_from_directory(directory_path, harness='auto', plugin_id='', blueprint_id='', name='', dry_run=False, overwrite=False, redact_secrets=True, link_skill_source_dirs=True)` — Reverse-compiles an existing project directory into a validated blueprint.",
          "15. `create_benchmark_task(task_id, name, description, prompt, verifiers_json, workspace_source, rubric_dimensions_json)` — Saves a new TaskSpec YAML.",
          "16. `run_benchmark_task(blueprint_id, task_id, harness, mode, custom_prompt_override)` — Runs a sandboxed benchmark execution.",
          "17. `evaluate_workspace_deliverables(target_workspace_dir, task_id, external_docs_dir)` — Evaluates a deployed folder and returns the 4-layer scorecard.",
          "18. `get_advisor_recommendations(run_id)` — Generates AI Advisor diagnoses and proposed v2 YAML.",
          "19. `upsert_blueprint_memory(blueprint_id, memory_id, scope, ..., mcp_server_json='', mcp_write_scope='', ...)` — Creates or updates a shared or private memory store (including single-box inline `mcp_server_json` and folder-scoped `mcp_write_scope`) with least-privilege agent bindings.",
          "20. `remove_blueprint_memory(blueprint_id, memory_id, scope='auto', owner_agent_id='', detach_only=False)` — Removes a shared/private memory store (pruning orphaned `memory_flows`) or detaches an agent binding.",
          "21. `import_skill_directory(architecture_id, source_dir, embed_files=True, link_source_dir=False, assign_to_agents=None)` — Imports a local multi-file skill folder (`SKILL.md` + `references/`, `scripts/`, `assets/`, `resources/`) directly into a blueprint's `SkillSpec.files`.",
        ],
      },
      {
        id: "cli-commands-playbooks",
        title: "harnessforge CLI Commands & Harness Playbooks",
        practicalSummary:
          "Use the `harnessforge` CLI for headless automation, and use the right invocation style inside Claude Code, Antigravity, or OpenCode once deployed.",
        practicalBullets: [
          "Claude Code (`claude`): `/verify-setup`, `/evaluate-project`, `/<custom_command>`, or ask the Lead Orchestrator in plain English (follows CLAUDE.md).",
          "Antigravity (`agy` / IDE): Ask `Run the verify-setup skill`, `Run the evaluate-project skill`, or invoke custom plugin command skills (e.g. `generate-tba-pack` in TBA blueprints, under `.agents/plugins/<arch_id>/skills/<slug>/SKILL.md`), or `Follow GEMINI.md and invoke <subagent>`.",
          "OpenCode (`opencode`): Press Tab to switch agents, mention `@<agent_id>`, or invoke `/verify-setup`, `/evaluate-project`, and custom commands.",
        ],
        technicalSummary:
          "All Typer commands implemented in `backend/app/cli.py`:",
        technicalBullets: [
          "`harnessforge serve [--host 127.0.0.1] [--port 8765] [--reload]` — Start FastAPI backend server.",
          "`harnessforge list` — Print tables of available blueprints and benchmark tasks.",
          "`harnessforge compile <arch_id> --harness <claude_code|antigravity|opencode|opencode_v2> [--output <dir>] [--skip-global-mcp-duplicates/--include-global-mcp-duplicates] [--preserve-existing-memory/--no-preserve-existing-memory]` — Preview or deploy compiled native files.",
          "`harnessforge import-dir <directory> [--harness auto|antigravity|claude_code|opencode|opencode_v2|generic] [--plugin <id>] [--id <slug>] [--name <title>] [--dry-run] [--overwrite] [--redact/--no-redact] [--link-skills/--no-link-skills]` — Reverse-compile an existing directory into a blueprint YAML.",
          "`harnessforge run <arch_id> <task_id> --harness <...> [--mode simulated_benchmark|headless|interactive] [--advisor/--no-advisor]` — Execute & grade in sandbox.",
          "`harnessforge evaluate-dir <project_dir> [--task <task_id>]` — Score a deployed folder and generate AI Advisor diagnoses.",
          "`harnessforge mcp start [--transport stdio|sse|streamable-http] [--port 8766]` / `harnessforge mcp memory-start` (`task-outcome-mcp`) / `harnessforge mcp list` — Start core 21-tool FastMCP server, start standalone 3-tool TaskOutcomeMemory stdio server, or list MCP catalog.",
        ],
        codeSnippets: [
          {
            id: "cli-examples",
            title: "Common PowerShell CLI Commands",
            language: "powershell",
            code: `cd "d:\\Python_Projects\\Harness Evaluation Tool\\backend"

# List blueprints & tasks
.\\.venv\\Scripts\\harnessforge.exe list

# Compile & deploy to a project workspace
.\\.venv\\Scripts\\harnessforge.exe compile planner-coder-verifier --harness opencode --output "D:\\MyProject"

# Reverse-compile an existing directory into a blueprint
.\\.venv\\Scripts\\harnessforge.exe import-dir "D:\\MyProject" --harness auto --dry-run

# Run a benchmark and auto-advise
.\\.venv\\Scripts\\harnessforge.exe run planner-coder-verifier bugfix-auth-token --harness claude_code

# Evaluate deliverables inside an already-deployed project directory
.\\.venv\\Scripts\\harnessforge.exe evaluate-dir "D:\\MyProject" --task tba-focusflow-todo-app`,
          },
        ],
      },
      {
        id: "task-outcome-memory",
        title: "Standalone TaskOutcomeMemory MCP Server & Custom MCP MemoryStoreSpec",
        practicalSummary:
          "Pair HarnessForge with the optional 3-tool TaskOutcomeMemory server (`task-outcome-mcp`) so agents record past outcomes in SQLite and synthesize cleaner retry plans from LM Studio or Ollama before retrying failed steps.",
        practicalBullets: [
          "3 Standalone Retry-Memory Tools: `record_outcome` (save attempt + embedding), `recall_outcomes` (semantic similarity search with status/harness/metadata filters), and `prepare_retry_plan` (synthesize actionable retry advice).",
          "LM Studio & Ollama Compatible: Works out of the box with both LM Studio (`http://localhost:1234/v1`) and local Ollama (`http://localhost:11434/v1/`), stripping `<think>` reasoning tags automatically.",
          "Wire Inside Any Blueprint: In Tab 1 -> Memory -> + New Store, choose 'Custom MCP Memory Server' (`mcp_custom`), set server ID to short `tom` for Antigravity compatibility, and configure top-level `timeout: 240000` (ms).",
        ],
        technicalSummary:
          "Standalone `MCPServer(\"TaskOutcomeMemory\")` in `backend/app/mcp/memory_mcp_server.py` paired with `app.runner.agent_loop` (`run_agent_loop`, `run_agent_loop_with_session`), zero extra runtime dependencies beyond `httpx` and `mcp>=2.0.0`.",
        technicalBullets: [
          "`extract_and_clean_llm_message()` checks `content` first (`used_reasoning_fallback=False`), then falls back across `(\"reasoning_content\", \"reasoning\")` (`used_reasoning_fallback=True`) for LM Studio and Ollama reasoning models.",
          "`LMStudioClient._post_json()` translates `httpx.HTTPStatusError` (<=500-char snippet + `reason_phrase` fallback), `httpx.TimeoutException`, `httpx.RequestError`, and JSON errors into descriptive `RuntimeError`s.",
          "`_run_tool_json()` translates errors into `TaskOutcomeValidationError` / `TaskOutcomeToolError` (`ToolError` subclasses) for verbatim MCP client surfacing under `mcp>=2.0.0`, while `_resolve_errlog()` falls back `sys.stderr -> sys.__stderr__ -> subprocess.DEVNULL` for Windows pytest `stdio_client` capture.",
          "Start via `harnessforge mcp memory-start`, `task-outcome-mcp`, or `python -m app.mcp.memory_mcp_server`; see `docs/TASK_OUTCOME_MEMORY.md` and `docs/examples/` (Antigravity Ollama + OpenCode v1/v2 LM Studio presets).",
        ],
        codeSnippets: [
          {
            id: "tom-memory-store-yaml",
            title: "Custom MCP MemoryStoreSpec YAML (id: tom, Top-Level timeout: 240000)",
            language: "yaml",
            code: `memory_stores:
  - id: task_outcomes
    name: Task Outcome Memory
    backend: mcp
    kind: episodic
    lifetime: persistent
    mcp_server:
      id: tom
      transport: stdio
      command: "\${WORKSPACE}/backend/.venv/Scripts/python.exe"
      args: ["-m", "app.mcp.memory_mcp_server"]
      cwd: "\${WORKSPACE}/backend"
      timeout: 240000
      env:
        LM_STUDIO_BASE_URL: "http://localhost:11434/v1/"
        LM_STUDIO_EMBED_MODEL: "nomic-embed-text"
        LM_STUDIO_MODEL: "gemma4:e4b"
        TASK_OUTCOME_DB_PATH: "\${WORKSPACE}/.harness-data/task_outcomes.db"`,
          },
        ],
      },
    ],
  },
  {
    id: "troubleshooting",
    order: "08",
    title: "Troubleshooting & A–Z Glossary",
    shortTitle: "Troubleshooting",
    subtitle: "Quick fixes for common setup, topology, MCP, and runtime issues",
    practicalSummary:
      "Stuck on a disabled Run button, missing role badge, or backend connection warning? Check the quick fixes below or filter the plain-English glossary.",
    technicalSummary:
      "Diagnostic playbook for unmatched MCP references, out-of-order edge/hook blocks, stale sandbox cleanup, port/binary overrides, and unresolved role_id references.",
    sections: [
      {
        id: "ts-common-fixes",
        title: "Common Pitfalls & Fast Fixes",
        practicalSummary:
          "Most issues are caused by an unconnected card, an active run lock, or an out-of-order workflow edge.",
        practicalBullets: [
          "Unmatched MCP Agent IDs: If an agent lists an Independent MCP ID that isn't defined at the blueprint level (or an MCP card has no agent wires), bind them in the Agent Inspector or convert it to an Embedded MCP.",
          "Out-of-Order Edges or Hook Blocks: Check Workflow Handoff Edges (#1, #2, #3...) in the Inspector and verify whether a PreToolUse hook blocked a read-only agent from writing files.",
          "Stale Runs & Sandbox Cleanup: Click 'Clear Stale' in Tab 3 Execution History to purge interrupted runs and orphan sandboxes without losing valid evaluations.",
          "Backend Connection (Port 8765 / Frontend 5173): Verify the backend terminal is running `harnessforge serve` and `http://127.0.0.1:8765/api/health` returns `{\"status\":\"ok\"}`.",
          "Antigravity MCP Tool-Name 64-Char Limit ('not enabled' / 'parameters: null'): Antigravity joins plugin + server + tool (`mcp_<blueprint_id>_<server_id>_<tool>` <= 64 chars). Shorten long server IDs (e.g. use `tom` instead of `task-outcome-memory`) or blueprint IDs, or move the MCP into global `~/.gemini/config/mcp_config.json` (which has no plugin prefix).",
          "Slow Local LLM MCP Timeouts: Set top-level \"timeout\": 240000 (integer ms) on the MCP server object rather than placing `timeout` inside `env`.",
          "Unresolved role_id Quick-Fix: Open Tab 1 -> Roles panel; click 'Create Role' on the amber warning banner to scaffold the missing Role definition, or 'Unlink' to clear it.",
        ],
        technicalSummary:
          "Environment variable overrides, storage reset paths, Antigravity MCP limits, and validator diagnostics.",
        technicalBullets: [
          "Antigravity 64-char guard: `check_antigravity_mcp_tool_name_limits(arch_id, specs_to_emit)` runs post-dedup without silent renaming, verifying `^[a-zA-Z0-9_-]+$`, known longest-tool lengths + `24`-char minimum budget for custom servers, and misplaced `env.timeout` keys.",
          "Custom CLI paths: Set `$env:CLAUDE_BINARY`, `$env:OPENCODE_BINARY`, or `$env:AGY_BINARY` before launching `harnessforge serve`.",
          "Reset run history cleanly: Remove `.harness-data/harnessforge.db` and `.harness-workspaces/` while keeping `blueprints/*.yaml` and `tasks/*.yaml` untouched.",
          "Validate YAML & warnings programmatically via MCP `validate_and_save_blueprint` or `inspect_blueprint`.",
        ],
        codeSnippets: [
          {
            id: "ts-env-overrides",
            title: "Custom Harness Binary Environment Overrides (PowerShell)",
            language: "powershell",
            code: `$env:CLAUDE_BINARY = "C:\\path\\to\\claude.exe"
$env:OPENCODE_BINARY = "C:\\path\\to\\opencode.exe"
$env:AGY_BINARY = "C:\\path\\to\\agy.exe"
cd "d:\\Python_Projects\\Harness Evaluation Tool\\backend"
.\\.venv\\Scripts\\harnessforge.exe serve --port 8765`,
          },
        ],
      },
    ],
  },
];

export const GLOSSARY_ENTRIES: GlossaryEntry[] = [
  {
    term: "Agent / Subagent",
    category: "Core",
    practicalDefinition:
      "A specialist AI team member with its own job description, tools, model tier, and write/shell permissions.",
    technicalDefinition:
      "SubagentSpec compiled to native subagent manifests (.claude/agents, .agents/plugins/<arch_id>/agents, .opencode/agent or .opencode/agents) with role_id, tools, permissions/steps, and max_turns.",
  },
  {
    term: "Artifact-Only Pipeline",
    category: "Topology",
    practicalDefinition:
      "A sequential workflow where specialists exchange compact deliverables (like Plan -> Guidelines -> Code -> Audit) instead of long chat logs.",
    technicalDefinition:
      "Canonical pattern `artifact-only-pipeline` with `strict_schema_handoff` and `no_shared_history`, verified for strict sequential stage order.",
  },
  {
    term: "Benchmark Task",
    category: "Evaluation",
    practicalDefinition:
      "A reusable practice assignment paired with automatic Pass/Fail grading rules so you can test team designs objectively.",
    technicalDefinition:
      "TaskSpec YAML defining prompt, workspace_source, expected_subagents, Verifier checks, and LLM Judge rubric dimensions.",
  },
  {
    term: "Blueprint",
    category: "Core",
    practicalDefinition:
      "Your complete saved AI team design: orchestrator, specialists, workflow order, skills, guardrails, memory stores, and MCP tools.",
    technicalDefinition:
      "AgentArchitecture Pydantic/YAML specification stored in blueprints/*.yaml with two-way sync to the ReactFlow canvas.",
  },
  {
    term: "Blueprint Memory (Shared & Private)",
    category: "Core",
    practicalDefinition:
      "Persistent or session-scoped knowledge stores configured either as shared Rose canvas nodes or private per-agent stores.",
    technicalDefinition:
      "`MemoryStoreSpec` entries in `blueprint.memory_stores[]` (canvas key `memory:<id>`) and `agent.private_memory[]`, bound via `agent.memory_access[]` and `native_memory_scope`.",
  },
  {
    term: "Memory Access Control (R vs RW)",
    category: "Evaluation",
    practicalDefinition:
      "Least-privilege permission per agent-memory link: Read-Only (R) allows reading facts while Read/Write (RW) permits updating them.",
    technicalDefinition:
      "`AgentMemoryBinding.access` (`read` | `read_write`); runtime hooks block unauthorized writes to `read` bindings and increment `memory_blocked_writes_count`.",
  },
  {
    term: "Memory Backends (file / native / mcp)",
    category: "MCP & Harness",
    practicalDefinition:
      "Choose how memory is stored from one unified Storage Type selector: local Markdown/JSON workspace files ('file'), harness-native memory ('native'), or a self-contained single-box MCP backend ('mcp_server' inline for Obsidian Vault/REST, Knowledge Graph, SQLite, or Mem0).",
    technicalDefinition:
      "`MemoryBackend`: `'file' | 'native' | 'mcp'`; `'file'` supports `path`, `format`, `track_in_git`, `seed_content`, `preload_in_context`, and `preserve_if_exists`; `'mcp'` embeds `mcp_server` (`MCPServerSpec`, auto-syncing `mcp_server_id`) and optional `mcp_write_scope` (full-store reads + fail-closed subfolder writes).",
  },
  {
    term: "Memory Flush & PreCompact",
    category: "Evaluation",
    practicalDefinition:
      "Automatically prompts agents to save key knowledge before context compaction or when finishing a session.",
    technicalDefinition:
      "`flush_on_compact` (triggered at `orchestrator.budgets.context_compaction_threshold_pct`, emitting `PreCompact`) and `flush_on_stop` lifecycle flags.",
  },
  {
    term: "Memory Kinds (semantic / episodic / working / procedural)",
    category: "Core",
    practicalDefinition:
      "Categorizes what a store holds: durable facts (semantic), session lessons (episodic), active scratchpads (working), or repeatable recipes (procedural).",
    technicalDefinition:
      "`MemoryKind`: `'semantic' | 'episodic' | 'working' | 'procedural'` paired with `MemoryLifetime`: `'persistent' | 'session'`.",
  },
  {
    term: "Memory-to-Memory Flows (memory_flows)",
    category: "Core",
    practicalDefinition:
      "Directed arrows between two Memory Stores (e.g., Session Scratchpad → Obsidian Vault) that govern promotion, summarization, sync, or archival before compaction or Stop.",
    technicalDefinition:
      "`MemoryFlowSpec` in `blueprint.memory_flows[]` (`flow_type`: `promote|summarize|sync|archive`; `trigger`: `on_stop_or_compact|on_stop|on_compact|on_demand`; `executor_agent_id`; optional `require_target_write_on_stop` Stop gate checked against `state['written_memory_store_ids']`).",
  },
  {
    term: "Obsidian Vault MCP & Write Scope (mcp_write_scope)",
    category: "MCP & Harness",
    practicalDefinition:
      "Connects your team to an Obsidian Markdown vault (`memory-obsidian-vault` or `memory-obsidian-rest`) in one Memory box where agents can read anywhere in the vault while writes stay safely locked inside a designated subfolder.",
    technicalDefinition:
      "Single-box inline `MemoryStoreSpec.mcp_server` + optional `mcp_write_scope` folder prefix enforced fail-closed across `hook_runner.py`, OpenCode's TS plugin, and `trajectory.py` (blocking pathless active-file writes, `..` traversal, and out-of-scope targets).",
  },
  {
    term: "memory_updated Verifier",
    category: "Evaluation",
    practicalDefinition:
      "An objective Layer 1 test confirming agents actually wrote new discoveries into a memory file rather than leaving the initial template untouched.",
    technicalDefinition:
      "Deterministic verifier comparing current memory file SHA-256 against `memory_seed_hashes` in `topology_config.json` and optional `pattern` regex.",
  },
  {
    term: "/remember & /recall Skills",
    category: "Core",
    practicalDefinition:
      "Auto-generated slash playbooks that teach agents cleanly how to retrieve past context and record durable findings.",
    technicalDefinition:
      "Synthesized automatically during compilation when `blueprint.auto_generate_memory_skills` or `store.auto_generate_skills` is enabled.",
  },
  {
    term: "Composite Score",
    category: "Evaluation",
    practicalDefinition:
      "The 0–100 headline grade combining deliverable checks (45%), workflow adherence (20%), efficiency (15%), and Judge review (20%).",
    technicalDefinition:
      "Weighted evaluation metric: `0.45 * deterministic + 0.20 * topology_adherence_pct + 0.15 * efficiency_pct + 0.20 * judge_score`.",
  },
  {
    term: "Debate / Multi-Agent Consensus",
    category: "Topology",
    practicalDefinition:
      "A structured debate between a Proposer and Critic across capped rounds before a Consensus Judge decides.",
    technicalDefinition:
      "Canonical pattern `debate-consensus` configuring `max_debate_rounds`, `consensus_rule`, and Judge reachability verification.",
  },
  {
    term: "Deterministic Verifier",
    category: "Evaluation",
    practicalDefinition:
      "An objective Pass/Fail check (such as running tests, checking a file exists, or auditing User Stories) that always grades consistently.",
    technicalDefinition:
      "One of 11 Layer 1 graders (`command_exit_code`, `pytest_pass`, `file_exists`, regex, markdown sections, INVEST, Mermaid, `memory_updated`, git diff).",
  },
  {
    term: "Embedded vs. Independent MCP",
    category: "MCP & Harness",
    practicalDefinition:
      "Embedded MCPs belong privately inside one agent; Independent MCPs sit on the canvas as shared purple cards wired to multiple agents.",
    technicalDefinition:
      "Agent `embedded_mcp_servers[]` (auto-namespaced if raw IDs collide across agents) vs. blueprint-level `mcp_servers[]` referenced by `agent.mcp_servers[]`.",
  },
  {
    term: "Enforcement Mode",
    category: "Topology",
    practicalDefinition:
      "Controls whether workflow rules are enforced via instructions (Prompt), hard runtime checks (Hook), or both (Dual).",
    technicalDefinition:
      "`topology.enforcement_mode`: `'prompt' | 'hook' | 'dual'`; `'dual'` pairs compiled Markdown contracts with `.harness-eval/hook_runner.py`.",
  },
  {
    term: "External Docs Linking",
    category: "MCP & Harness",
    practicalDefinition:
      "Gives your AI team read access to customer requirements or workshop folders stored outside your code repo.",
    technicalDefinition:
      "Optional `external_docs_dir` processed by `discover_and_inject_external_docs` into compiled Section 7 file manifests.",
  },
  {
    term: "Gated Verification",
    category: "Topology",
    practicalDefinition:
      "A quality gate loop that sends failing drafts back for revision up to a limit before escalating to human review.",
    technicalDefinition:
      "Canonical pattern `gated-verification` with `score_threshold`, `max_iterations`, `escalation_target`, and optional deterministic command gate.",
  },
  {
    term: "Guardrail Hook",
    category: "Core",
    practicalDefinition:
      "An automatic compliance rule that blocks unsafe edits, enforces step order, or runs checks during execution.",
    technicalDefinition:
      "HookSpec triggered on `PreToolUse | PostToolUse | SubagentStop | Stop | UserPromptSubmit` with `allow | block | run_command | warn` actions.",
  },
  {
    term: "Harness",
    category: "MCP & Harness",
    practicalDefinition:
      "The underlying AI coding application running your compiled team: Claude Code, Antigravity (AGY), OpenCode v1, or OpenCode v2.",
    technicalDefinition:
      "Target execution platform (`claude_code | antigravity | opencode | opencode_v2`) supported by dedicated compiler adapters (`opencode_v2` sharing model catalog/pricing via `canonicalModelHarness`) and CLI runners.",
  },
  {
    term: "MCP Server",
    category: "MCP & Harness",
    practicalDefinition:
      "A Model Context Protocol plug-in that connects AI specialists to tools like CodeGraph, GitHub, Figma, or databases (supporting top-level `timeout` in ms for slow local servers, or exposing HarnessForge itself).",
    technicalDefinition:
      "External `stdio`, `sse`, or `http` tool server (`MCPServerSpec` with optional top-level `timeout` in ms >= 1, checked against Antigravity's 64-char `mcp_<plugin>_<server>_<tool>` limit by `check_antigravity_mcp_tool_name_limits`); HarnessForge also exposes 21 core tools via `harnessforge-mcp` and 3 retry-memory tools via `task-outcome-mcp`.",
  },
  {
    term: "Model Tier",
    category: "Core",
    practicalDefinition:
      "A simple label (`default`, `reasoning`, `coding`, `fast`) that maps each specialist to the right model strength on any harness.",
    technicalDefinition:
      "Abstract model key resolved via `DEFAULT_MODEL_TIER_MAP` / `harness_models.json` or overridden with native/enterprise provider model IDs.",
  },
  {
    term: "Neuro-Symbolic Loop",
    category: "Topology",
    practicalDefinition:
      "Couples an AI thinker with real compilers, linters, or test suites so concrete error messages drive repairs until checks pass.",
    technicalDefinition:
      "Canonical pattern `neuro-symbolic` exchanging `exit_code`, `stderr`, `ast_diff`, and `sast_report` via `tool_signal` edges up to `max_repair_cycles`.",
  },
  {
    term: "Orchestrator",
    category: "Core",
    practicalDefinition:
      "The Engagement Lead AI that receives the goal, delegates tasks to specialists, and synthesizes results.",
    technicalDefinition:
      "Root `OrchestratorSpec` node with configurable permissions, budgets (`max_turns`, `max_cost_usd`, `timeout_seconds`), and tools.",
  },
  {
    term: "Pre-Flight Check",
    category: "Evaluation",
    practicalDefinition:
      "An automatic readiness check before launching a run so missing folders or active run locks are caught immediately.",
    technicalDefinition:
      "Server check returning `pass | warn | fail` items and `ready` boolean to gate execution start.",
  },
  {
    term: "Role (`role_id`)",
    category: "Core",
    practicalDefinition:
      "A reusable job template managed in the Roles panel so multiple specialists can share standardized instructions and defaults.",
    technicalDefinition:
      "`RoleSpec` stored in `blueprint.roles[]` and referenced by `SubagentSpec.role_id`, compiled into `## Role Definition` prompt blocks.",
  },
  {
    term: "Sandbox",
    category: "Evaluation",
    practicalDefinition:
      "An isolated copy of a workspace inside `.harness-workspaces/` where agents are tested without risking your original files.",
    technicalDefinition:
      "Isolated Git worktree or copy created per run where compiled harness files deploy and `git diff` is captured cleanly.",
  },
  {
    term: "Skill (`SKILL.md`)",
    category: "Core",
    practicalDefinition:
      "A reusable playbook, checklist, or folder of templates assigned to specific specialists.",
    technicalDefinition:
      "`SkillSpec` (inline instructions, portable embedded `SkillSpec.files[]` supporting `references/`, `scripts/`, `assets/`, `resources/`, and optional `source_dir` folder overlay) attached via Agent -> Skill canvas edges.",
  },
  {
    term: "Slash Command (Built-In & Custom)",
    category: "Core",
    practicalDefinition:
      "One-click /command shortcuts managed in the Cmds panel: every blueprint includes built-in /verify-setup and /evaluate-project (customizable, scopeable, or disableable), plus custom blueprint commands like /generate-tba-pack shown as Amber badges on assigned agent cards.",
    technicalDefinition:
      "`CommandSpec` merged with shipped `BUILTIN_COMMANDS` via `resolve_effective_commands` and single-pass `render_command_template` (10 `{{var}}` tokens + `$ARGUMENTS`); compiled via `upsert_compiled_file` to `.claude/commands/<slug>.md`, `.opencode/command/<slug>.md` (V1), `.opencode/commands/<slug>.md` (V2), or `.agents/plugins/<arch_id>/skills/<slug>/SKILL.md`, with `bypass_stop_gate_commands` enforced in `hook_runner.py`.",
  },
  {
    term: "Swarm P2P",
    category: "Topology",
    practicalDefinition:
      "A decentralized peer-to-peer team communicating directly and via a shared blackboard with loop limits.",
    technicalDefinition:
      "Canonical pattern `swarm-p2p` featuring `.harness-eval/blackboard.md`, `max_peer_handoffs`, `deadlock_guard`, and ABAB oscillation detection.",
  },
  {
    term: "TaskOutcomeMemory",
    category: "MCP & Harness",
    practicalDefinition:
      "HarnessForge's optional standalone 3-tool semantic retry-memory server (`task-outcome-mcp` / short ID `tom`) that stores task outcomes in SQLite and prepares cleaner retry plans from LM Studio or Ollama before an agent retries.",
    technicalDefinition:
      "Standalone `MCPServer(\"TaskOutcomeMemory\")` (`backend/app/mcp/memory_mcp_server.py`) exposing `record_outcome`, `recall_outcomes`, and `prepare_retry_plan` paired with `app.runner.agent_loop` (`run_agent_loop`, `_resolve_errlog`, `LMStudioClient._post_json`, `extract_and_clean_llm_message` `content` -> `(\"reasoning_content\", \"reasoning\")` fallback, and `ToolError` subclasses via `_run_tool_json`).",
  },
  {
    term: "TopologyViolation",
    category: "Evaluation",
    practicalDefinition:
      "An alert logged when an agent tries to break workflow order or permissions (like a read-only manager attempting to edit files).",
    technicalDefinition:
      "Telemetry event emitted when `hook_runner.py` blocks a `PreToolUse` or handoff rule; deducted in Layer 2 Topology Adherence.",
  },
];

export interface ChapterSearchMatch {
  chapterId: UserGuideChapterId;
  chapterOrder: string;
  chapterTitle: string;
  matchedSectionIds: string[];
  matchedSectionTitles: string[];
  score: number;
}

export interface UserGuideSearchResult {
  chapterMatches: ChapterSearchMatch[];
  glossaryMatches: GlossaryEntry[];
}

export function searchUserGuide(query: string): UserGuideSearchResult {
  const normalized = query.trim().toLowerCase();
  if (!normalized) {
    return { chapterMatches: [], glossaryMatches: [] };
  }

  const tokens = normalized.split(/\s+/).filter(Boolean);
  const matchesAllTokens = (haystack: string): boolean =>
    tokens.every((tok) => haystack.includes(tok));

  const chapterMatches: ChapterSearchMatch[] = [];

  for (const chapter of USER_GUIDE_CHAPTERS) {
    const matchedSectionIds: string[] = [];
    const matchedSectionTitles: string[] = [];
    let score = 0;

    const chapterHeaderText = [
      chapter.title,
      chapter.shortTitle,
      chapter.subtitle,
      chapter.practicalSummary,
      chapter.technicalSummary,
    ]
      .join(" ")
      .toLowerCase();

    if (matchesAllTokens(chapterHeaderText)) {
      score += 4;
    }

    if (chapter.id === "architecture") {
      const patternAndEdgeText = [
        ...CANONICAL_PATTERN_GUIDE_LIST.map(
          (p) => `${p.id} ${p.label} ${p.capabilitySummary} ${p.practicalSummary} ${p.technicalSummary}`
        ),
        ...EDGE_TYPE_GUIDE_LIST.map(
          (e) => `${e.edgeType} ${e.label} ${e.badgeText} ${e.practicalUsage} ${e.technicalUsage}`
        ),
      ]
        .join(" ")
        .toLowerCase();
      if (matchesAllTokens(patternAndEdgeText)) {
        score += 3;
      }
    }

    for (const section of chapter.sections) {
      const sectionText = [
        section.title,
        section.practicalSummary,
        section.practicalBullets.join(" "),
        section.technicalSummary || "",
        (section.technicalBullets || []).join(" "),
        (section.codeSnippets || [])
          .map((s) => `${s.title} ${s.code}`)
          .join(" "),
      ]
        .join(" ")
        .toLowerCase();

      if (matchesAllTokens(sectionText)) {
        matchedSectionIds.push(section.id);
        matchedSectionTitles.push(section.title);
        score += 2;
      }
    }

    if (score > 0 || matchedSectionIds.length > 0) {
      chapterMatches.push({
        chapterId: chapter.id,
        chapterOrder: chapter.order,
        chapterTitle: chapter.title,
        matchedSectionIds,
        matchedSectionTitles,
        score,
      });
    }
  }

  chapterMatches.sort((a, b) => b.score - a.score || a.chapterOrder.localeCompare(b.chapterOrder));

  const glossaryMatches = GLOSSARY_ENTRIES.filter((entry) => {
    const text = [
      entry.term,
      entry.category,
      entry.practicalDefinition,
      entry.technicalDefinition,
    ]
      .join(" ")
      .toLowerCase();
    return matchesAllTokens(text);
  });

  return { chapterMatches, glossaryMatches };
}
