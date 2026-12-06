# Changelog

All notable changes to **HarnessForge** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Studio Right Rail & Split Compile Panel (`frontend/src/components/StudioRightRail.tsx`, `frontend/src/App.tsx`)**: Added a collapsible, drag-resizable (`360–780px`, default `460px`, persisted in `localStorage`) right pane paired with an always-visible `60px` outer-right vertical icon rail organized into `Inspect` (`Inspect`), `Configure` (`Roles`, `Memory`, `Cmds`, `Models`), and `Output` (`YAML`, `Compile`). Split the `Compile` panel into `Preview Files` and `Deploy & Evaluate` sub-tabs and added Antigravity's `Skip global Antigravity MCP duplicates (reuse ~/.gemini/config)` toggle.
- **Antigravity Global MCP Discovery & Deduplication (`backend/app/mcp/catalog.py`, `backend/app/compilers/antigravity.py`, `backend/app/compilers/__init__.py`, `backend/app/api/blueprints.py`, `backend/app/cli.py`, `backend/app/mcp/server.py`, `backend/tests/conftest.py`)**: Scans `~/.gemini/config/mcp_config.json` (first precedence) and enabled `~/.gemini/config/plugins/*/{mcp_config.json,.mcp.json}` (`config.json` `plugins.<name>.enabled` overrides `plugin.json` `disabled`). Preserves full MCP documentation and frontmatter in `GEMINI.md`, `rules/AGENTS.md`, `agents/*.md`, and `topology_config.json` while omitting global duplicates from `.agents/plugins/<id>/mcp_config.json` when `skip_global_mcp_duplicates=True` (default across UI, REST API, CLI `--skip-global-mcp-duplicates`/`--include-global-mcp-duplicates`, and FastMCP `compile_and_deploy_system`). Added an `autouse` fixture in `backend/tests/conftest.py` isolating `_default_gemini_config_dir` for deterministic tests.
- **Plugin-Local Antigravity Runtime Bundle & Transcript Accounting (`backend/app/compilers/antigravity.py`, `backend/app/runner/transcript_parsers.py`, `backend/app/evaluator/advisor.py`, `backend/app/api/runs.py`, `backend/tests/test_antigravity_telemetry_attribution.py`)**: Emits plugin-local `.agents/plugins/<id>/.harness-eval/{hook_runner.py,topology_config.json,state.json}` alongside root `.harness-eval/`; deduplicates plugin-nested JSONL telemetry scoped to the latest `root_conversation_id`; overlays real `PLANNER_RESPONSE` token/cost usage from `state["transcript_paths"]` via `collect_antigravity_transcript_usage()` (mapping `"xhigh"` models to `"reasoning"` tier); and adds regression coverage in `backend/tests/test_antigravity_telemetry_attribution.py`.
- **Blueprints Catalog Updates (`blueprints/`)**: Added `memory-augmented-sdlc-react-python.yaml`, `gated-verification-system.yaml`, and `solo-baseline.yaml` (bringing the catalog to 21 Git-tracked blueprints).

### Changed
- **Built-In MCP Presets (`backend/app/mcp/catalog.py`)**: Updated `code-graph` preset command args to `npx -y @sdsrs/code-graph@latest serve` and `playwright` preset args to `npx -y @playwright/mcp@latest --headless`.
- **Deploy Cleanup & Blueprint Normalization (`backend/app/compilers/__init__.py`, `blueprints/`)**: `deploy_compiled_files()` unlinks stale `.agents/plugins/<id>/mcp_config.json` when omitted by global MCP deduplication; normalized blueprint schema fields and visual layouts across `blueprints/*.yaml`.

### Fixed
- **Antigravity Hook Payloads, Conversation Attribution & Path/Pagination Accounting (`backend/app/compilers/antigravity.py`, `backend/app/compilers/hook_templates.py`, `backend/app/evaluator/trajectory.py`)**:
  - Emits flat `SessionStart` handler lists in `hooks.json`, prints `{}` stdout for `SessionStart` and async `invoke_subagent` `PostToolUse`, and returns `"decision": "continue"` on Antigravity `Stop` blocks.
  - Queues `invoke_subagent` calls in `pending_subagents` and matches child conversations by `(prompt_match_score, model_tier_match, -idx)`, auto-resets stale state on new root sessions, and skips root `Stop` gates when `fullyIdle` is `false`.
  - Normalizes capitalized `Path`/`TargetFile`/`AbsolutePath`, Antigravity file tools (`write_to_file`, `replace_file_content`, `multi_replace_file_content`, `view_file_outline`, `view_code_item`), and plugin-prefixed `call_mcp_tool` `ServerName` across hook guardrails and `trajectory.py` memory inference, and keys `seen_read_paths` by `(agent_id, path, StartLine, EndLine, ByteOffset)` so byte-paginated `read_file` slices are not miscounted as redundant reads.

## [1.0.0] - 2026-12-05

Initial public release of **HarnessForge** — a local-first Multi-Harness Agent Architecture Design & Evaluation Studio for **Claude Code**, **Antigravity (`agy`)**, and **OpenCode**.

### Added

#### Visual Studio & 6-Node React Flow Canvas
- **6-Tab Studio Workspace (`frontend/`)**: React 18 + TypeScript + Vite + Tailwind CSS + React Flow 12 interface spanning `1. Architecture Studio`, `2. Benchmark Tasks`, `3. Execute & Trace`, `4. Evaluation Scorecard`, `5. A/B Matrix`, and `6. AI Advisor (v2 Diff)`.
- **6 Color-Coded Canvas Node Families**: Interactive canvas cards for **Root Orchestrator** (Indigo), **Subagent** (Cyan), **Skill / Command** (Emerald), **Guardrail Hook** (Amber), **Independent / Embedded MCP** (Purple), and **Memory Store** (Rose/Pink), plus collision-safe node IDs and automatic visual layout persistence.
- **Bidirectional YAML Sync & Live Inspectors**: Real-time two-way synchronization between the visual graph and `blueprints/*.yaml`, complete with Node & Edge Inspector, **Roles Manager** (`role_id` reusable role linking), **Commands Manager**, **Models** configurator (per-harness model tier overrides and Enterprise OpenAI-compatible provider gateways for OpenCode), and compiled file preview.
- **7 Canonical + 6 Classic Architecture Patterns & 8 Semantic Edge Types**: One-click scaffolding (`+ New` Pattern Gallery / `POST /api/blueprints/from-pattern`) for `orchestrator-workers`, `gated-verification`, `planner-worker`, `artifact-only-pipeline`, `swarm-p2p`, `debate-consensus`, and `neuro-symbolic` (alongside `solo`, `sequential-pipeline`, `generator-verifier-loop`, `parallel-swarm`, `router-dispatcher`, and `hierarchical-custom`), connected via 8 semantic edge types (`handoff`, `return`, `loopback`, `peer`, `gate_pass`, `gate_escalate`, `artifact`, `tool_signal`).
- **Interactive Help Drawer**: Context-sensitive `? Guide` drawer (keyboard shortcut `?`) documenting patterns, edges, memory scoping, and evaluation scoring.

#### Multi-Harness Compilation & Dual-Mode Guardrails
- **3 Native Harness Compilers (`backend/app/compilers/`)**: Translates a single declarative `AgentArchitecture` YAML blueprint into native layouts for **Claude Code** (`CLAUDE.md`, `.claude/agents/*.md`, `.claude/skills/**`, `.claude/commands/*.md`, `.claude/settings.local.json`, `.mcp.json`), **Antigravity** (`GEMINI.md`, `.agents/plugins/<id>/plugin.json`, `mcp_config.json`, `hooks.json`, `rules/AGENTS.md`, `rules/MEMORY.md`, `agents/*.md`, `skills/**`), and **OpenCode** (`AGENTS.md`, `opencode.json`, `.opencode/agent/*.md`, `.opencode/command/*.md`, `.opencode/plugin/harness_eval_telemetry.ts`).
- **Dual-Mode Topology Enforcement (`prompt` | `hook` | `dual`)**: Combines explicit markdown routing contracts with runtime enforcement via `.harness-eval/hook_runner.py`, `.harness-eval/topology_config.json`, `.harness-eval/state.json`, and OpenCode's native TypeScript plugin.
- **Dual-Track External Project Deployment**: Deploy blueprints directly into external engineering or no-code Business Analysis workspaces (`POST /api/blueprints/{id}/export`), optionally link external reference documentation folders without copying files, and evaluate deliverables via `POST /api/runs/evaluate-directory`.

#### First-Class Blueprint Memory
- **Multi-Backend `MemoryStoreSpec` Schema (`backend/app/schemas/blueprint.py`)**: Supports **3 backends** (`file`, `native`, `mcp`), **4 memory kinds** (`semantic`, `episodic`, `working`, `procedural`), `persistent` vs. `session` lifetimes, `markdown`/`json` formats, and clean YAML serialization.
- **Shared & Agent-Private Scoping with Least-Privilege Enforcement**: Configure shared `memory_stores`, per-agent `private_memory`, `native_memory_scope` (`project`, `user`, `local`), and `memory_access` bindings (`read` [`R`] / `read_write` [`RW`]). Runtime hooks and OpenCode's TS plugin intercept and block unauthorized writes to read-only memory paths.
- **Auto-Generated `/recall` & `/remember` Skills + Compaction Lifecycle**: Automatically synthesizes `/recall` and `/remember` skill playbooks when enabled, emits `SessionStart` recall context reminders, and triggers `PreCompact` (`context_compaction_threshold_pct`) & `Stop` flush checkpoints (`flush_on_compact`, `flush_on_stop`).
- **Cross-Harness Memory Compilation & Safe Persistence**: Emits `CLAUDE.md` `@import` directives, subagent `memory:` frontmatter, `autoMemoryEnabled`, and `SessionStart`/`PreCompact` hooks for Claude Code; `rules/MEMORY.md` for Antigravity; `opencode.json["instructions"]` and TS compaction/write guards for OpenCode; and `.harness-eval/memory/` seeds with SHA-256 `memory_seed_hashes`. Preserves persistent workspace memory on re-deploy (`preserve_existing_memory=True`) while cleanly re-seeding isolated benchmark sandboxes (`preserve_existing_memory=False`) and excluding `track_in_git: false` non-`.harness-eval` memory from diff evaluation.
- **Studio Memory Authoring UI**: Rose/Pink 6th canvas node family (`Memory Store`), right-hand `Memory` Manager sub-tab with **4 one-click templates** (*Project Knowledge*, *Episodic Lessons*, *Session Scratchpad*, *Knowledge Graph MCP*), and **Agent Memory** panel (`AgentMemoryConfigPanel`) inside the Node Inspector.

#### Directory Reverse-Compiler
- **Directory-to-Architecture Importer (`backend/app/importers/directory_importer.py`)**: Exposed via Studio **`Import Folder`**, `POST /api/blueprints/import-directory`, `harnessforge import-dir` CLI, and `import_blueprint_from_directory` MCP tool.
- **Multi-Harness Auto-Detection & Secret Redaction**: Automatically detects Antigravity, Claude Code, OpenCode, or generic `AGENTS.md`/`mcp.json` directories; restores exact topologies and memory definitions from `.harness-eval/topology_config.json` when present or infers patterns heuristically; detects `MEMORY.md`, `CLAUDE.local.md`, subagent `memory:`, `autoMemoryEnabled`, OpenCode extra `instructions`, and memory MCPs (`memory-kg`, `server-memory`, `mem0`); redacts secrets to `${ENV_VAR}` placeholders by default; and preserves multi-file skill bundles via `SkillSpec.source_dir`.

#### 4-Layer Evaluation, A/B Matrix & AI Advisor
- **4-Layer Composite Scoring Engine (`backend/app/evaluator/`)**: Computes weighted `0–100` scores across **45% Layer 1 Deterministic**, **20% Layer 2 Topology Adherence**, **15% Layer 2 Efficiency**, and **20% Layer 3 Judge**.
- **11 Deterministic Outcome Verifier Types**: `pytest_pass`, `command_exit_code`, `file_exists`, `file_contains_regex`, `file_not_contains_regex`, `git_diff_contains`, `git_diff_max_lines`, `user_story_invest_check`, `markdown_sections_present`, `mermaid_diagram_valid`, and `memory_updated` (SHA-256 seed comparison + regex matching).
- **Per-Node & Blueprint Memory Telemetry (Layer 2)**: Captures per-agent tokens, cost, latency, tool retries, redundant reads, topology violations, and memory metrics (`memory_reads_count`, `memory_writes_count`, `memory_blocked_writes_count`).
- **Flexible Layer 3 Judge, Tab 5 A/B Matrix & Tab 6 AI Advisor**: Supports `harness_cli`, `api_key`, and offline deterministic `heuristic_fallback` (`analytic_rubric_engine`) judges plus human 1–5 star grading; multi-run A/B matrix with automated `WINNER` selection; and AI Architecture Advisor generating diagnostic severity findings (`critical`, `warning`, `optimization` including persistent memory recommendations) with apply-ready v2 YAML diffs.
- **Isolated Git Worktree Sandbox & Live Telemetry**: Runs Simulated Sandbox Benchmarks (zero API key required), Headless CLI runs, and Interactive workspace tracking with single-flight execution locks, SQLite persistence, SSE log streaming, and UTF-16 lone surrogate sanitization.

#### FastMCP Server & CLI
- **20-Tool FastMCP Server (`backend/app/mcp/server.py`)**: Exposes discovery, blueprint authoring/import, MCP scope management, memory management (`upsert_blueprint_memory`, `remove_blueprint_memory`), compilation/benchmarking, and evaluation/advisor tools over `stdio` or `sse` (`harnessforge-mcp` / `harnessforge mcp start`).
- **11 Built-In MCP Catalog Presets & Host Auto-Detection (`backend/app/mcp/catalog.py`)**: Ships presets for `sqlite`, `yahoofinance`, `code-graph`, `stitch`, `postgres`, `github`, `playwright`, `filesystem`, `memory-kg`, `memory-sqlite`, and `memory-mem0`, plus automatic host MCP discovery.
- **Typer CLI (`harnessforge`) & End-to-End Demos**: Commands for `serve`, `list`, `compile`, `import-dir`, `run`, `evaluate-dir`, and `mcp start|list`, accompanied by 3 runnable scripts in `demos/`.

#### Dual-Audience Manuals & Showcase Blueprints
- **Documentation & Visual Assets**: Added [`docs/NON_TECHNICAL_USER_MANUAL.md`](docs/NON_TECHNICAL_USER_MANUAL.md), [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md), CSP-clean hero banner ([`docs/assets/banner.svg`](docs/assets/banner.svg)), Studio screenshots, and MIT [`LICENSE`](LICENSE).
- **18 Git-Tracked Blueprints & 9 Benchmark Tasks**: Includes `memory-augmented-sdlc.yaml` alongside SDLC, TBA, consulting, security triage, financial analysis, TDD, and solo/swarm templates, plus 9 benchmark tasks in `tasks/*.yaml` backed by 8 starter repos in `tasks/sample_repos/` and 113 passing `pytest` tests.

[Unreleased]: https://github.com/gnikoloudis/harnessforge/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/gnikoloudis/harnessforge/releases/tag/v1.0.0
