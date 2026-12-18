"""OpenCode Harness Adapters (V1 `opencode` and V2 `opencode_v2`).

Compiles AgentArchitecture into:
- AGENTS.md
- opencode.json
- .opencode/agent/<id>.md (V1) or .opencode/agents/<id>.md (V2)
- .opencode/command/<id>.md (V1) or .opencode/commands/<id>.md (V2)
- .opencode/skills/<slug>/**
- .opencode/plugin/harness_eval_telemetry.ts (V1) or .opencode/plugins/harness_eval_telemetry.ts (V2)
- .harness-eval/*
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

from app.compilers.base import CompiledMcpEntry, HarnessAdapter
from app.compilers.hook_templates import generate_harness_eval_bundle
from app.config import settings
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    CompiledFile,
    HarnessType,
    MemoryStoreSpec,
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
    should_preload_memory_store,
)


def _format_v1_yaml_tools_and_permission(
    tools_map: Dict[str, bool],
    perm_map: Dict[str, Any],
) -> str:
    """Serialize V1 `tools:` and `permission:` YAML frontmatter sections cleanly."""
    lines: List[str] = ["tools:"]
    for key, val in tools_map.items():
        lines.append(f"  {key}: {str(bool(val)).lower()}")
    lines.append("permission:")
    for key, val in perm_map.items():
        if isinstance(val, dict):
            lines.append(f"  {key}:")
            for sub_k, sub_v in val.items():
                lines.append(f"    {json.dumps(sub_k)}: {json.dumps(sub_v)}")
        else:
            lines.append(f"  {key}: {json.dumps(val)}")
    return "\n".join(lines) + "\n"


def _format_v2_yaml_permissions(permissions: List[Dict[str, str]]) -> str:
    """Serialize V2 ordered `permissions:` rule array as valid YAML frontmatter."""
    lines: List[str] = ["permissions:"]
    for rule in permissions:
        lines.append(f"  - action: {json.dumps(rule['action'])}")
        lines.append(f"    resource: {json.dumps(rule['resource'])}")
        lines.append(f"    effect: {json.dumps(rule['effect'])}")
    return "\n".join(lines) + "\n"


def _build_scoped_v1_write_permission(
    allow_write: bool,
    writable_memory_paths: Sequence[str] = (),
    readonly_memory_paths: Sequence[str] = (),
) -> Any:
    """Return V1 permission value (`"allow"`/`"deny"` or granular path dict) for write/edit."""
    if allow_write:
        if readonly_memory_paths:
            perm: Dict[str, str] = {"*": "allow"}
            for ro_path in readonly_memory_paths:
                perm[ro_path] = "deny"
            return perm
        return "allow"
    if writable_memory_paths:
        perm = {"*": "deny"}
        for rw_path in writable_memory_paths:
            perm[rw_path] = "allow"
        return perm
    return "deny"


_READONLY_MCP_ALLOWLISTS: Dict[str, List[str]] = {
    "memory-kg": ["read_graph", "search_nodes", "open_nodes"],
}
_GENERIC_MCP_WRITE_DENY_PATTERNS: tuple[str, ...] = (
    "create_*",
    "add_*",
    "delete_*",
    "remove_*",
    "update_*",
    "write_*",
    "edit_*",
    "patch_*",
    "append_*",
    "move_*",
    "put_*",
    "set_*",
    "upsert_*",
    "drop_*",
)
_SHELL_METACHAR_DENY_RESOURCES: tuple[str, ...] = (
    "*&&*",
    "*||*",
    "*;*",
    "*|*",
    "*`*",
    "*$(*",
)


def _lookup_readonly_mcp_allowlist(entry: Optional[CompiledMcpEntry]) -> Optional[List[str]]:
    """Return known read-only tool allowlist for an MCP entry, or None for generic write-verb denies."""
    if entry is None:
        return None
    for key in (entry.compiled_id, entry.raw_id):
        low = (key or "").strip().lower()
        if low in _READONLY_MCP_ALLOWLISTS:
            return list(_READONLY_MCP_ALLOWLISTS[low])
    args_joined = " ".join(str(a).lower() for a in (entry.spec.args or []))
    if "@modelcontextprotocol/server-memory" in args_joined:
        return list(_READONLY_MCP_ALLOWLISTS["memory-kg"])
    return None


def _is_workspace_root_cwd(resolved_cwd: Optional[str], workspace_dir: Optional[str]) -> bool:
    """Return True if an MCP server cwd resolves to the workspace root itself."""
    if not resolved_cwd:
        return True
    cleaned = resolved_cwd.strip().replace("\\", "/")
    if not cleaned:
        return True
    if cleaned in (".", "./", "${WORKSPACE}", "${workspaceFolder}", "${PROJECT_DIR}", "$WORKSPACE"):
        return True
    if workspace_dir:
        ws_posix = str(Path(workspace_dir).resolve()).replace("\\", "/").rstrip("/").lower()
        if cleaned.rstrip("/").lower() == ws_posix:
            return True
    return False


def _build_v1_agent_permission(
    *,
    read_allowed: bool,
    grep_allowed: bool,
    glob_allowed: bool,
    allow_write: bool,
    allow_shell: bool,
    allow_network: bool,
    is_restricted: bool,
    mcp_tools: Dict[str, bool],
    emit_playwright_stub: bool,
    writable_memory_paths: Sequence[str] = (),
    readonly_memory_paths: Sequence[str] = (),
    readonly_mcp_allowlists: Optional[Dict[str, Optional[List[str]]]] = None,
) -> Dict[str, Any]:
    """Build per-agent V1 `permission` map enforcing least-privilege lockdown and scoped memory permissions."""
    scoped_write = _build_scoped_v1_write_permission(
        allow_write,
        writable_memory_paths=writable_memory_paths,
        readonly_memory_paths=readonly_memory_paths,
    )
    perm_map: Dict[str, Any] = {
        "read": "allow" if read_allowed else "deny",
        "grep": "allow" if grep_allowed else "deny",
        "glob": "allow" if glob_allowed else "deny",
        "write": dict(scoped_write) if isinstance(scoped_write, dict) else scoped_write,
        "edit": dict(scoped_write) if isinstance(scoped_write, dict) else scoped_write,
        "bash": "allow" if allow_shell else "deny",
        "webfetch": "allow" if allow_network else "deny",
    }
    if is_restricted:
        perm_map["execute"] = "deny"
    ro_map = readonly_mcp_allowlists or {}
    for mcp_key, allowed in mcp_tools.items():
        srv_id = mcp_key[:-1] if mcp_key.endswith("*") else mcp_key
        perm_key = f"{srv_id}_*"
        if allowed and srv_id in ro_map:
            explicit_tools = ro_map[srv_id]
            if explicit_tools is not None:
                perm_map[perm_key] = "deny"
                for tool_name in explicit_tools:
                    perm_map[f"{srv_id}_{tool_name}"] = "allow"
            else:
                perm_map[perm_key] = "allow"
                for pat in _GENERIC_MCP_WRITE_DENY_PATTERNS:
                    perm_map[f"{srv_id}_{pat}"] = "deny"
        else:
            perm_map[perm_key] = "allow" if allowed else "deny"
    if emit_playwright_stub:
        perm_map["playwright_*"] = "deny"
    return perm_map


def _build_shell_v2_rules(
    *,
    allow_shell: bool,
    allowed_commands: List[str],
    blocked_commands: List[str],
) -> List[Dict[str, str]]:
    """Build ordered V2 `shell` permission rules with allowlist, chaining denies, and blocklist support."""
    if not allow_shell:
        return [{"action": "shell", "resource": "*", "effect": "deny"}]

    rules: List[Dict[str, str]] = []
    clean_allowed = [c.strip() for c in allowed_commands if c and c.strip()]
    if clean_allowed:
        rules.append({"action": "shell", "resource": "*", "effect": "deny"})
        for cmd in clean_allowed:
            rules.append({"action": "shell", "resource": cmd, "effect": "allow"})
            rules.append({"action": "shell", "resource": f"{cmd} *", "effect": "allow"})
        for pat in _SHELL_METACHAR_DENY_RESOURCES:
            rules.append({"action": "shell", "resource": pat, "effect": "deny"})
    else:
        rules.append({"action": "shell", "resource": "*", "effect": "allow"})

    for blocked in blocked_commands:
        cleaned_blocked = blocked.strip()
        if cleaned_blocked:
            rules.append({"action": "shell", "resource": f"{cleaned_blocked}*", "effect": "deny"})
    return rules


def _build_v2_agent_permissions(
    *,
    read_allowed: bool,
    grep_allowed: bool,
    glob_allowed: bool,
    subagent_allowed: bool,
    allow_write: bool,
    allow_shell: bool,
    allowed_commands: List[str],
    blocked_commands: List[str],
    allow_network: bool,
    is_restricted: bool,
    mcp_tools: Dict[str, bool],
    emit_playwright_stub: bool,
    writable_memory_paths: Sequence[str] = (),
    readonly_memory_paths: Sequence[str] = (),
    readonly_mcp_allowlists: Optional[Dict[str, Optional[List[str]]]] = None,
) -> List[Dict[str, str]]:
    """Build ordered V2 per-agent `permissions` rule array with scoped file-memory & MCP permissions."""
    rules: List[Dict[str, str]] = [
        {"action": "read", "resource": "*", "effect": "allow" if read_allowed else "deny"},
        {"action": "grep", "resource": "*", "effect": "allow" if grep_allowed else "deny"},
        {"action": "glob", "resource": "*", "effect": "allow" if glob_allowed else "deny"},
        {"action": "subagent", "resource": "*", "effect": "allow" if subagent_allowed else "deny"},
        {"action": "write", "resource": "*", "effect": "allow" if allow_write else "deny"},
        {"action": "edit", "resource": "*", "effect": "allow" if allow_write else "deny"},
    ]
    if allow_write:
        for ro_path in readonly_memory_paths:
            rules.append({"action": "write", "resource": ro_path, "effect": "deny"})
            rules.append({"action": "edit", "resource": ro_path, "effect": "deny"})
    else:
        for rw_path in writable_memory_paths:
            rules.append({"action": "write", "resource": rw_path, "effect": "allow"})
            rules.append({"action": "edit", "resource": rw_path, "effect": "allow"})
    rules.extend(
        _build_shell_v2_rules(
            allow_shell=allow_shell,
            allowed_commands=allowed_commands,
            blocked_commands=blocked_commands,
        )
    )
    rules.append({"action": "webfetch", "resource": "*", "effect": "allow" if allow_network else "deny"})
    if is_restricted:
        rules.append({"action": "execute", "resource": "*", "effect": "deny"})
    ro_map = readonly_mcp_allowlists or {}
    for mcp_key, allowed in mcp_tools.items():
        srv_id = mcp_key[:-1] if mcp_key.endswith("*") else mcp_key
        srv_action = f"{srv_id}_*"
        if allowed and srv_id in ro_map:
            explicit_tools = ro_map[srv_id]
            if explicit_tools is not None:
                rules.append({"action": srv_action, "resource": "*", "effect": "deny"})
                for tool_name in explicit_tools:
                    rules.append({"action": f"{srv_id}_{tool_name}", "resource": "*", "effect": "allow"})
            else:
                rules.append({"action": srv_action, "resource": "*", "effect": "allow"})
                for pat in _GENERIC_MCP_WRITE_DENY_PATTERNS:
                    rules.append({"action": f"{srv_id}_{pat}", "resource": "*", "effect": "deny"})
        else:
            rules.append({"action": srv_action, "resource": "*", "effect": "allow" if allowed else "deny"})
    if emit_playwright_stub:
        rules.append({"action": "playwright_*", "resource": "*", "effect": "deny"})
    return rules


_TS_COMMON_TEMPLATE = r'''/**
 * HarnessForge OpenCode Plugin (__PLUGIN_PATH__)
 * Delegates lifecycle guardrails & telemetry to `.harness-eval/hook_runner.py` when Python is available,
 * with a pure TypeScript/Node fallback for Python-less target workspaces.
 */
import * as fs from "fs";
import * as path from "path";
import { spawnSync } from "child_process";

interface PluginPaths {
  workDir: string;
  evalDir: string;
  configPath: string;
  statePath: string;
  telemetryLog: string;
  hookScript: string;
}

function resolvePaths(workDir: string): PluginPaths {
  const resolvedWorkDir = workDir || process.cwd();
  const evalDir = path.resolve(resolvedWorkDir, ".harness-eval");
  return {
    workDir: resolvedWorkDir,
    evalDir,
    configPath: path.join(evalDir, "topology_config.json"),
    statePath: path.join(evalDir, "state.json"),
    telemetryLog: path.join(evalDir, "telemetry.jsonl"),
    hookScript: path.join(evalDir, "hook_runner.py"),
  };
}

const DEFAULT_PATHS = resolvePaths(process.cwd());

interface McpMemoryStoreBinding {
  store_id: string;
  mcp_server_id: string;
  access: "read" | "read_write";
  mcp_write_scope?: string | null;
}

interface MemoryFlowSpec {
  id: string;
  source_memory_id: string;
  target_memory_id: string;
  flow_type: string;
  trigger: string;
  executor_agent_id?: string | null;
  require_target_write_on_stop?: boolean;
  instructions?: string;
}

const READONLY_MEMORY_BY_AGENT: Record<string, string[]> = __READONLY_MEMORY_BY_AGENT__;
const WRITABLE_MEMORY_BY_AGENT: Record<string, string[]> = __WRITABLE_MEMORY_BY_AGENT__;
const MCP_MEMORY_BY_AGENT: Record<string, McpMemoryStoreBinding[]> = __MCP_MEMORY_BY_AGENT__;
const SHARED_MCP_MEMORY_STORES: McpMemoryStoreBinding[] = __SHARED_MCP_MEMORY_STORES__;
const ALLOW_WRITE_BY_AGENT: Record<string, boolean> = __ALLOW_WRITE_BY_AGENT__;
const ALL_MEMORY_PATHS: string[] = __ALL_MEMORY_PATHS__;
const MEMORY_PATH_TO_STORE_ID: Record<string, string> = __MEMORY_PATH_TO_STORE_ID__;
const COMPACTION_FLUSH_STORES: Array<{ id: string; path: string | null; mcp_server_id?: string | null; mcp_write_scope?: string | null }> = __COMPACTION_FLUSH_STORES__;
const MEMORY_FLOWS: MemoryFlowSpec[] = __MEMORY_FLOWS__;
const CONTEXT_COMPACTION_PCT: number = __CONTEXT_COMPACTION_PCT__;

const WRITE_TOOL_RE = /^(write|edit|patch|multiedit|createfile|write_file|edit_file|apply_patch)$/i;
const READ_TOOL_RE = /^(read|view|read_file|view_file|cat|grep|glob)$/i;
const SHELL_TOOL_RE = /^(bash|run_command|shell|terminal|exec)$/i;
const SHELL_CHAIN_METACHAR_RE = /&&|\|\||[;|`\r\n]|\$\(/;
const SUBAGENT_TOOL_RE = /^(task|subagent|agent|invoke_subagent|dispatch_agent)$/i;
const MCP_WRITE_VERBS = new Set([
  "save", "write", "add", "create", "upsert", "update", "delete", "remove",
  "store", "remember", "append", "set", "patch", "put", "edit", "replace",
  "move", "rename", "modify", "insert", "overwrite",
]);
const MCP_READ_PREFIX_VERBS = new Set([
  "get", "read", "list", "search", "find", "fetch", "show", "view",
  "query", "lookup", "check", "inspect",
]);
const MCP_READ_BRAND_PREFIXES = new Set([
  "obsidian", "vault", "note", "notes", "file", "files", "memory", "kg",
]);
const MCP_TARGET_PATH_KEYS = [
  "path", "filepath", "filePath", "file_path", "filename", "fileName",
  "note_path", "notePath", "target_path", "targetPath",
  "file", "note",
  "source", "source_path", "sourcePath", "old_path", "oldPath",
  "from", "from_path", "fromPath",
  "destination", "destination_path", "destinationPath", "new_path", "newPath",
  "dest", "dest_path", "destPath", "to", "to_path", "toPath",
];
const MCP_TARGET_LIST_KEYS = ["paths", "files"];

let CACHED_PATH_PYTHON: string | null | undefined = undefined;

function findPythonBinary(workDir: string): string | null {
  const localCandidates = [
    path.join(workDir, ".venv", "Scripts", "python.exe"),
    path.join(workDir, ".venv", "bin", "python"),
    path.join(workDir, "backend", ".venv", "Scripts", "python.exe"),
    path.join(workDir, "backend", ".venv", "bin", "python"),
  ];
  for (const cand of localCandidates) {
    if (fs.existsSync(cand)) {
      return cand;
    }
  }
  if (CACHED_PATH_PYTHON !== undefined) {
    return CACHED_PATH_PYTHON;
  }
  const probeNames = process.platform === "win32" ? ["python", "python3"] : ["python3", "python"];
  for (const binName of probeNames) {
    try {
      const probe = spawnSync(binName, ["--version"], {
        encoding: "utf-8",
        timeout: 2000,
        windowsHide: true,
      });
      if (!probe.error && probe.status === 0) {
        CACHED_PATH_PYTHON = binName;
        return binName;
      }
    } catch {}
  }
  CACHED_PATH_PYTHON = null;
  return null;
}

interface HookRunnerResult {
  available: boolean;
  status: number;
  stdout: string;
  stderr: string;
}

function runHookRunner(
  eventName: string,
  payload: Record<string, any>,
  paths: PluginPaths,
): HookRunnerResult {
  if (!fs.existsSync(paths.hookScript)) {
    return { available: false, status: -1, stdout: "", stderr: "" };
  }
  const pyBin = findPythonBinary(paths.workDir);
  if (!pyBin) {
    return { available: false, status: -1, stdout: "", stderr: "" };
  }
  try {
    const res = spawnSync(pyBin, [paths.hookScript, eventName], {
      cwd: paths.workDir,
      input: JSON.stringify(payload || {}),
      encoding: "utf-8",
      timeout: 15000,
      windowsHide: true,
    });
    if (res.error) {
      return { available: false, status: -1, stdout: "", stderr: String(res.error) };
    }
    return {
      available: true,
      status: typeof res.status === "number" ? res.status : 0,
      stdout: res.stdout || "",
      stderr: res.stderr || "",
    };
  } catch (err) {
    return { available: false, status: -1, stdout: "", stderr: String(err) };
  }
}

function readJson(filePath: string, fallback: Record<string, any>): Record<string, any> {
  try {
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, "utf-8"));
    }
  } catch {}
  return fallback;
}

function writeJson(filePath: string, data: Record<string, any>): void {
  try {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, JSON.stringify(data, null, 2), "utf-8");
  } catch {}
}

function toRecord(val: unknown): Record<string, any> {
  if (val && typeof val === "object" && !Array.isArray(val)) {
    return val as Record<string, any>;
  }
  return {};
}

function resolveActiveAgent(
  eventAgent: unknown,
  state: Record<string, any>,
  orchId: string,
  cfg: Record<string, any>,
): string {
  if (typeof eventAgent === "string") {
    const trimmed = eventAgent.trim().replace(/^@/, "");
    if (trimmed) {
      const subagents = toRecord(cfg.subagents);
      if (
        trimmed === orchId ||
        Object.prototype.hasOwnProperty.call(ALLOW_WRITE_BY_AGENT, trimmed) ||
        Object.prototype.hasOwnProperty.call(subagents, trimmed)
      ) {
        return trimmed;
      }
    }
  }
  return state.active_agent || orchId;
}

function detectTargetSubagent(
  toolName: string,
  toolInput: Record<string, any>,
  subagents: Record<string, any>,
): string | null {
  if (!SUBAGENT_TOOL_RE.test((toolName || "").trim())) return null;
  const candidateKeys = [
    "subagent_type",
    "agent",
    "agent_id",
    "subagent",
    "name",
    "Name",
    "TypeName",
    "recipient",
    "target",
    "target_agent",
    "Role",
  ];
  for (const key of candidateKeys) {
    const val = toolInput?.[key];
    if (typeof val === "string") {
      const cleaned = val.trim().replace(/^@/, "");
      if (cleaned && Object.prototype.hasOwnProperty.call(subagents, cleaned)) {
        return cleaned;
      }
    }
  }
  const rawArgs = JSON.stringify(toolInput || {}).toLowerCase();
  for (const saId of Object.keys(subagents)) {
    if (rawArgs.includes(saId.toLowerCase())) {
      return saId;
    }
  }
  return null;
}

function selectTargetEdge(
  edges: Array<Record<string, any>>,
  activeAgent: string,
  delegatedSubagent: string,
  visited: Set<string>,
): Record<string, any> | null {
  const targetEdges = edges.filter((e) => e.target === delegatedSubagent);
  if (targetEdges.length === 0) return null;
  const exact = targetEdges.filter((e) => e.source === activeAgent);
  if (exact.length > 0) return exact[0];
  if (visited.has(delegatedSubagent)) {
    const cyclic = targetEdges.filter(
      (e) => e.edge_type === "loopback" || e.edge_type === "peer" || e.edge_type === "tool_signal" || e.required === false,
    );
    if (cyclic.length > 0) return cyclic[0];
  }
  return targetEdges[0];
}

function normalizeRelPath(args: Record<string, any> | undefined, workDir: string = process.cwd()): string | null {
  if (!args || typeof args !== "object") return null;
  const raw = args.filePath || args.file_path || args.path || args.target_file || args.filename || args.file;
  if (typeof raw !== "string" || !raw.trim()) return null;
  let rel = raw.trim().replace(/\\/g, "/");
  const cwdNorm = (workDir || process.cwd()).replace(/\\/g, "/").replace(/\/+$/, "");
  if (cwdNorm && rel.toLowerCase().startsWith(cwdNorm.toLowerCase() + "/")) {
    rel = rel.slice(cwdNorm.length + 1);
  }
  while (rel.startsWith("./")) rel = rel.slice(2);
  return rel;
}

function matchMemoryPath(relPath: string | null, candidates: string[]): string | null {
  if (!relPath || !Array.isArray(candidates)) return null;
  const norm = relPath.replace(/\\/g, "/").replace(/^\.\/+/, "");
  for (const cand of candidates) {
    const cNorm = String(cand).replace(/\\/g, "/").replace(/^\.\/+/, "");
    if (norm === cNorm || (process.platform === "win32" && norm.toLowerCase() === cNorm.toLowerCase())) {
      return cand;
    }
  }
  return null;
}

function isMcpWriteAction(rawAction: string): boolean {
  if (!rawAction) return false;
  const spaced = rawAction.replace(/([a-z0-9])([A-Z])/g, "$1_$2");
  const tokens = spaced.toLowerCase().match(/[a-z0-9]+/g) || [];
  if (tokens.length === 0) return false;
  if (
    MCP_READ_PREFIX_VERBS.has(tokens[0]) ||
    (tokens.length >= 2 && MCP_READ_BRAND_PREFIXES.has(tokens[0]) && MCP_READ_PREFIX_VERBS.has(tokens[1]))
  ) {
    return false;
  }
  return tokens.some((tok) => MCP_WRITE_VERBS.has(tok));
}

function extractMcpTargetPaths(mcpArgs: Record<string, any> | undefined): string[] {
  if (!mcpArgs || typeof mcpArgs !== "object") return [];
  const targets: string[] = [];
  for (const key of MCP_TARGET_PATH_KEYS) {
    if (Object.prototype.hasOwnProperty.call(mcpArgs, key)) {
      const val = mcpArgs[key];
      if (typeof val === "string") {
        targets.push(val.trim());
      }
    }
  }
  for (const listKey of MCP_TARGET_LIST_KEYS) {
    const arr = mcpArgs[listKey];
    if (Array.isArray(arr)) {
      for (const elem of arr) {
        if (typeof elem === "string") {
          targets.push(elem.trim());
        } else if (elem && typeof elem === "object") {
          targets.push(...extractMcpTargetPaths(elem));
        }
      }
    }
  }
  return targets;
}

function isPathWithinScope(rawPath: string, scope: string): boolean {
  if (typeof rawPath !== "string" || typeof scope !== "string") return false;
  if (rawPath.includes("\0") || scope.includes("\0")) return false;
  let p = rawPath.replace(/\\/g, "/").trim();
  let s = scope.replace(/\\/g, "/").trim();
  if (!p || !s) return false;
  if (p.startsWith("//") || p.startsWith("~") || /^[A-Za-z]:/.test(p)) return false;
  if (s.startsWith("//") || s.startsWith("~") || /^[A-Za-z]:/.test(s)) return false;
  if (p.startsWith("/")) p = p.slice(1);
  if (s.startsWith("/")) s = s.slice(1);
  while (p.startsWith("./")) p = p.slice(2);
  while (s.startsWith("./")) s = s.slice(2);
  if (!p || p.startsWith("~") || /^[A-Za-z]:/.test(p)) return false;
  if (!s || s.startsWith("~") || /^[A-Za-z]:/.test(s)) return false;
  const pParts = p.split("/");
  const sParts = s.split("/");
  if (pParts.some((seg) => seg === ".." || seg.includes(":"))) return false;
  if (sParts.some((seg) => seg === ".." || seg.includes(":"))) return false;
  const normP = pParts.filter((seg) => seg && seg !== ".").join("/").toLowerCase();
  const normS = sParts.filter((seg) => seg && seg !== ".").join("/").toLowerCase();
  if (!normP || !normS) return false;
  return normP === normS || normP.startsWith(normS + "/");
}

function unwrapMcpArgs(args: Record<string, any> | undefined): Record<string, any> {
  if (!args || typeof args !== "object") return {};
  if ("Arguments" in args || "arguments" in args) {
    const raw = args.Arguments !== undefined ? args.Arguments : args.arguments;
    if (raw && typeof raw === "object" && !Array.isArray(raw)) return raw;
    if (typeof raw === "string") {
      try {
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
      } catch {
        return {};
      }
    }
    return {};
  }
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(args)) {
    if (k !== "ServerName" && k !== "server_name" && k !== "ToolName" && k !== "tool_name") {
      out[k] = v;
    }
  }
  return out;
}

function detectMemoryMcp(
  toolName: string,
  activeAgent: string,
  toolArgs: Record<string, any>,
  cfg: Record<string, any>,
): {
  store_id: string;
  mcp_server_id: string;
  access: "read" | "read_write";
  mcp_write_scope?: string | null;
  isWrite: boolean;
  mcpArgs: Record<string, any>;
} | null {
  const rawTool = (toolName || "").trim();
  const tLower = rawTool.toLowerCase();
  const archIdLower = String(cfg.architecture_id || "").trim().toLowerCase();
  const agentBindings = MCP_MEMORY_BY_AGENT[activeAgent] || [];
  const candidates: McpMemoryStoreBinding[] = [...agentBindings, ...SHARED_MCP_MEMORY_STORES];
  if (candidates.length === 0) return null;

  let serverLower = "";
  let rawAction = "";
  let mcpArgs: Record<string, any> = toolArgs || {};

  if (tLower === "call_mcp_tool") {
    serverLower = String(toolArgs.ServerName || toolArgs.server_name || "").trim().toLowerCase();
    rawAction = String(toolArgs.ToolName || toolArgs.tool_name || "").trim();
    mcpArgs = unwrapMcpArgs(toolArgs);
  } else if (tLower.startsWith("mcp__")) {
    const rest = rawTool.slice(5);
    const idx = rest.lastIndexOf("__");
    if (idx <= 0) return null;
    serverLower = rest.slice(0, idx).toLowerCase();
    rawAction = rest.slice(idx + 2);
  } else {
    const knownServers = Array.from(
      new Set(candidates.map((c) => String(c.mcp_server_id || "").trim().toLowerCase()).filter(Boolean)),
    ).sort((a, b) => b.length - a.length);
    for (const srv of knownServers) {
      const prefixes = [`${srv}_`, `${srv}-`, `${srv}:`];
      if (archIdLower) {
        for (const sep of ["_", "-", ":"]) {
          prefixes.push(`${archIdLower}_${srv}${sep}`);
          prefixes.push(`${archIdLower}-${srv}${sep}`);
        }
      }
      for (const pref of prefixes) {
        if (tLower.startsWith(pref) && rawTool.length > pref.length) {
          serverLower = srv;
          rawAction = rawTool.slice(pref.length);
          break;
        }
      }
      if (serverLower) break;
    }
  }

  if (!serverLower) return null;
  const isWrite = isMcpWriteAction(rawAction);
  for (const item of candidates) {
    const srv = String(item.mcp_server_id || "").trim().toLowerCase();
    if (!srv) continue;
    const matches =
      serverLower === srv ||
      (archIdLower && (serverLower === `${archIdLower}_${srv}` || serverLower === `${archIdLower}-${srv}`)) ||
      serverLower.endsWith(`_${srv}`) ||
      serverLower.endsWith(`-${srv}`);
    if (matches) {
      return {
        store_id: item.store_id,
        mcp_server_id: item.mcp_server_id,
        access: item.access,
        mcp_write_scope: item.mcp_write_scope,
        isWrite,
        mcpArgs,
      };
    }
  }
  return null;
}

async function postOrLogTelemetry(
  cfg: Record<string, any>,
  eventPayload: Record<string, any>,
  paths: PluginPaths = DEFAULT_PATHS,
) {
  try {
    fs.mkdirSync(paths.evalDir, { recursive: true });
    fs.appendFileSync(paths.telemetryLog, JSON.stringify(eventPayload) + "\n", "utf-8");
  } catch {}

  if (cfg.server_url && cfg.run_id && cfg.run_id !== "preview-run") {
    try {
      await fetch(`${cfg.server_url}/api/runs/${cfg.run_id}/telemetry`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(eventPayload),
      });
    } catch {}
  }
}

function defaultState(cfg: Record<string, any>, orchId: string): Record<string, any> {
  return {
    run_id: cfg.run_id || "deployed-run",
    active_agent: orchId,
    visited_nodes: [orchId],
    edge_counts: {},
    tool_calls_count: 0,
    violations_blocked: 0,
    iterations: 0,
    repair_cycles: 0,
    peer_handoffs: 0,
    debate_rounds: 0,
    written_memory_store_ids: [],
  };
}

async function emitFallbackTelemetry(
  eventType: string,
  toolName: string,
  toolInput: Record<string, any>,
  extraMeta?: Record<string, any>,
  customMessage?: string,
  statusOverride?: string,
  paths: PluginPaths = DEFAULT_PATHS,
  agentOverride?: string,
) {
  const cfg = readJson(paths.configPath, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  const state = readJson(paths.statePath, defaultState(cfg, orchId));
  const activeAgent = agentOverride || state.active_agent || orchId;

  if (eventType === "PreToolUse") {
    state.tool_calls_count = (state.tool_calls_count || 0) + 1;
  } else if (eventType === "TopologyViolation") {
    state.violations_blocked = (state.violations_blocked || 0) + 1;
  }
  writeJson(paths.statePath, state);

  const eventPayload: Record<string, any> = {
    run_id: cfg.run_id || "deployed-run",
    timestamp: new Date().toISOString(),
    source: "hook",
    event_type: eventType,
    agent_id: activeAgent,
    tool_name: toolName || null,
    tool_input: toolInput || {},
    status: statusOverride || "ok",
    duration_ms: 0,
    input_tokens: 0,
    output_tokens: 0,
    message: customMessage || `Executed tool ${toolName}`,
  };
  if (extraMeta && Object.keys(extraMeta).length > 0) {
    eventPayload.metadata = extraMeta;
  }
  await postOrLogTelemetry(cfg, eventPayload, paths);
}

async function handlePreToolUseFallback(
  toolName: string,
  toolArgs: Record<string, any>,
  agentHint: string | undefined,
  paths: PluginPaths,
) {
  const cfg = readJson(paths.configPath, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  const state = readJson(paths.statePath, defaultState(cfg, orchId));
  state.edge_counts = toRecord(state.edge_counts);
  if (!Array.isArray(state.visited_nodes)) state.visited_nodes = [orchId];
  const activeAgent = resolveActiveAgent(agentHint, state, orchId, cfg);
  const enforce = cfg.enforcement_mode !== "prompt";
  const subagents = toRecord(cfg.subagents);
  const pattern = String(cfg.pattern || "generator-verifier-loop");
  const patternCfg = toRecord(cfg.pattern_config);
  const edges: Array<Record<string, any>> = Array.isArray(cfg.edges) ? cfg.edges : [];

  const delegatedSubagent = detectTargetSubagent(toolName, toolArgs, subagents);
  if (delegatedSubagent) {
    const visited = new Set<string>(state.visited_nodes);
    const targetEdge = edges.length > 0 ? selectTargetEdge(edges, activeAgent, delegatedSubagent, visited) : null;

    if (enforce && edges.length > 0 && SUBAGENT_TOOL_RE.test(toolName)) {
      if (pattern === "swarm-p2p") {
        const nextHandoffs = Number(state.peer_handoffs || 0) + 1;
        state.peer_handoffs = nextHandoffs;
        const maxHandoffs = Number(patternCfg.max_peer_handoffs || 8);
        if (patternCfg.deadlock_guard !== false && nextHandoffs > maxHandoffs) {
          const msg = `[HarnessForge Swarm Deadlock Guard] Max peer handoffs (${maxHandoffs}) exceeded on transition -> \`${delegatedSubagent}\`.`;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }
      } else if (targetEdge) {
        const targetOrder = Number(targetEdge.order || 1);
        const edgeId = String(targetEdge.id || `e_${delegatedSubagent}`);
        let maxLoops = Number(targetEdge.max_loops || 3);
        const currentLoops = Number(state.edge_counts[edgeId] || 0);

        if (pattern === "gated-verification") {
          const gateVisited = Array.from(visited).some((v) => v.toLowerCase().includes("gate"));
          const isRem = targetEdge.edge_type === "loopback" || (visited.has(delegatedSubagent) && gateVisited && !delegatedSubagent.toLowerCase().includes("gate"));
          if (isRem) {
            const maxIter = Number(patternCfg.max_iterations || 5);
            const currIter = Number(state.iterations || 0);
            if (currIter >= maxIter) {
              const msg = `[HarnessForge Gated Verification] Max iterations (${maxIter}) reached for \`${delegatedSubagent}\`.`;
              await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
              throw new Error(msg);
            }
            state.iterations = currIter + 1;
            maxLoops = Math.max(maxLoops, maxIter);
          }
        } else if (pattern === "debate-consensus") {
          const isDebateRepeat = targetEdge.edge_type === "loopback" || (visited.has(delegatedSubagent) && (targetEdge.edge_type === "peer" || targetEdge.edge_type === "loopback"));
          if (isDebateRepeat) {
            const maxRounds = Number(patternCfg.max_debate_rounds || 3);
            const currRounds = Number(state.debate_rounds || 0);
            if (currRounds >= maxRounds) {
              const msg = `[HarnessForge Debate Guard] Max debate rounds (${maxRounds}) exceeded for \`${delegatedSubagent}\`.`;
              await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
              throw new Error(msg);
            }
            state.debate_rounds = currRounds + 1;
            maxLoops = Math.max(maxLoops, maxRounds);
          }
        } else if (pattern === "neuro-symbolic") {
          const harnessVisited = Array.from(visited).some((v) => v.toLowerCase().includes("harness"));
          const isRepair = targetEdge.edge_type === "tool_signal" || (visited.has(delegatedSubagent) && harnessVisited && !delegatedSubagent.toLowerCase().includes("harness"));
          if (isRepair) {
            const maxCycles = Number(patternCfg.max_repair_cycles || 5);
            const currCycles = Number(state.repair_cycles || 0);
            if (currCycles >= maxCycles) {
              const msg = `[HarnessForge Neuro-Symbolic Guard] Max repair cycles (${maxCycles}) exceeded for \`${delegatedSubagent}\`.`;
              await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
              throw new Error(msg);
            }
            state.repair_cycles = currCycles + 1;
            maxLoops = Math.max(maxLoops, maxCycles);
          }
        }

        if (currentLoops >= maxLoops) {
          const msg = `[HarnessForge Topology Guard] Max loop count (${maxLoops}) exceeded for transition -> \`${delegatedSubagent}\`.`;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }

        const isCyclic =
          targetEdge.edge_type === "loopback" ||
          targetEdge.edge_type === "tool_signal" ||
          targetEdge.edge_type === "gate_escalate" ||
          (targetEdge.required === false && visited.has(delegatedSubagent));
        const isParallel = pattern === "orchestrator-workers" || pattern === "planner-worker" || pattern === "parallel-swarm";
        const upstreamFeeders = new Set(
          edges.filter((e) => e.target === delegatedSubagent && e.required !== false).map((e) => e.source),
        );

        if (!isCyclic) {
          for (const prior of edges) {
            if (Number(prior.order || 1) < targetOrder && prior.required !== false) {
              const reqTarget = String(prior.target || "");
              if (reqTarget && Object.prototype.hasOwnProperty.call(subagents, reqTarget) && !visited.has(reqTarget)) {
                if (isParallel) {
                  const isDep = reqTarget === targetEdge.source || upstreamFeeders.has(reqTarget) || prior.target === delegatedSubagent;
                  if (!isDep) continue;
                }
                const msg = `[HarnessForge Topology Guard] Out-of-order subagent call blocked: Cannot invoke \`${delegatedSubagent}\` (Step ${targetOrder}) before required subagent \`${reqTarget}\` (Step ${prior.order}) has run.`;
                await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
                throw new Error(msg);
              }
            }
          }
        }

        state.edge_counts[edgeId] = currentLoops + 1;
      }
    }

    state.active_agent = delegatedSubagent;
    if (!state.visited_nodes.includes(delegatedSubagent)) {
      state.visited_nodes.push(delegatedSubagent);
    }
    writeJson(paths.statePath, state);
    await emitFallbackTelemetry("SubagentStart", toolName, toolArgs, undefined, `Handoff to subagent \`${delegatedSubagent}\``, "ok", paths, delegatedSubagent);
    return;
  }

  const relPath = normalizeRelPath(toolArgs, paths.workDir);
  if (enforce && WRITE_TOOL_RE.test(toolName)) {
    const roMatched = matchMemoryPath(relPath, READONLY_MEMORY_BY_AGENT[activeAgent] || []);
    if (roMatched) {
      const msg = `[HarnessForge Memory Guard] Agent ${activeAgent} has read-only access to ${roMatched}`;
      await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, { memory_write_blocked: true, memory_path: roMatched }, msg, "blocked", paths, activeAgent);
      throw new Error(msg);
    }
    const rwMatched = matchMemoryPath(relPath, WRITABLE_MEMORY_BY_AGENT[activeAgent] || []);
    if (!rwMatched && ALLOW_WRITE_BY_AGENT[activeAgent] === false) {
      const msg = `[HarnessForge Guardrail] Agent ${activeAgent} has allow_write=false and cannot invoke ${toolName}`;
      await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
      throw new Error(msg);
    }
  }

  if (enforce) {
    const mcpMem = detectMemoryMcp(toolName, activeAgent, toolArgs, cfg);
    if (mcpMem && mcpMem.isWrite) {
      if (mcpMem.access === "read") {
        const msg = `[HarnessForge Memory Guard] Agent ${activeAgent} has read-only access to MCP memory store ${mcpMem.store_id} and cannot invoke ${toolName}`;
        await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, { memory_write_blocked: true, memory_store_id: mcpMem.store_id }, msg, "blocked", paths, activeAgent);
        throw new Error(msg);
      }
      if (mcpMem.mcp_write_scope) {
        const targets = extractMcpTargetPaths(mcpMem.mcpArgs);
        if (targets.length === 0 || targets.some((p) => !isPathWithinScope(p, mcpMem.mcp_write_scope!))) {
          const msg = `[HarnessForge Memory Scope Guard] MCP write to store ${mcpMem.store_id} via ${toolName} must target explicit path(s) inside ${mcpMem.mcp_write_scope}/`;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, { memory_write_blocked: true, memory_store_id: mcpMem.store_id, mcp_write_scope: mcpMem.mcp_write_scope }, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }
      }
    }

    if (SHELL_TOOL_RE.test(toolName)) {
      const agentCfg = activeAgent === orchId ? toRecord(cfg.orchestrator) : toRecord(subagents[activeAgent]);
      if (agentCfg.allow_shell === false) {
        const msg = `[HarnessForge Guardrail] Agent \`${activeAgent}\` has \`allow_shell: false\`.`;
        await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
        throw new Error(msg);
      }
      const cmdStr = String(toolArgs.command || toolArgs.CommandLine || toolArgs.cmd || toolArgs.script || "").trim();
      const blockedCmds: string[] = Array.isArray(agentCfg.blocked_commands) ? agentCfg.blocked_commands : [];
      for (const bSub of blockedCmds) {
        if (bSub && cmdStr.includes(bSub)) {
          const msg = `[HarnessForge Guardrail] Blocked dangerous command substring: \`${bSub}\``;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }
      }
      const allowedCmds: string[] = Array.isArray(agentCfg.allowed_commands) ? agentCfg.allowed_commands.map((c: unknown) => String(c || "").trim()).filter(Boolean) : [];
      if (allowedCmds.length > 0 && cmdStr) {
        if (SHELL_CHAIN_METACHAR_RE.test(cmdStr)) {
          const msg = `[HarnessForge Guardrail] Agent \`${activeAgent}\` command contains disallowed shell chaining/subshell metacharacters under allowed_commands allowlist.`;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }
        const permitted = allowedCmds.some(
          (pref) => cmdStr === pref || cmdStr.startsWith(pref + " ") || cmdStr.startsWith(pref + "\t"),
        );
        if (!permitted) {
          const msg = `[HarnessForge Guardrail] Agent \`${activeAgent}\` command \`${cmdStr}\` is not in allowed_commands.`;
          await emitFallbackTelemetry("TopologyViolation", toolName, toolArgs, undefined, msg, "blocked", paths, activeAgent);
          throw new Error(msg);
        }
      }
    }
  }

  await emitFallbackTelemetry("PreToolUse", toolName, toolArgs, undefined, undefined, "ok", paths, activeAgent);
}

async function handlePostToolUseFallback(
  toolName: string,
  toolArgs: Record<string, any>,
  agentHint: string | undefined,
  paths: PluginPaths,
) {
  const cfg = readJson(paths.configPath, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  const state = readJson(paths.statePath, defaultState(cfg, orchId));
  const subagents = toRecord(cfg.subagents);

  if (SUBAGENT_TOOL_RE.test(toolName)) {
    const finishedAgent = detectTargetSubagent(toolName, toolArgs, subagents) || state.active_agent || orchId;
    state.active_agent = orchId;
    writeJson(paths.statePath, state);
    await emitFallbackTelemetry("SubagentStop", toolName, toolArgs, undefined, `Subagent \`${finishedAgent}\` completed delegation`, "ok", paths, finishedAgent);
    return;
  }

  const activeAgent = resolveActiveAgent(agentHint, state, orchId, cfg);
  const relPath = normalizeRelPath(toolArgs, paths.workDir);
  let memMeta: Record<string, any> | undefined;

  if (WRITE_TOOL_RE.test(toolName)) {
    const matched =
      matchMemoryPath(relPath, WRITABLE_MEMORY_BY_AGENT[activeAgent] || []) ||
      matchMemoryPath(relPath, ALL_MEMORY_PATHS);
    if (matched) {
      memMeta = {
        memory_write: true,
        memory_path: matched,
        ...(MEMORY_PATH_TO_STORE_ID[matched] ? { memory_store_id: MEMORY_PATH_TO_STORE_ID[matched] } : {}),
      };
    }
  } else if (READ_TOOL_RE.test(toolName)) {
    const matched = matchMemoryPath(relPath, ALL_MEMORY_PATHS);
    if (matched) {
      memMeta = {
        memory_read: true,
        memory_path: matched,
        ...(MEMORY_PATH_TO_STORE_ID[matched] ? { memory_store_id: MEMORY_PATH_TO_STORE_ID[matched] } : {}),
      };
    }
  } else {
    const mcpMem = detectMemoryMcp(toolName, activeAgent, toolArgs, cfg);
    if (mcpMem) {
      const targets = extractMcpTargetPaths(mcpMem.mcpArgs);
      memMeta = {
        [mcpMem.isWrite ? "memory_write" : "memory_read"]: true,
        memory_store_id: mcpMem.store_id,
        ...(targets.length > 0 ? { memory_path: targets[0] } : {}),
      };
    }
  }

  if (memMeta?.memory_write && memMeta?.memory_store_id) {
    const writtenList = Array.isArray(state.written_memory_store_ids) ? state.written_memory_store_ids : [];
    const sid = String(memMeta.memory_store_id).trim();
    if (sid && !writtenList.includes(sid)) {
      writtenList.push(sid);
      state.written_memory_store_ids = writtenList;
      writeJson(paths.statePath, state);
    }
  }

  await emitFallbackTelemetry("PostToolUse", toolName, toolArgs, memMeta, undefined, "ok", paths, activeAgent);
}

async function handlePreCompactFallback(
  agentHint: string | undefined,
  paths: PluginPaths,
): Promise<string> {
  const cfg = readJson(paths.configPath, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  const state = readJson(paths.statePath, defaultState(cfg, orchId));
  const activeAgent = resolveActiveAgent(agentHint, state, orchId, cfg);
  const storeNames = COMPACTION_FLUSH_STORES.map((s) => {
    if (s.path) return `${s.id} (${s.path})`;
    if (s.mcp_server_id) {
      const scopePart = s.mcp_write_scope ? ` (${s.mcp_write_scope}/)` : "";
      return `${s.id} (MCP:${s.mcp_server_id}${scopePart})`;
    }
    return s.id;
  });
  const compactFlows = MEMORY_FLOWS.filter(
    (f) => f.trigger === "on_compact" || f.trigger === "on_stop_or_compact",
  );
  const flowReminders = compactFlows.map(
    (f) => `${f.source_memory_id} -> ${f.target_memory_id} (${f.flow_type || "promote"})`,
  );
  const parts: string[] = [];
  if (storeNames.length > 0) {
    parts.push(`Flush unsaved durable learnings to: ${storeNames.join(", ")}.`);
  }
  if (flowReminders.length > 0) {
    parts.push(`Execute memory flows: ${flowReminders.join(", ")}.`);
  }
  const summaryMsg =
    parts.length > 0
      ? `[HarnessForge PreCompact] Context threshold ${CONTEXT_COMPACTION_PCT}% reached. ${parts.join(" ")}`
      : `[HarnessForge PreCompact] Context threshold ${CONTEXT_COMPACTION_PCT}% reached.`;
  await emitFallbackTelemetry(
    "PreCompact",
    "compaction",
    {},
    {
      context_compaction_threshold_pct: CONTEXT_COMPACTION_PCT,
      flush_stores: COMPACTION_FLUSH_STORES,
      ...(compactFlows.length > 0 ? { memory_flows: compactFlows } : {}),
    },
    summaryMsg,
    "info",
    paths,
    activeAgent,
  );
  return summaryMsg;
}

async function handleStopFallback(paths: PluginPaths): Promise<void> {
  const cfg = readJson(paths.configPath, {});
  const orchId = cfg.orchestrator?.id || cfg.entry_node || "root_orchestrator";
  await emitFallbackTelemetry("SessionStop", "", {}, undefined, "Harness session completed", "ok", paths, orchId);
}
'''

_TS_V1_EXPORT = r'''
export const HarnessForgeEvalPlugin = async ({ directory }: { directory?: string } = {}) => {
  const paths = resolvePaths(directory || process.cwd());
  const callCache = new Map<string, { args: Record<string, any>; agent?: string }>();
  let turnSeq = 0;
  let lastHandledStopSeq = 0;
  let lastUserPrompt = "";

  return {
    "tool.execute.before": async (input: Record<string, any>, output: Record<string, any>) => {
      turnSeq += 1;
      const toolName = String(input?.tool || "");
      const toolArgs = toRecord(output?.args ?? input?.args ?? input?.input);
      const agentHint =
        typeof (input?.agent ?? output?.agent) === "string" ? (input?.agent ?? output?.agent) : undefined;
      const callId = typeof input?.callID === "string" ? input.callID : "";
      if (callId) {
        if (callCache.size > 200) callCache.clear();
        callCache.set(callId, { args: toolArgs, agent: agentHint });
      }
      const hookRes = runHookRunner("PreToolUse", { tool: toolName, input: toolArgs, agent: agentHint }, paths);
      if (hookRes.available) {
        if (hookRes.status === 2) {
          throw new Error((hookRes.stderr || "").trim() || "Blocked by HarnessForge hook");
        }
        return;
      }
      await handlePreToolUseFallback(toolName, toolArgs, agentHint, paths);
    },

    "tool.execute.after": async (input: Record<string, any>, output: Record<string, any>) => {
      const toolName = String(input?.tool || "");
      const callId = typeof input?.callID === "string" ? input.callID : "";
      const cached = callId ? callCache.get(callId) : undefined;
      if (callId) callCache.delete(callId);
      const rawArgs = input?.args ?? output?.args ?? output?.metadata?.args ?? input?.input ?? cached?.args;
      const toolArgs = toRecord(rawArgs);
      const agentHint = typeof input?.agent === "string" ? input.agent : cached?.agent;
      const hookRes = runHookRunner("PostToolUse", { tool: toolName, input: toolArgs, agent: agentHint }, paths);
      if (hookRes.available) {
        return;
      }
      await handlePostToolUseFallback(toolName, toolArgs, agentHint, paths);
    },

    "experimental.session.compacting": async (input: Record<string, any>, output: Record<string, any>) => {
      const agentHint = typeof input?.agent === "string" ? input.agent : undefined;
      const hookRes = runHookRunner("PreCompact", { agent: agentHint }, paths);
      if (hookRes.available) {
        try {
          const parsed = JSON.parse((hookRes.stdout || "").trim() || "{}");
          const ctxText = parsed?.additionalContext || parsed?.systemMessage;
          if (ctxText && output && Array.isArray(output.context)) {
            output.context.push(ctxText);
          }
        } catch {}
        return;
      }
      const fallbackMsg = await handlePreCompactFallback(agentHint, paths);
      if (fallbackMsg && output && Array.isArray(output.context)) {
        output.context.push(fallbackMsg);
      }
    },

    event: async ({ event }: { event?: Record<string, any> } = {}) => {
      const evType = String(event?.type || "");
      const props = toRecord(event?.properties);
      const nextPrompt =
        typeof props.prompt === "string" && props.prompt.trim()
          ? props.prompt
          : typeof props.text === "string" && props.role === "user" && props.text.trim()
            ? props.text
            : null;
      if (nextPrompt !== null) {
        if (nextPrompt !== lastUserPrompt || turnSeq === lastHandledStopSeq) {
          turnSeq += 1;
        }
        lastUserPrompt = nextPrompt;
      }
      if (evType !== "session.idle") return;
      if (lastHandledStopSeq === turnSeq) return;
      lastHandledStopSeq = turnSeq;
      const hookRes = runHookRunner("Stop", { lastUserInput: lastUserPrompt }, paths);
      if (hookRes.available) {
        return;
      }
      await handleStopFallback(paths);
    },
  };
};
'''

_TS_V2_EXPORT = r'''
export default {
  id: "harness-eval-telemetry",
  async setup(ctx: {
    location?: { directory?: string };
    tool?: {
      hook: (
        name: "execute.before" | "execute.after",
        cb: (event: Record<string, any>) => Promise<void> | void,
      ) => Promise<unknown>;
    };
    session?: {
      hook: (
        name: string,
        cb: (event: Record<string, any>) => Promise<void> | void,
      ) => Promise<unknown>;
    };
    event?: { subscribe?: (cb: (event: any) => Promise<void> | void) => unknown };
    events?: { subscribe?: (cb: (event: any) => Promise<void> | void) => unknown };
    bus?: { subscribe?: (cb: (event: any) => Promise<void> | void) => unknown };
  }) {
    const paths = resolvePaths(ctx?.location?.directory || process.cwd());
    let turnSeq = 0;
    let lastHandledStopSeq = 0;
    let lastUserPrompt = "";

    const handleStop = async (event: Record<string, any> | undefined, allowThrow: boolean) => {
      const userInput = String(event?.lastUserInput || event?.prompt || lastUserPrompt || "");
      if (turnSeq === lastHandledStopSeq) {
        if (!userInput.trim() || !allowThrow) return;
        turnSeq += 1;
      }
      lastHandledStopSeq = turnSeq;
      const hookRes = runHookRunner("Stop", { lastUserInput: userInput }, paths);
      if (hookRes.available) {
        if (allowThrow && hookRes.status === 2) {
          throw new Error((hookRes.stderr || "").trim() || "Blocked by HarnessForge Stop hook");
        }
        return;
      }
      await handleStopFallback(paths);
    };

    if (ctx?.tool?.hook) {
      await ctx.tool.hook("execute.before", async (event: Record<string, any>) => {
        turnSeq += 1;
        const toolName = String(event?.tool || "");
        const toolArgs = toRecord(event?.input);
        const agentHint = typeof event?.agent === "string" ? event.agent : undefined;
        const hookRes = runHookRunner("PreToolUse", { tool: toolName, input: toolArgs, agent: agentHint }, paths);
        if (hookRes.available) {
          if (hookRes.status === 2) {
            throw new Error((hookRes.stderr || "").trim() || "Blocked by HarnessForge hook");
          }
          return;
        }
        await handlePreToolUseFallback(toolName, toolArgs, agentHint, paths);
      });

      await ctx.tool.hook("execute.after", async (event: Record<string, any>) => {
        const toolName = String(event?.tool || "");
        const toolArgs = toRecord(event?.input);
        const agentHint = typeof event?.agent === "string" ? event.agent : undefined;
        const hookRes = runHookRunner("PostToolUse", { tool: toolName, input: toolArgs, agent: agentHint }, paths);
        if (hookRes.available) {
          return;
        }
        await handlePostToolUseFallback(toolName, toolArgs, agentHint, paths);
      });
    }

    if (ctx?.session?.hook) {
      try {
        await ctx.session.hook("compaction", async (event: Record<string, any>) => {
          const agentHint = typeof event?.agent === "string" ? event.agent : undefined;
          const hookRes = runHookRunner("PreCompact", { agent: agentHint }, paths);
          if (hookRes.available) {
            try {
              const parsed = JSON.parse((hookRes.stdout || "").trim() || "{}");
              const ctxText = parsed?.additionalContext || parsed?.systemMessage;
              if (ctxText && event && Array.isArray(event.system)) {
                event.system.push({ type: "text", text: ctxText });
              }
            } catch {}
            return;
          }
          const fallbackMsg = await handlePreCompactFallback(agentHint, paths);
          if (
            fallbackMsg &&
            event &&
            Array.isArray(event.system) &&
            (COMPACTION_FLUSH_STORES.length > 0 || MEMORY_FLOWS.length > 0)
          ) {
            event.system.push({ type: "text", text: fallbackMsg });
          }
        });
      } catch {}

      try {
        await ctx.session.hook("experimental.stopping", async (event: Record<string, any>) => {
          await handleStop(event, true);
        });
      } catch {}
    }

    const stopEventTypes = new Set([
      "session.idle",
      "session.execution.succeeded",
      "session.execution.failed",
      "session.execution.interrupted",
    ]);
    for (const emitter of [ctx?.event, ctx?.events, ctx?.bus]) {
      if (typeof emitter?.subscribe === "function") {
        try {
          await emitter.subscribe(async (rawEv: any) => {
            const ev = rawEv?.event && typeof rawEv.event === "object" ? rawEv.event : rawEv;
            const evType = String(ev?.type || ev?.event || "");
            if (typeof ev?.properties?.prompt === "string" && ev.properties.prompt.trim()) {
              const observedPrompt = ev.properties.prompt;
              if (observedPrompt !== lastUserPrompt || turnSeq === lastHandledStopSeq) {
                turnSeq += 1;
              }
              lastUserPrompt = observedPrompt;
            }
            if (stopEventTypes.has(evType)) {
              await handleStop(ev, false);
            }
          });
        } catch {}
      }
    }
  },
};
'''


class OpenCodeAdapter(HarnessAdapter):
    harness_type: HarnessType = "opencode"
    opencode_version: Literal["v1", "v2"] = "v1"

    def compile(
        self,
        blueprint: AgentArchitecture,
        run_id: str = "preview-run",
        server_url: str = "http://127.0.0.1:8765",
        workspace_dir: Optional[str] = None,
        skip_global_mcp_duplicates: bool = True,
    ) -> CompilationResult:
        files: List[CompiledFile] = []
        is_v2 = self.opencode_version == "v2"
        agent_dir = ".opencode/agents" if is_v2 else ".opencode/agent"
        command_dir = ".opencode/commands" if is_v2 else ".opencode/command"
        plugin_dir = ".opencode/plugins" if is_v2 else ".opencode/plugin"
        plugin_rel_path = f"{plugin_dir}/harness_eval_telemetry.ts"

        from app.commands.catalog import (
            render_command_template,
            resolve_effective_commands,
            resolve_primary_entry_agent,
            sanitize_command_slug,
        )
        from app.compilers.base import (
            build_opencode_local_command,
            detect_memory_grant_contradictions,
            find_missing_skill_references,
            find_skill_filename_warnings,
            get_harness_models_config,
            load_skill_bundle_files,
            render_subagent_system_prompt_body,
            resolve_compiled_mcp_registry,
            resolve_effective_skill_slug,
            resolve_effective_skills_with_memory,
            resolve_mcp_args,
            resolve_mcp_command,
            resolve_mcp_cwd,
            resolve_mcp_env,
            resolve_mcp_placeholder,
            upsert_compiled_file,
        )

        blueprint.normalize_topology_edges()
        workflow_edges = blueprint.workflow_handoff_edges()
        registry = resolve_compiled_mcp_registry(blueprint)
        effective_skills, _ = resolve_effective_skills_with_memory(
            blueprint, target_harness=self.harness_type
        )
        emit_playwright_stub = not bool(registry.all_compiled_specs)

        opencode_notes: List[str] = [
            f"Compiled orchestrator & topology contract into AGENTS.md and opencode.json ({self.opencode_version.upper()})",
            f"Generated {len(blueprint.subagents)} subagent(s) in {agent_dir}/",
            f"Generated {plugin_rel_path} for real-time hook enforcement",
        ]
        opencode_notes.extend(detect_memory_grant_contradictions(blueprint))

        # Precompute per-agent memory paths & MCP memory bindings for both agent permission scoping and plugin telemetry
        readonly_memory_by_agent: Dict[str, List[str]] = {}
        writable_memory_by_agent: Dict[str, List[str]] = {}
        readonly_mcp_allowlists_by_agent: Dict[str, Dict[str, Optional[List[str]]]] = {}
        mcp_memory_by_agent: Dict[str, List[Dict[str, Any]]] = {}
        shared_mcp_memory_stores: List[Dict[str, Any]] = []
        allow_write_by_agent: Dict[str, bool] = {}
        all_memory_paths: List[str] = []
        memory_path_to_store_id: Dict[str, str] = {}
        compaction_flush_stores: List[Dict[str, Any]] = []
        seen_flush_keys: set[str] = set()
        registry_by_compiled_id = {entry.compiled_id: entry for entry in registry.entries}

        def _resolve_store_compiled_mcp_id(
            store: MemoryStoreSpec,
            owner_agent_id: Optional[str],
        ) -> Optional[str]:
            compiled_id = registry.compiled_id_for_memory_store(store.id, owner_agent_id=owner_agent_id)
            if compiled_id:
                return compiled_id
            return resolve_memory_mcp_server_id(store)

        for ag in (blueprint.orchestrator, *blueprint.subagents):
            allow_write_by_agent[ag.id] = bool(ag.permissions.allow_write)
            ro_paths: List[str] = []
            rw_paths: List[str] = []
            mcp_stores_for_ag: List[Dict[str, Any]] = []
            mcp_access_sets: Dict[str, set[str]] = {}
            for b in effective_memory_bindings_for_agent(blueprint, ag.id):
                if b.resolved_path:
                    if b.resolved_path not in all_memory_paths:
                        all_memory_paths.append(b.resolved_path)
                    if b.resolved_path not in memory_path_to_store_id:
                        memory_path_to_store_id[b.resolved_path] = b.store.id
                    if b.access == "read_write":
                        if b.resolved_path not in rw_paths:
                            rw_paths.append(b.resolved_path)
                    elif b.resolved_path not in ro_paths:
                        ro_paths.append(b.resolved_path)
                eff_mcp_id = _resolve_store_compiled_mcp_id(b.store, b.owner_agent_id)
                if b.store.backend == "mcp" and eff_mcp_id:
                    mcp_access_sets.setdefault(eff_mcp_id, set()).add(b.access)
                    mcp_stores_for_ag.append(
                        {
                            "store_id": b.store.id,
                            "mcp_server_id": eff_mcp_id,
                            "access": b.access,
                            "mcp_write_scope": b.store.mcp_write_scope,
                        }
                    )
                if b.store.flush_on_compact:
                    fkey = f"{'priv:' + ag.id if b.is_private else 'shared'}:{b.store.id}"
                    if fkey not in seen_flush_keys:
                        seen_flush_keys.add(fkey)
                        compaction_flush_stores.append(
                            {
                                "id": b.store.id,
                                "path": b.resolved_path,
                                "mcp_server_id": eff_mcp_id,
                                "mcp_write_scope": b.store.mcp_write_scope,
                            }
                        )
            ro_mcp_map: Dict[str, Optional[List[str]]] = {}
            for srv_id, accesses in mcp_access_sets.items():
                if "read" in accesses and "read_write" not in accesses:
                    ro_mcp_map[srv_id] = _lookup_readonly_mcp_allowlist(registry_by_compiled_id.get(srv_id))
            readonly_mcp_allowlists_by_agent[ag.id] = ro_mcp_map
            readonly_memory_by_agent[ag.id] = ro_paths
            writable_memory_by_agent[ag.id] = rw_paths
            mcp_memory_by_agent[ag.id] = mcp_stores_for_ag

        # 1. AGENTS.md (Root Orchestrator & Topology Routing Contract)
        agents_md_content = self.render_routing_contract_markdown(blueprint, compiled_registry=registry)
        files.append(
            CompiledFile(
                relative_path="AGENTS.md",
                content=agents_md_content,
                description="OpenCode root AGENTS.md instruction contract & workflow topology",
            )
        )

        # 2. Primary Orchestrator & Subagents -> .opencode/agent(s)/<id>.md
        def _build_agent_mcp_tools(agent_id: str, assigned_shared_ids: List[str]) -> Dict[str, bool]:
            tool_flags: Dict[str, bool] = {}
            assigned_shared = set(assigned_shared_ids)
            agent_compiled_set = set(registry.agent_compiled_ids(agent_id))
            for entry in registry.entries:
                if entry.compiled_id in agent_compiled_set:
                    tool_flags[f"{entry.compiled_id}*"] = True
                elif entry.scope == "independent":
                    tool_flags[f"{entry.compiled_id}*"] = (not assigned_shared) and (len(entry.assigned_agent_ids) == 0)
                else:
                    tool_flags[f"{entry.compiled_id}*"] = False
            return tool_flags

        orch_model = self.resolve_agent_model(blueprint.orchestrator)
        orch_id = blueprint.orchestrator.id
        orch_steps = int(blueprint.orchestrator.budgets.max_turns)
        orch_desc_text = f"{blueprint.orchestrator.name} — {blueprint.orchestrator.role}"
        orch_desc = json.dumps(orch_desc_text)
        orch_perms = blueprint.orchestrator.permissions
        orch_tools_lower = {t.lower() for t in blueprint.orchestrator.tools}
        orch_read = ("read" in orch_tools_lower) or (not orch_tools_lower)
        orch_grep = "grep" in orch_tools_lower
        orch_glob = "glob" in orch_tools_lower
        orch_mcp_tools = _build_agent_mcp_tools(orch_id, blueprint.orchestrator.mcp_servers)
        orch_ro_mcps = readonly_mcp_allowlists_by_agent.get(orch_id, {})
        orch_restricted = (
            (not orch_perms.allow_write)
            or (not orch_perms.allow_shell)
            or (not orch_perms.allow_network)
            or any(v is False for v in orch_mcp_tools.values())
            or bool(orch_ro_mcps)
        )

        orch_rw_paths = writable_memory_by_agent.get(orch_id, [])
        orch_ro_paths = readonly_memory_by_agent.get(orch_id, [])

        agent_config_map: Dict[str, Any] = {}
        if is_v2:
            orch_v2_perms = _build_v2_agent_permissions(
                read_allowed=orch_read,
                grep_allowed=orch_grep,
                glob_allowed=orch_glob,
                subagent_allowed=True,
                allow_write=orch_perms.allow_write,
                allow_shell=orch_perms.allow_shell,
                allowed_commands=orch_perms.allowed_commands,
                blocked_commands=orch_perms.blocked_commands,
                allow_network=orch_perms.allow_network,
                is_restricted=orch_restricted,
                mcp_tools=orch_mcp_tools,
                emit_playwright_stub=emit_playwright_stub,
                writable_memory_paths=orch_rw_paths,
                readonly_memory_paths=orch_ro_paths,
                readonly_mcp_allowlists=orch_ro_mcps,
            )
            orch_md = (
                "---\n"
                f"description: {orch_desc}\n"
                "mode: primary\n"
                f"model: {orch_model}\n"
                f"steps: {orch_steps}\n"
                + _format_v2_yaml_permissions(orch_v2_perms)
                + "---\n\n"
                f"{agents_md_content}\n"
            )
            agent_config_map[orch_id] = {
                "mode": "primary",
                "model": orch_model,
                "steps": orch_steps,
                "description": orch_desc_text,
                "prompt": agents_md_content,
                "permissions": orch_v2_perms,
            }
        else:
            orch_can_use_write = bool(orch_perms.allow_write) or bool(orch_rw_paths)
            orch_v1_tools: Dict[str, bool] = {
                "read": orch_read,
                "grep": orch_grep,
                "glob": orch_glob,
                "write": orch_can_use_write,
                "edit": orch_can_use_write,
                "bash": orch_perms.allow_shell,
                "webfetch": orch_perms.allow_network,
            }
            if orch_restricted:
                orch_v1_tools["execute"] = False
            orch_v1_tools.update(orch_mcp_tools)
            if emit_playwright_stub:
                orch_v1_tools["playwright*"] = False
            orch_v1_perm = _build_v1_agent_permission(
                read_allowed=orch_read,
                grep_allowed=orch_grep,
                glob_allowed=orch_glob,
                allow_write=orch_perms.allow_write,
                allow_shell=orch_perms.allow_shell,
                allow_network=orch_perms.allow_network,
                is_restricted=orch_restricted,
                mcp_tools=orch_mcp_tools,
                emit_playwright_stub=emit_playwright_stub,
                writable_memory_paths=orch_rw_paths,
                readonly_memory_paths=orch_ro_paths,
                readonly_mcp_allowlists=orch_ro_mcps,
            )
            orch_md = (
                "---\n"
                f"description: {orch_desc}\n"
                "mode: primary\n"
                f"model: {orch_model}\n"
                f"steps: {orch_steps}\n"
                + _format_v1_yaml_tools_and_permission(orch_v1_tools, orch_v1_perm)
                + "---\n\n"
                f"{agents_md_content}\n"
            )
            agent_config_map[orch_id] = {
                "mode": "primary",
                "model": orch_model,
                "steps": orch_steps,
                "description": orch_desc_text,
                "prompt": agents_md_content,
                "tools": orch_v1_tools,
                "permission": orch_v1_perm,
            }

        files.append(
            CompiledFile(
                relative_path=f"{agent_dir}/{orch_id}.md",
                content=orch_md,
                description=f"OpenCode primary orchestrator agent `{orch_id}` (selectable via Tab)",
            )
        )

        for sa in blueprint.subagents:
            model_id = self.resolve_agent_model(sa)
            eff_role = blueprint.effective_role_description(sa)
            sa_desc_text = f"{sa.name} — {eff_role}"
            sa_desc = json.dumps(sa_desc_text)
            sa_mcp_tools = _build_agent_mcp_tools(sa.id, sa.mcp_servers)
            sa_ro_mcps = readonly_mcp_allowlists_by_agent.get(sa.id, {})
            sa_prompt_body = render_subagent_system_prompt_body(
                blueprint, sa, model_id, compiled_registry=registry, harness=self.harness_type
            )
            sa_prompt_doc = f"# {sa.name} (`{sa.id}`)\n\n{sa_prompt_body}"
            sa_tools_lower = {t.lower() for t in sa.tools}
            sa_read = ("read" in sa_tools_lower) or (not sa_tools_lower)
            sa_grep = "grep" in sa_tools_lower
            sa_glob = "glob" in sa_tools_lower
            sa_restricted = (
                (not sa.permissions.allow_write)
                or (not sa.permissions.allow_shell)
                or (not sa.permissions.allow_network)
                or any(v is False for v in sa_mcp_tools.values())
                or bool(sa_ro_mcps)
            )
            sa_subagent_allowed = (
                blueprint.topology.pattern in ("swarm-p2p", "debate-consensus")
                and (
                    any(e.source == sa.id and e.edge_type == "peer" for e in workflow_edges)
                    or ("subagent" in sa_tools_lower)
                )
            )

            sa_rw_paths = writable_memory_by_agent.get(sa.id, [])
            sa_ro_paths = readonly_memory_by_agent.get(sa.id, [])

            if is_v2:
                sa_v2_perms = _build_v2_agent_permissions(
                    read_allowed=sa_read,
                    grep_allowed=sa_grep,
                    glob_allowed=sa_glob,
                    subagent_allowed=sa_subagent_allowed,
                    allow_write=sa.permissions.allow_write,
                    allow_shell=sa.permissions.allow_shell,
                    allowed_commands=sa.permissions.allowed_commands,
                    blocked_commands=sa.permissions.blocked_commands,
                    allow_network=sa.permissions.allow_network,
                    is_restricted=sa_restricted,
                    mcp_tools=sa_mcp_tools,
                    emit_playwright_stub=emit_playwright_stub,
                    writable_memory_paths=sa_rw_paths,
                    readonly_memory_paths=sa_ro_paths,
                    readonly_mcp_allowlists=sa_ro_mcps,
                )
                subagent_md = (
                    "---\n"
                    f"description: {sa_desc}\n"
                    "mode: subagent\n"
                    f"model: {model_id}\n"
                    f"steps: {sa.max_turns}\n"
                    + _format_v2_yaml_permissions(sa_v2_perms)
                    + "---\n\n"
                    + sa_prompt_doc
                )
                agent_config_map[sa.id] = {
                    "mode": "subagent",
                    "model": model_id,
                    "steps": sa.max_turns,
                    "description": sa_desc_text,
                    "prompt": sa_prompt_doc,
                    "permissions": sa_v2_perms,
                }
            else:
                sa_can_use_write = bool(sa.permissions.allow_write) or bool(sa_rw_paths)
                sa_v1_tools: Dict[str, bool] = {
                    "read": sa_read,
                    "grep": sa_grep,
                    "glob": sa_glob,
                    "write": sa_can_use_write,
                    "edit": sa_can_use_write,
                    "bash": sa.permissions.allow_shell,
                    "webfetch": sa.permissions.allow_network,
                }
                if sa_restricted:
                    sa_v1_tools["execute"] = False
                sa_v1_tools.update(sa_mcp_tools)
                if emit_playwright_stub:
                    sa_v1_tools["playwright*"] = False
                sa_v1_perm = _build_v1_agent_permission(
                    read_allowed=sa_read,
                    grep_allowed=sa_grep,
                    glob_allowed=sa_glob,
                    allow_write=sa.permissions.allow_write,
                    allow_shell=sa.permissions.allow_shell,
                    allow_network=sa.permissions.allow_network,
                    is_restricted=sa_restricted,
                    mcp_tools=sa_mcp_tools,
                    emit_playwright_stub=emit_playwright_stub,
                    writable_memory_paths=sa_rw_paths,
                    readonly_memory_paths=sa_ro_paths,
                    readonly_mcp_allowlists=sa_ro_mcps,
                )
                subagent_md = (
                    "---\n"
                    f"description: {sa_desc}\n"
                    "mode: subagent\n"
                    f"model: {model_id}\n"
                    f"steps: {sa.max_turns}\n"
                    + _format_v1_yaml_tools_and_permission(sa_v1_tools, sa_v1_perm)
                    + "---\n\n"
                    + sa_prompt_doc
                )
                agent_config_map[sa.id] = {
                    "mode": "subagent",
                    "model": model_id,
                    "steps": sa.max_turns,
                    "description": sa_desc_text,
                    "prompt": sa_prompt_doc,
                    "tools": sa_v1_tools,
                    "permission": sa_v1_perm,
                }

            files.append(
                CompiledFile(
                    relative_path=f"{agent_dir}/{sa.id}.md",
                    content=subagent_md,
                    description=f"OpenCode subagent definition for `{sa.id}` (@subagent callable)",
                )
            )

        # 3. Skills & Commands -> .opencode/skills/<slug>/** + .opencode/command(s)/<slug>.md
        for sk in effective_skills:
            slug = resolve_effective_skill_slug(sk)
            bundle_files, effective_body = load_skill_bundle_files(sk, f".opencode/skills/{slug}")
            files.extend(bundle_files)
            missing_refs = find_missing_skill_references(bundle_files, effective_body)
            if missing_refs:
                opencode_notes.append(
                    f"Warning: skill `{slug}` references missing bundled file(s): {', '.join(missing_refs)}"
                )
            opencode_notes.extend(find_skill_filename_warnings(bundle_files))
            ref_hint = ""
            if len(bundle_files) > 1:
                ref_hint = (
                    f"\n> Skill bundle installed at `.opencode/skills/{slug}/` "
                    f"({len(bundle_files) - 1} supporting reference/script/asset file(s) available relative to that folder).\n\n"
                )
            cmd_md = (
                "---\n"
                f"description: {json.dumps(sk.description)}\n"
                "---\n\n"
                f"{ref_hint}"
                f"{effective_body.strip()}\n"
            )
            files.append(
                CompiledFile(
                    relative_path=f"{command_dir}/{slug}.md",
                    content=cmd_md,
                    description=f"OpenCode custom command `/{slug}`",
                )
            )

        # 3b. Unified Built-In & Custom Slash Commands -> .opencode/command(s)/<c_slug>.md
        effective_commands = resolve_effective_commands(blueprint, include_disabled=False)
        for cmd in effective_commands:
            c_slug = sanitize_command_slug(cmd.id)
            rendered_desc = render_command_template(
                cmd.description,
                blueprint,
                self.harness_type,
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            rendered_prompt = render_command_template(
                cmd.prompt,
                blueprint,
                self.harness_type,
                effective_commands=effective_commands,
                effective_skills=effective_skills,
            )
            fm_lines = ["---", f"description: {json.dumps(rendered_desc)}"]
            primary_agent = resolve_primary_entry_agent(cmd)
            if primary_agent:
                fm_lines.append(f"agent: {primary_agent}")
            fm_lines.append("---")

            callout_block = ""
            if len(cmd.assigned_agents) > 1 or (
                cmd.assigned_agents and cmd.assigned_agents != ([primary_agent] if primary_agent else [])
            ):
                assigned_fmt = ", ".join(f"`{a}`" for a in cmd.assigned_agents)
                callout_block = f"> Assigned Agents: {assigned_fmt}\n\n"

            cmd_md = "\n".join(fm_lines) + "\n\n" + callout_block + rendered_prompt.strip() + "\n"
            cmd_label = "built-in" if cmd.is_builtin else "user-defined"
            upsert_compiled_file(
                files,
                CompiledFile(
                    relative_path=f"{command_dir}/{c_slug}.md",
                    content=cmd_md,
                    description=f"OpenCode {cmd_label} command `/{c_slug}`",
                ),
            )

        # 4. opencode.json (Root config, custom enterprise providers, agent roster, permissions, MCP servers)
        models_cfg = get_harness_models_config()
        custom_providers_list = models_cfg.get("custom_providers", [])
        provider_config_map: Dict[str, Any] = {}
        for prov in custom_providers_list:
            if prov.get("enabled", True) is False:
                continue
            pid = str(prov.get("id", "")).strip()
            base_url = str(prov.get("base_url", "")).strip()
            if not pid or not base_url:
                continue
            prov_options: Dict[str, Any] = {"baseURL": base_url}
            api_key_env = str(prov.get("api_key_env", "")).strip()
            api_key_literal = str(prov.get("api_key", "")).strip()
            if api_key_env:
                prov_options["apiKey"] = f"{{env:{api_key_env}}}"
            elif api_key_literal:
                prov_options["apiKey"] = api_key_literal
            headers = prov.get("headers")
            if isinstance(headers, dict) and headers:
                prov_options["headers"] = headers

            prov_models: Dict[str, Any] = {}
            for raw_m in prov.get("models", []):
                m_id = str(raw_m.get("id") if isinstance(raw_m, dict) else raw_m).strip()
                m_name = str(raw_m.get("name") if isinstance(raw_m, dict) else m_id).strip() or m_id
                if m_id:
                    short_id = m_id[len(pid) + 1 :] if m_id.startswith(f"{pid}/") else m_id
                    prov_models[short_id] = {"name": m_name}

            provider_config_map[pid] = {
                "npm": "@ai-sdk/openai-compatible",
                "name": str(prov.get("name") or pid).strip(),
                "options": prov_options,
                "models": prov_models,
            }

        # Only shared file stores passing should_preload_memory_store() enter opencode.json["instructions"] (V1 & V2 parity);
        # private_memory and skipped stores stay on-demand via /recall, read, and scoped write/edit permissions.
        instruction_files: List[str] = ["AGENTS.md"]
        for m in blueprint.memory_stores:
            eff_p = resolve_effective_memory_path(m)
            if not eff_p or m.backend != "file":
                continue
            preload, preload_note = should_preload_memory_store(m)
            if preload_note and preload_note not in opencode_notes:
                opencode_notes.append(preload_note)
            if preload and eff_p not in instruction_files:
                instruction_files.append(eff_p)

        if is_v2:
            top_v2_permissions: List[Dict[str, str]] = [
                {"action": "read", "resource": "*", "effect": "allow"},
                {"action": "external_directory", "resource": "*", "effect": "ask"},
                {"action": "edit", "resource": "*", "effect": "allow" if orch_perms.allow_write else "deny"},
                {"action": "write", "resource": "*", "effect": "allow" if orch_perms.allow_write else "deny"},
            ]
            if orch_perms.allow_write:
                for ro_path in orch_ro_paths:
                    top_v2_permissions.append({"action": "write", "resource": ro_path, "effect": "deny"})
                    top_v2_permissions.append({"action": "edit", "resource": ro_path, "effect": "deny"})
            else:
                for rw_path in orch_rw_paths:
                    top_v2_permissions.append({"action": "write", "resource": rw_path, "effect": "allow"})
                    top_v2_permissions.append({"action": "edit", "resource": rw_path, "effect": "allow"})
            top_v2_permissions.extend(
                [
                    *_build_shell_v2_rules(
                        allow_shell=orch_perms.allow_shell,
                        allowed_commands=orch_perms.allowed_commands,
                        blocked_commands=orch_perms.blocked_commands,
                    ),
                    {"action": "webfetch", "resource": "*", "effect": "allow" if orch_perms.allow_network else "deny"},
                ]
            )
            opencode_json: Dict[str, Any] = {
                "$schema": "https://opencode.ai/config.json",
                "model": orch_model,
                "default_agent": orch_id,
                "instructions": instruction_files,
                "agents": agent_config_map,
                "permissions": top_v2_permissions,
            }
        else:
            top_v1_write_perm = _build_scoped_v1_write_permission(
                orch_perms.allow_write,
                writable_memory_paths=orch_rw_paths,
                readonly_memory_paths=orch_ro_paths,
            )
            opencode_json = {
                "$schema": "https://opencode.ai/config.json",
                "model": orch_model,
                "instructions": instruction_files,
                "agent": agent_config_map,
                "permission": {
                    "read": "allow",
                    "external_directory": "ask",
                    "write": dict(top_v1_write_perm) if isinstance(top_v1_write_perm, dict) else top_v1_write_perm,
                    "edit": dict(top_v1_write_perm) if isinstance(top_v1_write_perm, dict) else top_v1_write_perm,
                    "bash": "allow" if orch_perms.allow_shell else "deny",
                    "webfetch": "allow" if orch_perms.allow_network else "deny",
                },
            }

        if provider_config_map:
            opencode_json["provider"] = provider_config_map

        if registry.all_compiled_specs:
            mcp_map: Dict[str, Any] = {}
            for srv in registry.all_compiled_specs:
                if srv.transport in ("sse", "http") and srv.url:
                    oc_remote_entry: Dict[str, Any] = {
                        "type": "remote",
                        "url": resolve_mcp_placeholder(srv.url, workspace_dir),
                        "enabled": True,
                    }
                    if srv.headers:
                        oc_remote_entry["headers"] = {
                            k: resolve_mcp_placeholder(v, workspace_dir)
                            for k, v in srv.headers.items()
                        }
                    if srv.timeout is not None:
                        oc_remote_entry["timeout"] = srv.timeout
                    mcp_map[srv.id] = oc_remote_entry
                else:
                    resolved_command = resolve_mcp_command(srv.command, workspace_dir)
                    resolved_args = resolve_mcp_args(srv.args, workspace_dir)
                    resolved_cwd = resolve_mcp_cwd(srv.cwd, workspace_dir)
                    effective_cwd = None if _is_workspace_root_cwd(resolved_cwd, workspace_dir) else resolved_cwd
                    oc_mcp_entry: Dict[str, Any] = {
                        "type": "local",
                        "command": build_opencode_local_command(
                            resolved_command,
                            resolved_args,
                            effective_cwd,
                        ),
                        "enabled": True,
                    }
                    if srv.env:
                        oc_mcp_entry["environment"] = resolve_mcp_env(srv.env, workspace_dir)
                    if srv.timeout is not None:
                        oc_mcp_entry["timeout"] = srv.timeout
                    if effective_cwd:
                        opencode_notes.append(
                            f"OpenCode local MCP `{srv.id}` uses shell-wrapped command emulation for cwd={effective_cwd}"
                        )
                    mcp_map[srv.id] = oc_mcp_entry
        else:
            # Disable global Playwright browser MCP in local workspace runs so agents don't pop up Chrome windows
            mcp_map = {
                "playwright": {
                    "type": "local",
                    "command": ["npx", "@playwright/mcp@latest", "--no-sandbox"],
                    "enabled": False,
                }
            }

        opencode_json["mcp"] = {"servers": mcp_map} if is_v2 else mcp_map

        files.append(
            CompiledFile(
                relative_path="opencode.json",
                content=json.dumps(opencode_json, indent=2),
                description="OpenCode primary configuration file (agents, permissions, instructions, MCP)",
            )
        )

        # 5. OpenCode Plugin -> .opencode/plugin(s)/harness_eval_telemetry.ts
        for m in blueprint.memory_stores:
            eff_p = resolve_effective_memory_path(m)
            eff_mcp_id = _resolve_store_compiled_mcp_id(m, None)
            if eff_p:
                if eff_p not in all_memory_paths:
                    all_memory_paths.append(eff_p)
                if eff_p not in memory_path_to_store_id:
                    memory_path_to_store_id[eff_p] = m.id
            if m.backend == "mcp" and eff_mcp_id:
                shared_mcp_memory_stores.append(
                    {
                        "store_id": m.id,
                        "mcp_server_id": eff_mcp_id,
                        "access": "read_write",
                        "mcp_write_scope": m.mcp_write_scope,
                    }
                )
            if m.flush_on_compact and f"shared:{m.id}" not in seen_flush_keys:
                seen_flush_keys.add(f"shared:{m.id}")
                compaction_flush_stores.append(
                    {
                        "id": m.id,
                        "path": eff_p,
                        "mcp_server_id": eff_mcp_id,
                        "mcp_write_scope": m.mcp_write_scope,
                    }
                )

        memory_flows_payload = [f.model_dump(mode="json") for f in blueprint.memory_flows]
        context_compaction_pct = int(blueprint.orchestrator.budgets.context_compaction_threshold_pct)

        plugin_body = (
            _TS_COMMON_TEMPLATE
            + (_TS_V2_EXPORT if is_v2 else _TS_V1_EXPORT)
        )
        opencode_plugin_ts = (
            plugin_body
            .replace("__PLUGIN_PATH__", plugin_rel_path)
            .replace("__READONLY_MEMORY_BY_AGENT__", json.dumps(readonly_memory_by_agent))
            .replace("__WRITABLE_MEMORY_BY_AGENT__", json.dumps(writable_memory_by_agent))
            .replace("__MCP_MEMORY_BY_AGENT__", json.dumps(mcp_memory_by_agent))
            .replace("__SHARED_MCP_MEMORY_STORES__", json.dumps(shared_mcp_memory_stores))
            .replace("__ALLOW_WRITE_BY_AGENT__", json.dumps(allow_write_by_agent))
            .replace("__ALL_MEMORY_PATHS__", json.dumps(all_memory_paths))
            .replace("__MEMORY_PATH_TO_STORE_ID__", json.dumps(memory_path_to_store_id))
            .replace("__COMPACTION_FLUSH_STORES__", json.dumps(compaction_flush_stores))
            .replace("__MEMORY_FLOWS__", json.dumps(memory_flows_payload))
            .replace("__CONTEXT_COMPACTION_PCT__", str(context_compaction_pct))
        )
        files.append(
            CompiledFile(
                relative_path=plugin_rel_path,
                content=opencode_plugin_ts,
                description=f"OpenCode {self.opencode_version.upper()} lifecycle & memory guardrail plugin ({plugin_rel_path})",
            )
        )

        # 6. Runtime topology state machine & telemetry emitter -> .harness-eval/*
        eval_files, memory_excludes = generate_harness_eval_bundle(
            blueprint, self.harness_type, run_id, server_url
        )
        files.extend(eval_files)

        return CompilationResult(
            architecture_id=blueprint.metadata.id,
            architecture_version=blueprint.metadata.version,
            harness=self.harness_type,
            files=files,
            cli_preview_command=f'{settings.opencode_binary} run "<TASK_PROMPT>" -m {orch_model} --format json',
            interactive_launch_command=f"{settings.opencode_binary}",
            notes=opencode_notes,
            memory_excludes=memory_excludes,
        )


class OpenCodeV2Adapter(OpenCodeAdapter):
    harness_type: HarnessType = "opencode_v2"
    opencode_version: Literal["v1", "v2"] = "v2"
