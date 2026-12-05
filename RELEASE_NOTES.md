# HarnessForge v1.0.0 Release Notes

**Release Date:** 2026-12-05

**HarnessForge v1.0.0** is the first public release of the local-first **Multi-Harness Agent Architecture Design & Evaluation Studio** for **Claude Code**, **Antigravity (`agy`)**, and **OpenCode**. Design multi-agent teams visually on a React Flow canvas or in YAML, compile them into native harness layouts with dual-mode runtime guardrails and first-class memory, benchmark them inside isolated Git sandboxes (including an offline zero-API-key mode), and iteratively improve specs using 4-layer scorecards, A/B comparisons, and AI Advisor v2 diffs.

---

## Release Highlights

### 1. Visual Multi-Agent Studio (React 18 + React Flow 12)
- **6-Tab Workflow:** Author architectures (`1. Architecture Studio`), define assertions (`2. Benchmark Tasks`), stream live runs (`3. Execute & Trace`), inspect scorecards (`4. Evaluation Scorecard`), compare variants (`5. A/B Matrix`), and apply automated YAML patches (`6. AI Advisor`).
- **6 Color-Coded Canvas Node Families:** Drag, connect, and inspect **Root Orchestrator**, **Subagent**, **Skill / Command**, **Guardrail Hook**, **Independent / Embedded MCP**, and **Memory Store** (Rose/Pink) nodes with bidirectional YAML synchronization.
- **Pattern & Role Productivity:** Scaffold **7 canonical patterns** (`orchestrator-workers`, `gated-verification`, `planner-worker`, `artifact-only-pipeline`, `swarm-p2p`, `debate-consensus`, `neuro-symbolic`) and **6 classic topologies**, wire **8 semantic edge types**, manage reusable roles (`role_id`), and open the built-in **`? Guide`** drawer anytime.

### 2. Dual-Mode Multi-Harness Compilation
- **Write Once, Compile Everywhere:** Generate native files for **Claude Code** (`CLAUDE.md`, `.claude/`), **Antigravity** (`.agents/plugins/<id>/`, `GEMINI.md`), and **OpenCode** (`AGENTS.md`, `opencode.json`, `.opencode/`) from a single `AgentArchitecture` YAML spec.
- **Deterministic Enforcement (`prompt` | `hook` | `dual`):** Enforce tool permissions, orchestrator delegation boundaries, edge order, and retry caps through `.harness-eval/hook_runner.py` and OpenCode's native TypeScript plugin (`.opencode/plugin/harness_eval_telemetry.ts`).
- **Dual-Track External Workspace Deployment:** Deploy compiled teams directly into external engineering repos or zero-Python Business Analysis folders, link external reference docs without copying, and run project evaluation in one click.

### 3. First-Class Blueprint Memory
- **Multi-Backend & Multi-Kind Architecture:** Model `file` (`.md`/`.json`), `native` (`project`/`user`/`local`), and `mcp` memory stores across `semantic`, `episodic`, `working`, and `procedural` kinds (`persistent` or `session` lifetime).
- **Least-Privilege Scoping & Runtime Guards:** Combine shared `memory_stores` and per-agent `private_memory` with `read` (`R`) and `read_write` (`RW`) bindings enforced at runtime—blocking unauthorized writes to read-only memory stores.
- **Lifecycle Hooks & Auto-Generated Skills:** Automatically synthesize `/recall` and `/remember` skills, emit `SessionStart` recall context, trigger `PreCompact` (`context_compaction_threshold_pct`) & `Stop` flush checkpoints, and preserve existing workspace memory on re-deploy (`preserve_existing_memory=True`) while cleanly seeding isolated benchmark sandboxes (`preserve_existing_memory=False`).
- **Studio Authoring & Showcase:** Configure stores via the right-hand **`Memory`** sub-tab (**4 one-click templates**) and **Agent Memory** inspector panel, or explore [`blueprints/memory-augmented-sdlc.yaml`](blueprints/memory-augmented-sdlc.yaml).

### 4. Directory-to-Architecture Reverse-Compiler
- **Import Existing Setups (`Import Folder` / `harnessforge import-dir` / MCP):** Auto-detect Antigravity, Claude Code, OpenCode, or generic `AGENTS.md`/`mcp.json` directories into validated HarnessForge YAML.
- **Lossless + Heuristic Recovery:** Restore exact topologies and memory bindings from `.harness-eval/topology_config.json`, or heuristically detect `MEMORY.md`, `CLAUDE.local.md`, subagent `memory:` frontmatter, `autoMemoryEnabled`, OpenCode extra `instructions`, and memory MCP servers while redacting literal secrets to `${ENV_VAR}` placeholders.

### 5. 4-Layer Benchmarking, A/B Matrix & AI Advisor
- **Weighted 0–100 Evaluation Engine:** Combines **45% Layer 1 Deterministic** (across **11 verifier types**, including `memory_updated`), **20% Layer 2 Topology Adherence**, **15% Layer 2 Efficiency** (plus **Blueprint Memory Telemetry** and per-node resource breakdowns), and **20% Layer 3 Judge** (`harness_cli`, `api_key`, or offline `heuristic_fallback` plus human 1–5 star grading).
- **Side-by-Side A/B & Automated Evolution:** Compare multiple runs with automatic `WINNER` detection in Tab 5 and generate actionable v2 YAML diffs in Tab 6.

### 6. 20-Tool FastMCP Server & CLI
- **Programmatic Agent Authoring (`app.mcp.server`):** Exposes **20 FastMCP tools** (including `upsert_blueprint_memory` and `remove_blueprint_memory`) and **11 built-in MCP catalog presets** (`sqlite`, `yahoofinance`, `code-graph`, `stitch`, `postgres`, `github`, `playwright`, `filesystem`, `memory-kg`, `memory-sqlite`, `memory-mem0`) with automatic host MCP detection.
- **CLI & End-to-End Demos:** Run `harnessforge serve|list|compile|import-dir|run|evaluate-dir|mcp` or execute the 3 runnable demos in `demos/`.

---

## At-a-Glance Numbers

| Metric | Verified v1.0.0 Count | Details |
| :--- | :---: | :--- |
| **Target Harnesses** | **3** | Claude Code, Antigravity (`agy`), OpenCode |
| **Architecture Patterns** | **7 + 6** | 7 canonical patterns + 6 classic/legacy topologies |
| **Canvas Node Types** | **6** | Orchestrator, Subagent, Skill, Guardrail Hook, MCP, Memory Store |
| **Deterministic Verifiers** | **11** | Code (`pytest_pass`, `command_exit_code`, git diff), files, BA/INVEST/Mermaid, `memory_updated` |
| **FastMCP Server Tools** | **20** | Discovery (4), Authoring/Import (6), MCP Scope (3), Memory (2), Deploy/Benchmark (3), Eval/Advisor (2) |
| **Built-In MCP Presets** | **11** | 8 general/dev presets + `memory-kg`, `memory-sqlite`, `memory-mem0` |
| **Git-Tracked Blueprints** | **18** | Includes `memory-augmented-sdlc.yaml` (+ 3 local/studio templates on disk) |
| **Benchmark Tasks** | **9** | Code, security, TDD, financial, consulting, and no-code BA tasks across 8 sample repos |
| **Automated Test Suite** | **113** | Passing `pytest` integration & unit tests across compilers, memory, importer, evaluator, API & MCP |

---

## Quick Start

```bash
git clone https://github.com/gnikoloudis/harnessforge.git
cd harnessforge
```

**Backend (Windows PowerShell):**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
harnessforge serve
```

**Backend (macOS / Linux):**
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
harnessforge serve
```

**Frontend (second terminal, all platforms):**
```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** (or double-click `start_studio.bat` on Windows), select **`SDLC`** (`planner-coder-verifier`) or **`Memory-Augmented SDLC`** (`memory-augmented-sdlc`), and run your first **Simulated Sandbox Benchmark** without needing any external CLI or API key.

---

## Documentation & Links

- **[README](README.md)** — Architecture overview, quick start, and complete reference catalogs
- **[Non-Technical User Manual](docs/NON_TECHNICAL_USER_MANUAL.md)** — Plain-English guide for BAs, PMs, and consultants
- **[Full Technical User Guide](docs/USER_GUIDE.md)** — Deep-dive YAML, CLI, API, and FastMCP manual
- **[Changelog](CHANGELOG.md)** — Full `v1.0.0` change log
- **[MIT License](LICENSE)** — Open-source license
