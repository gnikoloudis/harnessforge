<div align="center">

<img src="docs/assets/banner.svg" alt="HarnessForge Multi-Harness Agent Studio" width="100%" />

<h1>HarnessForge</h1>

<p><strong>Design multi-agent architectures visually or in YAML. Compile with dual-mode guardrails across Claude Code, Antigravity, OpenCode v1, and OpenCode v2. Benchmark, compare A/B, and evolve specs automatically.</strong></p>

<p>
  <a href="https://github.com/gnikoloudis/harnessforge/releases/tag/v1.0.0"><img src="https://img.shields.io/badge/Release-v1.0.0-38bdf8.svg?style=flat-square" alt="Release v1.0.0" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-10b981.svg?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-%3E%3D3.10-3776ab.svg?style=flat-square&logo=python&logoColor=white" alt="Python >=3.10" />
  <img src="https://img.shields.io/badge/FastAPI-Pydantic%20v2-009688.svg?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI + Pydantic v2" />
  <img src="https://img.shields.io/badge/React%2018-React%20Flow%2012-61dafb.svg?style=flat-square&logo=react&logoColor=black" alt="React 18 + React Flow" />
  <img src="https://img.shields.io/badge/FastMCP-21%20Tools-a855f7.svg?style=flat-square" alt="FastMCP 21 Tools" />
  <a href="https://github.com/gnikoloudis/harnessforge/stargazers"><img src="https://img.shields.io/github/stars/gnikoloudis/harnessforge?style=flat-square&color=f59e0b" alt="GitHub Stars" /></a>
  <a href="https://github.com/gnikoloudis/harnessforge/issues"><img src="https://img.shields.io/github/issues/gnikoloudis/harnessforge?style=flat-square&color=ef4444" alt="GitHub Issues" /></a>
  <a href="https://github.com/gnikoloudis/harnessforge/commits/main"><img src="https://img.shields.io/github/last-commit/gnikoloudis/harnessforge?style=flat-square&color=6366f1" alt="Last Commit" /></a>
</p>

<p>
  <a href="#why-harnessforge--core-capabilities">Capabilities</a> &bull;
  <a href="#studio-visual-showcase">Visual Showcase</a> &bull;
  <a href="#multi-harness-compilation-dual-mode-enforcement--reverse-compiler">Compilers &amp; Guardrails</a> &bull;
  <a href="#5-minute-quick-start">5-Min Quick-Start</a> &bull;
  <a href="#dual-track-external-project-workspace-deploy--evaluate">External Deploy &amp; Eval</a> &bull;
  <a href="#reference-catalogs">Reference Catalogs</a> &bull;
  <a href="RELEASE_NOTES.md">Release Notes</a> &bull;
  <a href="CHANGELOG.md">Changelog</a> &bull;
  <a href="#contributing--development-guide">Contributing</a>
</p>

</div>

> **User Manuals, Role Guides & Release Docs**
> - **Business Analysts, Product Managers & Consultants (Zero Code):** Start with the **[Non-Technical User Manual](docs/NON_TECHNICAL_USER_MANUAL.md)** for a plain-English walkthrough of visual team design, copy-paste prompt playbooks, and no-code grading.
> - **Engineers, Architects & Operators:** See the **[Full Technical User Guide](docs/USER_GUIDE.md)** for YAML schemas, per-tab workflows, CLI automation, and FastMCP integration.
> - **TaskOutcomeMemory & Agent Retry Loop:** See **[`docs/TASK_OUTCOME_MEMORY.md`](docs/TASK_OUTCOME_MEMORY.md)** (plus [Antigravity](docs/examples/antigravity.mcp_config.json), [OpenCode v1](docs/examples/opencode.v1.json), and [OpenCode v2](docs/examples/opencode.v2.json) example configs) for standalone semantic outcome recall and LM Studio retry planning.
> - **v1.0.0 Release Docs:** Read **[`RELEASE_NOTES.md`](RELEASE_NOTES.md)** for release highlights and **[`CHANGELOG.md`](CHANGELOG.md)** for the complete `v1.0.0` change log.

---

## Why HarnessForge? & Core Capabilities

Designing production multi-agent systems by hand breaks down for three reasons:
1. **Fragmented Harness Configs:** **Claude Code** (`CLAUDE.md`, `.claude/`), **Antigravity** (`GEMINI.md`, `.agents/plugins/`), **OpenCode v1** (`opencode`, `.opencode/{agent,command,plugin}/`), and **OpenCode v2** (`opencode_v2`, `.opencode/{agents,commands,plugins}/`) each expect different directory layouts, frontmatter, hook payloads, permissions, and MCP schemas.
2. **Unenforced Prompt Diagrams:** Drawing an org chart in markdown does not stop a coordinator from bypassing a planner or skipping QA verification under token pressure.
3. **Guesswork Benchmarking:** Without deterministic outcome checks, per-node telemetry, and A/B baselines, you cannot prove whether a 4-agent team outperforms a solo prompt—or which change fixed a regression.

HarnessForge closes the entire loop in one local-first studio:

```mermaid
flowchart LR
    Design["1. Visual Studio or YAML\n(React Flow + 2-Way Sync)"] --> Compile["2. Multi-Harness Compiler\n(Claude Code / Antigravity / OpenCode v1 & v2\n+ .harness-eval/hook_runner.py)"]
    Compile --> Execute["3. Isolated Git Sandbox\nor External Workspace\n(Simulated / Headless / Interactive)"]
    Execute --> Evaluate["4. 4-Layer Evaluation Engine\n(45% Det + 20% Topo + 15% Eff + 20% Judge)"]
    Evaluate --> Matrix["5. Tab 5 A/B Matrix &\nTab 6 AI Advisor v2 YAML Diff"]
    Matrix -. "Apply Patch or Save v2" .-> Design
```

### 7 Canonical Architecture Patterns (+ 6 Classic Patterns)

Scaffold any canonical pattern in one click from **`+ New`** in the Studio, via `POST /api/blueprints/from-pattern`, or through the `list_architecture_patterns` / `describe_and_build_system` MCP tools:

| Pattern ID | Pattern Name | Control Topology | Core Strength & Tunable `pattern_config` |
| :--- | :--- | :--- | :--- |
| `orchestrator-workers` | **Orchestrator–Workers** | Centralised Top-Down | Parallel fan-out, shared task ledger, `synthesized_merge` aggregation |
| `gated-verification` | **Gated / Continuous Verification** | Conditional Loop | Objective score gate (`score_threshold=0.70`), `max_iterations=5`, human escalation |
| `planner-worker` | **Planner–Worker (Context-Bounded)** | Two-Phase Hierarchy | Partitioned root goals into isolated `AND` / `OR` / `LEAF` subtrees (`max_tree_depth=3`) |
| `artifact-only-pipeline` | **Artifact-Only Staged Pipeline** | Staged Sequential | Strict compact schema handoffs (`WHAT/WHY/HOW`), `no_shared_history=True` (~84% token savings) |
| `swarm-p2p` | **Swarm / Decentralized (P2P)** | Decentralised | Direct peer handoffs, shared `.harness-eval/blackboard.md`, `deadlock_guard` & handoff cap (`8`) |
| `debate-consensus` | **Debate / Multi-Agent Consensus** | Competitive / Deliberative | Red/Blue adversarial challenge rounds (`max_debate_rounds=3`) adjudicated by a Consensus Judge |
| `neuro-symbolic` | **Hybrid Neuro-Symbolic (LLM + Harness)** | Tool-Execution Loop | Tightly coupled LLM synthesis + deterministic compiler/pytest/SAST/OPA repair cycles (`max_repair_cycles=5`) |

> **6 Classic / Legacy Patterns** are also supported for backwards compatibility and quick templates: `solo`, `sequential-pipeline`, `generator-verifier-loop`, `parallel-swarm`, `router-dispatcher`, and `hierarchical-custom`.

### 8 Semantic Edge Types

Every directed workflow arrow (`TopologyEdge`) carries an explicit `order` (`1..N`), `required` vs. conditional flag, `max_loops` cap, optional `artifact_schema`, and one of **8 semantic edge types**:
`handoff` &bull; `return` &bull; `loopback` &bull; `peer` &bull; `gate_pass` &bull; `gate_escalate` &bull; `artifact` &bull; `tool_signal`

### First-Class Blueprint Memory

HarnessForge models persistent and ephemeral agent memory directly inside `AgentArchitecture` YAML and on the Studio canvas:
- **3 Backends, Single-Box Embedded MCPs & 4 Memory Kinds:** Declare `file` (`.md`/`.json`), `native` (`project`/`user`/`local` harness memory), or self-contained single-box `mcp` (`MemoryStoreSpec.mcp_server` inline—supporting optional top-level `timeout` in ms—for Obsidian Vault, Obsidian REST API, Knowledge Graph, SQLite, Mem0, or custom MCP backends such as standalone [`TaskOutcomeMemory`](docs/TASK_OUTCOME_MEMORY.md) with no duplicate Purple `MCP` canvas node required) across **`semantic`**, **`episodic`**, **`working`**, and **`procedural`** memory kinds (`persistent` or `session` lifetime).
- **Shared + Agent-Private Scoping, Memory-to-Memory Flows (`memory_flows`) & Least-Privilege `R` / `RW` Enforcement:** Share stores via `memory_stores` + `memory_access` (`read` [`R`] or `read_write` [`RW`]) or scope private stores inside an agent (`private_memory`). Connect Memory → Memory edges (`MemoryFlowSpec`: `promote`, `summarize`, `sync`, `archive`) with triggers (`on_stop_or_compact`, `on_stop`, `on_compact`, `on_demand`), optional executor assignment, and hard Stop write gates (`require_target_write_on_stop`). Optional `mcp_write_scope` enforces full-store reads alongside fail-closed subfolder-scoped writes across `.harness-eval/hook_runner.py`, OpenCode's TS plugin, and `trajectory.py`.
- **Smart Startup-Context Preloading, `/remember` & `/recall` Skills + Compaction/Stop Flush Lifecycle:** `should_preload_memory_store()` (`preload_in_context`, mirrored in `shouldPreloadMemoryStore`) auto-preloads compact (`<= 64 KiB`) persistent non-`working` Markdown stores at startup while keeping `json`, `working`, `session`, and `> 64 KiB` file stores on-demand via `/recall` or `read` (and capping `topology_config.json` `seed_content` at `8 KiB` while keeping full seed files on disk). Automatically synthesizes `/recall` and `/remember` skills (including active Memory-to-Memory Flow instructions) when enabled, injects `SessionStart` recall reminders, surfaces active flows in `PreCompact`, and tracks `written_memory_store_ids` at runtime for `Stop` flow verification.
- **Safe Workspace Persistence vs. Clean Sandbox Seeding:** Re-deploying into an existing workspace preserves persistent memory files by default (`preserve_existing_memory=True`), configurable via Studio **Deploy & Evaluate** (**Preserve existing memory** toggle), REST API (`POST /api/blueprints/{id}/export`), CLI (`--preserve-existing-memory/--no-preserve-existing-memory`), and MCP (`compile_and_deploy_system`). Disabling it safely purges `.harness-eval/memory/` and stale workspace file-backed memory paths (with path-traversal, `.git`, and symlink protections) before re-seeding, while benchmark sandboxes always seed fresh initial state (`preserve_existing_memory=False`) and exclude `track_in_git: false` non-`.harness-eval` memory from task diff scoring.
- **Portable Multi-File Skill Bundles (`SkillFileSpec`, `SkillBundleEditor`):** Author skills inline or bundle `references/`, `scripts/`, and `assets/` directly inside blueprints (`SkillSpec.files`, UTF-8 or base64 binary assets up to `1 MB`/file, `5 MB`/bundle, `100` files) via Studio's **Import Skill** browser folder picker, **SkillBundleEditor** (missing-reference `+ Create` stubs, inline editor, link insertion, image previewer), `POST /api/blueprints/parse-skill-upload`, or MCP `import_skill_directory`, with traversal-hardened deployment (`0o755` POSIX executables) and 4-harness stale cleanup.
- **Studio Canvas & Inspector Integration:** Adds the **Rose/Pink 6th canvas node family (`Memory Store`)** with a unified **Storage / Memory Type** selector, a right-hand **`Memory`** sub-tab with **5 one-click self-contained templates** (*Project Knowledge*, *Episodic Lessons*, *Session Scratchpad*, *Knowledge Graph MCP*, *Obsidian Vault MCP*), a **Startup Context Preload** selector (`Auto` / `Never preload` / `Always preload` + amber overflow warning banner for JSON or `> 64 KiB` forced preloads), and 1-click **Fix Wording** contradiction cleanup (`MemoryManagerPanel`), drag-to-connect **Memory → Memory Flows** edges (click any flow arrow to open the **Memory Flow Editor** in the right panel, or press `Delete`/`Backspace` to remove it), and an **Agent Memory** configuration panel inside the Node Inspector.

### Unified Built-In & Custom Slash Commands

HarnessForge manages universal built-in commands and blueprint-specific custom slash commands through a single unified pipeline (`backend/app/commands/catalog.py`):
- **2 Universal Built-In Commands + Blueprint Custom `commands:`:** Every blueprint ships with **`/verify-setup`** and **`/evaluate-project`** enabled (`default_bypass_stop_gates=True`, `default_assigned_agents=[]`). Blueprint-specific workflows like **`/generate-tba-pack`** live cleanly in the blueprint YAML's `commands:` list (e.g., `blueprints/technical-business-analyst.yaml` and `technical-business-analyst-v1_1_0.yaml` targeting `root_orchestrator` with `bypass_stop_gates: false`) rather than hardcoded compiler branches.
- **Sparse Overrides & Compact YAML Serialization:** Customize a built-in command's `description`, `prompt`, `agent` (primary target), `assigned_agents`, `enabled` toggle, or `bypass_stop_gates` override (`None` inherits `True` for built-ins and `False` for custom commands). `resolve_effective_commands(bp)` merges defaults with overrides while `blueprint_to_yaml` compacts unchanged fields (`agent: null`, `assigned_agents: []`, `enabled: true`, `bypass_stop_gates: null`, and empty built-in description/prompt overrides).
- **Single-Pass `{{var}}` Templating & `$ARGUMENTS` Pass-Through:** `render_command_template` interpolates 10 `{{var}}` tokens (`{{architecture_name}}`, `{{architecture_id}}`, `{{orchestrator}}`, `{{subagents}}`, `{{skills}}`, `{{commands}}`, `{{config_file}}`, `{{plugin_prefix}}`, `{{plugin_manifest_note}}`, `{{harness}}`) in a single regex pass while preserving `$ARGUMENTS`, `${ENV}`, `{env:KEY}`, JSON braces, and unknown `{{tokens}}` verbatim.
- **3-Harness Compilation, Collision Override & Routing Contracts:** Compiles enabled commands via `upsert_compiled_file` *after* skill mirrors (so explicit commands cleanly override colliding skill slugs with zero duplicate `relative_path` entries) into `.claude/commands/<slug>.md` (Claude Code), `.opencode/command/<slug>.md` (OpenCode, setting `agent:` frontmatter when a single primary entry agent resolves via `resolve_primary_entry_agent`), and `.agents/plugins/<id>/skills/<slug>/SKILL.md` (`# Command: /<slug>` on Antigravity). Emits `## 5b. Executable Slash Commands` and per-agent `## Assigned Commands` (keeping Section 1's `- **Tools**: ... | **Assigned Skills**: ... | **MCP Servers**: ...` line intact with `- **Assigned Commands**: ...` on a separate line below, plus Section 3's 10-column subagent table).
- **Dynamic Stop-Gate Bypass & Studio Authoring (`Cmds` + Inspector + Canvas Badges):** `.harness-eval/topology_config.json` persists `commands` and `bypass_stop_gate_commands` (`resolve_bypass_stop_gate_commands`), and `.harness-eval/hook_runner.py` evaluates Stop-gate bypasses with boundary-safe regex across `/<slug>`, bare `<slug>`, and space-separated forms (without substring false matches like `/verify-setup-v2`). In Tab 1 Studio, manage Built-In & Custom commands with clickable variable chips and **Live Compiled Preview** in the **`Cmds`** right-rail panel (`CommandsManagerPanel`), toggle per-agent participation under **Assigned Slash Commands** (`AgentCommandsConfigPanel`) in the Node Inspector, and view Amber `/<slug>` pills directly on Orchestrator and Subagent canvas cards.

---

## Studio Visual Showcase

HarnessForge Studio ships as a 6-tab React 18 + React Flow workspace featuring **Tab 2 (`2. Benchmark Tasks`)**, a collapsible, drag-resizable right rail (**`Inspect`** | **`Roles`**, **`Memory`**, **`Cmds`**, **`Models`** | **`YAML`**, **`Compile`** with **`Preview Files`** & **`Deploy & Evaluate`** sub-tabs, plus Antigravity's **`Skip global Antigravity MCP duplicates`** toggle), the **Pattern Gallery (`+ New`)**, **Import Folder** directory reverse-compiler, and an interactive **`? Guide`** drawer (keyboard shortcut `?`).

<table>
  <tr>
    <td width="50%" valign="top">
      <p><strong>1. Architecture Studio (Tab 1)</strong><br/><sub>Interactive React Flow canvas with <strong>6 color-coded canvas node families</strong> (Orchestrator, Subagent, Skill, Guardrail Hook, Independent/Embedded MCP, and Rose <strong>Memory Store</strong>) plus Amber <code>/&lt;slug&gt;</code> command badges, 2-way YAML sync, right-hand <strong>Memory</strong> &amp; <strong>Cmds</strong> panels, and live <strong>Agent Memory</strong> &amp; <strong>Assigned Slash Commands</strong> Node Inspectors.</sub></p>
      <a href="docs/assets/01-architecture-studio.png"><img src="docs/assets/01-architecture-studio.png" alt="Tab 1 Architecture Studio" width="100%" /></a>
    </td>
    <td width="50%" valign="top">
      <p><strong>2. Execute &amp; Trace (Tab 3)</strong><br/><sub>Pre-Flight readiness checks (<code>READY</code>), single-flight concurrency lock, and live coalesced timeline cards (<code>SessionStart</code>, <code>SubagentStart</code>, <code>PostToolUse</code>, <code>PreCompact</code>, <code>SessionStop</code>) plus copyable <code>execution.log</code>.</sub></p>
      <a href="docs/assets/02-execute-trace.png"><img src="docs/assets/02-execute-trace.png" alt="Tab 3 Execute and Trace" width="100%" /></a>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <p><strong>3. 4-Layer Evaluation Scorecard (Tab 4)</strong><br/><sub>Composite 0–100 KPI cards, Per-Node token/cost/latency breakdown, <strong>Blueprint Memory Telemetry (Layer 2)</strong> (reads, writes, blocked RO writes), 11 Layer 1 Deterministic Verifiers (<code>pytest</code>, git diff, BA &amp; memory checks), and Layer 3 Rubric Judge + Human 1–5 star grading.</sub></p>
      <a href="docs/assets/03-evaluation-scorecard.png"><img src="docs/assets/03-evaluation-scorecard.png" alt="Tab 4 Evaluation Scorecard" width="100%" /></a>
    </td>
    <td width="50%" valign="top">
      <p><strong>4. A/B Matrix &amp; AI Advisor v2 Diff (Tabs 5 &amp; 6)</strong><br/><sub>Side-by-side multi-run A/B matrix with automated <code>WINNER</code> detection feeding Tab 6 AI Architecture Advisor diagnoses (<code>CRITICAL</code> / <code>WARNING</code> / memory recommendations) and color-coded Unified YAML Patches (<code>v1.0.0 -&gt; v1.1.0</code>).</sub></p>
      <a href="docs/assets/04-ab-matrix-advisor.png"><img src="docs/assets/04-ab-matrix-advisor.png" alt="Tab 6 AI Architecture Advisor Unified YAML Diff" width="100%" /></a>
    </td>
  </tr>
</table>

---

## Multi-Harness Compilation, Dual-Mode Enforcement & Reverse-Compiler

A single declarative `AgentArchitecture` YAML specification compiles cleanly to native files across all four targets (`claude_code`, `antigravity`, `opencode`, `opencode_v2`) while injecting a shared `.harness-eval/` state-machine, memory seed, and telemetry runtime:

```mermaid
flowchart TD
    BP["Single AgentArchitecture YAML\n(Orchestrator, Subagents, Roles, Skills,\nHooks, MCPs, Memory Stores)"] --> Mode{"Topology Enforcement Mode\nprompt | hook | dual"}

    Mode --> CC["Claude Code Compiler\nCLAUDE.md (@imports), .claude/agents/*.md (memory:),\n.claude/skills/**, .claude/commands/*.md,\n.claude/settings.local.json (SessionStart/PreCompact), .mcp.json"]
    Mode --> AGY["Antigravity Compiler\nGEMINI.md, .agents/plugins/<id>/plugin.json,\nmcp_config.json, hooks.json, rules/AGENTS.md,\nrules/MEMORY.md, agents/*.md, skills/** (incl. /commands), .harness-eval/"]
    Mode --> OC1["OpenCode v1 (opencode)\nAGENTS.md, opencode.json (agent/permission/mcp),\n.opencode/{agent,command,plugin}/ + HarnessForgeEvalPlugin"]
    Mode --> OC2["OpenCode v2 (opencode_v2)\nAGENTS.md, opencode.json (default_agent/agents/permissions/mcp.servers),\n.opencode/{agents,commands,plugins}/ + setup(ctx) telemetry"]

    CC --> Eval["Shared Runtime Guardrails, Memory & Telemetry (.harness-eval/)\nhook_runner.py | topology_config.json | state.json | telemetry.jsonl | memory/"]
    AGY --> Eval
    OC1 --> Eval
    OC2 --> Eval
```

### Enforcement Modes (`topology.enforcement_mode`) & Native Memory Compilation
- **`prompt`**: Compiles explicit routing tables, subagent invocation contracts, permission rules, and memory access policies into `CLAUDE.md` / `rules/AGENTS.md` + `rules/MEMORY.md` / `AGENTS.md`.
- **`hook`**: Enforces tool boundaries, orchestrator write restrictions, edge ordering, retry caps, least-privilege `R`/`RW` memory paths, shell allowlist chaining guards (`SHELL_CHAIN_METACHAR_RE`), and dynamic `bypass_stop_gate_commands` Stop-gate bypasses via `.harness-eval/hook_runner.py`, `.harness-eval/topology_config.json`, and `.harness-eval/state.json`.
- **`dual`** *(default)*: Combines prompt contracts with deterministic runtime hook enforcement and live telemetry emission to `.harness-eval/telemetry.jsonl` (and HTTP SSE when Studio is running).
- **Selectable OpenCode v1 (`opencode`) vs. OpenCode v2 (`opencode_v2`) & Least-Privilege Hardening:** Both V1 and V2 compile turn budgets as `steps` (never `max_turns`), subagents as `mode: subagent`, path-scoped file-memory `write`/`edit` exceptions (allowing writes solely to authorized `writable_memory_paths` when `allow_write=False`), narrowed read-only MCP tool permissions (`memory-kg` allowlists or generic write-verb denies), portable workspace-root stdio MCP `cwd` handling, `external_directory: "ask"`, `execute` lockdown when restricted, and orphan root `mcp.json` cleanup (`opencode.json` authoritative). V1 emits `HarnessForgeEvalPlugin`, while V2 emits ordered `permissions` rules (`shell` exact + `cmd *` allowlists with metacharacter denies) and `setup(ctx)` (`experimental.stopping` + `session.idle`/`session.execution.*`) wired directly to `.harness-eval/hook_runner.py`.
- **Native Harness Memory Targets:** Compiles `CLAUDE.md` `@import` memory references (strictly for preload-eligible shared file stores passing `should_preload_memory_store`) + subagent `memory:` frontmatter + `autoMemoryEnabled` + `SessionStart`/`PreCompact` hooks for **Claude Code**, `.agents/plugins/<id>/rules/MEMORY.md` for **Antigravity**, `opencode.json["instructions"]` (preload-eligible shared file stores only) + OpenCode V1/V2 compaction/write guards for **OpenCode**, and shared `.harness-eval/memory/` seeds with SHA-256 `memory_seed_hashes` (while keeping non-preloaded stores on-demand and stripping `seed_content` > `8 KiB` from `topology_config.json` with full seed files preserved on disk).
- **Antigravity Global MCP Deduplication, 64-Char Tool-Name Guard & First-Class Top-Level `timeout`:** By default (`skip_global_mcp_duplicates=True`), Antigravity compilation preserves full MCP docs/frontmatter while omitting servers already declared in `~/.gemini/config/mcp_config.json` or enabled `~/.gemini/config/plugins/*` from `.agents/plugins/<id>/mcp_config.json`, emits plugin-local `.agents/plugins/<id>/.harness-eval/` hook runtime files, attributes child conversations per `conversationId`, and overlays real `PLANNER_RESPONSE` token/cost usage from transcripts. Post-deduplication, `check_antigravity_mcp_tool_name_limits()` validates emitted plugin servers without silent renaming—checking `^[a-zA-Z0-9_-]+$`, Antigravity's 64-character `mcp_<plugin>_<server>_<tool>` limit (plus a `24`-character minimum remaining tool budget for unknown/custom servers), and misplaced `env.timeout` keys. First-class top-level `MCPServerSpec.timeout` (integer ms) compiles cleanly across `.mcp.json` (Claude Code), `mcp_config.json` (Antigravity), and `opencode.json` (`opencode` & `opencode_v2`) for local and remote MCPs, compacts `timeout: None` out of `blueprint_to_yaml`, and round-trips through `frontend/src/utils/mcpJson.ts` and `directory_importer.py`.

### Directory-to-Architecture Reverse-Compiler (`Import Folder` / `harnessforge import-dir`)
Already have agents configured in an existing repository? HarnessForge includes a deterministic + heuristic reverse-compiler (`backend/app/importers/directory_importer.py`):
- **Auto-detects** Antigravity (`.agents/plugins/*`, `GEMINI.md`), Claude Code (`CLAUDE.md`, `.claude/`, `.mcp.json`), **OpenCode v1** (`.opencode/{agent,command,plugin}` / `opencode.json["agent"]`), **OpenCode v2** (`.opencode/{agents,commands,plugins}` / `opencode.json["agents","permissions","mcp.servers"]`), or generic `AGENTS.md` / `mcp.json` layouts.
- **Lossless Round-Trip + Heuristic Memory & Command Detection:** Restores exact topology patterns, `pattern_config`, edge semantics, `commands` (overrides, `assigned_agents`, `bypass_stop_gates`), and shared/private memory configs (including `mcp_write_scope`) when `.harness-eval/topology_config.json` is present—or heuristically detects `MEMORY.md` / `CLAUDE.local.md` / `.claude/MEMORY.md`, subagent `memory:` frontmatter, `autoMemoryEnabled`, OpenCode extra `instructions`, memory MCPs (`memory-kg`, `server-memory`, `mem0`, `obsidian`, `mcpvault`), read-only MCP tool allowlists, scoped `allow_write=False` memory permissions, deduplicated `allowed_commands`, and Section 5b / `## Assigned Commands` / `# Command: /<slug>` slash commands (preserving customized/disabled built-in overrides while omitting unmodified built-ins).
- **Automatic Secret Redaction**: Replaces literal tokens, API keys, passwords, and bearer headers in MCP `env`/`headers` with safe `${ENV_VAR}` placeholders (`--redact` enabled by default).
- **Portable Multi-File Skill Bundles**: Preserves multi-file skill folders (`SKILL.md` + `references/`, `scripts/`, `assets/`) embedded portably inside `SkillSpec.files` (and optionally linked via `SkillSpec.source_dir`).

---

## 5-Minute Quick-Start

### Prerequisites
- **Python** `>= 3.10`
- **Node.js** `>= 18` and **npm** `>= 9`
- **Git** `>= 2.30`
- *(Optional)* Any supported harness CLI for live headless/interactive runs: **`claude`** (Claude Code), **`agy`** (Antigravity), or **`opencode`** (OpenCode).

> **No API key or external CLI required to start!** HarnessForge ships with a **Simulated Sandbox Benchmark** mode that executes your architecture in real Git worktree sandboxes and runs real Layer 1 deterministic verifiers offline.

### 1. Clone & Install

```bash
git clone https://github.com/gnikoloudis/harnessforge.git
cd harnessforge
```

**Backend Setup — Windows (PowerShell):**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
cd ..
```

**Backend Setup — macOS / Linux:**
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cd ..
```

**Frontend Setup (all platforms):**
```bash
cd frontend
npm install
cd ..
```

### 2. Launch HarnessForge Studio

- **Option A — Windows One-Click Launcher:** Double-click **[`start_studio.bat`](start_studio.bat)** (or run `.\start_studio.bat`). It launches the FastAPI backend on `http://127.0.0.1:8765`, the React Flow studio on `http://localhost:5173`, and opens your browser.
- **Option B — Manual Two-Terminal Launch (Cross-Platform):**

```bash
# Terminal 1 — FastAPI Backend (http://127.0.0.1:8765)
cd backend
# Windows: .\.venv\Scripts\harnessforge.exe serve
# macOS/Linux: ./.venv/bin/harnessforge serve
harnessforge serve

# Terminal 2 — React Flow Web Studio (http://localhost:5173)
cd frontend
npm run dev
```

### 3. Your First 60-Second Zero-API-Key Benchmark
1. Open **`http://localhost:5173`** and select **`SDLC`** (`planner-coder-verifier`) in **Tab 1 (`1. Architecture Studio`)**.
2. Switch to **Tab 3 (`3. Execute & Trace`)**, confirm **Execution Mode** is **`Simulated Sandbox Benchmark`**, and verify **Pre-Flight Checks** shows **`READY`**.
3. Click **`Start Execution Run`** (Task: `bugfix-auth-token`) and watch the live telemetry cards stream as `planner` → `coder` → `verifier` fix `token_validator.py` inside `.harness-workspaces/run-...`.
4. Click **`View Full Evaluation`** to inspect the **4-Layer Scorecard**, then run **`Solo Generalist Agent (Baseline)`** (`solo-generalist`) on the same task to compare both in **Tab 5 (`5. A/B Matrix`)** and inspect the `v1.0.0 -> v1.1.0` upgrade diff in **Tab 6 (`6. AI Advisor`)**.

---

## Dual-Track External Project Workspace Deploy & Evaluate

You can deploy any blueprint directly into an external project directory, link an external documentation folder without copying files into your repo, and evaluate the real deliverables back inside HarnessForge.

### Track A — Software Engineering (SDLC + MCP)
1. In **Tab 1 → `Compile` → `Deploy & Evaluate`**, pick **`Claude Code`**, **`Antigravity (AGY)`**, **`OpenCode v1`** (`opencode`), or **`OpenCode v2`** (`opencode_v2`) and deploy **`planner-coder-verifier`** (or **`security-bugfix-triage`** with `code-graph` MCP) to your target repo folder via **`1. Deploy & Link Docs`** (or `harnessforge compile <id> --harness <harness> --output /path/to/repo`, adding `--no-preserve-existing-memory` when a clean workspace memory reset is needed).
2. Inside the target workspace, verify installation with the universal built-in **`/verify-setup`** command (Claude Code / OpenCode) or *"Run the `verify-setup` skill"* (Antigravity), run your engineering prompt (or any custom slash command configured in **`Cmds`**), and wrap up with built-in **`/evaluate-project`** if desired.
3. Click **`2. Evaluate Project`** in Studio (or run `harnessforge evaluate-dir /path/to/repo`) to ingest `.harness-eval/telemetry.jsonl`, auto-synthesize or run task verifiers (`pytest_pass`, `command_exit_code`, `git_diff_*`), and generate AI Advisor diagnoses.

### Track B — No-Code Business Analysis & Consulting (Zero Python Required in Target Folder)
1. In **Tab 1 → `Compile` → `Deploy & Evaluate`**, select **`technical-business-analyst`** (or **`business-consulting-firm`**).
2. Set **Target Project Workspace Folder** (e.g., `/path/to/ba-workspace`), **External Reference Documentation Folder** (e.g., `test_application_docs/` containing `initial_customer_requirements/`, `workshops/`, and `bor_dor_and_dod/`), and **Evaluation Benchmark Task** (`tba-focusflow-todo-app` or `consulting-saas-turnaround`).
3. Click **`1. Deploy & Link Docs`**, then run the universal built-in **`/verify-setup`** command and `technical-business-analyst`'s blueprint-defined custom **`/generate-tba-pack`** command inside your harness (or *"Run the `verify-setup` / `generate-tba-pack` skill"* in Antigravity) to author `BOR_FOCUSFLOW.md`, `WORKFLOWS_AND_DELIVERY_DOCS.md`, and `EPICS_AND_USER_STORIES.md`, followed by built-in **`/evaluate-project`**.
4. Click **`2. Evaluate Project`** (or `harnessforge evaluate-dir /path/to/ba-workspace --task tba-focusflow-todo-app`) to score **Connextra / Ron Jeffries' 3 Cs / Bill Wake's INVEST / BDD (`Given/When/Then`)**, **Mermaid diagram validity**, and **Markdown section & RTM coverage**—no Python installation needed in the target BA folder.

---

## Reference Catalogs

<details>
<summary><strong>1. Architecture Blueprints Catalog (23 Git-Tracked)</strong></summary>

Verified via `git ls-files blueprints/`:

| Blueprint File (`blueprints/`) | ID | Pattern | Enforcement | Subagents | MCPs / Memory | Git Status |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `planner-coder-verifier.yaml` | `planner-coder-verifier` | `sequential-pipeline` | `prompt` | 3 | `playwright`, `code-graph` | Tracked |
| `memory-augmented-sdlc.yaml` | `memory-augmented-sdlc` | `generator-verifier-loop` | `dual` | 3 | `code-graph` *(+single-box `kg_memory` [`memory-kg`], `project_memory`, `session_notes` + promote flow)* | Tracked |
| `memory-augmented-sdlc-react-python.yaml` | `memory-augmented-sdlc-react-python` | `generator-verifier-loop` | `dual` | 3 | `code-graph`, `playwright` *(embedded; +single-box `kg_memory` [`memory-kg`], `project_memory`, `session_notes` + promote flow & 3 private stores)* | Tracked |
| `planner-coder-verifier-custom.yaml` | `planner-coder-verifier-custom` | `generator-verifier-loop` | `dual` | 5 | `codegraph` | Tracked |
| `custom-sdlc.yaml` | `custom-sdlc` | `generator-verifier-loop` | `dual` | 5 | `codegraph` | Tracked |
| `solo-generalist.yaml` | `solo-generalist` | `solo` | `dual` | 0 | — | Tracked |
| `solo-generalist-custom.yaml` | `solo-generalist-custom` | `solo` | `dual` | 0 | — | Tracked |
| `parallel-specialist-swarm.yaml` | `parallel-specialist-swarm` | `parallel-swarm` | `dual` | 3 | — | Tracked |
| `parallel-specialist-swarm-custom.yaml` | `parallel-specialist-swarm-custom` | `parallel-swarm` | `dual` | 3 | — | Tracked |
| `technical-business-analyst.yaml` | `technical-business-analyst` | `generator-verifier-loop` | `dual` | 4 | — | Tracked |
| `technical-business-analyst-v1_1_0.yaml` | `technical-business-analyst-v1_1_0` | `generator-verifier-loop` | `dual` | 4 | — | Tracked |
| `business-consulting-firm.yaml` | `business-consulting-firm` | `generator-verifier-loop` | `dual` | 3 | — | Tracked |
| `financial-market-news-analyst.yaml` | `financial-market-news-analyst` | `generator-verifier-loop` | `dual` | 5 | `sqlite`, `yahoofinance` | Tracked |
| `tdd-user-story-developer.yaml` | `tdd-user-story-developer` | `generator-verifier-loop` | `dual` | 3 | — | Tracked |
| `security-bugfix-triage.yaml` | `security-bugfix-triage` | `generator-verifier-loop` | `dual` | 3 | `code-graph` | Tracked |
| `mcp-antigravity-fullstack-studio.yaml` | `mcp-antigravity-fullstack-studio` | `generator-verifier-loop` | `dual` | 4 | `code-graph`, `stitch`, `postgres` | Tracked |
| `mcp-claude-code-security-ops.yaml` | `mcp-claude-code-security-ops` | `generator-verifier-loop` | `dual` | 3 | `github`, `sentry`, `filesystem` | Tracked |
| `mcp-opencode-data-platform.yaml` | `mcp-opencode-data-platform` | `generator-verifier-loop` | `dual` | 3 | `context7`, `postgres`, `playwright` | Tracked |
| `ted-publication-analysus.yaml` | `ted-publication-analysus` | `solo` | `dual` | 0 | `harnessforge` | Tracked |
| `gated-verification-system.yaml` | `gated-verification-system` | `gated-verification` | `dual` | 3 | — | Tracked |
| `solo-baseline.yaml` | `solo-baseline` | `solo` | `dual` | 1 | — | Tracked |
| `obsidian-knowledge-team.yaml` | `obsidian-knowledge-team` | `generator-verifier-loop` | `dual` | 3 | *(single-box `obsidian_vault` [`memory-obsidian-vault`, `mcp_write_scope: AgentMemory/KnowledgeTeam`] + `session_notes` + promote flow)* | Tracked |
| `obsidian-memory-sdlc.yaml` | `obsidian-memory-sdlc` | `generator-verifier-loop` | `dual` | 3 | `code-graph` *(+single-box `obsidian_vault` [`memory-obsidian-vault`, `mcp_write_scope: AgentMemory/SDLC`] + `session_notes` + promote flow)* | Tracked |

</details>

<details>
<summary><strong>2. Benchmark Tasks (9 Git-Tracked Tasks, 8 Sample Repos) &amp; All 11 Deterministic Verifier Types</strong></summary>

#### Benchmark Tasks (`tasks/*.yaml` — all 9 tracked in Git)

| Task ID | Category | Difficulty | Verifiers |
| :--- | :--- | :--- | :--- |
| `bugfix-auth-token` | `bugfix` | `easy` | 3 (`pytest_pass`, `git_diff_contains`, `git_diff_max_lines`) |
| `feature-rate-limiter` | `feature` | `medium` | 2 (`pytest_pass`, `file_not_contains_regex`) |
| `refactor-order-pricing` | `refactor` | `hard` | 2 (`pytest_pass`, `file_exists`) |
| `security-ast-bugfix-triage` | `bugfix` | `medium` | 3 (`file_contains_regex` x2, `pytest_pass`) |
| `tdd-user-story-implementation` | `bugfix` | `medium` | 3 (`file_exists` x2, `pytest_pass`) |
| `financial-news-correlation-benchmark` | `bugfix` | `medium` | 2 (`file_exists`, `file_contains_regex`) |
| `consulting-saas-turnaround` | `custom` | `medium` | 3 (`file_exists`, `pytest_pass`, `file_contains_regex`) |
| `tba-chargeback-dispute-system` | `business-analysis` | `medium` | 4 (`user_story_invest_check`, `markdown_sections_present`, `mermaid_diagram_valid`, `pytest_pass`) |
| `tba-focusflow-todo-app` | `business-analysis` | `hard` | 4 (`user_story_invest_check`, `markdown_sections_present`, `mermaid_diagram_valid`, `file_contains_regex`) |

Starter sandboxes live in `tasks/sample_repos/` (`auth_service`, `client_saas_metrics`, `financial_analysis`, `order_pricing`, `rate_limiter`, `tba_stakeholder_intake`, `tdd_calculator_service`, `vulnerable_auth_api`).

#### All 11 Deterministic Outcome Verifier Types (`backend/app/evaluator/deterministic.py`)

| Verifier `type` | Domain | What It Validates |
| :--- | :--- | :--- |
| `pytest_pass` | Code / Tests | Runs `pytest -v` (or custom command) with auto-detected/bootstrapped project `.venv` |
| `command_exit_code` | Build / Lint / Custom | Executes any shell command (`npm run build`, `npx tsc -b`, `ruff check`, etc.) and asserts exit code `0` |
| `file_exists` | General | Confirms `target_path` exists inside the sandbox/workspace |
| `file_contains_regex` | Code / Docs | Checks multiline regex `pattern` matches inside `target_path` |
| `file_not_contains_regex` | Code / Docs | Ensures forbidden patterns (e.g., `NotImplementedError`, `TODO`) do not appear in `target_path` |
| `git_diff_contains` | Git Audit | Asserts `git diff` matches `pattern` (e.g., expected modified filename or symbol) |
| `git_diff_max_lines` | Git Audit | Enforces minimal blast radius (`changed_lines <= max_lines`) |
| `user_story_invest_check` | No-Code BA | Audits Connextra format (`>=2`), 3 Cs (`EPIC-xx`/`US-xxx`, Developer rules, `>=2` BDD `Given/When/Then` + `TC-xxx`), all 6 INVEST terms, and DoR/DoD |
| `markdown_sections_present` | No-Code Docs | Verifies every comma-separated heading/section in `pattern` appears in `target_path` |
| `mermaid_diagram_valid` | No-Code Workflows | Validates fenced ```` ```mermaid ```` blocks (`flowchart`, `graph`, `sequenceDiagram`, `stateDiagram`, `erDiagram`) with edges (`-->` or `->>`) |
| `memory_updated` | Memory | Validates that target (or seeded/default) memory file exists, differs from initial seed SHA-256 hash, and optionally matches regex `pattern` |

</details>

<details>
<summary><strong>3. CLI Reference (<code>harnessforge</code>)</strong></summary>

Run via `harnessforge` (with `backend/.venv` activated) or `backend/.venv/Scripts/harnessforge.exe` (Windows) / `backend/.venv/bin/harnessforge` (macOS/Linux):

| Command | Purpose & Flags |
| :--- | :--- |
| `harnessforge serve [--host 127.0.0.1] [--port 8765] [--reload]` | Start the FastAPI backend server and initialize SQLite storage |
| `harnessforge list` | Print Rich tables of all blueprints (`blueprints/*.yaml`) and benchmark tasks (`tasks/*.yaml`) |
| `harnessforge compile <arch_id> [--harness claude_code\|antigravity\|opencode\|opencode_v2] [--output DIR] [--skip-global-mcp-duplicates/--include-global-mcp-duplicates] [--preserve-existing-memory/--no-preserve-existing-memory]` | Compile native harness files and optionally deploy directly into `DIR` (omitting global Antigravity MCP duplicates and preserving persistent memory files by default; pass `--no-preserve-existing-memory` to purge and re-seed) |
| `harnessforge import-dir <dir> [--harness auto\|antigravity\|claude_code\|opencode\|opencode_v2\|generic] [--plugin ID] [--id SLUG] [--name TITLE] [--dry-run] [--overwrite] [--redact/--no-redact] [--link-skills/--no-link-skills]` | Reverse-compile an existing directory into a validated blueprint YAML with secret redaction and portable skill embedding |
| `harnessforge run <arch_id> <task_id> [--harness ...] [--mode simulated_benchmark\|headless\|interactive] [--advisor/--no-advisor]` | Execute a benchmark in an isolated Git sandbox, score across 4 layers, and print AI Advisor v2 diff summary |
| `harnessforge evaluate-dir <project_dir> [--task TASK_ID]` | Evaluate a deployed project directory using `.harness-eval/` telemetry & deliverables + AI Advisor |
| `harnessforge mcp start [--transport stdio\|sse\|streamable-http] [--port 8766]` | Start the FastMCP server (`stdio` default, `sse`, or `streamable-http`) |
| `harnessforge mcp memory-start` *(or `task-outcome-mcp`)* | Start the standalone 3-tool `TaskOutcomeMemory` stdio MCP server (`app.mcp.memory_mcp_server`) |
| `harnessforge mcp list` | Display all built-in MCP presets and host-detected MCP servers |

</details>

<details>
<summary><strong>4. REST API Overview (Swagger UI at <code>http://127.0.0.1:8765/docs</code>)</strong></summary>

| Group | Endpoints |
| :--- | :--- |
| **Health & Config** | `GET /api/health`, `GET /api/config`, `PUT /api/config`, `POST /api/config/reset-pricing` |
| **Blueprints, Patterns & Import** | `GET /api/blueprints`, `GET /api/blueprints/patterns`, `POST /api/blueprints/from-pattern`, `GET /api/blueprints/mcp-catalog`, `GET /api/blueprints/builtin-commands`, `POST /api/blueprints/import-directory/preview`, `POST /api/blueprints/import-directory`, `GET /api/blueprints/{id}`, `POST /api/blueprints`, `POST /api/blueprints/inspect-skill-dir`, `POST /api/blueprints/parse-skill-upload`, `POST /api/blueprints/convert-yaml`, `DELETE /api/blueprints/{id}`, `POST /api/blueprints/compile-preview`, `GET /api/blueprints/{id}/compile/{harness}`, `POST /api/blueprints/{id}/export` *(accepts `preserve_existing_memory`; returns `installed_commands`, `preserved_memory_files`, `purged_memory_files`)* |
| **Benchmark Tasks** | `GET /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks`, `DELETE /api/tasks/{id}` |
| **Runs, Models & Telemetry** | `GET /api/runs/harnesses/status`, `GET /api/runs/harnesses/models`, `PUT /api/runs/harnesses/models`, `POST /api/runs/harnesses/models/sync`, `GET /api/runs`, `GET /api/runs/active`, `POST /api/runs/preflight`, `DELETE /api/runs/stale`, `GET /api/runs/{id}`, `POST /api/runs`, `POST /api/runs/{id}/stop`, `POST /api/runs/evaluate-directory`, `POST /api/runs/{id}/complete-interactive`, `GET /api/runs/{id}/telemetry`, `GET /api/runs/{id}/log`, `POST /api/runs/{id}/telemetry`, `GET /api/runs/{id}/stream` (SSE), `DELETE /api/runs/{id}`, `DELETE /api/runs` |
| **Evaluation, A/B & Advisor** | `POST /api/evaluations/runs/{id}/evaluate`, `POST /api/evaluations/runs/{id}/human-grade`, `POST /api/evaluations/compare`, `GET /api/evaluations/runs/{id}/advisor`, `POST /api/evaluations/runs/{id}/advisor/apply`, `GET /api/evaluations/settings/judge`, `PUT /api/evaluations/settings/judge` |

</details>

<details>
<summary><strong>5. FastMCP Server (21 Tools, 13 Presets, Cross-Platform Config &amp; 3 Demos)</strong></summary>

#### All 21 Exposed FastMCP Tools (`app.mcp.server`)

| Category | Tools |
| :--- | :--- |
| **Discovery (4)** | `list_architecture_patterns`, `list_mcp_catalog`, `list_blueprints_and_tasks`, `inspect_blueprint` |
| **Authoring & Import (7)** | `describe_and_build_system` *(accepts `commands_json`, skill `files`, & contradiction/command agent warnings)*, `save_blueprint`, `update_blueprint`, `delete_blueprint`, `validate_and_save_blueprint` *(warns on memory grant contradictions and unknown command `agent` / `assigned_agents`)*, `import_blueprint_from_directory`, `import_skill_directory` *(imports multi-file skill folder bundles into `SkillSpec.files`)* |
| **MCP Scope Management (3)** | `upsert_blueprint_mcp_server`, `convert_blueprint_mcp_scope`, `remove_blueprint_mcp_server` |
| **Memory Management (2)** | `upsert_blueprint_memory`, `remove_blueprint_memory` |
| **Deploy & Benchmark (3)** | `compile_and_deploy_system` *(supports `skip_global_mcp_duplicates=True` and `preserve_existing_memory=True`)*, `create_benchmark_task`, `run_benchmark_task` |
| **Evaluate & Advise (2)** | `evaluate_workspace_deliverables`, `get_advisor_recommendations` |

#### 13 Built-In MCP Catalog Presets (`backend/app/mcp/catalog.py`)
`sqlite` &bull; `yahoofinance` &bull; `code-graph` (`npx -y @sdsrs/code-graph@latest serve`) &bull; `stitch` &bull; `postgres` &bull; `github` &bull; `playwright` (`npx -y @playwright/mcp@latest --headless`) &bull; `filesystem` &bull; `memory-kg` &bull; `memory-sqlite` &bull; `memory-mem0` &bull; `memory-obsidian-vault` (`npx -y @bitbonsai/mcpvault@latest ${OBSIDIAN_VAULT_PATH}`) &bull; `memory-obsidian-rest` (`uvx mcp-obsidian`) *(plus automatic host detection from workspace `mcp.json`, `.agent/mcp.json`, `.agents/mcp.json`, `opencode.json`, `~/.codegraphcontext/mcp.json`, and global Antigravity `~/.gemini/config/mcp_config.json` + enabled `~/.gemini/config/plugins/*/{mcp_config.json,.mcp.json}`)*.

#### Cross-Platform `mcp.json` Configuration
Replace `/path/to/harnessforge` with your local clone path (on Windows, use `C:/path/to/harnessforge/backend/.venv/Scripts/python.exe` with forward slashes). Optional top-level `"timeout"` (integer ms, e.g., `240000` for slow local LLM MCP servers) is supported natively on every server entry; for the standalone 3-tool retry-memory server (`app.mcp.memory_mcp_server`), see [`docs/TASK_OUTCOME_MEMORY.md`](docs/TASK_OUTCOME_MEMORY.md):

```json
{
  "mcpServers": {
    "harnessforge": {
      "command": "/path/to/harnessforge/backend/.venv/bin/python",
      "args": ["-m", "app.mcp.server"],
      "cwd": "/path/to/harnessforge/backend",
      "timeout": 240000
    }
  }
}
```

#### 3 Runnable End-to-End MCP Demos (`demos/`)

```bash
# Demo 1: Financial Market & News Correlation (SQLite + YahooFinance MCP)
python demos/demo_1_financial_analysis.py

# Demo 2: Complete TDD Pipeline (User Story -> Red Tests -> Green Code -> Pytest)
python demos/demo_2_tdd_pipeline.py

# Demo 3: Security & Bugfix Triage (Code-Graph AST + Pytest Verifiers)
python demos/demo_3_security_triage.py
```

</details>

---

## Environment Variables & Configuration

### Custom Harness CLI Paths
If your CLI binaries live outside standard `PATH` locations, override them before starting the backend:

| Environment Variable | Default | Purpose |
| :--- | :--- | :--- |
| `CLAUDE_BINARY` | `claude` | Path or binary name for Claude Code CLI |
| `OPENCODE_BINARY` | `opencode` | Path or binary name for OpenCode CLI |
| `AGY_BINARY` | `agy` | Path or binary name for Antigravity CLI |

### LLM-as-a-Judge Modes (`GET/PUT /api/evaluations/settings/judge`)
`JudgeProviderConfig` supports three evaluation modes in `backend/app/evaluator/judge.py`:
- **`harness_cli`** *(default)*: Invokes the configured installed harness CLI (`claude_code`, `opencode`, or `antigravity`).
- **`api_key`**: Calls Anthropic, OpenAI, Gemini, OpenRouter, or Ollama directly via `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or explicit `api_key` + optional `base_url` (e.g., `http://localhost:11434/v1`).
- **`heuristic_fallback`** *(auto-fallback when offline)*: Uses the deterministic `analytic_rubric_engine` (`harnessforge-rubric-v1`) for zero-latency, zero-cost scoring.

### Per-Provider Token Pricing & Harness Lock (`.harness-data/app_config.json`)
`AppUserConfig` persists `target_harness`, `harness_locked`, and `token_pricing` across `anthropic`, `google`, `opencode`, and `openai` tiers (`default`, `reasoning`, `coding`, `fast`, `free`) plus per-model ID overrides—editable via the Studio Settings modal or `PUT /api/config` (`POST /api/config/reset-pricing` restores defaults).

---

## Contributing & Development Guide

### Running the Test Suite & Build Checks

```bash
# Backend unit & integration test suite
# (backend/pyproject.toml sets testpaths = ["tests"] and asyncio_mode = "auto";
#  run from backend/ or pass `-c backend/pyproject.toml`. backend/tests/conftest.py
#  automatically isolates ~/.gemini/config for deterministic host-config tests.)
cd backend
pytest -v

# Frontend TypeScript check & production Vite build
cd ../frontend
npm run build
```

### Extension Points
- **New Blueprints:** Add validated YAML specs to `blueprints/` (schema in [`backend/app/schemas/blueprint.py`](backend/app/schemas/blueprint.py)).
- **New Canonical Patterns:** Register `PatternDefinition` metadata and scaffold wiring in [`backend/app/patterns/registry.py`](backend/app/patterns/registry.py).
- **New Deterministic Verifiers:** Extend `VerificationCheck` in [`backend/app/schemas/task.py`](backend/app/schemas/task.py) and `run_deterministic_verifiers` in [`backend/app/evaluator/deterministic.py`](backend/app/evaluator/deterministic.py).
- **New Harness Compilers:** Implement `HarnessAdapter` in `backend/app/compilers/`.

---

## Troubleshooting & Quick FAQ

- **"Failed to connect to backend" in Web Studio:** Confirm the FastAPI server is running and `http://127.0.0.1:8765/api/health` returns `{"status": "ok"}`.
- **No Claude/Antigravity/OpenCode CLI installed or no API key?** Select **`Simulated Sandbox Benchmark`** in Tab 3—runs still execute inside real Git worktrees with real Layer 1 deterministic checks and the offline `analytic_rubric_engine` judge.
- **`Start Execution Run` is locked / 409 Conflict:** HarnessForge enforces a single-flight execution lock so overlapping sandboxes cannot corrupt telemetry. Wait for the active run to finish, click **`Stop & Evaluate Now`**, or click **`Clear Stale`** (`DELETE /api/runs/stale`) in Tab 3.
- **Resetting local run history & sandboxes:** Delete `.harness-data/harnessforge.db` and `.harness-workspaces/` to clear historical runs while keeping all `blueprints/*.yaml` and `tasks/*.yaml` untouched.

---

## Roadmap

- [ ] Additional harness adapters (Cursor, Codex CLI, Windsurf)
- [ ] Containerized `Dockerfile` & `docker-compose.yml` multi-service startup
- [ ] Headless CI/CD GitHub Action runner for pull-request regression gates
- [ ] Live WebSocket/SSE trace replay scrubbing and multi-run trend charts

---

## Repository Structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers (blueprints, tasks, runs, evaluations)
│   │   ├── commands/       # Universal built-in slash command catalog, {{var}} renderer & scope resolver
│   │   ├── compilers/      # Claude Code, Antigravity, OpenCode v1 & v2 compilers + hook_templates.py
│   │   ├── db/             # SQLite run/telemetry DB & YAML storage
│   │   ├── evaluator/      # 4-layer engine: deterministic, trajectory, judge, advisor + A/B matrix
│   │   ├── importers/      # Directory-to-architecture reverse-compiler + secret redaction
│   │   ├── mcp/            # FastMCP server (21 tools), standalone memory_mcp_server.py (3 tools) & 13-preset catalog
│   │   ├── patterns/       # 7 canonical + 6 legacy pattern registry & scaffolder
│   │   ├── runner/         # Isolated Git sandbox runner, transcript parsers & agent_loop.py (MCP retry loop)
│   │   ├── schemas/        # Pydantic v2 models (blueprint, task, evaluation)
│   │   ├── cli.py          # Typer CLI entrypoint (`harnessforge`)
│   │   ├── config.py       # AppUserConfig, token pricing, JudgeProviderConfig & binary overrides
│   │   └── main.py         # FastAPI app & /api/health, /api/config routes
│   ├── tests/              # End-to-end pytest suites
│   └── pyproject.toml
├── frontend/               # React 18 + TypeScript + Vite + Tailwind + React Flow 12 Studio
├── blueprints/             # Starter & custom YAML multi-agent blueprints
├── tasks/                  # Code & no-code benchmark tasks + sample_repos/
├── test_application_docs/  # Sample FocusFlow To-Do workshops, intake & BoR/DoR/DoD governance docs
├── demos/                  # 3 runnable end-to-end MCP workflow scripts
├── docs/
│   ├── assets/             # SVG hero banner & live Studio showcase screenshots
│   ├── examples/           # TaskOutcomeMemory client templates (Antigravity Ollama & OpenCode v1/v2 LM Studio)
│   ├── NON_TECHNICAL_USER_MANUAL.md
│   ├── TASK_OUTCOME_MEMORY.md
│   └── USER_GUIDE.md
├── CHANGELOG.md            # Keep a Changelog release history
├── LICENSE                 # MIT License
├── README.md
├── RELEASE_NOTES.md        # GitHub release summary for v1.0.0
└── start_studio.bat        # Windows one-click Studio launcher
```

---

## License

Released under the **MIT License** — see [`LICENSE`](LICENSE) for details.

`Copyright (c) 2026 George Nikoloudis (@gnikoloudis)`
