# TaskOutcomeMemory MCP Server & Agent Retry Loop

`TaskOutcomeMemory` is a standalone, zero-extra-dependency stdio MCP server (`backend/app/mcp/memory_mcp_server.py`) paired with an async retry loop (`backend/app/runner/agent_loop.py`) that records task outcomes with normalized SQLite float32 embeddings and synthesizes actionable retry plans via OpenAI-compatible HTTP APIs (`httpx`) such as **LM Studio** and **Ollama**.

---

## Architecture Overview

- **Standalone MCP Server (`MCPServer("TaskOutcomeMemory")`)**: Runs separately from HarnessForge's core 21-tool server (`app.mcp.server`), preserving strict tool/catalog isolation and zero extra runtime dependencies (`httpx`, `mcp>=2.0.0`, and Python stdlib).
- **Strict `stderr`-only Logging**: `configure_logging()` routes logs solely to `sys.stderr` (plus an optional `TASK_OUTCOME_LOG_FILE`), sets `httpx`/`httpcore` loggers to `WARNING`, and avoids `stdout` writes so stdio JSON-RPC framing stays intact.
- **SQLite Vector Store (`TaskOutcomeStore`)**: Thread-safe (`threading.RLock()`) storage of `task_outcomes` with `PRAGMA table_info(task_outcomes)` auto-migration (`harness`, `metadata_json`), parameterized `status`/`harness` SQL filtering, nested metadata subset matching (distinguishing `bool` vs `int`), and fast-fail `RuntimeError` guards on embedding dimension mismatches.
- **LM Studio & Ollama HTTP Error Translation (`LMStudioClient._post_json`)**: Works against both LM Studio (`http://localhost:1234/v1`) and Ollama (`http://localhost:11434/v1/`) OpenAI-compatible endpoints. Translates `httpx.HTTPStatusError` (sanitized, whitespace-collapsed `<= 500`-char snippet with `reason_phrase` fallback via `_format_http_error_detail()`), `httpx.TimeoutException`, `httpx.RequestError`, and JSON decoding errors into descriptive `RuntimeError`s.
- **Reasoning-Model Cleaning (`extract_and_clean_llm_message`)**: Strips `<think>...</think>` blocks case-insensitively and unwraps single enclosing outer markdown fences (preserving internal code blocks and separate multi-fence sections). Checks `message["content"]` first (`used_reasoning_fallback=False`), then falls back across `("reasoning_content", "reasoning")` in order (`used_reasoning_fallback=True`) to handle both LM Studio (`reasoning_content`) and Ollama (`reasoning`) models cleanly.
- **Verbatim MCP Error Surfacing (`_run_tool_json`)**: Under `mcp>=2.0.0` (`2.3.0`), raw non-`ToolError` exceptions are hidden behind `UnexpectedToolError`. All three `@mcp_server.tool()` handlers wrap execution in `_run_tool_json()`, raising `TaskOutcomeValidationError` (`(ToolError, ValueError)`) and `TaskOutcomeToolError` (`(ToolError, RuntimeError)`) so MCP clients receive exact validation and runtime diagnostics verbatim while direct Python callers still observe `ValueError`/`RuntimeError`.
- **Agent Retry Loop & Windows Capture Safety (`app.runner.agent_loop`)**: `run_agent_loop` / `run_agent_loop_with_session` records every attempt via `record_outcome` and, on `attempt > 1`, calls `prepare_retry_plan(status="failed", harness=..., metadata_filter=...)` to pass retry guidance into `step_fn(task_text, attempt, retry_guidance)`. `_resolve_errlog()` falls back across `sys.stderr` -> `sys.__stderr__` -> `subprocess.DEVNULL` so `stdio_client()` works safely on Windows under `pytest` stdout/stderr capture.

---

## Exposed MCP Tools (3)

| Tool | Purpose | Key Parameters |
| :--- | :--- | :--- |
| `record_outcome` | Embed and store a task outcome in SQLite | `task_text`, `outcome_text`, `status`, `harness=""`, `metadata=None` |
| `recall_outcomes` | Filtered semantic similarity search over stored outcomes | `query`, `limit=5`, `status=None`, `harness=None`, `metadata_filter=None`, `min_similarity=None` |
| `prepare_retry_plan` | Recall matching prior outcomes and synthesize a clean retry plan | `task_text`, `latest_error=""`, `limit=5`, `status="failed"`, `harness=None`, `metadata_filter=None` |

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `LM_STUDIO_BASE_URL` | `http://localhost:1234/v1` | OpenAI-compatible API base URL (LM Studio `http://localhost:1234/v1` or Ollama `http://localhost:11434/v1/`) |
| `LM_STUDIO_EMBED_MODEL` | `text-embedding-qwen3-embedding-0.6b` | Embedding model ID for `/embeddings` |
| `LM_STUDIO_MODEL` | `deepseek/deepseek-r1-0528-qwen3-8b` | Chat/reasoning model ID for `/chat/completions` |
| `LM_STUDIO_MAX_TOKENS` | `768` | Maximum tokens (`>= 1`) for retry plan generation |
| `LM_STUDIO_TIMEOUT_SEC` | `180.0` | HTTP request timeout in seconds (`> 0.0`) |
| `LM_STUDIO_API_KEY` | `""` | Optional bearer token (`Authorization: Bearer ...`) |
| `TASK_OUTCOME_DB_PATH` | `.harness-data/task_outcomes.db` | SQLite database file path |
| `TASK_OUTCOME_LOG_FILE` | `""` | Optional log file path (disabled when empty) |
| `TASK_OUTCOME_LOG_LEVEL` | `INFO` | Logger verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

---

## Running the Server

```bash
# Direct module execution
python -m app.mcp.memory_mcp_server

# Installed console script entrypoint
task-outcome-mcp

# HarnessForge CLI subcommand (stdio)
harnessforge mcp memory-start
```

---

## Example Client Configurations

Client timeout should exceed `LM_STUDIO_TIMEOUT_SEC` (`180.0` s) so reasoning-model retry synthesis does not hit premature MCP client timeouts — all example configs place top-level `"timeout": 240000` (240 seconds in milliseconds, never inside `env`):

- **Antigravity (`mcp_config.json`, Ollama preset)**: [`docs/examples/antigravity.mcp_config.json`](examples/antigravity.mcp_config.json) targets local Ollama (`http://localhost:11434/v1/`, `nomic-embed-text`, `gemma4:e4b`) with top-level `"timeout": 240000` (use `.venv/bin/python` on macOS/Linux or `.venv/Scripts/python.exe` on Windows).
- **OpenCode v1 (`opencode.json` `mcp`, LM Studio preset)**: [`docs/examples/opencode.v1.json`](examples/opencode.v1.json) targets LM Studio (`http://localhost:1234/v1`) with top-level `"timeout": 240000`.
- **OpenCode v2 (`opencode.json` `mcp.servers`, LM Studio preset)**: [`docs/examples/opencode.v2.json`](examples/opencode.v2.json) targets LM Studio (`http://localhost:1234/v1`) with top-level `"timeout": 240000`.

### Antigravity's 64-Character Qualified MCP Tool-Name Limit

Antigravity qualifies plugin-local MCP tools as `mcp_<plugin>_<server>_<tool>` and validates that every qualified name matches `^[a-zA-Z0-9_-]{1,64}$`:

- **Global `~/.gemini/config/mcp_config.json`** (no `<plugin>` prefix): `mcp_task-outcome-memory_prepare_retry_plan` is **42 characters**, so `"task-outcome-memory"` fits comfortably.
- **Plugin-local `.agents/plugins/<blueprint_id>/mcp_config.json`**: Because `<blueprint_id>` is included in the prefix, long server IDs can overflow 64 chars. Use a short server ID such as `"tom"` (`mcp_memory-augmented-sdlc-react-python_tom_prepare_retry_plan` = **61 chars <= 64**), shorten the blueprint ID, or configure `"task-outcome-memory"` globally in `~/.gemini/config/mcp_config.json` (which HarnessForge automatically deduplicates when `skip_global_mcp_duplicates=True`).
- **Automatic Compiler Guard (`check_antigravity_mcp_tool_name_limits`)**: During Antigravity compilation (after global-duplicate filtering, preserving IDs without silent renaming), HarnessForge emits `Warning:` notes if any plugin server violates `^[a-zA-Z0-9_-]+$`, exceeds 64 chars for known tools (or leaves `< 24` chars for unknown servers), or places `timeout` inside `env` when top-level `timeout` is `None`.

---

## Configuring `TaskOutcomeMemory` as a Custom MCP Memory Store (`MemoryStoreSpec`)

You can wire `TaskOutcomeMemory` directly into any blueprint as a self-contained single-box MCP memory store (`backend: mcp` with inline `mcp_server`) — keeping `mcp_server.id: tom` short for Antigravity plugin compatibility and setting top-level `timeout: 240000` (ms).

### 1. Blueprint YAML (`memory_stores` & `memory_access` / `private_memory`)

```yaml
memory_stores:
  - id: task_outcomes
    name: Task Outcome Memory
    description: Semantic SQLite + LLM retry memory for cross-attempt recall and retry planning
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
        LM_STUDIO_MAX_TOKENS: "768"
        LM_STUDIO_TIMEOUT_SEC: "180.0"
        TASK_OUTCOME_DB_PATH: "${WORKSPACE}/.harness-data/task_outcomes.db"
        TASK_OUTCOME_LOG_LEVEL: "INFO"
    flush_on_stop: true

subagents:
  - id: coder
    # ...
    memory_access:
      - memory_id: task_outcomes
        access: read_write
        instructions: Record task outcomes and prepare retry plans on failed attempts.
  - id: verifier
    # ...
    memory_access:
      - memory_id: task_outcomes
        access: read
        instructions: Query prior task outcomes for regression context without writing new records.
```

> **Private Per-Agent Stores (`private_memory`)**: The same `MemoryStoreSpec` schema (`backend: mcp` + inline `mcp_server` with `id: tom` and top-level `timeout: 240000`) can also be placed inside an agent's `private_memory:` list when only one agent should own that SQLite DB.

### 2. Studio UI (`Memory` -> Custom MCP Memory Server)

1. Open **Tab 1 (`Architecture Studio`)** -> **`Memory`** on the right rail -> **`+ New Store`**.
2. Set **Storage / Memory Type** to **`Custom MCP Memory Server`** (`mcp_custom`), which expands the **Inline MCP Server Definition** panel.
3. Set **Compiled MCP ID** to `tom`, **Transport** to `stdio`, **Command** to `${WORKSPACE}/backend/.venv/Scripts/python.exe` (or `${WORKSPACE}/backend/.venv/bin/python` on macOS/Linux), **Args** to `-m app.mcp.memory_mcp_server`, and **Environment Variables** (`KEY=VALUE` per line). To include or edit top-level `"timeout": 240000` (ms), paste a standard `{"mcpServers": {...}}` JSON snippet via **Import Independent MCP JSON** / the agent MCP JSON importer (which preserves top-level `timeout` via `parseMcpServersPayload()`) or edit `timeout: 240000` directly in the **YAML** panel.
4. Drag Rose edges from agents to the store to grant `read` (`R`) or `read_write` (`RW`) access.

### 3. FastMCP Tool (`upsert_blueprint_memory`)

Pass `backend="mcp"`, `mcp_server_json` with inline `id: "tom"` and top-level `timeout: 240000`, and `agent_bindings_json`:

```json
{
  "blueprint_id": "my-sdlc-blueprint",
  "memory_id": "task_outcomes",
  "scope": "shared",
  "backend": "mcp",
  "kind": "episodic",
  "lifetime": "persistent",
  "description": "Semantic SQLite + LLM retry memory",
  "mcp_server_json": {
    "id": "tom",
    "transport": "stdio",
    "command": "${WORKSPACE}/backend/.venv/Scripts/python.exe",
    "args": ["-m", "app.mcp.memory_mcp_server"],
    "cwd": "${WORKSPACE}/backend",
    "timeout": 240000,
    "env": {
      "LM_STUDIO_BASE_URL": "http://localhost:11434/v1/",
      "LM_STUDIO_EMBED_MODEL": "nomic-embed-text",
      "LM_STUDIO_MODEL": "gemma4:e4b",
      "LM_STUDIO_MAX_TOKENS": "768",
      "LM_STUDIO_TIMEOUT_SEC": "180.0",
      "TASK_OUTCOME_DB_PATH": "${WORKSPACE}/.harness-data/task_outcomes.db",
      "TASK_OUTCOME_LOG_LEVEL": "INFO"
    }
  },
  "agent_bindings_json": {
    "root_orchestrator": "read_write",
    "coder": "read_write",
    "verifier": "read"
  },
  "flush_on_stop": true
}
```

---

## Programmatic Retry Loop Usage

```python
from app.runner.agent_loop import StepExecutionResult, run_agent_loop

async def execute_step(task_text: str, attempt: int, retry_guidance: str | None) -> StepExecutionResult:
    if attempt == 1:
        return StepExecutionResult(
            success=False,
            outcome_text="Initial test run failed",
            error_text="AssertionError: token expired at boundary",
        )
    return StepExecutionResult(
        success=True,
        outcome_text=f"Fixed using guidance: {retry_guidance}",
    )

result = await run_agent_loop(
    task_text="Fix token expiration boundary check",
    step_fn=execute_step,
    max_attempts=3,
    harness="antigravity",
    metadata={"component": "auth"},
    metadata_filter={"component": "auth"},
)
```
