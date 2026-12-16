"""Generator for .harness-eval/hook_runner.py and topology state-machine configuration."""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple

from app.schemas.blueprint import (
    AgentArchitecture,
    CompiledFile,
    HarnessType,
    MemoryStoreSpec,
    TOPOLOGY_CONFIG_MAX_SEED_BYTES,
    effective_memory_bindings_for_agent,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
)
from app.utils.unicode import json_dumps_sanitized


def _build_default_memory_seed(store: MemoryStoreSpec, owner_agent_id: Optional[str] = None) -> str:
    """Build deterministic initial seed file contents for a file-backed memory store."""
    if store.seed_content and store.seed_content.strip():
        return store.seed_content if store.seed_content.endswith("\n") else store.seed_content + "\n"
    if store.format == "json":
        payload = {
            "store_id": store.id,
            "name": store.name,
            "kind": store.kind,
            "lifetime": store.lifetime,
            "owner": owner_agent_id or "shared",
            "entries": [],
        }
        return json_dumps_sanitized(payload, indent=2) + "\n"
    scope_label = f"Private to `{owner_agent_id}`" if owner_agent_id else "Shared across authorized agents"
    purpose = store.description.strip() or "Persistent architectural decisions, conventions, and learnings."
    return (
        f"# Memory Store: {store.name} (`{store.id}`)\n\n"
        f"- **Kind**: `{store.kind}` | **Lifetime**: `{store.lifetime}` | **Scope**: {scope_label}\n"
        f"- **Purpose**: {purpose}\n\n"
        "## Entries\n\n"
    )


def _hash_normalized_text(content: str) -> str:
    norm = content.replace("\r\n", "\n").encode("utf-8", errors="replace")
    return hashlib.sha256(norm).hexdigest()


def _serialize_store_for_topology_config(store: MemoryStoreSpec) -> Dict[str, Any]:
    """Dump MemoryStoreSpec for topology_config.json while stripping oversized seed_content."""
    payload = store.model_dump(mode="json")
    raw_seed = payload.get("seed_content") or ""
    # hook_runner.py only inspects paths, memory_seed_hashes, and metadata (never seed_content),
    # so stripping >8 KiB seeds keeps topology_config.json fast while _register_file_store writes/hashes full seeds on disk.
    if len(raw_seed.encode("utf-8", errors="ignore")) > TOPOLOGY_CONFIG_MAX_SEED_BYTES:
        payload["seed_content"] = ""
    return payload


def generate_harness_eval_bundle(
    blueprint: AgentArchitecture,
    harness: HarnessType,
    run_id: str,
    server_url: str = "http://127.0.0.1:8765",
) -> Tuple[List[CompiledFile], List[str]]:
    """Generate injected .harness-eval/ scripts, memory seed files, and non-eval gitignore memory excludes."""

    subagent_map = {
        sa.id: {
            "name": sa.name,
            "allow_write": sa.permissions.allow_write,
            "allow_shell": sa.permissions.allow_shell,
            "allowed_commands": sa.permissions.allowed_commands,
            "blocked_commands": sa.permissions.blocked_commands,
        }
        for sa in blueprint.subagents
    }

    memory_seed_files: List[CompiledFile] = []
    memory_seed_hashes: Dict[str, str] = {}
    memory_excludes: List[str] = []
    seen_seed_paths: set[str] = set()
    memory_path_to_id: Dict[str, str] = {}
    all_memory_paths: List[str] = []

    def _register_file_store(store: MemoryStoreSpec, owner_agent_id: Optional[str]) -> Optional[str]:
        eff_path = resolve_effective_memory_path(store, owner_agent_id=owner_agent_id)
        if not eff_path:
            return None
        if eff_path not in memory_path_to_id:
            memory_path_to_id[eff_path] = store.id
        if eff_path not in all_memory_paths:
            all_memory_paths.append(eff_path)
        if not store.track_in_git and not eff_path.startswith(".harness-eval/") and eff_path not in memory_excludes:
            memory_excludes.append(eff_path)
        if store.backend == "file" and eff_path not in seen_seed_paths:
            seen_seed_paths.add(eff_path)
            seed_content = _build_default_memory_seed(store, owner_agent_id=owner_agent_id)
            memory_seed_hashes[eff_path] = _hash_normalized_text(seed_content)
            scope_note = f"private to `{owner_agent_id}`" if owner_agent_id else "shared"
            memory_seed_files.append(
                CompiledFile(
                    relative_path=eff_path,
                    content=seed_content,
                    description=f"Seed {scope_note} memory store `{store.id}` ({store.kind}, {store.lifetime})",
                    preserve_if_exists=(store.lifetime == "persistent"),
                )
            )
        return eff_path

    shared_store_paths: Dict[str, str] = {}
    for store in blueprint.memory_stores:
        reg_path = _register_file_store(store, None)
        if reg_path:
            shared_store_paths[store.id] = reg_path

    all_agents = [blueprint.orchestrator, *blueprint.subagents]
    for ag in all_agents:
        for pm in ag.private_memory:
            _register_file_store(pm, ag.id)

    from app.compilers.base import reconcile_memory_binding_instructions, resolve_compiled_mcp_registry

    compiled_mcp_registry = resolve_compiled_mcp_registry(blueprint)
    agent_memories: Dict[str, Dict[str, Any]] = {}
    for ag in all_agents:
        bindings = effective_memory_bindings_for_agent(blueprint, ag.id)
        reconciled_instr_by_store: Dict[str, str] = {}
        readable_paths: List[str] = []
        writable_paths: List[str] = []
        readonly_paths: List[str] = []
        mcp_memory_stores: List[Dict[str, Any]] = []
        for b in bindings:
            eff_instr, _ = reconcile_memory_binding_instructions(b, agent_id=ag.id)
            if not b.is_private:
                reconciled_instr_by_store[b.store.id] = eff_instr
            if b.resolved_path:
                if b.resolved_path not in readable_paths:
                    readable_paths.append(b.resolved_path)
                if b.access == "read_write":
                    if b.resolved_path not in writable_paths:
                        writable_paths.append(b.resolved_path)
                elif b.resolved_path not in readonly_paths:
                    readonly_paths.append(b.resolved_path)
            if b.store.backend == "mcp":
                raw_mcp_id = resolve_memory_mcp_server_id(b.store)
                compiled_mcp_id = (
                    compiled_mcp_registry.compiled_id_for_memory_store(
                        b.store.id,
                        owner_agent_id=ag.id if b.is_private else None,
                    )
                    or raw_mcp_id
                )
                if compiled_mcp_id or raw_mcp_id:
                    entry: Dict[str, Any] = {
                        "store_id": b.store.id,
                        "mcp_server_id": compiled_mcp_id or raw_mcp_id,
                        "access": b.access,
                        "mcp_write_scope": b.store.mcp_write_scope,
                    }
                    if raw_mcp_id and compiled_mcp_id and raw_mcp_id != compiled_mcp_id:
                        entry["raw_mcp_server_id"] = raw_mcp_id
                    mcp_memory_stores.append(entry)
        reconciled_access_payload: List[Dict[str, Any]] = []
        for mb in ag.memory_access:
            mb_dict = mb.model_dump(mode="json")
            if mb.memory_id in reconciled_instr_by_store:
                mb_dict["instructions"] = reconciled_instr_by_store[mb.memory_id]
            reconciled_access_payload.append(mb_dict)

        agent_memories[ag.id] = {
            "native_memory_scope": ag.native_memory_scope,
            "memory_access": reconciled_access_payload,
            "private_memory": [_serialize_store_for_topology_config(pm) for pm in ag.private_memory],
            "readable_paths": readable_paths,
            "writable_paths": writable_paths,
            "readonly_paths": readonly_paths,
            "mcp_memory_stores": mcp_memory_stores,
        }

    from app.commands.catalog import resolve_bypass_stop_gate_commands, resolve_effective_commands

    pattern_cfg_dict = blueprint.topology.pattern_config.model_dump(mode="json")
    topology_config = {
        "run_id": run_id,
        "architecture_id": blueprint.metadata.id,
        "harness": harness,
        "server_url": server_url.rstrip("/"),
        "pattern": blueprint.topology.pattern,
        "pattern_config": pattern_cfg_dict,
        "enforcement_mode": blueprint.topology.enforcement_mode,
        "entry_node": blueprint.topology.entry_node,
        "context_compaction_threshold_pct": blueprint.orchestrator.budgets.context_compaction_threshold_pct,
        "auto_generate_memory_skills": blueprint.auto_generate_memory_skills,
        "commands": [c.model_dump(mode="json") for c in resolve_effective_commands(blueprint, include_disabled=False)],
        "bypass_stop_gate_commands": resolve_bypass_stop_gate_commands(blueprint),
        "orchestrator": {
            "id": blueprint.orchestrator.id,
            "allow_write": blueprint.orchestrator.permissions.allow_write,
            "allow_shell": blueprint.orchestrator.permissions.allow_shell,
            "allowed_commands": blueprint.orchestrator.permissions.allowed_commands,
            "blocked_commands": blueprint.orchestrator.permissions.blocked_commands,
        },
        "subagents": subagent_map,
        "edges": [e.model_dump() for e in blueprint.workflow_handoff_edges()],
        "hooks": [h.model_dump() for h in blueprint.hooks],
        "memory_stores": [_serialize_store_for_topology_config(m) for m in blueprint.memory_stores],
        "memory_flows": [f.model_dump(mode="json") for f in blueprint.memory_flows],
        "memory_store_paths": shared_store_paths,
        "memory_path_to_id": memory_path_to_id,
        "all_memory_paths": all_memory_paths,
        "agent_memories": agent_memories,
        "memory_seed_hashes": memory_seed_hashes,
        "memory_excludes": memory_excludes,
    }

    initial_state = {
        "run_id": run_id,
        "active_agent": blueprint.orchestrator.id,
        "visited_nodes": [blueprint.orchestrator.id],
        "edge_counts": {},
        "tool_calls_count": 0,
        "violations_blocked": 0,
        "iterations": 0,
        "repair_cycles": 0,
        "peer_handoffs": 0,
        "debate_rounds": 0,
        "last_gate_passed": None,
        "escalated": False,
        "written_memory_store_ids": [],
        "root_conversation_id": None,
        "conversation_agents": {},
        "pending_subagents": [],
        "transcript_paths": {},
    }

    hook_runner_script = '''#!/usr/bin/env python3
"""HarnessForge Runtime Topology Enforcer & Telemetry Emitter (.harness-eval/hook_runner.py)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
# Resolve workspace root & canonical `.harness-eval/` across root, `.agents/.harness-eval/`, and `.agents/plugins/<arch_id>/.harness-eval/`
if (
    len(EVAL_DIR.parents) >= 4
    and EVAL_DIR.parents[1].name == "plugins"
    and EVAL_DIR.parents[2].name in (".agents", ".agent")
):
    WORKSPACE_ROOT_DEFAULT = EVAL_DIR.parents[3]
    ROOT_EVAL_DIR = WORKSPACE_ROOT_DEFAULT / ".harness-eval"
elif EVAL_DIR.parent.name in (".agents", ".agent"):
    WORKSPACE_ROOT_DEFAULT = EVAL_DIR.parent.parent
    ROOT_EVAL_DIR = WORKSPACE_ROOT_DEFAULT / ".harness-eval"
else:
    WORKSPACE_ROOT_DEFAULT = EVAL_DIR.parent
    ROOT_EVAL_DIR = EVAL_DIR
CONFIG_PATH = EVAL_DIR / "topology_config.json"
STATE_PATH = ROOT_EVAL_DIR / "state.json" if ROOT_EVAL_DIR.exists() else EVAL_DIR / "state.json"
TELEMETRY_LOG = ROOT_EVAL_DIR / "telemetry.jsonl" if ROOT_EVAL_DIR.exists() else EVAL_DIR / "telemetry.jsonl"

WRITE_TOOL_PATTERNS = re.compile(
    r"^(Write|Edit|MultiEdit|CreateFile|write_file|edit_file|patch|write_to_file|replace_file_content|multi_replace_file_content)$",
    re.IGNORECASE,
)
READ_TOOL_PATTERNS = re.compile(
    r"^(Read|read_file|view_file|view_file_outline|view_code_item|cat|grep|glob|Grep|Glob)$",
    re.IGNORECASE,
)
SHELL_TOOL_PATTERNS = re.compile(r"^(Bash|run_command|shell|terminal|exec)$", re.IGNORECASE)
SHELL_CHAIN_METACHAR_RE = re.compile(r"&&|\\|\\||[;|`\\r\\n]|\\$\\(")
SUBAGENT_TOOL_PATTERNS = re.compile(r"^(Task|Agent|invoke_subagent|subagent|dispatch_agent)$", re.IGNORECASE)
MCP_WRITE_VERBS = frozenset({
    "save", "write", "add", "create", "upsert", "update", "delete", "remove",
    "store", "remember", "append", "set", "patch", "put", "edit", "replace",
    "move", "rename", "modify", "insert", "overwrite",
})
MCP_READ_PREFIX_VERBS = frozenset({
    "get", "read", "list", "search", "find", "fetch", "show", "view",
    "query", "lookup", "check", "inspect",
})
_MCP_TARGET_PATH_KEYS = (
    "path", "filepath", "filePath", "file_path", "filename", "fileName",
    "note_path", "notePath", "target_path", "targetPath",
    "file", "note",
    "source", "source_path", "sourcePath", "old_path", "oldPath",
    "from", "from_path", "fromPath",
    "destination", "destination_path", "destinationPath", "new_path", "newPath",
    "dest", "dest_path", "destPath", "to", "to_path", "toPath",
)
_MCP_TARGET_LIST_KEYS = ("paths", "files")
_SURROGATE_RE = re.compile(r"[\\ud800-\\udfff]")
_CONV_CONTEXT: dict = {"conversation_id": "", "root_conversation_id": None}


def _sanitize_surrogates(value: str) -> str:
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return _SURROGATE_RE.sub("\\ufffd", value)


def _sanitize_data(obj):
    if isinstance(obj, str):
        return _sanitize_surrogates(obj)
    if isinstance(obj, dict):
        return {_sanitize_data(k): _sanitize_data(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_data(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_sanitize_data(v) for v in obj)
    if isinstance(obj, set):
        return {_sanitize_data(v) for v in obj}
    return obj


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    for attempt in range(2):
        try:
            raw = _sanitize_surrogates(path.read_text(encoding="utf-8", errors="replace"))
            data = _sanitize_data(json.loads(raw))
            if isinstance(data, dict):
                return data
            return default
        except json.JSONDecodeError:
            if attempt == 0:
                time.sleep(0.01)
                continue
            return default
        except Exception:
            return default
    return default


def save_json(path: Path, payload: dict) -> None:
    try:
        clean_payload = _sanitize_data(payload)
        path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(clean_payload, indent=2)
        path.write_text(serialized, encoding="utf-8", errors="replace")
        if path != EVAL_DIR / "state.json" and EVAL_DIR.exists():
            (EVAL_DIR / "state.json").write_text(serialized, encoding="utf-8", errors="replace")
    except Exception:
        pass


def emit_telemetry(config: dict, event_payload: dict) -> None:
    """Append event to local JSONL and fire-and-forget POST to HarnessForge server."""
    c_id = _CONV_CONTEXT.get("conversation_id")
    if c_id:
        existing_meta = event_payload.get("metadata")
        merged_meta = dict(existing_meta) if isinstance(existing_meta, dict) else {}
        merged_meta.setdefault("conversation_id", c_id)
        root_c_id = _CONV_CONTEXT.get("root_conversation_id")
        if root_c_id:
            merged_meta.setdefault("root_conversation_id", root_c_id)
        event_payload = {**event_payload, "metadata": merged_meta}
    clean_payload = _sanitize_data(event_payload)
    try:
        TELEMETRY_LOG.parent.mkdir(parents=True, exist_ok=True)
        with TELEMETRY_LOG.open("a", encoding="utf-8", errors="replace") as f:
            f.write(json.dumps(clean_payload) + "\\n")
    except Exception:
        pass

    server_url = config.get("server_url")
    run_id = config.get("run_id")
    if not server_url or not run_id or run_id == "preview-run":
        return

    url = f"{server_url}/api/runs/{run_id}/telemetry"
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(clean_payload).encode("utf-8", errors="replace"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5):
            pass
    except Exception:
        pass


def detect_target_subagent(tool_name: str, tool_input: dict, subagents: dict) -> str | None:
    """Detect if a tool invocation is actually invoking/delegating to a subagent (not merely defining or reading it)."""
    t_lower = (tool_name or "").lower()
    if SUBAGENT_TOOL_PATTERNS.match(t_lower):
        for key in (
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
        ):
            val = tool_input.get(key)
            if isinstance(val, str):
                cleaned = val.strip().lstrip("@")
                if cleaned in subagents:
                    return cleaned
        raw = json.dumps(tool_input).lower()
        for sa_id in subagents:
            if sa_id.lower() in raw:
                return sa_id
    return None


def estimate_tool_tokens(tool_name: str, tool_input: dict) -> tuple[int, int, float]:
    """Estimate input/output tokens and cost for hook-captured tool steps."""
    raw_len = len(json.dumps(tool_input))
    in_tok = max(320, min(4800, 350 + raw_len // 3))
    t_lower = (tool_name or "").lower()
    if t_lower in ("write_file", "edit_file", "write", "edit", "createfile"):
        out_tok = max(450, min(6500, 300 + raw_len // 4))
    elif t_lower in ("invoke_subagent", "task", "agent", "subagent"):
        out_tok = 620
    else:
        out_tok = 210
    cost_usd = round((in_tok * 3.0 + out_tok * 15.0) / 1_000_000, 6)
    return in_tok, out_tok, cost_usd


def print_hook_stdout(is_antigravity: bool, hook_event: str, decision: str = "allow", reason: str = "") -> None:
    """Emit official Antigravity JSON stdout contract when running under Antigravity hooks.json."""
    if not is_antigravity:
        return
    if hook_event == "PreToolUse":
        payload = {"decision": decision}
        if reason:
            payload["reason"] = reason
        sys.stdout.write(json.dumps(payload) + "\\n")
        sys.stdout.flush()
    elif hook_event == "PostToolUse":
        sys.stdout.write("{}\\n")
        sys.stdout.flush()
    elif hook_event == "Stop":
        payload = {"decision": decision}
        if reason:
            payload["reason"] = reason
        sys.stdout.write(json.dumps(payload) + "\\n")
        sys.stdout.flush()


def _build_workspace_roots(stdin_data: dict) -> list[Path]:
    """Build ordered, deduplicated workspace root candidates prioritizing stdin workspacePaths, default root, and cwd."""
    candidates: list[Path] = []
    ws_paths = stdin_data.get("workspacePaths") if isinstance(stdin_data, dict) else None
    if isinstance(ws_paths, list):
        for item in ws_paths:
            if isinstance(item, str) and item.strip():
                candidates.append(Path(item.strip()))
    elif isinstance(ws_paths, str) and ws_paths.strip():
        candidates.append(Path(ws_paths.strip()))
    candidates.append(WORKSPACE_ROOT_DEFAULT)
    cwd_val = stdin_data.get("cwd") if isinstance(stdin_data, dict) else None
    if isinstance(cwd_val, str) and cwd_val.strip():
        candidates.append(Path(cwd_val.strip()))

    roots: list[Path] = []
    seen: set[str] = set()
    for cand in candidates:
        try:
            key = str(cand.resolve()).replace("\\\\", "/").rstrip("/")
        except Exception:
            key = str(cand).replace("\\\\", "/").rstrip("/")
        if os.name == "nt":
            key = key.lower()
        if key and key not in seen:
            seen.add(key)
            roots.append(cand)
    return roots or [WORKSPACE_ROOT_DEFAULT]


def _extract_target_path(tool_input: dict, workspace_roots: Path | list[Path]) -> str | None:
    """Extract normalized workspace-relative POSIX path from common file tool argument keys."""
    if not isinstance(tool_input, dict):
        return None
    raw_path = None
    for key in (
        "file_path",
        "filePath",
        "Path",
        "path",
        "target_file",
        "TargetFile",
        "AbsolutePath",
        "filename",
        "file",
        "memory_path",
    ):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            raw_path = val.strip()
            break
    if not raw_path:
        return None
    roots = list(workspace_roots) if isinstance(workspace_roots, (list, tuple)) else [workspace_roots]
    posix_raw = raw_path.replace("\\\\", "/")
    cand = Path(raw_path)
    if cand.is_absolute():
        matched_rel = None
        for root in roots:
            try:
                rel = cand.resolve().relative_to(root.resolve())
                matched_rel = rel.as_posix()
                break
            except Exception:
                ws_norm = str(root.resolve()).replace("\\\\", "/").rstrip("/")
                cand_norm = str(cand.resolve()).replace("\\\\", "/")
                ws_raw_norm = str(root).replace("\\\\", "/").rstrip("/")
                for cand_str, ws_prefix in (
                    (posix_raw, ws_norm),
                    (cand_norm, ws_norm),
                    (posix_raw, ws_raw_norm),
                ):
                    if ws_prefix and cand_str.lower().startswith(ws_prefix.lower() + "/"):
                        matched_rel = cand_str[len(ws_prefix) + 1 :]
                        break
                if matched_rel is not None:
                    break
        if matched_rel is not None:
            posix_raw = matched_rel
    while posix_raw.startswith("./"):
        posix_raw = posix_raw[2:]
    return posix_raw


def _path_matches_memory(rel_path: str | None, candidate_paths: list[str]) -> str | None:
    """Match a workspace-relative path against a list of memory paths, returning canonical path."""
    if not rel_path or not candidate_paths:
        return None
    norm = re.sub(r"^(?:\\./)+", "", rel_path.replace("\\\\", "/"))
    for cand in candidate_paths:
        c_norm = re.sub(r"^(?:\\./)+", "", str(cand).replace("\\\\", "/"))
        if norm == c_norm:
            return cand
        if os.name == "nt" and norm.lower() == c_norm.lower():
            return cand
    return None


def _mcp_server_matches(server_lower: str, srv: str, arch_id_lower: str) -> bool:
    if not srv or not server_lower:
        return False
    if server_lower == srv:
        return True
    if arch_id_lower and server_lower in (f"{arch_id_lower}_{srv}", f"{arch_id_lower}-{srv}"):
        return True
    if server_lower.endswith(f"_{srv}") or server_lower.endswith(f"-{srv}"):
        return True
    return False


def _is_mcp_write_action(raw_action: str) -> bool:
    """Classify an MCP action name as a write operation via camelCase + delimiter tokenization."""
    if not raw_action:
        return False
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\\1_\\2", str(raw_action))
    tokens = re.findall(r"[a-z0-9]+", spaced.lower())
    if not tokens:
        return False
    if tokens[0] in MCP_READ_PREFIX_VERBS or (
        len(tokens) >= 2
        and tokens[0] in ("obsidian", "vault", "note", "notes", "file", "files", "memory", "kg")
        and tokens[1] in MCP_READ_PREFIX_VERBS
    ):
        return False
    return any(tok in MCP_WRITE_VERBS for tok in tokens)


def _extract_mcp_target_paths(mcp_args: dict) -> list[str]:
    """Extract all single-target, source/destination, and batch target paths from MCP tool arguments."""
    if not isinstance(mcp_args, dict):
        return []
    targets: list[str] = []
    for key in _MCP_TARGET_PATH_KEYS:
        if key in mcp_args:
            val = mcp_args.get(key)
            if isinstance(val, str):
                stripped = val.strip()
                targets.append(stripped)
    for list_key in _MCP_TARGET_LIST_KEYS:
        raw_list = mcp_args.get(list_key)
        if isinstance(raw_list, list):
            for elem in raw_list:
                if isinstance(elem, str):
                    targets.append(elem.strip())
                elif isinstance(elem, dict):
                    targets.extend(_extract_mcp_target_paths(elem))
    return targets


def _path_within_scope(raw_path: str, scope: str) -> bool:
    """Check whether raw_path is safely contained inside relative folder scope (fail-closed)."""
    if not isinstance(raw_path, str) or not isinstance(scope, str):
        return False
    if "\\x00" in raw_path or "\\x00" in scope:
        return False
    p = raw_path.replace("\\\\", "/").strip()
    s = scope.replace("\\\\", "/").strip()
    if not p or not s:
        return False
    if p.startswith("//") or p.startswith("~") or re.match(r"^[A-Za-z]:", p):
        return False
    if s.startswith("//") or s.startswith("~") or re.match(r"^[A-Za-z]:", s):
        return False
    if p.startswith("/"):
        p = p[1:]
    if s.startswith("/"):
        s = s[1:]
    while p.startswith("./"):
        p = p[2:]
    while s.startswith("./"):
        s = s[2:]
    if not p or p.startswith("~") or re.match(r"^[A-Za-z]:", p):
        return False
    if not s or s.startswith("~") or re.match(r"^[A-Za-z]:", s):
        return False
    p_parts = p.split("/")
    s_parts = s.split("/")
    if any(seg == ".." or ":" in seg for seg in p_parts):
        return False
    if any(seg == ".." or ":" in seg for seg in s_parts):
        return False
    norm_p = "/".join(seg for seg in p_parts if seg and seg != ".")
    norm_s = "/".join(seg for seg in s_parts if seg and seg != ".")
    if not norm_p or not norm_s:
        return False
    np_low = norm_p.lower()
    ns_low = norm_s.lower()
    return np_low == ns_low or np_low.startswith(ns_low + "/")


def _unwrap_mcp_arguments(ti: dict) -> dict:
    """Unwrap Antigravity call_mcp_tool Arguments/arguments (dict or JSON string)."""
    if not isinstance(ti, dict):
        return {}
    if "Arguments" in ti or "arguments" in ti:
        raw_args = ti.get("Arguments") if ti.get("Arguments") is not None else ti.get("arguments")
        if isinstance(raw_args, dict):
            return raw_args
        if isinstance(raw_args, str):
            stripped = raw_args.strip()
            if not stripped:
                return {}
            try:
                parsed = json.loads(stripped)
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}
    return {k: v for k, v in ti.items() if k not in ("ServerName", "server_name", "ToolName", "tool_name")}


def _item_mcp_server_ids(item: dict) -> list[str]:
    """Return lowercased candidate MCP server IDs for a memory store dict (inline or legacy)."""
    out: list[str] = []
    inline = item.get("mcp_server")
    inline_id = inline.get("id") if isinstance(inline, dict) else None
    for cand in (item.get("mcp_server_id"), inline_id, item.get("raw_mcp_server_id")):
        val = str(cand or "").strip().lower()
        if val and val not in out:
            out.append(val)
    return out


def _detect_memory_mcp(
    tool_name: str,
    agent_mem: dict,
    shared_stores: list | None = None,
    tool_input: dict | None = None,
    arch_id: str | None = None,
) -> dict | None:
    """Detect whether an MCP tool invocation targets a configured MCP-backed memory store."""
    raw_tool = (tool_name or "").strip()
    t_lower = raw_tool.lower()
    arch_id_lower = (arch_id or "").strip().lower()
    ti = tool_input if isinstance(tool_input, dict) else {}
    server_lower = ""
    raw_action = ""
    mcp_args: dict = ti

    candidate_groups = [
        (agent_mem.get("mcp_memory_stores", []) or [], "store_id", False),
        (shared_stores or [], "id", True),
    ]

    if t_lower == "call_mcp_tool":
        server_lower = str(ti.get("ServerName") or ti.get("server_name") or "").strip().lower()
        raw_action = str(ti.get("ToolName") or ti.get("tool_name") or "").strip()
        mcp_args = _unwrap_mcp_arguments(ti)
        if not server_lower:
            return None
    elif t_lower.startswith("mcp__"):
        rest = raw_tool[5:]
        if "__" not in rest:
            return None
        raw_server, raw_action = rest.rsplit("__", 1)
        server_lower = raw_server.lower()
    else:
        # Support OpenCode <srv>_<act>, <srv>-<act>, and <srv>:<act> MCP tool names
        known_servers: list[str] = []
        for entries, _, require_mcp_backend in candidate_groups:
            for item in entries:
                if require_mcp_backend and item.get("backend") != "mcp":
                    continue
                for srv in _item_mcp_server_ids(item):
                    if srv not in known_servers:
                        known_servers.append(srv)
        known_servers.sort(key=len, reverse=True)
        for srv in known_servers:
            prefixes = [f"{srv}_", f"{srv}-", f"{srv}:"]
            if arch_id_lower:
                for sep in ("_", "-", ":"):
                    prefixes.append(f"{arch_id_lower}_{srv}{sep}")
                    prefixes.append(f"{arch_id_lower}-{srv}{sep}")
            for pref in prefixes:
                if t_lower.startswith(pref) and len(raw_tool) > len(pref):
                    server_lower = srv
                    raw_action = raw_tool[len(pref):]
                    break
            if server_lower:
                break
        if not server_lower:
            return None

    is_write = _is_mcp_write_action(raw_action)
    for entries, id_key, require_mcp_backend in candidate_groups:
        for item in entries:
            if require_mcp_backend and item.get("backend") != "mcp":
                continue
            inline = item.get("mcp_server")
            eff_mcp_id = item.get("mcp_server_id") or (inline.get("id") if isinstance(inline, dict) else None)
            if any(_mcp_server_matches(server_lower, srv, arch_id_lower) for srv in _item_mcp_server_ids(item)):
                return {
                    "store_id": item.get(id_key),
                    "mcp_server_id": eff_mcp_id,
                    "access": item.get("access", "read_write") if not require_mcp_backend else "read_write",
                    "mcp_write_scope": item.get("mcp_write_scope"),
                    "is_write": is_write,
                    "mcp_args": mcp_args,
                }
    return None


def _model_tier(model_name: str) -> str:
    m = (model_name or "").strip().lower()
    if not m or m in ("inherit", "default"):
        return ""
    if any(tok in m for tok in ("flash", "fast", "lite", "mini", "low", "haiku")):
        return "flash"
    if any(tok in m for tok in ("pro", "neon", "opus", "sonnet", "high", "reasoning", "xhigh")):
        return "pro"
    return m


def _prompt_match_score(user_input: str, pending_prompt: str) -> float:
    u = (user_input or "").strip().lower()
    p = (pending_prompt or "").strip().lower()
    if not u or not p:
        return 0.0
    if u == p:
        return 3.0
    if p in u or u in p or (len(p) >= 24 and p[:48] in u) or (len(u) >= 24 and u[:48] in p):
        return 2.0
    u_words = set(re.findall(r"[a-z0-9_]+", u))
    p_words = set(re.findall(r"[a-z0-9_]+", p))
    if not u_words or not p_words:
        return 0.0
    union = u_words | p_words
    return len(u_words & p_words) / len(union) if union else 0.0


def _is_bypass_command_turn(user_text: str, cfg: dict) -> bool:
    text = str(user_text or "").strip().lower()
    if not text:
        return False
    raw_cmds = cfg.get("bypass_stop_gate_commands")
    if raw_cmds is None:
        raw_cmds = ["verify-setup", "evaluate-project"]
    for raw_slug in raw_cmds:
        slug = str(raw_slug or "").strip().lstrip("/").lower()
        if not slug:
            continue
        escaped_slug = re.escape(slug)
        spaced = slug.replace("-", " ").replace("_", " ")
        patterns = [
            r"(?:^|[^a-z0-9_/-])/" + escaped_slug + r"(?=$|[^a-z0-9_-])",
            r"(?<![a-z0-9_/-])" + escaped_slug + r"(?![a-z0-9_-])",
        ]
        if spaced != slug and " " in spaced:
            parts = [re.escape(part) for part in spaced.split() if part]
            if len(parts) > 1:
                escaped_spaced = r"\\s+".join(parts)
                patterns.append(r"(?<![a-z0-9_/-])" + escaped_spaced + r"(?![a-z0-9_-])")
        for pat in patterns:
            if re.search(pat, text):
                return True
    return False


def _pop_best_pending_subagent(pending_subs: list, user_input: str, model_name: str) -> dict | None:
    if not pending_subs:
        return None
    sub_tier = _model_tier(model_name)
    sub_model_lower = (model_name or "").strip().lower()
    best_idx = 0
    best_key = (-1.0, -1, 1)
    for idx, entry in enumerate(pending_subs):
        if not isinstance(entry, dict):
            continue
        p_score = _prompt_match_score(user_input, str(entry.get("prompt") or ""))
        e_model = str(entry.get("model") or "").strip().lower()
        e_tier = _model_tier(e_model)
        if sub_model_lower and e_model and (sub_model_lower == e_model or (sub_tier and e_tier and sub_tier == e_tier)):
            m_match = 1
        else:
            m_match = 0
        cand_key = (p_score, m_match, -idx)
        if cand_key > best_key:
            best_key = cand_key
            best_idx = idx
    return pending_subs.pop(best_idx)


def _block_violation(
    config: dict,
    state: dict,
    is_antigravity: bool,
    hook_event: str,
    agent_id: str,
    tool_name: str,
    tool_input: dict,
    elapsed_ms: float,
    msg: str,
    tool_output: str | None = None,
    extra_fields: dict | None = None,
) -> int:
    state["violations_blocked"] = state.get("violations_blocked", 0) + 1
    save_json(STATE_PATH, state)
    ev = {
        "run_id": config.get("run_id", "preview-run"),
        "timestamp": utc_now(),
        "source": "hook",
        "event_type": "TopologyViolation",
        "agent_id": agent_id,
        "tool_name": tool_name or None,
        "tool_input": tool_input,
        "status": "blocked",
        "duration_ms": elapsed_ms,
        "message": msg,
    }
    if tool_output is not None:
        ev["tool_output"] = tool_output
    if isinstance(extra_fields, dict):
        ev.update(extra_fields)
    emit_telemetry(config, ev)
    if is_antigravity:
        block_decision = "continue" if hook_event == "Stop" else "deny"
        print_hook_stdout(True, hook_event, decision=block_decision, reason=msg)
        return 0
    sys.stderr.write(msg + "\\n")
    return 2


def _select_target_edge(edges: list, active_agent: str, delegated_subagent: str, visited: set) -> dict | None:
    target_edges = [e for e in edges if e.get("target") == delegated_subagent]
    if not target_edges:
        return None
    exact = [e for e in target_edges if e.get("source") == active_agent]
    if exact:
        return exact[0]
    if delegated_subagent in visited:
        cyclic = [
            e
            for e in target_edges
            if e.get("edge_type") in ("loopback", "peer", "tool_signal") or not e.get("required", True)
        ]
        if cyclic:
            return cyclic[0]
    return target_edges[0]


def main() -> int:
    _CONV_CONTEXT["conversation_id"] = ""
    _CONV_CONTEXT["root_conversation_id"] = None
    hook_event = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HARNESS_HOOK_EVENT", "PreToolUse")
    config = load_json(CONFIG_PATH, {})
    orch_id = config.get("orchestrator", {}).get("id") or config.get("entry_node") or "root_orchestrator"
    pattern = str(config.get("pattern") or "generator-verifier-loop")
    pattern_config = config.get("pattern_config") if isinstance(config.get("pattern_config"), dict) else {}
    now_epoch = time.time()
    state = load_json(
        STATE_PATH,
        {
            "run_id": config.get("run_id", "unknown"),
            "active_agent": orch_id,
            "visited_nodes": [orch_id],
            "edge_counts": {},
            "tool_calls_count": 0,
            "violations_blocked": 0,
            "iterations": 0,
            "repair_cycles": 0,
            "peer_handoffs": 0,
            "debate_rounds": 0,
            "last_gate_passed": None,
            "escalated": False,
            "written_memory_store_ids": [],
            "root_conversation_id": None,
            "conversation_agents": {},
            "pending_subagents": [],
            "transcript_paths": {},
            "last_event_epoch": now_epoch,
        },
    )
    state.setdefault("iterations", 0)
    state.setdefault("repair_cycles", 0)
    state.setdefault("peer_handoffs", 0)
    state.setdefault("debate_rounds", 0)
    state.setdefault("last_gate_passed", None)
    state.setdefault("escalated", False)
    state.setdefault("written_memory_store_ids", [])
    state.setdefault("root_conversation_id", None)
    state.setdefault("conversation_agents", {})
    state.setdefault("pending_subagents", [])
    state.setdefault("transcript_paths", {})

    stdin_data = {}
    if not sys.stdin.isatty():
        try:
            if hasattr(sys.stdin, "reconfigure"):
                sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            raw_in = _sanitize_surrogates(sys.stdin.read().strip()) if os.environ.get("HARNESS_READ_STDIN") != "0" else ""
            if raw_in:
                loaded_in = _sanitize_data(json.loads(raw_in))
                if isinstance(loaded_in, dict):
                    stdin_data = loaded_in
        except Exception:
            stdin_data = {}

    is_antigravity = (
        config.get("harness") == "antigravity"
        or "toolCall" in stdin_data
        or "hookEventName" in stdin_data
        or "conversationId" in stdin_data
    )
    is_opencode = config.get("harness") in ("opencode", "opencode_v2")

    # Support both Claude Code (`tool_name`, `tool_input`) and Antigravity (`toolCall.name`, `toolCall.args`)
    tool_call_obj = stdin_data.get("toolCall") if isinstance(stdin_data.get("toolCall"), dict) else {}
    tool_name = (
        stdin_data.get("tool_name")
        or stdin_data.get("tool")
        or tool_call_obj.get("name")
        or os.environ.get("HARNESS_TOOL_NAME")
        or ""
    )
    tool_input = (
        stdin_data.get("tool_input")
        or stdin_data.get("input")
        or tool_call_obj.get("args")
        or {}
    )
    if not isinstance(tool_input, dict):
        tool_input = {"raw": str(tool_input)}

    if stdin_data.get("transcriptPath"):
        state["transcript_path"] = stdin_data["transcriptPath"]

    last_epoch = float(state.get("last_event_epoch") or now_epoch)
    elapsed_ms = round(max(120.0, min(45000.0, (now_epoch - last_epoch) * 1000.0)), 2)
    state["last_event_epoch"] = now_epoch

    active_agent = state.get("active_agent", orch_id)
    conv_id = str(stdin_data.get("conversationId") or "").strip()
    transcript_path = str(stdin_data.get("transcriptPath") or "").strip()
    state_dirty = False

    if is_antigravity and conv_id:
        conv_agents = state.get("conversation_agents")
        if not isinstance(conv_agents, dict):
            conv_agents = {}
            state["conversation_agents"] = conv_agents
        pending_subs = state.get("pending_subagents")
        if not isinstance(pending_subs, list):
            pending_subs = []
            state["pending_subagents"] = pending_subs
        t_paths = state.get("transcript_paths")
        if not isinstance(t_paths, dict):
            t_paths = {}
            state["transcript_paths"] = t_paths

        if conv_id in conv_agents:
            active_agent = conv_agents[conv_id]
        elif not state.get("root_conversation_id"):
            state["root_conversation_id"] = conv_id
            conv_agents[conv_id] = orch_id
            active_agent = orch_id
            state_dirty = True
        elif conv_id != state.get("root_conversation_id"):
            if pending_subs:
                matched = _pop_best_pending_subagent(
                    pending_subs,
                    str(stdin_data.get("lastUserInput") or ""),
                    str(stdin_data.get("modelName") or ""),
                )
                matched_agent = str((matched or {}).get("agent_id") or orch_id)
                conv_agents[conv_id] = matched_agent
                active_agent = matched_agent
                if matched_agent not in state.get("visited_nodes", []):
                    state.setdefault("visited_nodes", []).append(matched_agent)
                state_dirty = True
            else:
                state["active_agent"] = orch_id
                state["visited_nodes"] = [orch_id]
                state["edge_counts"] = {}
                state["tool_calls_count"] = 0
                state["violations_blocked"] = 0
                state["iterations"] = 0
                state["repair_cycles"] = 0
                state["peer_handoffs"] = 0
                state["debate_rounds"] = 0
                state["last_gate_passed"] = None
                state["escalated"] = False
                state["stop_warned"] = False
                state["written_memory_store_ids"] = []
                state["root_conversation_id"] = conv_id
                conv_agents = {conv_id: orch_id}
                state["conversation_agents"] = conv_agents
                state["pending_subagents"] = []
                t_paths = {}
                state["transcript_paths"] = t_paths
                active_agent = orch_id
                state_dirty = True

        if transcript_path:
            tp_entry = {"agent_id": active_agent, "path": transcript_path}
            if t_paths.get(conv_id) != tp_entry:
                t_paths[conv_id] = tp_entry
                state_dirty = True

        _CONV_CONTEXT["conversation_id"] = conv_id
        _CONV_CONTEXT["root_conversation_id"] = state.get("root_conversation_id")

        if state_dirty:
            save_json(STATE_PATH, state)

    subagents = config.get("subagents", {})
    raw_agent_hint = stdin_data.get("agent")
    if (
        not is_antigravity
        and isinstance(raw_agent_hint, str)
        and raw_agent_hint.strip()
    ):
        trimmed_agent = raw_agent_hint.strip().lstrip("@")
        if trimmed_agent == orch_id or trimmed_agent in subagents:
            active_agent = trimmed_agent
    enforce = config.get("enforcement_mode", "dual") in ("hook", "dual")

    if hook_event == "SessionStart":
        agent_mem = config.get("agent_memories", {}).get(active_agent, {})
        mem_paths = agent_mem.get("readable_paths") or config.get("all_memory_paths", []) or []
        native_scope = agent_mem.get("native_memory_scope")
        mcp_stores = agent_mem.get("mcp_memory_stores") or []
        parts = []
        if mem_paths:
            parts.append("memory files: " + ", ".join(mem_paths))
        if native_scope:
            parts.append(f"native scope: {native_scope}")
        if mcp_stores:
            parts.append("MCP memory: " + ", ".join(str(m.get("store_id")) for m in mcp_stores))
        ctx_msg = (
            "[HarnessForge SessionStart] Recall existing memory before taking actions ("
            + "; ".join(parts)
            + ")."
            if parts
            else "Harness session started."
        )
        emit_telemetry(
            config,
            {
                "run_id": config.get("run_id", "preview-run"),
                "timestamp": utc_now(),
                "source": "hook",
                "event_type": "SessionStart",
                "agent_id": active_agent,
                "status": "ok",
                "duration_ms": elapsed_ms,
                "message": ctx_msg,
                "metadata": {"memory_paths": mem_paths} if mem_paths else {},
            },
        )
        if is_antigravity:
            sys.stdout.write("{}\\n")
            sys.stdout.flush()
        elif parts:
            sys.stdout.write(
                json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx_msg}})
                + "\\n"
            )
            sys.stdout.flush()
        return 0

    if hook_event == "PreCompact":
        compaction_pct = int(config.get("context_compaction_threshold_pct") or 80)
        flush_stores = []
        flush_store_ids = []
        for s in config.get("memory_stores", []) or []:
            if s.get("flush_on_compact"):
                sid = s.get("id")
                flush_store_ids.append(sid)
                s_mcp_id = (s.get("mcp_server") or {}).get("id") or s.get("mcp_server_id")
                if s.get("backend") == "mcp" and s_mcp_id:
                    spath = f"MCP:{s_mcp_id}"
                    if s.get("mcp_write_scope"):
                        spath += f" ({s.get('mcp_write_scope')}/)"
                else:
                    spath = config.get("memory_store_paths", {}).get(sid) or s.get("path") or sid
                flush_stores.append(f"{sid} ({spath})")
        for ag_id, amem in (config.get("agent_memories", {}) or {}).items():
            for pm in amem.get("private_memory", []) or []:
                if pm.get("flush_on_compact"):
                    pid = f"{ag_id}.{pm.get('id')}"
                    flush_store_ids.append(pid)
                    pm_mcp_id = (pm.get("mcp_server") or {}).get("id") or pm.get("mcp_server_id")
                    if pm.get("backend") == "mcp" and pm_mcp_id:
                        pscope = f" ({pm.get('mcp_write_scope')}/)" if pm.get("mcp_write_scope") else ""
                        flush_stores.append(f"{pid} (MCP:{pm_mcp_id}{pscope})")
                    else:
                        flush_stores.append(pid)
        active_compact_flows = [
            f
            for f in (config.get("memory_flows") or [])
            if f.get("trigger") in ("on_compact", "on_stop_or_compact")
        ]
        flow_notes = []
        for f in active_compact_flows:
            src = f.get("source_memory_id")
            tgt = f.get("target_memory_id")
            ftype = f.get("flow_type", "promote")
            exec_ag = f.get("executor_agent_id")
            instr = str(f.get("instructions") or "").strip()
            note = f"{src} -> {tgt} ({ftype}" + (f", by {exec_ag}" if exec_ag else "") + ")"
            if instr:
                note += f": {instr}"
            flow_notes.append(note)
        flush_list_str = ", ".join(flush_stores) if flush_stores else "authorized writable memory stores"
        flow_suffix = f" Active memory flows: {'; '.join(flow_notes)}." if flow_notes else ""
        compact_msg = (
            f"[HarnessForge PreCompact] Context reached {compaction_pct}% compaction threshold. "
            f"Flush unsaved durable decisions and state to: {flush_list_str}.{flow_suffix}"
        )
        emit_telemetry(
            config,
            {
                "run_id": config.get("run_id", "preview-run"),
                "timestamp": utc_now(),
                "source": "hook",
                "event_type": "PreCompact",
                "agent_id": active_agent,
                "status": "info",
                "duration_ms": elapsed_ms,
                "message": compact_msg,
                "metadata": {
                    "context_compaction_threshold_pct": compaction_pct,
                    "flush_store_ids": flush_store_ids,
                },
            },
        )
        if not is_antigravity:
            sys.stdout.write(
                json.dumps({"systemMessage": compact_msg, "additionalContext": compact_msg}) + "\\n"
            )
            sys.stdout.flush()
        return 0

    # Check if this tool call delegates to a subagent
    delegated_subagent = detect_target_subagent(tool_name, tool_input, subagents)
    if hook_event == "PreToolUse" and delegated_subagent:
        edges = config.get("edges", [])
        visited = set(state.get("visited_nodes", [orch_id]))
        target_edge = _select_target_edge(edges, active_agent, delegated_subagent, visited) if edges else None

        if enforce and edges and SUBAGENT_TOOL_PATTERNS.match(tool_name or ""):
            if pattern == "swarm-p2p":
                next_handoffs = int(state.get("peer_handoffs", 0)) + 1
                state["peer_handoffs"] = next_handoffs
                max_handoffs = int(pattern_config.get("max_peer_handoffs", 8))
                if bool(pattern_config.get("deadlock_guard", True)) and next_handoffs > max_handoffs:
                    msg = (
                        f"[HarnessForge Swarm Deadlock Guard] Max peer handoffs ({max_handoffs}) exceeded "
                        f"on transition -> `{delegated_subagent}`."
                    )
                    return _block_violation(
                        config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                    )
            elif target_edge is not None:
                target_order = target_edge.get("order", 1)
                edge_id = target_edge.get("id", f"e_{delegated_subagent}")
                max_loops = target_edge.get("max_loops", 3)
                current_loops = state.get("edge_counts", {}).get(edge_id, 0)

                if pattern == "gated-verification":
                    gate_visited = any("gate" in v.lower() for v in visited)
                    is_remediation = (
                        target_edge.get("edge_type") == "loopback"
                        or (delegated_subagent in visited and gate_visited and "gate" not in delegated_subagent.lower())
                    )
                    if is_remediation:
                        max_iter = int(pattern_config.get("max_iterations", 5))
                        curr_iter = int(state.get("iterations", 0))
                        if curr_iter >= max_iter:
                            state["escalated"] = True
                            esc_target = str(pattern_config.get("escalation_target") or "human_review")
                            msg = (
                                f"[HarnessForge Gated Verification] Max iterations ({max_iter}) reached; "
                                f"escalate `{delegated_subagent}` to Human Review (`{esc_target}`)."
                            )
                            return _block_violation(
                                config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                            )
                        state["iterations"] = curr_iter + 1
                        max_loops = max(max_loops, max_iter)

                elif pattern == "debate-consensus":
                    is_debate_repeat = (
                        target_edge.get("edge_type") == "loopback"
                        or (delegated_subagent in visited and target_edge.get("edge_type") in ("peer", "loopback"))
                    )
                    if is_debate_repeat:
                        max_rounds = int(pattern_config.get("max_debate_rounds", 3))
                        curr_rounds = int(state.get("debate_rounds", 0))
                        if curr_rounds >= max_rounds:
                            msg = (
                                f"[HarnessForge Debate Guard] Max debate rounds ({max_rounds}) exceeded "
                                f"for transition -> `{delegated_subagent}`."
                            )
                            return _block_violation(
                                config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                            )
                        state["debate_rounds"] = curr_rounds + 1
                        max_loops = max(max_loops, max_rounds)

                elif pattern == "neuro-symbolic":
                    harness_visited = any("harness" in v.lower() for v in visited)
                    is_repair = (
                        target_edge.get("edge_type") == "tool_signal"
                        or (delegated_subagent in visited and harness_visited and "harness" not in delegated_subagent.lower())
                    )
                    if is_repair:
                        max_cycles = int(pattern_config.get("max_repair_cycles", 5))
                        curr_cycles = int(state.get("repair_cycles", 0))
                        if curr_cycles >= max_cycles:
                            msg = (
                                f"[HarnessForge Neuro-Symbolic Guard] Max repair cycles ({max_cycles}) exceeded "
                                f"for transition -> `{delegated_subagent}`."
                            )
                            return _block_violation(
                                config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                            )
                        state["repair_cycles"] = curr_cycles + 1
                        max_loops = max(max_loops, max_cycles)

                if current_loops >= max_loops:
                    msg = (
                        f"[HarnessForge Topology Guard] Max loop count ({max_loops}) exceeded "
                        f"for transition -> `{delegated_subagent}`."
                    )
                    return _block_violation(
                        config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                    )

                is_cyclic_remediation = (
                    target_edge.get("edge_type") in ("loopback", "tool_signal", "gate_escalate")
                    or (not target_edge.get("required", True) and delegated_subagent in visited)
                )
                is_parallel_pattern = pattern in ("orchestrator-workers", "planner-worker", "parallel-swarm")
                upstream_feeders = {
                    e.get("source")
                    for e in edges
                    if e.get("target") == delegated_subagent and e.get("required", True)
                }

                if not is_cyclic_remediation:
                    for prior in edges:
                        if prior.get("order", 1) < target_order and prior.get("required", True):
                            req_target = prior.get("target")
                            if req_target and req_target in subagents and req_target not in visited:
                                if is_parallel_pattern:
                                    is_dependency = (
                                        req_target == target_edge.get("source")
                                        or req_target in upstream_feeders
                                        or prior.get("target") == delegated_subagent
                                    )
                                    if not is_dependency:
                                        continue
                                msg = (
                                    f"[HarnessForge Topology Guard] Out-of-order subagent call blocked: "
                                    f"Cannot invoke `{delegated_subagent}` (Step {target_order}) before required "
                                    f"subagent `{req_target}` (Step {prior.get('order')}) has run."
                                )
                                return _block_violation(
                                    config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                                )

                state.setdefault("edge_counts", {})[edge_id] = current_loops + 1

        if is_antigravity and conv_id:
            state.setdefault("pending_subagents", []).append(
                {
                    "agent_id": delegated_subagent,
                    "prompt": str(tool_input.get("Prompt") or tool_input.get("prompt") or ""),
                    "model": str(tool_input.get("Model") or tool_input.get("model") or ""),
                    "dispatched_at": now_epoch,
                }
            )
        else:
            state["active_agent"] = delegated_subagent
        if delegated_subagent not in state.get("visited_nodes", []):
            state.setdefault("visited_nodes", []).append(delegated_subagent)
        save_json(STATE_PATH, state)
        in_tok, out_tok, cost_usd = estimate_tool_tokens(tool_name, tool_input)
        artifact_schema = None
        if target_edge is not None:
            artifact_schema = target_edge.get("artifact_schema")
        if not artifact_schema and pattern == "artifact-only-pipeline":
            schemas_map = pattern_config.get("artifact_schemas") or {}
            if isinstance(schemas_map, dict):
                artifact_schema = schemas_map.get(delegated_subagent)
        start_msg = f"Handoff to subagent `{delegated_subagent}`"
        if artifact_schema:
            start_msg += f" [Artifact Schema: `{artifact_schema}`]"
        emit_telemetry(
            config,
            {
                "run_id": config.get("run_id", "preview-run"),
                "timestamp": utc_now(),
                "source": "hook",
                "event_type": "SubagentStart",
                "agent_id": delegated_subagent,
                "tool_name": tool_name,
                "tool_input": tool_input,
                "status": "ok",
                "duration_ms": elapsed_ms,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cost_usd": cost_usd,
                "message": start_msg,
            },
        )
        print_hook_stdout(is_antigravity, "PreToolUse", decision="allow")
        return 0

    # Check custom architecture hooks & permission boundaries on PreToolUse
    if hook_event == "PreToolUse" and enforce:
        agent_cfg = (
            config.get("orchestrator", {})
            if active_agent == orch_id
            else subagents.get(active_agent, {})
        )
        workspace_roots = _build_workspace_roots(stdin_data)
        target_rel_path = _extract_target_path(tool_input, workspace_roots)
        agent_mem = config.get("agent_memories", {}).get(active_agent, {})
        readonly_paths = agent_mem.get("readonly_paths", []) or []
        writable_paths = agent_mem.get("writable_paths", []) or []
        matched_ro = _path_matches_memory(target_rel_path, readonly_paths)
        matched_rw = _path_matches_memory(target_rel_path, writable_paths)
        is_write_tool = bool(WRITE_TOOL_PATTERNS.match(tool_name))
        is_authorized_memory_write = False

        # 1. Check read-only memory bindings first (blocks writes even if agent has allow_write=True)
        if is_write_tool and matched_ro:
            msg = (
                f"[HarnessForge Memory Guard] Agent `{active_agent}` has read-only access to "
                f"`{matched_ro}` and cannot modify it via `{tool_name}`."
            )
            return _block_violation(
                config,
                state,
                is_antigravity,
                "PreToolUse",
                active_agent,
                tool_name,
                tool_input,
                elapsed_ms,
                msg,
                extra_fields={"metadata": {"memory_write_blocked": True, "memory_path": matched_ro}},
            )

        mcp_mem = _detect_memory_mcp(
            tool_name,
            agent_mem,
            config.get("memory_stores", []),
            tool_input=tool_input,
            arch_id=config.get("architecture_id"),
        )
        if mcp_mem and mcp_mem.get("is_write"):
            if mcp_mem.get("access") == "read":
                msg = (
                    f"[HarnessForge Memory Guard] Agent `{active_agent}` has read-only access to "
                    f"MCP memory store `{mcp_mem.get('store_id')}` and cannot invoke `{tool_name}`."
                )
                return _block_violation(
                    config,
                    state,
                    is_antigravity,
                    "PreToolUse",
                    active_agent,
                    tool_name,
                    tool_input,
                    elapsed_ms,
                    msg,
                    extra_fields={
                        "metadata": {
                            "memory_write_blocked": True,
                            "memory_store_id": mcp_mem.get("store_id"),
                        }
                    },
                )
            write_scope = mcp_mem.get("mcp_write_scope")
            if write_scope:
                mcp_targets = _extract_mcp_target_paths(mcp_mem.get("mcp_args") or {})
                if not mcp_targets or any(not _path_within_scope(tp, write_scope) for tp in mcp_targets):
                    msg = (
                        f"[HarnessForge Memory Scope Guard] MCP write to store `{mcp_mem.get('store_id')}` "
                        f"via `{tool_name}` must target explicit path(s) inside `{write_scope}/` "
                        "(pathless active-file writes and out-of-scope paths are blocked)."
                    )
                    return _block_violation(
                        config,
                        state,
                        is_antigravity,
                        "PreToolUse",
                        active_agent,
                        tool_name,
                        tool_input,
                        elapsed_ms,
                        msg,
                        extra_fields={
                            "metadata": {
                                "memory_write_blocked": True,
                                "memory_store_id": mcp_mem.get("store_id"),
                                "mcp_write_scope": write_scope,
                            }
                        },
                    )
            is_authorized_memory_write = True

        # 2. Allow explicit read_write memory paths even when agent allow_write=False on regular code
        if is_write_tool and matched_rw:
            is_authorized_memory_write = True

        if is_write_tool and not is_authorized_memory_write and not agent_cfg.get("allow_write", True):
            msg = (
                f"[HarnessForge Guardrail] Agent `{active_agent}` has `allow_write: false` "
                f"and cannot invoke `{tool_name}`. Delegate file modifications to an authorized coding subagent."
            )
            return _block_violation(
                config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
            )

        if SHELL_TOOL_PATTERNS.match(tool_name):
            if not agent_cfg.get("allow_shell", True):
                msg = f"[HarnessForge Guardrail] Agent `{active_agent}` has `allow_shell: false`."
                return _block_violation(
                    config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                )

            cmd_str = str(
                tool_input.get("command")
                or tool_input.get("CommandLine")
                or tool_input.get("cmd")
                or tool_input.get("script")
                or ""
            ).strip()
            for blocked_sub in agent_cfg.get("blocked_commands", []):
                if blocked_sub and blocked_sub in cmd_str:
                    msg = f"[HarnessForge Guardrail] Blocked dangerous command substring: `{blocked_sub}`"
                    return _block_violation(
                        config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                    )

            allowed_cmds = [str(c).strip() for c in (agent_cfg.get("allowed_commands") or []) if str(c).strip()]
            if allowed_cmds and cmd_str:
                if SHELL_CHAIN_METACHAR_RE.search(cmd_str):
                    msg = (
                        f"[HarnessForge Guardrail] Agent `{active_agent}` command contains disallowed "
                        "shell chaining/subshell metacharacters under allowed_commands allowlist."
                    )
                    return _block_violation(
                        config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                    )
                if not any(
                    cmd_str == prefix
                    or cmd_str.startswith(prefix + " ")
                    or cmd_str.startswith(prefix + "\\t")
                    for prefix in allowed_cmds
                ):
                    msg = (
                        f"[HarnessForge Guardrail] Agent `{active_agent}` command `{cmd_str}` "
                        f"is not in allowed_commands ({', '.join(allowed_cmds)})."
                    )
                    return _block_violation(
                        config, state, is_antigravity, "PreToolUse", active_agent, tool_name, tool_input, elapsed_ms, msg
                    )

        for hook in config.get("hooks", []):
            if hook.get("event") == "PreToolUse" and hook.get("action") == "block":
                target_ag = hook.get("target_agent", "*")
                if target_ag in ("*", active_agent):
                    matcher = hook.get("matcher", ".*")
                    if re.search(matcher, tool_name, re.IGNORECASE):
                        if target_ag == active_agent and not agent_cfg.get("allow_write", True) and not is_authorized_memory_write:
                            msg = f"[HarnessForge Hook `{hook.get('id')}`] {hook.get('message')}"
                            if is_antigravity:
                                print_hook_stdout(True, "PreToolUse", decision="deny", reason=msg)
                                return 0
                            sys.stderr.write(msg + "\\n")
                            return 2

    if hook_event == "SubagentStop":
        finished_agent = active_agent
        state["active_agent"] = orch_id
        save_json(STATE_PATH, state)
        emit_telemetry(
            config,
            {
                "run_id": config.get("run_id", "preview-run"),
                "timestamp": utc_now(),
                "source": "hook",
                "event_type": "SubagentStop",
                "agent_id": finished_agent,
                "status": "ok",
                "duration_ms": elapsed_ms,
                "message": f"Subagent `{finished_agent}` returned control to `{orch_id}`",
            },
        )
        return 0

    if hook_event == "Stop":
        if is_antigravity and conv_id and active_agent != orch_id:
            emit_telemetry(
                config,
                {
                    "run_id": config.get("run_id", "preview-run"),
                    "timestamp": utc_now(),
                    "source": "hook",
                    "event_type": "SubagentStop",
                    "agent_id": active_agent,
                    "status": "ok",
                    "duration_ms": elapsed_ms,
                    "message": f"Subagent `{active_agent}` returned control to `{orch_id}`",
                },
            )
            print_hook_stdout(True, "Stop", decision="allow")
            return 0

        if is_antigravity and active_agent == orch_id and stdin_data.get("fullyIdle") is False:
            print_hook_stdout(True, "Stop", decision="allow")
            return 0

        visited = set(state.get("visited_nodes", []))
        last_input = str(stdin_data.get("lastUserInput") or stdin_data.get("prompt") or "")
        is_health_check_turn = _is_bypass_command_turn(last_input, config)

        if enforce and not is_health_check_turn:
            # 1. Debate-consensus requires a Consensus Judge node visitation
            if pattern == "debate-consensus":
                judge_ids = [sid for sid in subagents if "judge" in sid.lower()]
                if not judge_ids:
                    req_targets = [
                        e.get("target")
                        for e in config.get("edges", [])
                        if e.get("required", True) and e.get("target") in subagents
                    ]
                    if req_targets:
                        judge_ids = [req_targets[-1]]
                if judge_ids and not any(jid in visited for jid in judge_ids):
                    msg = (
                        f"[HarnessForge Debate Consensus Guard] Cannot complete session before "
                        f"Consensus Judge (`{', '.join(judge_ids)}`) has adjudicated."
                    )
                    return _block_violation(
                        config, state, is_antigravity, "Stop", orch_id, "Stop", {}, elapsed_ms, msg
                    )

            # 2. Executable deterministic gate for gated-verification & neuro-symbolic
            verif_cmds = [
                str(c).strip()
                for c in (pattern_config.get("verification_commands") or [])
                if str(c).strip()
            ]
            if (
                pattern in ("gated-verification", "neuro-symbolic")
                and not state.get("escalated")
                and bool(pattern_config.get("run_deterministic_gate"))
                and verif_cmds
            ):
                workspace_root = WORKSPACE_ROOT_DEFAULT
                for cmd in verif_cmds:
                    try:
                        proc = subprocess.run(
                            cmd,
                            shell=True,
                            cwd=str(workspace_root),
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=120,
                            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0),
                        )
                        rc = proc.returncode
                        out_txt = _sanitize_surrogates((proc.stdout or "")[-500:])
                        err_txt = _sanitize_surrogates((proc.stderr or "")[-500:])
                    except Exception as exc:
                        rc = 1
                        out_txt = ""
                        err_txt = _sanitize_surrogates(str(exc))

                    if rc != 0:
                        state["last_gate_passed"] = False
                        if pattern == "gated-verification":
                            next_iter = int(state.get("iterations", 0)) + 1
                            state["iterations"] = next_iter
                            max_iter = int(pattern_config.get("max_iterations", 5))
                            esc_note = ""
                            if next_iter >= max_iter:
                                state["escalated"] = True
                                esc_target = str(pattern_config.get("escalation_target") or "human_review")
                                esc_note = f" Iteration cap ({max_iter}) reached — escalate to `{esc_target}`."
                            msg = (
                                f"[HarnessForge Deterministic Gate] Command `{cmd}` failed (exit_code={rc})."
                                f"{esc_note} stdout: {out_txt.strip()} | stderr: {err_txt.strip()}"
                            )
                        else:
                            next_cyc = int(state.get("repair_cycles", 0)) + 1
                            state["repair_cycles"] = next_cyc
                            max_cyc = int(pattern_config.get("max_repair_cycles", 5))
                            msg = (
                                f"[HarnessForge Neuro-Symbolic Signal] Command `{cmd}` failed (exit_code={rc}, "
                                f"repair_cycle={next_cyc}/{max_cyc}). stdout: {out_txt.strip()} | stderr: {err_txt.strip()}"
                            )
                        return _block_violation(
                            config,
                            state,
                            is_antigravity,
                            "Stop",
                            orch_id,
                            "Bash",
                            {"command": cmd, "exit_code": rc},
                            elapsed_ms,
                            msg,
                            tool_output=f"exit_code={rc}\\n{out_txt}\\n{err_txt}".strip()[:800],
                        )
                state["last_gate_passed"] = True
                save_json(STATE_PATH, state)

            # 3. Standard required-subagent check for non-antigravity harnesses (preserving legacy behavior)
            if not is_antigravity and pattern != "swarm-p2p":
                for edge in config.get("edges", []):
                    target = edge.get("target")
                    if edge.get("required", True) and target in subagents and target not in visited:
                        if not state.get("stop_warned"):
                            state["stop_warned"] = True
                            save_json(STATE_PATH, state)
                            msg = (
                                f"[HarnessForge Topology Guard] Cannot complete task yet: required subagent "
                                f"`{target}` has not been invoked."
                            )
                            emit_telemetry(
                                config,
                                {
                                    "run_id": config.get("run_id", "preview-run"),
                                    "timestamp": utc_now(),
                                    "source": "hook",
                                    "event_type": "TopologyViolation",
                                    "agent_id": orch_id,
                                    "status": "blocked",
                                    "duration_ms": elapsed_ms,
                                    "message": msg,
                                },
                            )
                            sys.stderr.write(msg + "\\n")
                            return 2

            # 4. Memory-to-Memory Flow Stop enforcement
            written_mem_ids = {str(x) for x in (state.get("written_memory_store_ids") or []) if x}
            for mflow in (config.get("memory_flows") or []):
                if mflow.get("trigger") not in ("on_stop", "on_stop_or_compact"):
                    continue
                if not mflow.get("require_target_write_on_stop"):
                    continue
                tgt_id = str(mflow.get("target_memory_id") or "").strip()
                if not tgt_id or tgt_id in written_mem_ids:
                    continue
                src_id = str(mflow.get("source_memory_id") or "").strip()
                ftype = str(mflow.get("flow_type") or "promote").strip()
                exec_ag = str(mflow.get("executor_agent_id") or "").strip()
                instr = str(mflow.get("instructions") or "").strip()
                exec_note = f" (assigned to `{exec_ag}`)" if exec_ag else ""
                instr_note = f" Instructions: {instr}" if instr else ""
                msg = (
                    f"[HarnessForge Memory Flow Guard] Cannot complete session before "
                    f"Memory Flow `{src_id} -> {tgt_id}` ({ftype}) writes to `{tgt_id}`{exec_note}.{instr_note}"
                )
                return _block_violation(
                    config,
                    state,
                    is_antigravity,
                    "Stop",
                    orch_id,
                    "Stop",
                    {
                        "memory_flow_id": mflow.get("id"),
                        "source_memory_id": src_id,
                        "target_memory_id": tgt_id,
                    },
                    elapsed_ms,
                    msg,
                )

        written_mem_ids = {str(x) for x in (state.get("written_memory_store_ids") or []) if x}
        stop_flow_reminders = []
        for mflow in (config.get("memory_flows") or []):
            if mflow.get("trigger") not in ("on_stop", "on_stop_or_compact"):
                continue
            tgt_id = str(mflow.get("target_memory_id") or "").strip()
            if not tgt_id or tgt_id in written_mem_ids:
                continue
            src_id = str(mflow.get("source_memory_id") or "").strip()
            ftype = str(mflow.get("flow_type") or "promote").strip()
            stop_flow_reminders.append(f"{src_id} -> {tgt_id} ({ftype})")
        stop_msg = "Harness session completed"
        if stop_flow_reminders:
            stop_msg += " | Memory flow reminders (unwritten targets): " + "; ".join(stop_flow_reminders)

        emit_telemetry(
            config,
            {
                "run_id": config.get("run_id", "preview-run"),
                "timestamp": utc_now(),
                "source": "hook",
                "event_type": "SessionStop",
                "agent_id": orch_id,
                "status": "ok",
                "duration_ms": elapsed_ms,
                "message": stop_msg,
            },
        )
        print_hook_stdout(is_antigravity, "Stop", decision="allow")
        return 0

    # Record standard PreToolUse / PostToolUse telemetry
    if hook_event in ("PreToolUse", "PostToolUse"):
        # When an invoke_subagent / Task / Agent call completes in PostToolUse, return active_agent to orchestrator
        if hook_event == "PostToolUse" and SUBAGENT_TOOL_PATTERNS.match(tool_name or ""):
            if is_antigravity and (tool_name or "").lower() == "invoke_subagent":
                print_hook_stdout(True, "PostToolUse", decision="allow")
                return 0
            finished_agent = detect_target_subagent(tool_name, tool_input, subagents) or state.get("active_agent", orch_id)
            state["active_agent"] = orch_id
            save_json(STATE_PATH, state)
            emit_telemetry(
                config,
                {
                    "run_id": config.get("run_id", "preview-run"),
                    "timestamp": utc_now(),
                    "source": "hook",
                    "event_type": "SubagentStop",
                    "agent_id": finished_agent,
                    "tool_name": tool_name,
                    "status": "ok",
                    "duration_ms": elapsed_ms,
                    "message": f"Subagent `{finished_agent}` completed delegation",
                },
            )
            print_hook_stdout(is_antigravity, "PostToolUse", decision="allow")
            return 0

        in_tok, out_tok, cost_usd = (0, 0, 0.0)
        mem_meta = {}
        if hook_event == "PreToolUse":
            state["tool_calls_count"] = state.get("tool_calls_count", 0) + 1
            save_json(STATE_PATH, state)
            in_tok, out_tok, cost_usd = estimate_tool_tokens(tool_name, tool_input)
        elif hook_event == "PostToolUse":
            target_rel_path = _extract_target_path(tool_input, _build_workspace_roots(stdin_data))
            all_mem_paths = config.get("all_memory_paths", []) or []
            path_to_id = config.get("memory_path_to_id", {}) or {}
            agent_mem = config.get("agent_memories", {}).get(active_agent, {})
            if WRITE_TOOL_PATTERNS.match(tool_name):
                matched_path = _path_matches_memory(target_rel_path, agent_mem.get("writable_paths", []) or all_mem_paths) or _path_matches_memory(target_rel_path, all_mem_paths)
                if matched_path:
                    mem_meta = {"memory_write": True, "memory_path": matched_path}
                    if path_to_id.get(matched_path):
                        mem_meta["memory_store_id"] = path_to_id[matched_path]
            elif READ_TOOL_PATTERNS.match(tool_name):
                matched_path = _path_matches_memory(target_rel_path, all_mem_paths)
                if matched_path:
                    mem_meta = {"memory_read": True, "memory_path": matched_path}
                    if path_to_id.get(matched_path):
                        mem_meta["memory_store_id"] = path_to_id[matched_path]
            else:
                mcp_mem = _detect_memory_mcp(
                    tool_name,
                    agent_mem,
                    config.get("memory_stores", []),
                    tool_input=tool_input,
                    arch_id=config.get("architecture_id"),
                )
                if mcp_mem:
                    mem_key = "memory_write" if mcp_mem.get("is_write") else "memory_read"
                    mem_meta = {mem_key: True, "memory_store_id": mcp_mem.get("store_id")}
                    mcp_targets = _extract_mcp_target_paths(mcp_mem.get("mcp_args") or {})
                    if mcp_targets:
                        mem_meta["memory_path"] = mcp_targets[0]
            if mem_meta.get("memory_write") and mem_meta.get("memory_store_id"):
                written_sid = str(mem_meta.get("memory_store_id") or "").strip()
                written_list = state.setdefault("written_memory_store_ids", [])
                if written_sid and written_sid not in written_list:
                    written_list.append(written_sid)
                    save_json(STATE_PATH, state)

        ev_payload = {
            "run_id": config.get("run_id", "preview-run"),
            "timestamp": utc_now(),
            "source": "hook",
            "event_type": hook_event,
            "agent_id": active_agent,
            "tool_name": tool_name or "tool",
            "tool_input": tool_input,
            "status": "ok",
            "duration_ms": elapsed_ms if hook_event == "PreToolUse" else 45.0,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": cost_usd,
        }
        if mem_meta:
            ev_payload["metadata"] = mem_meta
        emit_telemetry(config, ev_payload)
        print_hook_stdout(is_antigravity, hook_event, decision="allow")

    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

    files: List[CompiledFile] = [
        CompiledFile(
            relative_path=".harness-eval/topology_config.json",
            content=json_dumps_sanitized(topology_config, indent=2),
            description="Compiled topology state machine, permissions, and telemetry endpoint config",
        ),
        CompiledFile(
            relative_path=".harness-eval/state.json",
            content=json_dumps_sanitized(initial_state, indent=2),
            description="Initial runtime state for tracking active node, visited subagents, and loop counters",
        ),
        CompiledFile(
            relative_path=".harness-eval/hook_runner.py",
            content=hook_runner_script,
            description="Dual-mode runtime topology guardrail and real-time telemetry hook emitter",
            executable=True,
        ),
    ]

    if (
        blueprint.topology.pattern == "swarm-p2p"
        and blueprint.topology.pattern_config.blackboard_enabled
    ):
        bb_path = (
            blueprint.topology.pattern_config.blackboard_path or ".harness-eval/blackboard.md"
        ).strip().removeprefix("./").lstrip("/")
        if not bb_path:
            bb_path = ".harness-eval/blackboard.md"
        peer_list = ", ".join(
            [f"`{blueprint.orchestrator.id}`", *[f"`{sa.id}`" for sa in blueprint.subagents]]
        )
        blackboard_seed = (
            f"# Swarm Shared Blackboard — {blueprint.metadata.name}\n\n"
            f"- **Run ID**: `{run_id}`\n"
            f"- **Entry Peer**: `{blueprint.orchestrator.id}`\n"
            f"- **Active Peers**: {peer_list}\n"
            f"- **Max Peer Handoffs**: `{blueprint.topology.pattern_config.max_peer_handoffs}` "
            f"(Deadlock Guard: `{blueprint.topology.pattern_config.deadlock_guard}`)\n\n"
            "## Shared Pub/Sub Findings & Handoff Log\n\n"
            "_Peers append concise discoveries, blockers, and verification status below._\n"
        )
        files.append(
            CompiledFile(
                relative_path=bb_path,
                content=blackboard_seed,
                description="Seed pub/sub shared blackboard for decentralized swarm-p2p coordination",
            )
        )

    files.extend(memory_seed_files)
    return files, memory_excludes


def generate_harness_eval_files(
    blueprint: AgentArchitecture,
    harness: HarnessType,
    run_id: str,
    server_url: str = "http://127.0.0.1:8765",
) -> List[CompiledFile]:
    """Generate the injected .harness-eval/ runtime scripts and seeded memory files."""
    files, _ = generate_harness_eval_bundle(
        blueprint,
        harness,
        run_id=run_id,
        server_url=server_url,
    )
    return files
