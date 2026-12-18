# HarnessForge User Guide — From Zero to Benchmarking Agent Architectures

> **New to HarnessForge?** This guide is written for a first-time user with zero prior familiarity. Follow **Part 1** to launch the studio in under 2 minutes, then follow **Part 2** for a hands-on walkthrough of your first architecture design, deployment, evaluation, and AI-assisted upgrade.

---

## What Is HarnessForge? (In Plain English)

Modern AI coding tools—called **Coding Harnesses** (such as **Claude Code**, **Antigravity**, and **OpenCode**)—allow you to define custom **Subagents** (e.g., a Planner, a Coder, a QA Verifier), **Skills/Commands**, and **Hooks** (rules that block bad actions).

However, building these multi-agent setups by hand is hard because:
1. Every harness uses different folders, file formats, and configuration files.
2. You have no visual way to wire how agents hand off work to one another.
3. You have no way to scientifically test if Architecture A (e.g., a 3-agent *Planner → Coder ↔ Verifier* loop) is actually better, faster, or cheaper than Architecture B (e.g., a single *Solo Agent*).

**HarnessForge solves all three problems:**
1. **Design Visually or in YAML**: Draw your agent team on an interactive canvas (or edit a clean `.yaml` file).
2. **Compile to Any Harness**: Automatically translates your design into native files for **Claude Code**, **Antigravity**, and **OpenCode**, plus injects a runtime guardrail script (`.harness-eval/hook_runner.py`) that enforces your workflow rules.
3. **Execute & Benchmark in Safe Sandboxes**: Runs coding tasks inside isolated Git copies so your real files are never harmed, then grades the architecture across **4 evaluation layers** and suggests a **v2 upgrade diff**.

---

## Part 1: Step-by-Step Installation & Startup Guide

### Step 1.1: Check What Is Already Installed
Everything required to run HarnessForge is already installed in your project folder (`d:\Python_Projects\Harness Evaluation Tool`):
- **Backend Python Virtual Environment**: Located at `backend\.venv`
- **Frontend Node Packages**: Located at `frontend\node_modules`
- **Starter Blueprints & Sample Tasks**: Located in `blueprints\` and `tasks\`

> **Do I need Claude Code, Antigravity, or OpenCode installed first?**
> **No!** HarnessForge includes a built-in **Simulated Sandbox Benchmark Mode** that runs your architecture inside real Git sandboxes and runs real `pytest` verifiers even if you have not installed or logged into an external harness CLI yet. When you *do* have `claude`, `agy`, or `opencode` installed on your computer, HarnessForge automatically detects them for **Headless** and **Interactive** modes.

---

### Step 1.2: How to Launch HarnessForge (Two Ways)

#### Option A: One-Click Launcher (Easiest)
Double-click `start_studio.bat` in Windows Explorer, or run it from PowerShell:
```powershell
cd "d:\Python_Projects\Harness Evaluation Tool"
.\start_studio.bat
```
This automatically opens the Backend API Server (`http://127.0.0.1:8765`), starts the Web Studio (`http://localhost:5173`), and opens your browser.

---

#### Option B: Manual Two-Terminal Startup (Recommended for Developers)

**Terminal 1 — Start the Backend Server:**
1. Open PowerShell.
2. Copy and paste these two lines:
   ```powershell
   cd "d:\Python_Projects\Harness Evaluation Tool\backend"
   .\.venv\Scripts\harnessforge.exe serve
   ```
3. You will see:
   `Starting HarnessForge API Server on http://127.0.0.1:8765`
   *(Leave this terminal window open!)*

**Terminal 2 — Start the Visual Web Studio:**
1. Open a **second** PowerShell window.
2. Copy and paste these two lines:
   ```powershell
   cd "d:\Python_Projects\Harness Evaluation Tool\frontend"
   npm run dev
   ```
3. Open your web browser and go to:
   **http://localhost:5173**

---

### Step 1.3: First-Time Installation on a Brand New Computer
If you ever move this folder to another machine and need to install dependencies from scratch:
```powershell
# 1. Setup Backend Python Environment
cd "d:\Python_Projects\Harness Evaluation Tool\backend"
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[dev]"

# 2. Setup Frontend Node Environment
cd "d:\Python_Projects\Harness Evaluation Tool\frontend"
npm install
```

---

## Part 2: Your First 5 Minutes (Hands-On Tutorial)

Follow these 6 simple steps in the Web Studio (`http://localhost:5173`) to complete a full design-to-evaluation cycle:

### Step 1: Explore an Architecture in Tab 1 (`1. Architecture Studio`)
1. Look at the **left sidebar** under **Architecture Blueprints**. You will see all **23 pre-built blueprints** from `blueprints/`—including:
   - **Solo Generalist Agent (Baseline)** (`solo-generalist`): 1 root agent doing everything alone.
   - **Planner -> Coder <-> Verifier (Actor-Critic Loop)** (`planner-coder-verifier`): 1 root orchestrator coordinating 3 specialized subagents.
   - **Memory-Augmented SDLC (React+Python)** (`memory-augmented-sdlc-react-python`): 3 specialized subagents with shared + private memory stores, self-contained single-box Knowledge Graph (`memory-kg` inline in `kg_memory`) + promote memory flow + `code-graph` + embedded `playwright` MCPs, and `/recall` + `/remember` skills.
   - **Obsidian Knowledge & Research Team** (`obsidian-knowledge-team`) & **Obsidian Memory SDLC** (`obsidian-memory-sdlc`): Knowledge and engineering teams wired to a self-contained single-box `obsidian_vault` MCP store (`memory-obsidian-vault`, full-vault reads + `mcp_write_scope` subfolder protection) plus a `session_notes -> obsidian_vault` promote flow.
   - **Parallel Specialist Swarm** (`parallel-specialist-swarm`): A triage coordinator fanning out to backend, security, and test specialists.
2. Click on **Planner -> Coder <-> Verifier**.
3. On the **center canvas**, click any node card (for example, click **Architecture Planner (`planner`)** or **Implementation Engineer (`coder`)**).
4. Look at the **right-hand Studio Rail (`60px` outer-right vertical icon rail)** grouped into **`Inspect`** (`Inspect`), **`Configure`** (`Roles`, `Memory`, `Cmds`, `Models`), and **`Output`** (`YAML`, `Compile`). The collapsible, drag-resizable pane (`360–780px`, default `460px`, persisted across reloads; double-click the left-edge separator to reset) opens to **`Node Inspector`**, where you can view and edit that agent's Name, Role, Model Tier, `Allow Write/Edit` checkbox, `Allow Bash/Shell` checkbox, **Memory Access**, **Assigned Slash Commands**, and System Prompt (or click **`Cmds`** on the right rail to customize built-in `/verify-setup` & `/evaluate-project` commands and author custom slash commands).

### Step 2: Preview the Compiled Harness Files
1. On the **outer-right vertical icon rail** of Tab 1, click **`Compile`** (`Compiled & Deploy`) and make sure the **`Preview Files`** sub-tab is active.
2. Click between **`Claude Code`**, **`Antigravity (AGY)`**, **`OpenCode v1`** (`opencode`), and **`OpenCode v2`** (`opencode_v2`). When **`Antigravity (AGY)`** is selected, notice the **`Skip global Antigravity MCP duplicates (reuse ~/.gemini/config)`** checkbox (checked by default) that omits servers already configured in `~/.gemini/config` from `.agents/plugins/<id>/mcp_config.json` while keeping full MCP docs and frontmatter intact. Any compilation warnings—such as `check_antigravity_mcp_tool_name_limits()` alerting when an emitted Antigravity plugin MCP server approaches/exceeds the 64-character `mcp_<plugin>_<server>_<tool>` limit or places `timeout` inside `env`—appear in the compilation notes list.
3. Click the file pills (`CLAUDE.md`, `.claude/agents/planner.md`, `.claude/settings.local.json`, `.harness-eval/hook_runner.py`, `.agents/plugins/<id>/...`, `opencode.json`, `.opencode/agent(s)/*.md`, `.opencode/skills/*`, etc.) to inspect native files—or preview decoded binary skill images/assets cleanly inside the built-in asset viewer.

### Step 3: Run Your First Benchmark
1. Look at the **top-right corner** of the top navigation bar.
2. Select **`Target: Claude Code`** (or Antigravity / OpenCode) and click the green **`Deploy & Evaluate`** button.
3. HarnessForge automatically switches to **Tab 3 (`3. Execute & Trace`)**, creates a fresh isolated Git sandbox in `.harness-workspaces/run-xxxxxxxx`, deploys the compiled architecture files, runs the task (`Fix Token Expiration Off-by-One & Scope Validation Bug`), and streams every telemetry event live (`SessionStart` → `SubagentStart` → `PreToolUse` → `PostToolUse` → `SubagentStop` → `SessionStop`).

### Step 4: Inspect the 4-Layer Evaluation Scorecard
1. Once the run status says **`COMPLETED`**, click the blue **`View Full Evaluation`** button (or click **Tab 4: `4. Evaluation Scorecard`**).
2. You will see:
   - **Overall Composite Score** (e.g., `96.2 / 100`)
   - **Layer 1: Deterministic Tests** (`100.0%` — `pytest -v` output and Git diff checks)
   - **Layer 2: Topology Adherence** (`100.0%` — confirming the root agent called `planner` → `coder` → `verifier` in the required order)
   - **Per-Node Architecture Breakdown**: Horizontal bars showing exactly how many tokens, dollars, and milliseconds were spent by `root_orchestrator` vs `planner` vs `coder` vs `verifier`.
   - **Captured Sandbox Git Diff**: The exact code lines changed in `token_validator.py`.

### Step 5: Run a Second Architecture & Compare Side-by-Side (A/B Test)
1. In **Tab 3 (`3. Execute & Trace`)**, in the left launchpad box, change **Architecture Blueprint** to **`Solo Generalist Agent (Baseline)`** and click **`Start Execution Run`**.
2. Once it finishes, click **Tab 5 (`5. A/B Matrix`)**.
3. Check the boxes for both runs and click **`Recompute A/B Matrix`**.
4. You now have a side-by-side table comparing the **Solo Agent** against the **Planner-Coder-Verifier** architecture across composite score, token usage, cost, duration, and orchestration quality!

### Step 6: Let the AI Architecture Advisor Upgrade the Solo Agent
1. In **Tab 3**, click your **Solo Generalist Agent** run in the Execution History list to make it the active run.
2. Click **Tab 6 (`6. AI Advisor (v2 Diff)`)**.
3. The Advisor diagnoses that the Solo Agent lacks an independent QA Verifier subagent and automatically generates a **Unified YAML Diff (`v1.0.0 → v1.1.0`)** adding a `verifier` subagent and a topology edge.
4. Click **`Save as New v2 Blueprint`** (or **`Apply Patch`**) — your upgraded architecture immediately opens on the visual canvas in Tab 1!

---

## Part 3: Deep-Dive Reference for Every Tab

### Tab 1: Architecture Studio (Visual Canvas & Inspector)
- **In-App Interactive User Guide (`? Guide` / `?` Shortcut)**:
  - Click **`? Guide`** in the top-right header (or press **`?`** outside any text input; **`Esc`** closes) to open the searchable 8-chapter User Guide drawer with **Practical** vs. **Technical** mode toggle, **6-Step Pipeline** launcher, A–Z Glossary, and contextual **`?`** triggers across every tab.
- **7 Canonical Architecture Patterns & Pattern Gallery (`+ New`)**:
  - Click **`+ New`** in the left Blueprints sidebar (or launch from the User Guide's *"Which Architecture Should I Pick?"* helper) to scaffold any of the 7 canonical patterns: `orchestrator-workers`, `gated-verification`, `planner-worker`, `artifact-only-pipeline`, `swarm-p2p`, `debate-consensus`, and `neuro-symbolic`, each with tunable `pattern_config` parameters.
- **Import Architecture from Directory (`Import Folder`)**:
  - Click **`Import Folder`** in the left Blueprints sidebar header to reverse-compile an existing **Antigravity** (`.agents/plugins/*`, `GEMINI.md`), **Claude Code** (`CLAUDE.md`, `.claude/`, `.mcp.json`), **OpenCode v1** (`.opencode/{agent,command,plugin}`, `opencode.json["agent"]`), **OpenCode v2** (`.opencode/{agents,commands,plugins}`, `opencode.json["agents","permissions","mcp.servers"]`), or **Generic** (`AGENTS.md` / `mcp.json`) folder into a studio blueprint.
  - Step 1 lets you pick the directory path, harness auto-detect or explicit override (`auto`, `antigravity`, `claude_code`, `opencode`, `opencode_v2`, `generic`), **Redact MCP Secrets** (`${ENV_VAR}` placeholders), and **Link Skill Bundle Folders** (`source_dir` for multi-file skills—note that embedded `SkillSpec.files` are preserved inside the blueprint even when `link_skill_source_dirs` is disabled); Step 2 lets you switch between detected harnesses/plugins, inspect lossless `.harness-eval/topology_config.json` vs. heuristic pattern rationale, edit the Name/Slug ID (or toggle **Overwrite**), and click **`Import & Open on Canvas`**.
  - **Command, Permission & MCP Round-Trip Fidelity**: Restores `commands` losslessly when `.harness-eval/topology_config.json` is present—and in markdown-only heuristic fallback reconstructs Antigravity `# Command: /<slug>` skills, Section 5b / `## Assigned Commands` scoping, `bypass_stop_gates`, custom commands, OpenCode `allow_write=False` memory-scoped exceptions, read-only MCP tool allowlists, deduplicated `allowed_commands`, and disabled or sparsely customized built-in overrides (`/verify-setup`, `/evaluate-project`) while cleanly omitting unmodified shipped built-ins.
- **Adding Nodes & Importing Multi-File Skill Bundles**:
  - Click **`Subagent`** or **`+ Agent + MCP`** in the left sidebar to spawn a new specialist subagent on the canvas, or click **`Import Skill`** next to **`+ Skill`** to upload an entire local skill folder (containing `SKILL.md` plus `references/`, `scripts/`, `assets/`, `resources/` via `POST /api/blueprints/parse-skill-upload`) directly onto the canvas.
  - Inside any Skill card's **`Inspect`** panel (**`SkillBundleEditor`**), import via browser folder picker (`webkitdirectory`) or local **`Import & Embed`** (`inspect_skill_directory`, optionally checking **Keep linked to disk**), manage UTF-8 text or base64 binary assets (`1 MB` per file, `5 MB` bundle total, `100` files max), click **`+ Create`** in the missing-references banner to stub referenced `references/` / `scripts/` / `assets/` / `resources/` paths, insert links into `SKILL.md`, or preview images inline. Compiled deployments sanitize traversal/symlinks via `_resolve_safe_workspace_output_path()`, write decoded binary assets cleanly, mark scripts `0o755` on POSIX, and sweep stale skill folders across all 4 targets.
  - Click **`Guardrail`** to add a `PreToolUse`, `PostToolUse`, `SubagentStop`, `Stop`, or `UserPromptSubmit` guardrail rule, **`Independent MCP`** / **`Import Independent MCP JSON`** for shared external tool nodes, or **`+ Memory Store`** to add a Rose-colored shared **Memory Store** node to the canvas.
- **Wiring Handoff Edges (8 Semantic Edge Types)**:
  - Hover over the bottom handle (dot) of any node on the canvas, click and drag a line to the top handle of another node.
  - This creates a directed rule in **Workflow Handoff Edges** supporting 8 edge types (`handoff`, `return`, `loopback`, `peer`, `gate_pass`, `gate_escalate`, `artifact`, `tool_signal`), explicit `1..N` ordering, `Required` vs. `Conditional` toggles, and `max_loops` caps.
- **Roles Manager (`Roles` Right-Rail Button & `role_id`)**:
  - Click **`Roles`** on the right icon rail (`RolesManagerPanel`) to define reusable `RoleSpec` templates once (compiled into `## Role Definition` inside subagent prompts) with default model tiers, tools, and permissions, then link subagents via `role_id`.
  - If a subagent references a missing `role_id`, the amber **Unresolved role_id** banner offers one-click **`Create Role`** or **`Unlink`**.
- **Memory Manager, Unified Single-Box MCPs & Memory-to-Memory Flows (`Memory` Right-Rail Button & `AgentMemoryConfigPanel`)**:
  - Click **`Memory`** on the right icon rail to manage shared `memory_stores` (with **5 one-click self-contained templates**: *Project Knowledge*, *Episodic Lessons*, *Session Scratchpad*, *Knowledge Graph MCP*, and *Obsidian Vault MCP*) using a unified **Storage / Memory Type** selector that embeds `mcp_server` inline directly inside the Rose store box (`memory-obsidian-vault`, `memory-obsidian-rest`, `memory-kg`, `memory-sqlite`, `memory-mem0`, or custom MCP — no separate Purple `Independent MCP` card required), alongside optional `mcp_write_scope` (allowing full-vault reads while fail-closed blocking writes outside that subfolder). For shared file-backed stores, configure **Startup Context Preload** (`preload_in_context`: **Auto**, **Never preload**, or **Always preload**): **Auto** preloads compact (`<= 64 KiB`) persistent non-`working` Markdown stores into `opencode.json["instructions"]` and `CLAUDE.md` `@` imports while keeping `json`, `working`, `session`, `> 64 KiB` seeds, and agent-private `private_memory` stores on-demand via `/recall` or `read` (preventing startup context overflow while preserving disk seeds, permissions, and Section 6c docs). Selecting **Always preload** on JSON or `> 64 KiB` files surfaces an amber context-overflow warning banner; for querying large multi-document JSON corpora, prefer **`memory-sqlite` MCP** (or keep a small Markdown index store alongside regular workspace files).
  - Connect **Memory → Memory Flows** (`blueprint.memory_flows`) by dragging from one Rose Memory Store handle to another on the canvas (or via **Memory Flows** in the Memory tab / Inspector) to define `promote`, `summarize`, `sync`, or `archive` rules with triggers (`on_stop_or_compact`, `on_stop`, `on_compact`, `on_demand`), optional `executor_agent_id`, and strict `require_target_write_on_stop` Stop gating; click any flow arrow on the canvas to open its Memory Flow Editor in the right panel (`Delete`/`Backspace` removes it).
  - Inside any agent's **`Inspect`** panel (`AgentMemoryConfigPanel`), bind shared stores with least-privilege **`read` (`R`)** or **`read_write` (`RW`)** access, add agent-private `private_memory` stores, set `native_memory_scope`, and toggle auto-generated `/recall` + `/remember` skills and `PreCompact` / `Stop` flush checkpoints. Toggling `read` ↔ `read_write` automatically reconciles stale binding guidance wording, and **Memory Manager** surfaces an amber contradiction banner with a 1-click **`Fix Wording`** button if shared `read_write` grants ever clash with read-only role/prompt wording (preserving legitimate write hygiene rules like `"Never write secrets"`).
- **Slash Commands (`Cmds` Right-Rail Button, Agent Inspector & Canvas Badges)**:
  - Click **`Cmds`** on the right icon rail (`CommandsManagerPanel`) to manage both **Built-In Commands** (the 2 universal shipped commands: `/verify-setup` and `/evaluate-project`, enabled with `Bypass Stop Workflow Gates` on by default) and blueprint **Custom Commands** (`blueprint.commands[]`, such as `/generate-tba-pack` in TBA presets). Note that **`/verify-setup`** explicitly separates **Configuration Integrity** (configs, permissions, hooks, and flagging any orphan root `mcp.json` on OpenCode since `opencode.json` is authoritative) from **Workspace Environment Preconditions** (`git rev-parse --is-inside-work-tree` and `pytest --collect-only`, reporting exit code `5` "no tests collected" as `WARN`).
  - Customize built-in commands with sparse overrides (description, prompt, **Primary Target** `agent`, **Assigned Agents** multi-select, **Enabled in Compilation**, and **Bypass Stop Workflow Gates**), clone a built-in into a custom command, or restore shipped defaults (`blueprint_to_yaml` compacts unchanged defaults out of YAML cleanly).
  - Use clickable `{{var}}` chips (`{{architecture_name}}`, `{{architecture_id}}`, `{{orchestrator}}`, `{{subagents}}`, `{{skills}}`, `{{commands}}`, `{{config_file}}`, `{{plugin_prefix}}`, `{{plugin_manifest_note}}`, `{{harness}}`) plus pass-through `$ARGUMENTS` (rendered in a single pass leaving `${ENV}` and JSON braces untouched) and inspect the collapsible **Live Compiled Preview** across Claude Code (`.claude/commands/<slug>.md`), **OpenCode v1** (`.opencode/command/<slug>.md`), **OpenCode v2** (`.opencode/commands/<slug>.md`), and Antigravity (`.agents/plugins/<id>/skills/<slug>/SKILL.md` with `# Command: /<slug>`). Explicit commands override colliding skill slugs cleanly via `upsert_compiled_file`, emit Section 5b + `## Assigned Commands`, and populate `commands` & `bypass_stop_gate_commands` in `.harness-eval/topology_config.json` for boundary-safe Stop-gate bypass in `.harness-eval/hook_runner.py`.
  - Toggle command participation per agent under **Assigned Slash Commands** (`AgentCommandsConfigPanel`) inside the Node Inspector, and view Amber `/<slug>` badges directly on Orchestrator and Subagent canvas cards.
- **MCP Scopes: Embedded (`embedded_mcp_servers`) vs. Independent (`mcp_servers`)**:
  - Attach **Embedded MCPs** privately inside an individual agent's Inspector (`embedded_mcp_servers`, auto-namespaced if identical raw IDs appear on multiple agents), wire **Independent MCPs** as shared purple canvas nodes (`mcp_servers`), or embed an inline `mcp_server` inside a Rose `MemoryStoreSpec` (**Memory → Custom MCP Memory Server**).
  - Paste standard `{"mcpServers": {...}}` configs via the JSON Importer (with automatic `"/path/to/directory"` → `"${WORKSPACE}"` replacement and preservation of optional top-level `"timeout"` in integer milliseconds, e.g. `240000`, via `mcpJson.ts`) and promote or move/clone MCPs between Embedded and Independent scopes in one click. On OpenCode v1/v2, stdio MCP servers whose `cwd` points to the workspace root omit redundant shell `cd` wrappers automatically (`_is_workspace_root_cwd()`).
- **Permission Guardrails (`Read-Only` vs `Write: ON`) & Least-Privilege Scoping**:
  - For a multi-agent setup, uncheck **`Allow Direct File Write`** on the `Root Orchestrator` and on your `Planner` / `Verifier` subagents, leaving it checked **only** on your `Coder` subagent.
  - **OpenCode v1 & v2 Enforcement**: When a read-only agent holds declared `read_write` file memory stores (e.g., `session_notes` or a private scratchpad), OpenCode denies wildcard `*` writes/edits while granting scoped `write`/`edit` access solely to those authorized `writable_memory_paths` (and explicitly denies `readonly_memory_paths` on writable agents). Agents bound solely to `read` MCP memory stores (`memory-kg` or custom MCPs) receive narrowed read-only MCP tool permissions; shell allowlists emit exact `cmd` + `cmd *` rules with chaining/subshell metacharacter denies (`SHELL_CHAIN_METACHAR_RE`); and top-level `external_directory` defaults to `"ask"`.
- **`YAML` Right-Rail Button (2-Way Blueprint Sync)**:
  - Every drag, prompt edit, or permission toggle on the visual canvas automatically updates the YAML specification.
  - Click **`YAML`** on the right icon rail to type or paste YAML directly into the editor and click **`Apply & Save YAML`** to update the visual canvas.
- **`Compile` Panel (`Preview Files` & `Deploy & Evaluate` Sub-Tabs)**:
  - Click **`Compile`** on the outer-right icon rail, then switch between **`Preview Files`** (inspect generated native files for **Claude Code**, **Antigravity (AGY)**, or **OpenCode**, headless invocation commands, and Antigravity's **`Skip global Antigravity MCP duplicates (reuse ~/.gemini/config)`** checkbox) and **`Deploy & Evaluate`** (**`1. Deploy & Link Docs`** & **`2. Evaluate Project`**).
  - **Field 0 — Architecture Blueprint to Deploy**: The active multi-agent blueprint being compiled and exported.
  - **Field 1 — Target Project Workspace Folder**: Any folder on your computer (e.g., `D:\Projects\my-app`) where HarnessForge writes the native agents, skills, commands, and hooks.
  - **Field 2 — External Reference Documentation Folder (Optional)**: A separate folder containing customer requirements, workshops, or specs that your agents need read access to without copying them into the code repo.
  - **`Preserve existing memory` (`preserve_existing_memory`) Checkbox & Deployment Receipt**:
    - Checked by default (`true`) so persistent file-backed memory stores keep accumulated project learnings across re-deployments (while session-only memory files are always refreshed).
    - Uncheck it (shows an amber reset warning) to safely purge `.harness-eval/memory/` and configured workspace file memory stores before re-seeding fresh defaults; external MCP memory backends (such as `memory-kg` or Obsidian vaults) are never wiped.
    - After clicking **`1. Deploy & Link Docs`** (or AI Advisor's **Apply Patch & Re-Deploy to Project**), the **Deployment Receipt** reports **`Memory Mode`**, **`Preserved Memory Files`**, and **`Purged Memory Files`**.
  - **Field 3 — Evaluation Benchmark Task *(Verifiers used when clicking "2. Evaluate Project")***:
    - **What it is**: The **grading checklist / automated verifier suite** that HarnessForge runs against your Target Project Workspace Folder when you click **`2. Evaluate Project`**.
    - **Why choosing the right option matters**: Every option in this dropdown defines its own **Layer 1 Deterministic Verifiers** (which account for **45%** of your total Composite Score). Always match the selected option to the work your agents actually performed in that folder.

    #### Detailed Guide to All 9 Built-In Benchmark Task Options

    1. **`FocusFlow To-Do Application — Full TBA Delivery Pack (From 5 Workshops & Customer Intake) (4 verifiers)`** (`tba-focusflow-todo-app`)
       - **Best for**: Evaluating a **Technical Business Analyst (TBA)** architecture on the FocusFlow To-Do App documentation (`test_application_docs/` or your own copy of `Documentation/`).
       - **Python required in target folder?**: **No** (100% no-code document verifiers).
       - **Exact Verifiers Executed**:
         - `user_story_invest_check` *(weight `2.5`, required)* — Audits `EPICS_AND_USER_STORIES.md` for `>= 2` Connextra stories (`As a... I want... So that...`), 3 Cs Card (`EPIC-xx` & `US-xxx`), Conversation (Dev rules), Confirmation (`>= 2` BDD `Given/When/Then` scenarios & `TC-xxx` IDs), Bill Wake's INVEST checklist, and DoR/DoD.
         - `markdown_sections_present` *(weight `1.5`, required)* — Confirms all 8 sections (`Epics`, `User Stories`, `Conversation`, `Confirmation`, `INVEST`, `Definition of Ready`, `Definition of Done`, `Traceability Matrix`) exist in `EPICS_AND_USER_STORIES.md`.
         - `mermaid_diagram_valid` *(weight `1.5`, required)* — Confirms `WORKFLOWS_AND_DELIVERY_DOCS.md` contains valid fenced ```` ```mermaid ```` diagrams (`flowchart`, `sequenceDiagram`, `stateDiagram-v2`).
         - `file_contains_regex` *(weight `1.5`, required)* — Confirms FocusFlow workshop domain rules (`120`, `BLOCKED`, `30`) are covered in `EPICS_AND_USER_STORIES.md`.

    2. **`Technical BA Delivery Pack: FinTech Card Chargeback & Dispute Resolution Portal (4 verifiers)`** (`tba-chargeback-dispute-system`)
       - **Best for**: Evaluating a **Technical Business Analyst (TBA)** architecture on the built-in FinTech Chargeback sample repo (`tasks/sample_repos/tba_stakeholder_intake`).
       - **Python required in target folder?**: **Yes** (runs `pytest -v` on `test_ba_deliverables.py` in addition to the 3 no-code BA verifiers).
       - **Exact Verifiers Executed**:
         - `user_story_invest_check` *(weight `2.5`, required)* — Audits `EPICS_AND_USER_STORIES.md` for Connextra, 3 Cs, BDD, INVEST, and DoR/DoD.
         - `markdown_sections_present` *(weight `1.5`, required)* — Checks the 8 required BA & Traceability Matrix sections.
         - `mermaid_diagram_valid` *(weight `1.5`, required)* — Validates Mermaid process/sequence/state diagrams in `WORKFLOWS_AND_DELIVERY_DOCS.md`.
         - `pytest_pass` *(weight `1.5`, required)* — Runs `pytest -v` to check Chargeback-specific regulatory thresholds (60-day window, \$25 auto-refund, \$500 approval, 10MB evidence limit).

    3. **`B2B SaaS Growth & Margin Turnaround Strategy Case (AcmeCloud) (3 verifiers)`** (`consulting-saas-turnaround`)
       - **Best for**: Evaluating a **Business Consulting** architecture (`business-consulting-firm`) analyzing `client_metrics.json` and authoring `EXECUTIVE_MEMO.md`.
       - **Python required in target folder?**: **Yes** (runs `pytest -v` on `test_consulting_memo.py`).
       - **Exact Verifiers Executed**:
         - `file_exists` *(weight `1.0`, required)* — Confirms `EXECUTIVE_MEMO.md` was created.
         - `pytest_pass` *(weight `2.0`, required)* — Runs quantitative fact-check & MECE structure tests (`pytest -v`).
         - `file_contains_regex` *(weight `1.0`, required)* — Confirms key unit economics (`38%` SMB churn / `118%` Enterprise NDR) are cited.

    4. **`Fix Token Expiration Off-by-One & Scope Validation Bug (3 verifiers)`** (`bugfix-auth-token`)
       - **Best for**: Quick **Python Bugfix** benchmark on `tasks/sample_repos/auth_service` (`token_validator.py`).
       - **Python required in target folder?**: **Yes** (`pytest -v`).
       - **Exact Verifiers Executed**:
         - `pytest_pass` *(weight `2.0`, required)* — Runs `pytest -v` on `test_token_validator.py`.
         - `git_diff_contains` *(weight `1.0`, required)* — Confirms `token_validator.py` was modified in `git diff`.
         - `git_diff_max_lines` *(weight `0.5`, optional)* — Checks that the fix stays within `60` changed lines.

    5. **`Implement Sliding Window Rate Limiter with Burst Allowance (2 verifiers)`** (`feature-rate-limiter`)
       - **Best for**: Medium **Python Feature Implementation** benchmark on `tasks/sample_repos/rate_limiter` (`limiter.py`).
       - **Python required in target folder?**: **Yes** (`pytest -v`).
       - **Exact Verifiers Executed**:
         - `pytest_pass` *(weight `2.0`, required)* — Runs `pytest -v` on `test_limiter.py`.
         - `file_not_contains_regex` *(weight `1.0`, required)* — Confirms no `NotImplementedError` placeholders remain in `limiter.py`.

    6. **`Refactor Order Pricing Engine & Fix Tiered Discount Rounding (2 verifiers)`** (`refactor-order-pricing`)
       - **Best for**: Hard **Python Refactoring** benchmark on `tasks/sample_repos/order_pricing` (`pricing.py`).
       - **Python required in target folder?**: **Yes** (`pytest -v`).
       - **Exact Verifiers Executed**:
         - `pytest_pass` *(weight `2.0`, required)* — Runs `pytest -v` on `test_pricing.py`.
         - `file_exists` *(weight `0.5`, required)* — Confirms `pricing.py` exists and was preserved.

    7. **`Security AST Vulnerability Triage & Patch Benchmark (3 verifiers)`** (`security-ast-bugfix-triage`)
       - **Best for**: Evaluating a security team using `code-graph` MCP on `tasks/sample_repos/vulnerable_auth_api` (`auth.py`).
       - **Python required in target folder?**: **Yes** (`pytest -v test_auth.py`).
       - **Exact Verifiers Executed**:
         - `file_contains_regex` *(weight `2.0`, required)* — Confirms `compare_digest` is used in `auth.py`.
         - `file_contains_regex` *(weight `2.0`, required)* — Confirms redirect validation (`startswith`) in `auth.py`.
         - `pytest_pass` *(weight `4.0`, required)* — Runs `pytest -v test_auth.py`.

    8. **`TDD User Story to Test Suite & Implementation Benchmark (3 verifiers)`** (`tdd-user-story-implementation`)
       - **Best for**: Evaluating test-first engineering teams (`tdd-user-story-developer`) on `tasks/sample_repos/tdd_calculator_service` (`USER_STORIES.md`).
       - **Python required in target folder?**: **Yes** (`pytest -v tests/test_service.py`).
       - **Exact Verifiers Executed**:
         - `file_exists` *(weight `2.0`, required)* — Confirms `tests/test_service.py` was authored.
         - `file_exists` *(weight `2.0`, required)* — Confirms `service.py` was implemented.
         - `pytest_pass` *(weight `4.0`, required)* — Runs `pytest -v tests/test_service.py`.

    9. **`Financial News Correlation & Anomaly Ingestion Benchmark (2 verifiers)`** (`financial-news-correlation-benchmark`)
       - **Best for**: Evaluating data/MCP analyst teams (`financial-market-news-analyst` with `sqlite` + `yahoofinance` MCPs) on `tasks/sample_repos/financial_analysis`.
       - **Python required in target folder?**: **No** (`file_exists` + `file_contains_regex`).
       - **Exact Verifiers Executed**:
         - `file_exists` *(weight `2.0`, required)* — Confirms `correlation_report.json` was generated.
         - `file_contains_regex` *(weight `2.0`, required)* — Confirms `"AAPL"` or `"NVDA"` metrics appear in `correlation_report.json`.

    10. **Evaluating Your Own Custom Code / React UI / Domain Project?**
        - None of the 9 built-in tasks above will match your custom filenames or test commands (e.g., `npm run build`, `npx tsc -b`, `npx vitest run`).
        - Instead, open **Tab 2 (`2. Benchmark Tasks`)**, duplicate any task YAML with a new `id` (e.g., `my-react-ui-app`), define your own verifiers (`command_exit_code`, `file_exists`, `file_contains_regex`, `memory_updated`, etc.), and click **`Save Task YAML`**. Your new task immediately appears in this dropdown!

    - **What happens step-by-step when you click `2. Evaluate Project`**:
      1. **Ingests Session Telemetry & Antigravity Transcripts**: Discovers `.harness-eval/state.json` and `.harness-eval/telemetry.jsonl` across both workspace root `.harness-eval/` and Antigravity plugin-nested `.agents/plugins/<id>/.harness-eval/` (deduplicating repeated events and scoping to the latest `root_conversation_id`), and overlays real `PLANNER_RESPONSE` token/cost usage when transcript paths are present.
      2. **Runs Layer 1 Deterministic Verifiers (45% of score)**: Executes every verifier defined in the selected **Evaluation Benchmark Task** directly inside your Target Project Workspace Folder. *(Note: No-code BA/Document verifiers do **not** require Python to be installed in your target workspace.)*
      3. **Computes Layer 2 & Layer 3 Scores (55% of score)**: Grades **Topology Adherence (20%)**, **Efficiency (15%)** (including **Blueprint Memory Telemetry**: `Memory Reads`, `Memory Writes`, `Blocked RO Writes`), and **Qualitative Judge Dimensions (20%)**, then opens **Tab 4 (`4. Evaluation Scorecard`)**.
      4. **Feeds Tab 5 & Tab 6**: Saves the evaluated run so you can compare harnesses side-by-side in **Tab 5 (`A/B Matrix`)** (e.g., Antigravity vs. OpenCode) and generate targeted `v2` blueprint fixes in **Tab 6 (`AI Advisor`)** for any verifier that failed.

### Tab 2: Benchmark Tasks & Verifiers
Use this tab to inspect, edit, or create the **Evaluation Benchmark Tasks** that appear in Field 3 (`Evaluation Benchmark Task`) and Tab 3:
- **Task Prompt**: The problem statement sent to the harness when running headless or simulated benchmarks.
- **Deterministic Outcome Verifiers (11 Types — Layer 1, 45% of Composite Score)**:
  - **Code & CLI Verifiers**:
    - `pytest_pass`: Runs `pytest -v` (or a specified pytest command) and checks `exit_code == 0`.
    - `command_exit_code`: Runs any custom shell command (e.g., `npm run build`, `npx tsc -b`, `npx vitest run`, `ruff check`, `mypy`) and checks `exit_code == 0`.
    - `git_diff_contains` / `git_diff_max_lines`: Confirms expected source files were modified and changes stay concise.
  - **No-Code Document & Business Analyst Verifiers**:
    - `user_story_invest_check`: Audits `EPICS_AND_USER_STORIES.md` for Connextra user stories (single- or multi-line), Ron Jeffries' 3 Cs (`EPIC-xx`/`US-xxx` Card, Developer Conversation, QA Confirmation with BDD `Given/When/Then` scenarios & `TC-xxx` IDs), Bill Wake's INVEST checklist, and DoR/DoD.
    - `markdown_sections_present`: Confirms all required headings/sections (e.g., `Epics`, `User Stories`, `Traceability Matrix`) exist in a target Markdown file.
    - `mermaid_diagram_valid`: Validates fenced ```` ```mermaid ```` blocks (`flowchart`, `sequenceDiagram`, `stateDiagram-v2`, `erDiagram`) in `WORKFLOWS_AND_DELIVERY_DOCS.md`.
    - `file_exists` / `file_contains_regex` / `file_not_contains_regex`: Confirms deliverables exist and contain required domain rules (or no `TODO` placeholders).
  - **Memory Verifier**:
    - `memory_updated` (`+ Memory Updated` one-click button): Validates that the target (or seeded/default) memory file exists, differs from its initial seed SHA-256 hash, and optionally matches regex `pattern`.
- **Weights & Required Flag**: Each verifier has a `weight` (controls its share of the 100% Layer 1 score) and `required: true/false` (if any `required` verifier fails, the run is flagged as incomplete and surfaced in **Tab 6: AI Advisor**).

### Tab 3: Execute & Trace (3 Execution Modes)
When launching a run from the left panel of Tab 3, you can choose between **3 Execution Modes**:
1. **`Simulated Sandbox Benchmark (Fast Topology Test)`**:
   - Creates a real isolated Git sandbox, deploys all compiled harness files, simulates the multi-agent handoff trajectory across your graph nodes, applies the task solution, and runs the real `pytest` verifiers.
   - Best for rapid topology testing and A/B comparisons without spending API credits.
2. **`Headless Automated Harness CLI`**:
   - Invokes your installed harness CLI headlessly (`claude -p "<prompt>" --output-format stream-json`, `opencode run "<prompt>" --format json`, or `agy -p "<TASK_PROMPT>" --output-format stream-json --dangerously-skip-permissions`).
   - Streams live tool calls, thinking steps, and token counts to the UI and auto-evaluates upon exit.
3. **`Interactive User Session`**:
   - Prepares the isolated Git worktree sandbox and deploys your compiled architecture.
   - Displays a copy-paste command:
     `cd "d:\Python_Projects\Harness Evaluation Tool\.harness-workspaces\run-xxxx" && claude` (or `opencode` / `agy .`).
   - While you chat and execute tasks interactively in your terminal/IDE, `.harness-eval/hook_runner.py` streams your subagent handoffs and tool calls live into the HarnessForge UI!
   - When you finish working, click **`Complete & Evaluate Interactive Session`** in the UI to grade your session.

### Tab 4: 4-Layer Evaluation Scorecard
Every completed run is graded on a 0–100 composite scale:
`Composite Score = 0.45 * Deterministic + 0.20 * Topology Adherence + 0.15 * Efficiency + 0.20 * Judge`
- **Layer 1 — Deterministic Score (45%)**: Weighted pass rate of all `pytest`, command, file, and git diff checks.
- **Layer 2 — Topology Adherence (20%) & Efficiency (15%)**:
  - Did the orchestrator invoke all `required: true` subagent edges in the right order?
  - Were there blocked hook violations, failed tool retries, or redundant file reads? (Byte-paginated `read_file` slices are tracked by `(agent_id, path, StartLine, EndLine, ByteOffset)` so sequential chunks do not count as redundant reads.)
  - Includes **Blueprint Memory Telemetry (Layer 2)** (`Memory Reads`, `Memory Writes`, `Blocked RO Writes`), runtime tracking of `written_memory_store_ids` with `PreCompact` / `Stop` memory-flow reminders or strict target-write Stop gates, and a **Per-Node Breakdown** showing exact tokens, cost, and time spent by each subagent (powered on Antigravity by discovery across root `.harness-eval/` + `.agents/plugins/<id>/.harness-eval/`, latest `root_conversation_id` scoping, and `PLANNER_RESPONSE` transcript usage accounting).
- **Layer 3 — LLM-as-a-Judge & Human Rating (20%)**:
  - Grades the run from 1.0–5.0 across **Task Correctness**, **Code Quality**, and **Orchestration Fidelity**.
  - Lets you save your own 1–5 star human rating and review notes.

### Tabs 5 & 6: A/B Matrix & AI Architecture Advisor
- **Tab 5 (`A/B Matrix`)**:
  - Select 2 or more runs to compare different architectures (*Solo* vs *Actor-Critic* vs *Swarm*) or different harnesses (*Claude Code* vs *Antigravity* vs *OpenCode*) on the exact same task.
  - Highlights the **WINNER** badge and auto-generates takeaways for **Top Performer**, **Most Cost-Efficient**, and **Lowest Latency**.
- **Tab 6 (`AI Advisor (v2 Diff)`)**:
  - Inspects your run's telemetry and verifier outputs for architectural weaknesses (e.g., missing QA verifier node, root agent direct-write risk, bloated turn budgets on read-only planners, or failed tests).
  - Shows a color-coded **Unified YAML Diff** and lets you apply the upgrade with one click.

---

## Part 4: How to Add Your Own Project & Custom Benchmark Task

Want to evaluate an agent architecture on **your own real codebase**?

1. Open **Tab 2 (`2. Benchmark Tasks`)**.
2. Select any existing task as a template, edit the YAML in the right editor, change its `id` (e.g. `my-custom-feature`), and click **`Save Task YAML`**:

```yaml
api_version: harnessforge/v1
kind: TaskSpec
id: my-custom-feature
name: "Add CSV Export Endpoint to My Project"
category: feature
difficulty: medium
description: "Tests whether the architecture plans, implements, and tests a CSV export utility."
prompt: |
  Add a `export_users_to_csv(users)` function in `exporter.py` and write unit tests in `test_exporter.py`.
  Run `pytest -v` to confirm all tests pass.
workspace_source: "D:/Path/To/Your/Local/Git/Repo"   # <-- Can be any local folder or Git repo!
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
  - id: exporter_created
    name: "exporter.py exists"
    type: file_exists
    target_path: "exporter.py"
    weight: 1.0
    required: true
    timeout_seconds: 10
```

> **Your original folder at `workspace_source` is never modified!**
> Whenever you start a run, HarnessForge creates an isolated Git worktree or fresh copy inside `.harness-workspaces/run-<id>` and runs the agent and tests inside that sandbox.

---

## Part 5: Command-Line Interface (`harnessforge` CLI) Reference

Everything you can do in the Web Studio can also be automated from PowerShell using `backend\.venv\Scripts\harnessforge.exe`:

| Goal | PowerShell Command |
| :--- | :--- |
| **List all blueprints & tasks** | `.\.venv\Scripts\harnessforge.exe list` |
| **Preview compiled files for Claude Code** | `.\.venv\Scripts\harnessforge.exe compile planner-coder-verifier --harness claude_code` |
| **Preview compiled files for Antigravity (skipping global MCP duplicates by default)** | `.\.venv\Scripts\harnessforge.exe compile planner-coder-verifier --harness antigravity` *(or pass `--include-global-mcp-duplicates` to include all MCPs)* |
| **Preview compiled files for OpenCode v1 / v2** | `.\.venv\Scripts\harnessforge.exe compile planner-coder-verifier --harness opencode_v2` *(or `--harness opencode` for OpenCode v1)* |
| **Deploy an architecture into a project folder** | `.\.venv\Scripts\harnessforge.exe compile planner-coder-verifier --harness claude_code --output "D:\MyProject"` *(preserves persistent memory by default via `--preserve-existing-memory`; pass `--no-preserve-existing-memory` to purge and re-seed)* |
| **Import / reverse-compile a directory into a blueprint** | `.\.venv\Scripts\harnessforge.exe import-dir "D:\MyProject" --harness auto --dry-run` *(or `--harness antigravity\|claude_code\|opencode\|opencode_v2\|generic`)* |
| **Run a benchmark & AI Advisor from terminal** | `.\.venv\Scripts\harnessforge.exe run planner-coder-verifier bugfix-auth-token --harness claude_code` |
| **Evaluate a deployed project directory** | `.\.venv\Scripts\harnessforge.exe evaluate-dir "D:\MyProject" --task tba-focusflow-todo-app` |
| **Start the FastMCP server** | `.\.venv\Scripts\harnessforge.exe mcp start [--transport stdio\|sse\|streamable-http] [--port 8766]` |
| **Start the standalone `TaskOutcomeMemory` MCP server** | `.\.venv\Scripts\harnessforge.exe mcp memory-start` *(or installed script `task-outcome-mcp`)* |
| **List built-in & host-detected MCP servers** | `.\.venv\Scripts\harnessforge.exe mcp list` |
| **Start the Backend API server** | `.\.venv\Scripts\harnessforge.exe serve --port 8765` |

---

## Part 6: Troubleshooting & FAQ

1. **"Failed to connect to backend" in the Web Studio**:
   - Make sure the Backend API terminal is running (`.\.venv\Scripts\harnessforge.exe serve`).
   - Check that `http://127.0.0.1:8765/api/health` opens in your browser and returns `{"status":"ok"}`.
2. **Custom Harness CLI Binary Locations**:
   - If `claude`, `opencode`, or `agy` is installed in a non-standard directory, set its path before starting the backend:
     ```powershell
     $env:CLAUDE_BINARY = "C:\path\to\claude.exe"
     $env:OPENCODE_BINARY = "C:\path\to\opencode.exe"
     $env:AGY_BINARY = "C:\path\to\agy.exe"
     .\.venv\Scripts\harnessforge.exe serve
     ```
3. **Resetting Run History**:
   - Delete `.harness-data\harnessforge.db` and `.harness-workspaces\` to clear previous runs while keeping all your `.yaml` blueprints and tasks intact.

---

## Part 7: Designing & Evaluating a Technical Business Analyst (TBA) System

> **Non-Coding / Specification Delivery Mode**: When you use HarnessForge for **Technical Business Analysis (TBA)** or **Business Consulting**, your agents produce **Epics, User Stories, Mermaid Process Workflows, Data Dictionaries, and Traceability Matrices** rather than application source code. Most importantly, the **User Story** is the formal interface contract between the **Development Team** and the **Testing (QA) Team** (following the Connextra, Ron Jeffries' 3 Cs, and Bill Wake's INVEST User Story standard).

### 7.1 Built-In Technical Business Analyst Architecture (`technical-business-analyst.yaml`)

HarnessForge includes a ready-to-run **Technical Business Analyst Practice** blueprint (`blueprints/technical-business-analyst.yaml`) with 4 specialized subagents, 2 BA skills, and a blueprint-defined custom slash command (`/generate-tba-pack` targeting `root_orchestrator`, complementing the 2 universal built-in commands `/verify-setup` and `/evaluate-project`):
1. **`root_orchestrator` (Lead Technical Business Analyst)**: Read-only coordinator (`allow_write: false`) that enforces the 4-stage BA delivery pipeline.
2. **`requirements_elicitor` (Requirements Discovery & Domain Analyst)**: Reads raw stakeholder transcripts (`stakeholder_interview_notes.md`) and extracts numbered Business Requirements (`BR-001`..), Personas, SLAs, and Non-Functional Requirements (`NFR-001`..).
3. **`workflow_architect` (Process & Workflow Architect)**: Authors `WORKFLOWS_AND_DELIVERY_DOCS.md` containing Mermaid Process Flowcharts (`flowchart TD`), Sequence Diagrams (`sequenceDiagram`), Lifecycle State Diagrams (`stateDiagram-v2`), and a Data Dictionary / API Contract.
4. **`user_story_author` (Agile Epics & User Story Author — Dev/QA Bridge)**: Authors `EPICS_AND_USER_STORIES.md` following the Wikipedia User Story standard.
5. **`ba_qa_gatekeeper` (BA Quality & Traceability Gatekeeper)**: Audits both deliverables against the 3 Cs, INVEST, and BDD testability rules before approving completion.

### 7.2 How User Stories Bridge the Development Team & Testing Team (Wikipedia Standard)

Every User Story generated by `user_story_author` (and verified by `user_story_invest_check`) enforces 4 mandatory sections:
1. **Part A — The Card (Connextra Template & Agile Metadata)**:
   - Canonical format: **`As a <role/persona>, I want <capability/goal>, so that <measurable business benefit>.`**
   - Metadata: Story ID (`US-101`), Parent Epic (`EPIC-01`), Source Requirement (`BR-001`), MoSCoW Priority, Story Points (Fibonacci), and Dependencies.
2. **Part B — The Conversation (Development Team Interface)**:
   - Gives **Developers** unambiguous implementation rules: exact field names, data types, boundary math (`<= 60 days`, `<= $25.00`, `> $500.00`, `<= 10 MB`), API status codes (`HTTP 422`), and state transitions.
3. **Part C — The Confirmation (Testing Team Interface / BDD Acceptance Criteria)**:
   - Gives **QA Engineers** directly executable test cases (`TC-101-01`, `TC-101-02`, `TC-101-03`) written in strict **Gherkin (`Given ... When ... Then ...`)** syntax covering Happy Path, Boundary/Threshold Conditions, and Negative Rejection Scenarios.
4. **Part D — Bill Wake's INVEST Checklist + DoR / DoD + RTM**:
   - Explicitly verifies **I**ndependent, **N**egotiable, **V**aluable, **E**stimable, **S**mall, **T**estable, plus **Definition of Ready (DoR)**, **Definition of Done (DoD)**, and a **Requirements Traceability Matrix (RTM)** mapping `BR-xxx` → `EPIC-xx` → `US-xxx` → `Dev Component` → `QA Test Case (TC-xxx)`.

### 7.3 Using No-Code BA & Document Verifiers (Zero Python Required!)

In **Tab 2 (`2. Benchmark Tasks`)**, under **Deterministic Outcome Verifiers**, you can click any of the 3 one-click buttons to grade non-coding Business Analysis and Consulting deliverables:

| One-Click Button / Verifier Type | Target File Example | What It Grades Automatically |
| :--- | :--- | :--- |
| **`+ Wikipedia User Story (3Cs + INVEST + BDD)`**<br>(`type: user_story_invest_check`) | `EPICS_AND_USER_STORIES.md` | Checks Connextra statements (`As a... I want... So that...`), **3 Cs** (`Card` Epic/Story IDs, `Conversation` Dev notes, `Confirmation` `Given/When/Then` BDD scenarios & `TC-xxx` QA test IDs), all 6 **INVEST** criteria, and **DoR/DoD**. |
| **`+ Required Markdown Sections`**<br>(`type: markdown_sections_present`) | `EPICS_AND_USER_STORIES.md` | Verifies that every comma-separated heading in `pattern` (e.g. `Epics,User Stories,Conversation,Confirmation,INVEST,Traceability Matrix`) is present. |
| **`+ Mermaid Workflow Validator`**<br>(`type: mermaid_diagram_valid`) | `WORKFLOWS_AND_DELIVERY_DOCS.md` | Verifies that the document contains valid ` ```mermaid ` workflow diagrams (`flowchart`, `sequenceDiagram`, `stateDiagram-v2`). |

### 7.4 Deploying Your Technical Business Analyst Team to OpenCode

```powershell
cd "d:\Python_Projects\Harness Evaluation Tool\backend"

# 1. Benchmark the TBA architecture on the Chargeback & Dispute Portal Stakeholder Intake task
.\.venv\Scripts\harnessforge.exe run technical-business-analyst tba-chargeback-dispute-system --harness opencode

# 2. Export the compiled OpenCode TBA system into any real project directory
.\.venv\Scripts\harnessforge.exe compile technical-business-analyst --harness opencode --output "D:\BA_Projects\My_Initiative"
```

---

## Part 8: The 5-Step Continuous Improvement Loop with OpenCode & External Documentation

When your **OpenCode workspace** lives in one folder (e.g. `tba_opencode_workspace`) and your **customer documentation / workshop transcripts** live in a different folder (e.g. `test_application_docs`), follow this 5-step closed loop:

1. **Step 1 — Deploy to OpenCode & Link External Documentation Folder**:
   - In **Tab 1 (`1. Architecture Studio` → `Compile` → `Deploy & Evaluate` → `OpenCode`)**:
     - Set **Box 1 (`Target OpenCode / Project Workspace Folder`)** to `tba_opencode_workspace`.
     - Set **Box 2 (`External Documentation Folder`)** to `test_application_docs`.
     - Click **`1. Deploy & Link Docs`**.
   - In PowerShell:
     ```powershell
     cd "d:\Python_Projects\Harness Evaluation Tool\tba_opencode_workspace"
     opencode agent list
     opencode
     ```
   - Inside OpenCode, type **`/verify-setup`** (universal built-in command shipped in every blueprint) to validate **Configuration Integrity** (agents, permissions, hooks, and verifying `opencode.json` with no orphan `mcp.json`) separately from **Workspace Environment Preconditions** (`git rev-parse --is-inside-work-tree` and `pytest --collect-only` readiness). Note: select **`OpenCode v2`** (`opencode_v2`) in Studio / CLI for newer OpenCode releases using `.opencode/{agents,commands,plugins}/` and `setup(ctx)` plugins, or **`OpenCode v1`** (`opencode`) for `.opencode/{agent,command,plugin}/` (`HarnessForgeEvalPlugin`).
2. **Step 2 — Run the System in OpenCode to Produce User Stories & Project Documentation**:
   - Inside OpenCode, type **`/generate-tba-pack`** (the TBA blueprint's custom slash command defined in `technical-business-analyst.yaml`'s `commands:` list and editable in **`Cmds`**, or enter your own task prompt).
   - Your OpenCode agents will read `initial_customer_requirements/`, `workshops/`, and `bor_dor_and_dod/` from the external documentation folder and generate `BOR_FOCUSFLOW.md`, `WORKFLOWS_AND_DELIVERY_DOCS.md`, and `EPICS_AND_USER_STORIES.md` inside `tba_opencode_workspace`.
3. **Step 3 — Measure Performance & Report the 4-Layer Scorecard**:
   - Type **`/evaluate-project`** (universal built-in command) in OpenCode, OR click **`2. Evaluate Project`** in HarnessForge Studio (or run `.\.venv\Scripts\harnessforge.exe evaluate-dir "d:\Python_Projects\Harness Evaluation Tool\tba_opencode_workspace" --task tba-focusflow-todo-app`).
   - Inspect your score across Deterministic BA Verifiers (Wikipedia 3Cs + INVEST + BDD `TC-xxx` + Mermaid Workflows), Topology Adherence, Per-Node Tokens/Latency, and Rubric Judge in **Tab 4 (`4. Evaluation Scorecard`)**.
4. **Step 4 — Make Updates to the Architecture in HarnessForge**:
   - Open **Tab 6 (`6. AI Advisor (v2 Diff)`)** to inspect project-specific diagnoses and the proposed `v1.1.0` YAML patch (or manually adjust prompts, skills, hooks, and per-subagent models in **Tab 1**).
5. **Step 5 — Re-Deploy & Repeat**:
   - Click **`Apply Patch & Re-Deploy to Project`** in **Tab 6** (or **`1. Deploy & Link Docs`** in **Tab 1**) to push the upgraded agents back into `tba_opencode_workspace`, re-run in OpenCode, and compare `v1.0.0` vs. `v1.1.0` in **Tab 5 (`5. A/B Matrix`)**!

---

## Part 9: Model Context Protocol (MCP) Server & All 21 Exposed Tools

HarnessForge exposes a **FastMCP server** (`harnessforge-mcp` / `app.mcp.server`) so AI assistants inside **Claude Code**, **Antigravity**, or **OpenCode** can inspect catalogs, design custom architectures, reverse-compile directories, import multi-file skill bundles, manage MCP scopes and memory stores, deploy to workspaces, run benchmarks, evaluate deliverables, and request AI Advisor v2 diffs directly from chat.

> **Standalone Semantic Retry Memory (`TaskOutcomeMemory`)**: `app.mcp.memory_mcp_server` (`task-outcome-mcp` / `harnessforge mcp memory-start`) provides a standalone 3-tool stdio MCP server (`record_outcome`, `recall_outcomes`, `prepare_retry_plan`) backed by SQLite float32 embeddings and OpenAI-compatible LM Studio (`http://localhost:1234/v1`) or Ollama (`http://localhost:11434/v1/`) APIs (supporting `reasoning_content` / `reasoning` fallback, descriptive `httpx` error translation, verbatim `ToolError` surfacing under `mcp>=2.0.0`, and Windows `pytest` stderr capture safety in `app.runner.agent_loop`). See **[`docs/TASK_OUTCOME_MEMORY.md`](TASK_OUTCOME_MEMORY.md)** and the `"timeout": 240000` templates in [`docs/examples/`](examples/).

### 9.1 Copyable `mcp.json` Configuration

Add the following entry to your harness's `mcp.json` (or run `.\.venv\Scripts\harnessforge.exe mcp start` / `--transport sse --port 8766` / `--transport streamable-http --port 8766`):

```json
{
  "mcpServers": {
    "harnessforge": {
      "command": "d:/Python_Projects/Harness Evaluation Tool/backend/.venv/Scripts/python.exe",
      "args": ["-m", "app.mcp.server"],
      "cwd": "d:/Python_Projects/Harness Evaluation Tool/backend",
      "timeout": 240000
    }
  }
}
```

### 9.2 Complete Reference of All 21 HarnessForge MCP Tools

| Category | Tool Name | Purpose & Key Arguments |
| :--- | :--- | :--- |
| **Discovery** | `list_mcp_catalog` | Lists built-in MCP presets and host-detected MCP servers (`workspace_dir`). |
| **Discovery** | `list_architecture_patterns` | Returns all 7 canonical patterns with trade-offs, capability pills, and `default_pattern_config`. |
| **Discovery** | `list_blueprints_and_tasks` | Summarizes all saved blueprints (including MCP bindings) and benchmark tasks. |
| **Discovery** | `inspect_blueprint` | Returns raw YAML, topology, roles, skills, commands, hooks, and MCP scope summary for `blueprint_id`. |
| **Authoring** | `describe_and_build_system` | Scaffolds or constructs full custom `AgentArchitecture` blueprints from description, canonical/legacy pattern, custom orchestrator/subagents/roles/skills (including optional bundled `files`)/`commands_json` (custom slash commands & sparse built-in overrides)/hooks/edges, `pattern_config_json`, `memory_stores_json`, `memory_flows_json`, `auto_generate_memory_skills`, and independent/embedded MCPs (`save=True`, emitting warnings for memory contradictions and unknown command `agent`/`assigned_agents`). |
| **Authoring** | `save_blueprint` | Creates or upserts a validated blueprint from `blueprint_yaml` or `blueprint_spec` (preserving/populating layout). |
| **Authoring** | `update_blueprint` | Deep-merges partial `patch_spec` or `patch_yaml` onto an existing blueprint (`merge_lists_by_id` option). |
| **Authoring** | `delete_blueprint` | Deletes a saved blueprint YAML file by `blueprint_id`. |
| **Authoring** | `validate_and_save_blueprint` | Schema-validates YAML or JSON spec, emits authoring warnings (including memory grant contradictions and unknown `CommandSpec.agent` and `assigned_agents` references), populates layout, and persists to disk. |
| **Import** | `import_blueprint_from_directory` | Reverse-compiles an existing Antigravity, Claude Code, OpenCode v1/v2, or generic directory into a validated blueprint (`dry_run`, `overwrite`, `redact_secrets`, `link_skill_source_dirs`). |
| **Import** | `import_skill_directory` | Imports a local multi-file skill folder (`SKILL.md` + `references/`, `scripts/`, `assets/`, `resources/`) directly into a blueprint's `SkillSpec.files` (with optional `assign_to_agents`). |
| **MCP Scope** | `upsert_blueprint_mcp_server` | Adds or updates an `independent` (shared) or `embedded` (private `owner_agent_id`) MCP server on a blueprint. |
| **MCP Scope** | `convert_blueprint_mcp_scope` | Converts an MCP server between `embedded` and `independent` scopes (`keep_shared_copy` option). |
| **MCP Scope** | `remove_blueprint_mcp_server` | Removes or detaches (`detach_only=True`) an independent or embedded MCP server from a blueprint. |
| **Memory** | `upsert_blueprint_memory` | Creates or updates a `shared` or `private` memory store (`file`, `native`, or single-box inline `mcp` via `mcp_server_json` + optional `mcp_write_scope`; `semantic`/`episodic`/`working`/`procedural`; optional `preload_in_context` `Optional[bool]` where `None`=auto persistent Markdown `<= 64 KiB`) with least-privilege `agent_bindings_json` (`read` / `read_write`) and `/recall` + `/remember` auto-skills. |
| **Memory** | `remove_blueprint_memory` | Removes a `shared` or `private` memory store (pruning orphaned `memory_flows`) or detaches an agent `memory_access` binding (`detach_only=True`). |
| **Deploy** | `compile_and_deploy_system` | Compiles a persisted `blueprint_id` or inline YAML/spec for `claude_code`, `antigravity`, `opencode`, or `opencode_v2`, deploys to `target_workspace_dir`, optionally links `external_docs_dir`, sweeps stale `.opencode/` / orphan root `mcp.json` files, and supports `skip_global_mcp_duplicates=True` (default) for Antigravity and `preserve_existing_memory=True` (default; pass `False` to purge workspace memory and re-seed). |
| **Benchmark** | `create_benchmark_task` | Creates and saves a new `TaskSpec` YAML (`task_id`, `verifiers_json`, `workspace_source`, `rubric_dimensions_json`). |
| **Benchmark** | `run_benchmark_task` | Executes a benchmark task (`simulated_benchmark`, `headless`, or `interactive`) in an isolated sandbox. |
| **Evaluate** | `evaluate_workspace_deliverables` | Evaluates a deployed workspace folder against a task's verifiers (or auto-synthesized checks) and returns the 4-layer scorecard. |
| **Advise** | `get_advisor_recommendations` | Generates trace diagnoses (`critical`/`warning`/`optimization`) and a proposed v2 YAML diff for `run_id`. |

### 9.3 Custom MCP Memory Stores (`MemoryStoreSpec`), Top-Level `timeout`, and Antigravity 64-Char Tool Name Limits

1. **Inline Custom MCP Memory (`MemoryStoreSpec.mcp_server`)**:
   - Any shared (`memory_stores`) or agent-private (`private_memory`) store with `backend: mcp` can embed its `mcp_server` inline (`MemoryStoreSpec` auto-syncs `mcp_server_id` from `mcp_server.id` when `mcp_server_id` is omitted, and you can select **Custom MCP Memory Server** (`mcp_custom`) in the Studio **Memory** panel).
   - **YAML example** (using short `id: tom` for Antigravity compatibility and top-level `timeout: 240000` ms):
     ```yaml
     memory_stores:
       - id: task_outcomes
         name: Task Outcome Memory
         backend: mcp
         kind: episodic
         lifetime: persistent
         mcp_server:
           id: tom
           transport: stdio
           command: "${WORKSPACE}/backend/.venv/Scripts/python.exe"
           args: ["-m", "app.mcp.memory_mcp_server"]
           cwd: "${WORKSPACE}/backend"
           timeout: 240000
           env:
             LM_STUDIO_BASE_URL: "http://localhost:11434/v1/"
             LM_STUDIO_EMBED_MODEL: "nomic-embed-text"
             LM_STUDIO_MODEL: "gemma4:e4b"
     ```
   - **MCP tool (`upsert_blueprint_memory`)**: Pass `backend="mcp"`, `mcp_server_json={"id": "tom", "transport": "stdio", "command": "...", "args": ["-m", "app.mcp.memory_mcp_server"], "timeout": 240000, "env": {...}}`, and `agent_bindings_json={"coder": "read_write", "verifier": "read"}` (`mcp_server_id` auto-syncs from `mcp_server_json["id"]`).

2. **First-Class Top-Level `timeout` (Milliseconds)**:
   - `MCPServerSpec.timeout` (`Optional[int]`, `>= 1`, validated by `parse_optional_mcp_timeout`) sets the MCP client request timeout in milliseconds at the **top level** of the server object—never inside `env` or `environment`.
   - Compilers emit top-level `"timeout"` across Claude Code (`.mcp.json`), Antigravity (`.agents/plugins/<id>/mcp_config.json`), OpenCode v1 (`opencode.json` `mcp`), and OpenCode v2 (`opencode.json` `mcp.servers`) for both local `stdio` and remote `sse`/`http` servers.
   - `blueprint_to_yaml` compacts `timeout: None` cleanly out of YAML, `frontend/src/utils/mcpJson.ts` (`parseOptionalTimeoutMs`, `parseMcpServersPayload`, `toStandardMcpEntry`) preserves top-level `"timeout"` during Studio JSON import/export, and `directory_importer.py` round-trips `"timeout"` losslessly.

3. **Antigravity 64-Character Qualified Tool-Name Guard (`check_antigravity_mcp_tool_name_limits`)**:
   - Antigravity registers plugin-local MCP tools as `mcp_<plugin_id>_<server_id>_<tool_name>`, which must match `^[a-zA-Z0-9_-]{1,64}$`.
   - `AntigravityAdapter.compile()` preserves IDs without silent renaming and runs `check_antigravity_mcp_tool_name_limits(arch_id, specs_to_emit)` **after** `skip_global_mcp_duplicates` filtering (skipping checks if all servers are globally deduplicated).
   - It warns automatically when: (a) `mcp_<plugin_id>_<server_id>` contains invalid characters (such as `.`), (b) known servers (`harnessforge`, `tom`/`task-outcome-memory`, `playwright`, `memory-kg`, `code-graph`, `memory-obsidian-vault`) exceed 64 chars with their longest tool, (c) unknown/custom servers leave fewer than `24` characters for tool names, or (d) `timeout` is placed inside `env` while top-level `timeout` is `None`.
   - **Remediation**: Shorten the MCP server ID (e.g., `"tom"` instead of `"task-outcome-memory"`, keeping `mcp_memory-augmented-sdlc-react-python_tom_prepare_retry_plan` at 61 chars), shorten the blueprint ID, or move the MCP entry into global `~/.gemini/config/mcp_config.json` (no plugin prefix).
