"""Deterministic & heuristic reverse-compiler importing existing project directories into AgentArchitecture."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

from pydantic import Field

from app.commands.catalog import (
    BUILTIN_COMMANDS,
    BUILTIN_COMMAND_IDS,
    BUILTIN_COMMANDS_BY_ID,
    is_command_override_default,
    normalize_command_id,
    render_command_template,
    resolve_effective_commands,
)
from app.compilers.base import (
    AUTO_MEMORY_SKILL_MARKER,
    DEFAULT_MODEL_TIER_MAP,
    _IGNORED_SKILL_DIRS,
    _parse_skill_frontmatter,
    get_harness_models_config,
    read_skill_file_spec,
    resolve_effective_skills_with_memory,
)
from app.config import ROOT_DIR
from app.db.storage import blueprint_to_yaml, get_blueprint, save_blueprint
from app.schemas.blueprint import (
    AgentArchitecture,
    AgentMemoryBinding,
    AgentPermissions,
    BlueprintMetadata,
    CANONICAL_TOPOLOGY_PATTERNS,
    CommandSpec,
    ExecutionBudgets,
    HarnessType,
    HookSpec,
    LEGACY_TOPOLOGY_PATTERNS,
    MAX_SKILL_BUNDLE_BYTES,
    MAX_SKILL_FILES,
    MCPServerSpec,
    MemoryFlowSpec,
    MemoryStoreSpec,
    NodePosition,
    OrchestratorSpec,
    PatternConfig,
    RoleSpec,
    SkillFileSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    TopologyPattern,
    TopologySpec,
    VisualLayout,
    canonical_model_harness,
    is_opencode_harness,
    parse_optional_mcp_timeout,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
    validate_safe_slug_id,
)
from app.utils.unicode import (
    SanitizedBaseModel,
    json_loads_sanitized,
    read_text_sanitized,
    sanitize_surrogates,
    sanitize_unicode_data,
    yaml_safe_load_sanitized,
)


ImportHarnessOption = Literal["auto", "antigravity", "claude_code", "opencode", "opencode_v2", "generic"]
ResolvedImportHarness = Literal["antigravity", "claude_code", "opencode", "opencode_v2", "generic"]

_ALL_TOPOLOGY_PATTERNS: frozenset[str] = frozenset(
    (*CANONICAL_TOPOLOGY_PATTERNS, *LEGACY_TOPOLOGY_PATTERNS)
)
_BUILTIN_HARNESSFORGE_SKILLS: frozenset[str] = BUILTIN_COMMAND_IDS
_HARNESS_TIE_BREAK: Dict[str, int] = {
    "antigravity": 4,
    "claude_code": 3,
    "opencode_v2": 2,
    "opencode": 2,
    "generic": 1,
}
_SECRET_KEY_RE = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASS|AUTH|CREDENTIAL|PRIVATE|COOKIE|BEARER)",
    re.IGNORECASE,
)
_ALREADY_TEMPLATED_RE = re.compile(r"\$\{[^}]+\}|\{env:[^}]+\}|<[^>]+>")
_BEARER_VALUE_RE = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)


class DetectedPluginInfo(SanitizedBaseModel):
    id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    plugin_dir: str
    has_topology_config: bool = False


class RedactedSecretEntry(SanitizedBaseModel):
    mcp_id: str
    field: Literal["env", "headers"]
    key: str
    replacement: str


class DirectoryImportDiagnostics(SanitizedBaseModel):
    source_directory: str
    detected_harnesses: List[str]
    selected_harness: ResolvedImportHarness
    available_plugins: List[DetectedPluginInfo] = Field(default_factory=list)
    selected_plugin: Optional[str] = None
    used_topology_config: bool = False
    inferred_pattern_reason: str = ""
    discovered_files: List[str] = Field(default_factory=list)
    redacted_secrets: List[RedactedSecretEntry] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class DirectoryImportPreview(SanitizedBaseModel):
    blueprint: AgentArchitecture
    raw_yaml: str
    already_exists: bool
    existing_blueprint_path: Optional[str] = None
    diagnostics: DirectoryImportDiagnostics


class DirectoryImportResult(SanitizedBaseModel):
    blueprint: AgentArchitecture
    raw_yaml: str
    file_path: str
    action: Literal["created", "updated", "preview"]
    diagnostics: DirectoryImportDiagnostics


def _to_posix_rel(path: Path, root: Path) -> str:
    try:
        return sanitize_surrogates(path.resolve().relative_to(root.resolve()).as_posix())
    except Exception:
        return sanitize_surrogates(str(path).replace("\\", "/"))


def _slugify_blueprint_id(raw: str, fallback: str = "imported-architecture") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", sanitize_surrogates(raw or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip(".-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"arch-{cleaned}" if cleaned else fallback
    cleaned = cleaned[:128].rstrip(".")
    if not cleaned:
        cleaned = fallback
    return validate_safe_slug_id(cleaned, kind="blueprint")


def _slugify_id(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", sanitize_surrogates(raw or "").strip().lower())
    cleaned = re.sub(r"_{2,}", "_", cleaned).strip("_-")
    return cleaned or fallback


def _slugify_skill_id(raw: str, fallback: str = "custom-skill") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", sanitize_surrogates(raw or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned or fallback


def _parse_bool_str(raw: str, default: bool = False) -> bool:
    val = (raw or "").strip().strip("`").lower()
    if val in ("true", "yes", "1", "allow", "on"):
        return True
    if val in ("false", "no", "0", "deny", "ask", "off"):
        return False
    return default


def _parse_json_safe(path: Path, warnings: List[str], root: Optional[Path] = None) -> Optional[Any]:
    if not path.is_file():
        return None
    label = _to_posix_rel(path, root) if root else path.name
    try:
        raw = read_text_sanitized(path)
        return json_loads_sanitized(raw)
    except Exception as exc:
        warnings.append(f"Skipped malformed JSON file '{label}': {exc}")
        return None


def _parse_md_frontmatter_robust(raw_md: str) -> tuple[Dict[str, Any], str]:
    """Parse YAML frontmatter with a safe key:value fallback for unquoted native markdown values."""
    clean_md = sanitize_surrogates(raw_md)
    m = re.match(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n?([\s\S]*)$", clean_md)
    if not m:
        return {}, clean_md

    fm_text = m.group(1)
    body = sanitize_surrogates(m.group(2))
    meta, parsed_body = _parse_skill_frontmatter(clean_md)
    if meta:
        return meta, parsed_body

    # Line-by-line fallback when YAML contains unquoted colons or special characters
    fallback_meta: Dict[str, Any] = {}
    current_map_key: Optional[str] = None
    for line in fm_text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if current_map_key and (line.startswith("  ") or line.startswith("\t")) and ":" in line:
            sub_k, sub_v = line.strip().split(":", 1)
            sub_k = sub_k.strip().strip("\"'")
            sub_v_clean = sub_v.strip().strip("\"'")
            if isinstance(fallback_meta.get(current_map_key), dict):
                if sub_v_clean.lower() == "true":
                    fallback_meta[current_map_key][sub_k] = True
                elif sub_v_clean.lower() == "false":
                    fallback_meta[current_map_key][sub_k] = False
                else:
                    fallback_meta[current_map_key][sub_k] = sub_v_clean
            continue
        current_map_key = None
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip().strip("\"'")
            v = v.strip()
            if not v:
                fallback_meta[k] = {}
                current_map_key = k
            else:
                v_unquoted = v.strip("\"'")
                if v_unquoted.lower() == "true":
                    fallback_meta[k] = True
                elif v_unquoted.lower() == "false":
                    fallback_meta[k] = False
                elif v_unquoted.isdigit():
                    fallback_meta[k] = int(v_unquoted)
                else:
                    fallback_meta[k] = v_unquoted
    return sanitize_unicode_data(fallback_meta), body


def _resolve_target_directory(raw_path: str) -> Path:
    cleaned = sanitize_surrogates(raw_path or "").strip()
    if not cleaned:
        raise ValueError("Target directory path must not be empty.")
    cand = Path(cleaned)
    resolved = cand.resolve() if cand.is_absolute() else (ROOT_DIR / cand).resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Directory does not exist: {resolved}")
    if not resolved.is_dir():
        raise ValueError(f"Path is not a directory: {resolved}")
    return resolved


def _strip_section_7(text: str) -> str:
    return re.sub(
        r"(?:\r?\n---\s*)?\r?\n## 7\. External Reference Documentation Directory\b[\s\S]*$",
        "",
        sanitize_surrogates(text),
    ).rstrip()


def _iter_non_fenced_lines(text: str) -> List[tuple[int, str, bool]]:
    """Return (line_idx, line, in_fence) for each line in text."""
    results: List[tuple[int, str, bool]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(text.splitlines()):
        stripped = line.lstrip()
        m_fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and stripped[len(marker):].strip() == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
            results.append((idx, line, True))
            continue
        results.append((idx, line, in_fence))
    return results


def _split_top_level_contract_sections(text: str) -> tuple[str, Dict[str, str]]:
    """Split HarnessForge routing contract into preamble + numbered sections {1, 2, 3, 4, 5, 5b, 6, 6b, 6c}."""
    lines = text.splitlines()
    annotated = _iter_non_fenced_lines(text)
    section_starts: List[tuple[int, str]] = []
    for idx, line, in_fence in annotated:
        if in_fence:
            continue
        m = re.match(r"^##\s+(1|2|3|4|5b|5|6c|6b|6)\.\s+", line.strip())
        if m:
            section_starts.append((idx, m.group(1)))

    if not section_starts:
        return text, {}

    preamble = "\n".join(lines[: section_starts[0][0]]).strip()
    sections: Dict[str, str] = {}
    for pos, (start_idx, sec_key) in enumerate(section_starts):
        end_idx = section_starts[pos + 1][0] if pos + 1 < len(section_starts) else len(lines)
        sections[sec_key] = "\n".join(lines[start_idx + 1 : end_idx]).strip()
    return preamble, sections


def _extract_agy_registration_appendix(raw_text: str) -> tuple[str, Dict[str, Dict[str, Any]]]:
    """Strip `## Antigravity Subagent Registration & Invocation Contract` and recover define_subagent specs."""
    cleaned = _strip_section_7(raw_text)
    lines = cleaned.splitlines()
    annotated = _iter_non_fenced_lines(cleaned)
    appendix_idx: Optional[int] = None
    for idx, line, in_fence in annotated:
        if not in_fence and re.match(r"^##\s+Antigravity Subagent Registration & Invocation Contract\b", line.strip()):
            appendix_idx = idx
            break

    if appendix_idx is None:
        return cleaned, {}

    main_text = "\n".join(lines[:appendix_idx]).rstrip()
    appendix_text = "\n".join(lines[appendix_idx + 1 :])

    recovered: Dict[str, Dict[str, Any]] = {}
    # Split subagent blocks outside fences
    app_lines = appendix_text.splitlines()
    app_annotated = _iter_non_fenced_lines(appendix_text)
    sub_starts: List[tuple[int, str, str]] = []
    for idx, line, in_fence in app_annotated:
        if in_fence:
            continue
        m = re.match(r"^###\s+Subagent\s+`([^`]+)`\s*(?:—|--|-)\s*(.+)$", line.strip())
        if m:
            sub_starts.append((idx, m.group(1).strip(), m.group(2).strip()))

    for pos, (start_idx, sa_id, sa_name) in enumerate(sub_starts):
        end_idx = sub_starts[pos + 1][0] if pos + 1 < len(sub_starts) else len(app_lines)
        block = "\n".join(app_lines[start_idx + 1 : end_idx])

        desc = ""
        m_desc = re.search(r"-\s*`Description`:\s*(.+)$", block, re.MULTILINE)
        if m_desc:
            raw_d = m_desc.group(1).strip()
            try:
                desc = str(json_loads_sanitized(raw_d))
            except Exception:
                desc = raw_d.strip("\"'")

        allow_write = True
        allow_shell = True
        m_write = re.search(r"\(Write:\s*`(True|False)`,\s*Shell:\s*`(True|False)`\)", block)
        if m_write:
            allow_write = _parse_bool_str(m_write.group(1), True)
            allow_shell = _parse_bool_str(m_write.group(2), True)

        mcp_ids: List[str] = []
        m_mcp = re.search(r"\(Assigned MCP Servers:\s*([^\n)]+)\)", block)
        if m_mcp:
            mcp_ids = re.findall(r"`([^`]+)`", m_mcp.group(1))

        resolved_model = ""
        max_turns = 20
        m_model = re.search(
            r"\(Configured Model:\s*`([^`]+)`,\s*Max Turns:\s*`(\d+)`\)", block
        )
        if m_model:
            resolved_model = m_model.group(1).strip()
            max_turns = int(m_model.group(2))

        prompt_body = ""
        m_prompt_start = re.search(r"-\s*\*\*`SystemPrompt`\*\*:\s*\r?\n```(?:markdown)?\s*\r?\n", block)
        if m_prompt_start:
            tail = block[m_prompt_start.end() :]
            # Find closing ``` at end of block
            last_fence = tail.rfind("\n```")
            if last_fence != -1:
                prompt_body = tail[:last_fence].strip()
            elif tail.rstrip().endswith("```"):
                prompt_body = tail.rstrip()[:-3].strip()
            else:
                prompt_body = tail.strip()

        recovered[sa_id] = {
            "id": sa_id,
            "name": sa_name,
            "role": desc,
            "allow_write": allow_write,
            "allow_shell": allow_shell,
            "mcp_ids": mcp_ids,
            "resolved_model": resolved_model,
            "max_turns": max_turns,
            "prompt_body": prompt_body,
        }

    return main_text, recovered


def _infer_model_tier(
    resolved_model: str,
    tier_hint: Optional[str],
    harness: str,
    is_orchestrator: bool = False,
) -> tuple[str, Dict[str, str]]:
    """Reverse-resolve (model_tier_or_id, harness_models) from compiled resolved model & optional tier hint."""
    clean_resolved = (resolved_model or "").strip()
    clean_tier = (tier_hint or "").strip()
    canon_harness = canonical_model_harness(harness)
    effective_harness = canon_harness if canon_harness in DEFAULT_MODEL_TIER_MAP else "claude_code"

    try:
        cfg_tier_map = get_harness_models_config().get("tier_map", DEFAULT_MODEL_TIER_MAP)
    except Exception:
        cfg_tier_map = DEFAULT_MODEL_TIER_MAP

    harness_defaults = DEFAULT_MODEL_TIER_MAP.get(effective_harness, {})  # type: ignore[arg-type]
    harness_cfg_map = cfg_tier_map.get(effective_harness, harness_defaults)

    if clean_tier in ("default", "reasoning", "coding", "fast"):
        expected_cfg = harness_cfg_map.get(clean_tier)
        expected_def = harness_defaults.get(clean_tier)
        if not clean_resolved or clean_resolved in (expected_cfg, expected_def):
            return clean_tier, {}
        return clean_tier, {effective_harness: clean_resolved}

    if clean_tier and clean_resolved == clean_tier:
        return clean_tier, {}
    if clean_tier and clean_resolved:
        return clean_tier, {effective_harness: clean_resolved}

    if not clean_resolved:
        return ("default" if is_orchestrator else "coding"), {}

    # Check canonical DEFAULT_MODEL_TIER_MAP first so local harness_models.json overrides
    # do not skew tier inference on native hand-authored agent files.
    preferred_order = (
        ("default", "coding", "reasoning", "fast")
        if is_orchestrator
        else ("coding", "default", "reasoning", "fast")
    )
    for tier_key in preferred_order:
        if harness_defaults.get(tier_key) == clean_resolved:
            return tier_key, {}
    for tier_key in preferred_order:
        if harness_cfg_map.get(tier_key) == clean_resolved:
            return tier_key, {}

    return clean_resolved, {}


def _parse_mcp_badges_list(raw_text: str) -> tuple[List[str], List[tuple[str, str]]]:
    """Parse `_format_agent_mcp_badges` output into (shared_ids, [(compiled_id, raw_id), ...])."""
    shared: List[str] = []
    embedded: List[tuple[str, str]] = []
    if not raw_text or raw_text.strip().lower() == "none":
        return shared, embedded

    pattern = re.compile(
        r"`([^`]+)`\s*\((shared|embedded(?:,\s*raw ID:\s*`([^`]+)`)?|memory:\s*`[^`]+`(?:,\s*raw ID:\s*`[^`]+`)?)\)",
        re.IGNORECASE,
    )
    matched_any = False
    for m in pattern.finditer(raw_text):
        matched_any = True
        cid = m.group(1).strip()
        scope_text = m.group(2).lower()
        raw_id = (m.group(3) or cid).strip()
        if scope_text.startswith("embedded"):
            embedded.append((cid, raw_id))
        elif scope_text.startswith("memory:"):
            # Memory-bound inline MCPs belong to their MemoryStoreSpec, not agent.mcp_servers
            continue
        else:
            if cid not in shared:
                shared.append(cid)

    if not matched_any:
        for tok in re.findall(r"`([^`]+)`", raw_text):
            if tok not in shared:
                shared.append(tok)
    return shared, embedded


def _parse_pattern_protocol_section(pattern: str, section4_body: str) -> PatternConfig:
    """Parse `### Pattern Execution Protocol & Capabilities` back into PatternConfig."""
    cfg = PatternConfig()
    m_proto = re.search(
        r"###\s+Pattern Execution Protocol & Capabilities\s*\r?\n([\s\S]*)$",
        section4_body,
    )
    if not m_proto:
        return cfg
    proto = m_proto.group(1)

    def _b(name: str) -> Optional[bool]:
        m = re.search(rf"{re.escape(name)}=(True|False)", proto)
        return _parse_bool_str(m.group(1)) if m else None

    if pattern == "orchestrator-workers":
        pd = _b("parallel_dispatch")
        if pd is not None:
            cfg.parallel_dispatch = pd
        m = re.search(r"\*\*Aggregation Strategy\*\*:\s*`([^`]+)`\s+via return channel\s+`([^`]+)`", proto)
        if m:
            cfg.aggregation_strategy = m.group(1).strip()
            cfg.return_channel = m.group(2).strip()
    elif pattern == "gated-verification":
        m_st = re.search(r"score_threshold=([\d.]+)", proto)
        if m_st:
            cfg.score_threshold = float(m_st.group(1))
        m_mi = re.search(r"max_iterations=(\d+)", proto)
        if m_mi:
            cfg.max_iterations = int(m_mi.group(1))
        m_esc = re.search(r"\*\*Escalation Target\*\*:\s*`([^`]+)`", proto)
        if m_esc:
            cfg.escalation_target = m_esc.group(1).strip()
        m_dg = re.search(r"\*\*Deterministic Gate\*\*:\s*`(True|False)`", proto)
        if m_dg:
            cfg.run_deterministic_gate = _parse_bool_str(m_dg.group(1))
        m_chk = re.search(r"\*\*Checks\*\*:\s*(.*?)\s*\|\s*\*\*Verification Commands\*\*:\s*(.+)$", proto, re.MULTILINE)
        if m_chk:
            chk_raw = m_chk.group(1).strip()
            cmd_raw = m_chk.group(2).strip()
            cfg.deterministic_checks = [] if chk_raw == "None" else re.findall(r"`([^`]+)`", chk_raw)
            cfg.verification_commands = [] if cmd_raw == "None" else re.findall(r"`([^`]+)`", cmd_raw)
    elif pattern == "planner-worker":
        cbt = _b("context_bounded_trees")
        if cbt is not None:
            cfg.context_bounded_trees = cbt
        m_nt = re.search(
            r"\*\*Tree Node Types\*\*:\s*(.*?)\s*\|\s*\*\*Max Tree Depth\*\*:\s*`(\d+)`\s*\|\s*\*\*Isolated Worker Context\*\*:\s*`(True|False)`",
            proto,
        )
        if m_nt:
            cfg.tree_node_types = re.findall(r"`([^`]+)`", m_nt.group(1)) or ["AND", "OR", "LEAF"]
            cfg.max_tree_depth = int(m_nt.group(2))
            cfg.isolated_worker_context = _parse_bool_str(m_nt.group(3), True)
    elif pattern == "artifact-only-pipeline":
        ssh = _b("strict_schema_handoff")
        nsh = _b("no_shared_history")
        if ssh is not None:
            cfg.strict_schema_handoff = ssh
        if nsh is not None:
            cfg.no_shared_history = nsh
        m_sc = re.search(r"\*\*Stage Artifact Schemas\*\*:\s*(.+)$", proto, re.MULTILINE)
        if m_sc:
            schemas: Dict[str, str] = {}
            for pair in re.finditer(r"`([^`]+)`\s*->\s*`([^`]+)`", m_sc.group(1)):
                schemas[pair.group(1).strip()] = pair.group(2).strip()
            cfg.artifact_schemas = schemas
    elif pattern == "swarm-p2p":
        de = _b("decentralized_entry")
        be = _b("blackboard_enabled")
        dg = _b("deadlock_guard")
        if de is not None:
            cfg.decentralized_entry = de
        if be is not None:
            cfg.blackboard_enabled = be
        if dg is not None:
            cfg.deadlock_guard = dg
        m_bp = re.search(r"`blackboard_enabled=(?:True|False)`\s*\(`([^`]+)`\)", proto)
        if m_bp:
            cfg.blackboard_path = m_bp.group(1).strip()
        m_mp = re.search(r"\*\*Max Peer Handoffs\*\*:\s*`(\d+)`", proto)
        if m_mp:
            cfg.max_peer_handoffs = int(m_mp.group(1))
    elif pattern == "debate-consensus":
        m_dr = re.search(r"max_debate_rounds=(\d+)", proto)
        if m_dr:
            cfg.max_debate_rounds = int(m_dr.group(1))
        m_cr = re.search(
            r"\*\*Consensus Rule\*\*:\s*`([^`]+)`\s*\|\s*\*\*Require Adversarial Challenge\*\*:\s*`(True|False)`",
            proto,
        )
        if m_cr:
            rule = m_cr.group(1).strip()
            if rule in ("judge_verdict", "majority", "unanimous"):
                cfg.consensus_rule = rule  # type: ignore[assignment]
            cfg.require_adversarial_challenge = _parse_bool_str(m_cr.group(2), True)
    elif pattern == "neuro-symbolic":
        m_rc = re.search(r"max_repair_cycles=(\d+)", proto)
        if m_rc:
            cfg.max_repair_cycles = int(m_rc.group(1))
        m_sig = re.search(
            r"\*\*Execution Signals\*\*:\s*(.*?)\s*\|\s*\*\*Deterministic Gate\*\*:\s*`(True|False)`",
            proto,
        )
        if m_sig:
            cfg.signal_types = re.findall(r"`([^`]+)`", m_sig.group(1)) or ["exit_code", "stderr"]
            cfg.run_deterministic_gate = _parse_bool_str(m_sig.group(2))
        m_vc = re.search(r"\*\*Verification Commands\*\*:\s*(.+)$", proto, re.MULTILINE)
        if m_vc:
            vc_raw = m_vc.group(1).strip()
            cfg.verification_commands = [] if vc_raw == "None" else re.findall(r"`([^`]+)`", vc_raw)
    return cfg


def _parse_routing_contract_markdown(raw_md: str, harness: str) -> Dict[str, Any]:
    """Parse HarnessForge routing contract (CLAUDE.md / GEMINI.md / AGENTS.md / rules/AGENTS.md)."""
    cleaned_no_appendix, agy_define_subagents = _extract_agy_registration_appendix(raw_md)
    claude_memory_imports: List[str] = []
    m_imp = re.search(
        r"\r?\n*<!--\s*HarnessForge Memory Imports\s*-->\s*\r?\n([\s\S]*)$",
        cleaned_no_appendix,
    )
    if m_imp:
        for line in m_imp.group(1).splitlines():
            s = line.strip()
            if s.startswith("@") and len(s) > 1:
                imp_path = s[1:].strip().replace("\\", "/")
                if imp_path and imp_path not in claude_memory_imports:
                    claude_memory_imports.append(imp_path)
        cleaned_no_appendix = cleaned_no_appendix[: m_imp.start()].rstrip()
    preamble, sections = _split_top_level_contract_sections(cleaned_no_appendix)

    result: Dict[str, Any] = {
        "is_contract": bool(sections) or bool(re.search(r"^#\s+Architecture Blueprint:", cleaned_no_appendix, re.MULTILINE)),
        "metadata": {},
        "active_plugin_from_gemini": None,
        "orchestrator": {},
        "subagents": [],
        "topology": {},
        "edges": [],
        "skill_edges": [],
        "skill_edge_conditions": {},
        "skills_meta": {},
        "commands": [],
        "has_sec5b": False,
        "has_unified_sec5b": bool(
            re.search(r"^##\s+5b\.\s+Executable Slash Commands\s*$", cleaned_no_appendix, re.MULTILINE)
        ),
        "hooks": [],
        "mcp_scopes": {},
        "agy_define_subagents": agy_define_subagents,
        "claude_memory_imports": claude_memory_imports,
        "memory_stores": [],
        "memory_flows": [],
        "agent_memory_bindings": {},
        "auto_generate_memory_skills": False,
        "raw_clean_markdown": cleaned_no_appendix.strip(),
    }

    m_plugin = re.search(
        r">\s*\*\*Active Antigravity Plugin\*\*:\s*`\.agents/plugins/([^/`]+)/?`",
        cleaned_no_appendix,
    )
    if m_plugin:
        result["active_plugin_from_gemini"] = m_plugin.group(1).strip()

    m_hdr = re.search(
        r"^#\s+Architecture Blueprint:\s*(.+?)\s*\(`([^`]+)`\s+v([^)]+)\)\s*$",
        cleaned_no_appendix,
        re.MULTILINE,
    )
    if m_hdr:
        result["metadata"] = {
            "name": m_hdr.group(1).strip(),
            "id": m_hdr.group(2).strip(),
            "version": m_hdr.group(3).strip(),
        }
    else:
        m_alt_hdr = re.search(
            r"^#\s+Architecture:\s*(.+?)\s*\(v([^)]+)\)\s*$",
            cleaned_no_appendix,
            re.MULTILINE,
        )
        if m_alt_hdr:
            result["metadata"] = {
                "name": m_alt_hdr.group(1).strip(),
                "version": m_alt_hdr.group(2).strip(),
            }

    # Section 1: Orchestrator
    sec1 = sections.get("1", "")
    if sec1:
        orch: Dict[str, Any] = {}
        sec1_lines = sec1.splitlines()
        prompt_start = 0
        for idx, line in enumerate(sec1_lines):
            s = line.strip()
            m_role = re.match(
                r"^-\s+\*\*(?:Orchestrator|Entry Peer \(Decentralized Coordinator\))\*\*:\s*(.+?)\s*\(`([^`]+)`\)\s*(?:—|--|-)\s*(.*)$",
                s,
            )
            if m_role:
                orch["name"] = m_role.group(1).strip()
                orch["id"] = m_role.group(2).strip()
                orch["role"] = m_role.group(3).strip()
                prompt_start = idx + 1
                continue
            m_mod = re.match(
                r"^-\s+\*\*Target Harness\*\*:\s*`([^`]+)`\s*\|\s*\*\*Orchestrator Model\*\*:\s*`([^`]+)`\s*\(Tier:\s*`([^`]+)`\)$",
                s,
            )
            if m_mod:
                orch["resolved_model"] = m_mod.group(2).strip()
                orch["model_tier"] = m_mod.group(3).strip()
                prompt_start = idx + 1
                continue
            m_tm = re.match(
                r"^-\s+\*\*Tools\*\*:\s*(.*?)\s*\|\s*\*\*Assigned Skills\*\*:\s*(.*?)\s*\|\s*\*\*MCP Servers\*\*:\s*(.*)$",
                s,
            )
            if m_tm:
                tools_raw = m_tm.group(1).strip()
                skills_raw = m_tm.group(2).strip()
                mcp_raw = m_tm.group(3).strip()
                orch["tools"] = [] if tools_raw == "None" else re.findall(r"`([^`]+)`", tools_raw)
                if skills_raw != "None":
                    for sk_slug in re.findall(r"`/([^`]+)`", skills_raw):
                        orch.setdefault("skill_ids", []).append(sk_slug.strip())
                shared_ids, emb_pairs = _parse_mcp_badges_list(mcp_raw)
                orch["mcp_servers"] = shared_ids
                orch["embedded_mcp_hints"] = emb_pairs
                prompt_start = idx + 1
                continue
            m_cmds = re.match(r"^-\s+\*\*Assigned Commands\*\*:\s*(.*)$", s)
            if m_cmds:
                cmds_raw = m_cmds.group(1).strip()
                if cmds_raw.lower() != "none":
                    for c_slug in re.findall(r"`/([^`]+)`", cmds_raw):
                        cleaned_c = normalize_command_id(c_slug)
                        if cleaned_c and cleaned_c not in orch.setdefault("assigned_commands", []):
                            orch["assigned_commands"].append(cleaned_c)
                prompt_start = idx + 1
                continue
            if prompt_start > 0 and s == "":
                prompt_start = idx + 1
                continue
            if prompt_start > 0:
                break
        orch["system_prompt"] = "\n".join(sec1_lines[prompt_start:]).strip()
        result["orchestrator"] = orch

    # Section 2: Budgets & Permissions
    sec2 = sections.get("2", "")
    if sec2:
        orch = result["orchestrator"]
        budgets: Dict[str, Any] = {}
        perms: Dict[str, Any] = {}
        m_turns = re.search(r"-\s+\*\*Max Turns\*\*:\s*`(\d+)`", sec2)
        if m_turns:
            budgets["max_turns"] = int(m_turns.group(1))
        m_cost = re.search(r"-\s+\*\*Max Budget \(USD\)\*\*:\s*`\$([\d.]+)`", sec2)
        if m_cost:
            budgets["max_cost_usd"] = float(m_cost.group(1))
        m_to = re.search(r"-\s+\*\*Timeout\*\*:\s*`(\d+)s`", sec2)
        if m_to:
            budgets["timeout_seconds"] = int(m_to.group(1))
        m_cc = re.search(r"-\s+\*\*Context Compaction Threshold\*\*:\s*`(\d+)%`", sec2)
        if m_cc:
            budgets["context_compaction_threshold_pct"] = max(20, min(99, int(m_cc.group(1))))
        m_w = re.search(r"-\s+\*\*Orchestrator Direct File Write Allowed\*\*:\s*`(True|False)`", sec2)
        if m_w:
            perms["allow_write"] = _parse_bool_str(m_w.group(1), True)
        m_sh = re.search(r"-\s+\*\*Orchestrator Direct Shell Execution Allowed\*\*:\s*`(True|False)`", sec2)
        if m_sh:
            perms["allow_shell"] = _parse_bool_str(m_sh.group(1), True)
        m_net = re.search(r"-\s+\*\*Orchestrator Network Access Allowed\*\*:\s*`(True|False)`", sec2)
        if m_net:
            perms["allow_network"] = _parse_bool_str(m_net.group(1), False)
        m_ac = re.search(r"-\s+\*\*Orchestrator Allowed Commands\*\*:\s*(.+)$", sec2, re.MULTILINE)
        if m_ac:
            perms["allowed_commands"] = re.findall(r"`([^`]+)`", m_ac.group(1))
        m_bc = re.search(r"-\s+\*\*Orchestrator Blocked Commands\*\*:\s*(.+)$", sec2, re.MULTILINE)
        if m_bc:
            perms["blocked_commands"] = re.findall(r"`([^`]+)`", m_bc.group(1))
        if budgets:
            orch["budgets"] = budgets
        if perms:
            orch["permissions"] = perms

    # Section 3: Subagent Roster Table
    sec3 = sections.get("3", "")
    if sec3:
        for line in sec3.splitlines():
            s = line.strip()
            if not s.startswith("|") or s.startswith("| Subagent ID") or s.startswith("| :---"):
                continue
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", s)[1:-1]]
            if len(cells) < 10:
                continue
            sa_id = cells[0].strip("`").strip()
            if not sa_id:
                continue
            sa_name = cells[1].strip()
            sa_role = cells[2].replace("\\|", "|").strip()
            sa_resolved_model = cells[3].strip("`").strip()
            sa_tools = [] if cells[4].strip() == "None" else re.findall(r"`([^`]+)`", cells[4])
            sa_skills = [] if cells[5].strip() == "None" else [
                sk.strip() for sk in re.findall(r"`/([^`]+)`", cells[5])
            ]
            sa_shared_mcps, sa_emb_mcps = _parse_mcp_badges_list(cells[6])
            try:
                sa_max_turns = int(cells[7].strip("`").strip())
            except Exception:
                sa_max_turns = 20
            sa_write = _parse_bool_str(cells[8], True)
            sa_shell = _parse_bool_str(cells[9], True)
            result["subagents"].append(
                {
                    "id": sa_id,
                    "name": sa_name,
                    "role": sa_role,
                    "resolved_model": sa_resolved_model,
                    "tools": sa_tools,
                    "skill_ids": sa_skills,
                    "mcp_servers": sa_shared_mcps,
                    "embedded_mcp_hints": sa_emb_mcps,
                    "max_turns": sa_max_turns,
                    "allow_write": sa_write,
                    "allow_shell": sa_shell,
                }
            )

    # Section 4: Workflow Topology
    sec4 = sections.get("4", "")
    if sec4:
        # Look for header line directly from cleaned text because heading was stripped by splitter
        m_sec4_hdr = re.search(
            r"^##\s+4\.\s+Mandatory Workflow Topology\s*\(`([^`]+)`\s*(?:—|--|-)\s*Enforcement:\s*`([^`]+)`\)",
            cleaned_no_appendix,
            re.MULTILINE,
        )
        if m_sec4_hdr:
            pat = m_sec4_hdr.group(1).strip()
            enf = m_sec4_hdr.group(2).strip()
            if pat in _ALL_TOPOLOGY_PATTERNS:
                result["topology"]["pattern"] = pat
                result["topology"]["pattern_config"] = _parse_pattern_protocol_section(pat, sec4)
            if enf in ("prompt", "hook", "dual"):
                result["topology"]["enforcement_mode"] = enf

        edge_re = re.compile(
            r"^(\d+)\.\s+\*\*`([^`]+)`\s*->\s*`([^`]+)`\*\*\s*\[(REQUIRED|CONDITIONAL)\](?:\s*\[([^\]]+)\])?\s*(?:—|--|-)\s*\*Trigger\*:\s*(.*?)\s*\(Max loops:\s*`(\d+)`\)(?:\s*\|\s*Schema:\s*`([^`]+)`)?\s*$"
        )
        for line in sec4.splitlines():
            m_e = edge_re.match(line.strip())
            if not m_e:
                continue
            order = int(m_e.group(1))
            src = m_e.group(2).strip()
            tgt = m_e.group(3).strip()
            req = m_e.group(4) == "REQUIRED"
            etype = (m_e.group(5) or "handoff").strip()
            cond = m_e.group(6).strip()
            max_loops = int(m_e.group(7))
            schema = m_e.group(8).strip() if m_e.group(8) else None
            result["edges"].append(
                TopologyEdge(
                    id=f"edge_{src}_{tgt}_{order}",
                    source=src,
                    target=tgt,
                    condition=cond or "Always",
                    order=order,
                    required=req,
                    max_loops=max(1, min(20, max_loops)),
                    edge_type=etype if etype in ("handoff", "return", "loopback", "peer", "gate_pass", "gate_escalate", "artifact", "tool_signal") else "handoff",  # type: ignore[arg-type]
                    artifact_schema=schema,
                )
            )

    # Section 5: Skills & Agent->Skill assignments
    sec5 = sections.get("5", "")
    if sec5:
        sk_line_re = re.compile(
            r"^-\s+\*\*`([^`]+)`\*\*(?:\s*\(`([^`]+)`\))?:\s*(.*?)(?:\s*\|\s*\*\*Assigned to\*\*:\s*(.*))?$"
        )
        trigger_re = re.compile(r"^-\s+\*Trigger\s*\(`([^`]+)`\)\*:\s*(.+)$")
        current_slug: Optional[str] = None
        for line in sec5.splitlines():
            stripped = line.strip()
            if current_slug:
                m_tr = trigger_re.match(stripped)
                if m_tr:
                    ag_id = m_tr.group(1).strip()
                    cond = m_tr.group(2).strip()
                    if ag_id and cond:
                        result["skill_edge_conditions"][(ag_id, current_slug)] = cond
                        if (ag_id, current_slug) not in result["skill_edges"]:
                            result["skill_edges"].append((ag_id, current_slug))
                    continue
            m_sk = sk_line_re.match(stripped)
            if not m_sk:
                continue
            slug = m_sk.group(1).strip()
            current_slug = slug
            desc = (m_sk.group(3) or "").strip()
            assigned_raw = (m_sk.group(4) or "").strip()
            result["skills_meta"][slug] = {"description": desc}
            if assigned_raw and "Available to all agents" not in assigned_raw:
                for ag_id in re.findall(r"`([^`]+)`", assigned_raw):
                    result["skill_edges"].append((ag_id.strip(), slug))

    # Section 5b: Unified & Legacy Executable Slash Commands
    sec5b = sections.get("5b", "")
    if sec5b:
        result["has_sec5b"] = True
        unified_cmd_line_re = re.compile(r"^-\s+\*\*`/([^`]+)`\*\*(.*)$")
        for line in sec5b.splitlines():
            m_c = unified_cmd_line_re.match(line.strip())
            if not m_c:
                continue
            cmd_id = normalize_command_id(m_c.group(1))
            if not cmd_id:
                continue
            rest = m_c.group(2).strip()

            assigned_agents: List[str] = []
            m_ass = re.search(r"\s*\|\s*\*\*Assigned to\*\*:\s*(.*)$", rest)
            if m_ass:
                assigned_raw = m_ass.group(1).strip()
                rest = rest[: m_ass.start()].strip()
                if assigned_raw and "Available to all agents" not in assigned_raw:
                    for ag in re.findall(r"`([^`]+)`", assigned_raw):
                        cleaned_ag = ag.strip()
                        if cleaned_ag and cleaned_ag not in assigned_agents:
                            assigned_agents.append(cleaned_ag)

            agent_val: Optional[str] = None
            bypass_val: Optional[bool] = None
            has_unified_marker = False
            m_meta = re.match(r"^\*\(([^)]+)\)\*(.*)$", rest)
            if m_meta:
                meta_tokens = [tok.strip() for tok in m_meta.group(1).split("|")]
                rest = m_meta.group(2).strip()
                for tok in meta_tokens:
                    if tok in ("[Built-in]", "[Custom]"):
                        has_unified_marker = True
                    elif tok == "Stop-gate bypass":
                        bypass_val = True
                    else:
                        m_ag = re.match(r"^(?:Primary|Agent):\s*`([^`]+)`$", tok)
                        if m_ag:
                            agent_val = m_ag.group(1).strip() or None
                if has_unified_marker and bypass_val is None:
                    bypass_val = False

            desc_val = rest[1:].strip() if rest.startswith(":") else rest.strip()
            result["commands"].append(
                {
                    "id": cmd_id,
                    "agent": agent_val,
                    "assigned_agents": assigned_agents,
                    "bypass_stop_gates": bypass_val,
                    "has_unified_marker": has_unified_marker,
                    "description": desc_val,
                }
            )

    # Section 6: Hooks
    sec6 = sections.get("6", "")
    if sec6:
        hk_re = re.compile(
            r"^-\s+\*\*`([^`]+)`\*\*\s*\(`([^`]+)`\s+matching\s+`(.+?)`\s+on\s+`([^`]+)`\s*->\s*`([^`]+)`\):\s*(.*)$"
        )
        for line in sec6.splitlines():
            m_h = hk_re.match(line.strip())
            if not m_h:
                continue
            ev = m_h.group(2).strip()
            act = m_h.group(5).strip()
            if ev not in ("PreToolUse", "PostToolUse", "SubagentStop", "Stop", "UserPromptSubmit"):
                ev = "PreToolUse"
            if act not in ("allow", "block", "run_command", "warn"):
                act = "block"
            result["hooks"].append(
                HookSpec(
                    id=m_h.group(1).strip(),
                    event=ev,  # type: ignore[arg-type]
                    matcher=m_h.group(3).strip(),
                    target_agent=m_h.group(4).strip(),
                    action=act,  # type: ignore[arg-type]
                    message=m_h.group(6).strip() or "Action blocked by architecture guardrail hook.",
                )
            )

    # Section 6b: Connected MCP Servers & Scope Annotations
    sec6b = sections.get("6b", "")
    if sec6b:
        mcp_re = re.compile(
            r"^-\s+\*\*`([^`]+)`\*\*\s*\[([^\]]+)\]\s*\(`(stdio|sse|http)`:\s*`([^`]+)`\)"
            r"(?:\s*\(cwd:\s*`([^`]+)`\))?"
            r"(?:\s*(?:—|--|-)\s*(.*?))?"
            r"\s*\|\s*\*\*Assigned to\*\*:\s*(.*)$"
        )
        for line in sec6b.splitlines():
            m_m = mcp_re.match(line.strip())
            if not m_m:
                continue
            compiled_id = m_m.group(1).strip()
            scope_raw = m_m.group(2).strip()
            transport = m_m.group(3).strip()
            endpoint = m_m.group(4).strip()
            cwd_val = m_m.group(5).strip() if m_m.group(5) else None
            desc_val = (m_m.group(6) or "").strip()
            assigned_raw = m_m.group(7).strip()

            scope: Literal["shared", "embedded", "memory"] = "shared"
            owner_agent_id: Optional[str] = None
            owner_memory_id: Optional[str] = None
            raw_id = compiled_id
            m_emb = re.match(
                r"^embedded\s+on\s+`([^`]+)`(?:,\s*raw ID:\s*`([^`]+)`)?$",
                scope_raw,
                re.IGNORECASE,
            )
            m_mem_priv = re.match(
                r"^private\s+memory\s+`([^`]+)`\s+on\s+`([^`]+)`(?:,\s*raw ID:\s*`([^`]+)`)?$",
                scope_raw,
                re.IGNORECASE,
            )
            m_mem_shared = re.match(
                r"^memory\s+store\s+`([^`]+)`(?:,\s*raw ID:\s*`([^`]+)`)?$",
                scope_raw,
                re.IGNORECASE,
            )
            if m_emb:
                scope = "embedded"
                owner_agent_id = m_emb.group(1).strip()
                raw_id = (m_emb.group(2) or compiled_id).strip()
                assigned_agents = [owner_agent_id]
            elif m_mem_priv:
                scope = "memory"
                owner_memory_id = m_mem_priv.group(1).strip()
                owner_agent_id = m_mem_priv.group(2).strip()
                raw_id = (m_mem_priv.group(3) or compiled_id).strip()
                assigned_agents = [owner_agent_id]
            elif m_mem_shared:
                scope = "memory"
                owner_memory_id = m_mem_shared.group(1).strip()
                raw_id = (m_mem_shared.group(2) or compiled_id).strip()
                if "Unbound" in assigned_raw or "Unassigned" in assigned_raw:
                    assigned_agents = []
                else:
                    assigned_agents = re.findall(r"`([^`]+)`", assigned_raw)
            else:
                if "Unassigned" in assigned_raw:
                    assigned_agents = []
                else:
                    assigned_agents = re.findall(r"`([^`]+)`", assigned_raw)

            result["mcp_scopes"][compiled_id] = {
                "compiled_id": compiled_id,
                "raw_id": raw_id,
                "scope": scope,
                "owner_agent_id": owner_agent_id,
                "owner_memory_id": owner_memory_id,
                "assigned_agents": assigned_agents,
                "transport": transport,
                "endpoint": endpoint,
                "cwd": cwd_val,
                "description": desc_val,
            }

    # Section 6c: Memory Architecture (heuristic recovery if topology_config.json absent)
    sec6c = sections.get("6c", "")
    if sec6c:
        if "Auto-Generated Memory Skills**: Enabled" in sec6c:
            result["auto_generate_memory_skills"] = True
        mem_re = re.compile(
            r"^-\s+\*\*`([^`]+)`\*\*\s*\(`(file|native|mcp)`,\s*`(semantic|episodic|working|procedural)`,\s*`(persistent|session)`\)"
            r"(?:\s*\(([^)]*)\))?"
            r"(?:\s*\[([^\]]*)\])?"
            r"(?:\s*(?:—|--|-)\s*(.*?))?"
            r"\s*\|\s*\*\*Assigned to\*\*:\s*(.*)$"
        )
        for line in sec6c.splitlines():
            m_mem = mem_re.match(line.strip())
            if not m_mem:
                continue
            mid = m_mem.group(1).strip()
            backend = m_mem.group(2).strip()
            kind = m_mem.group(3).strip()
            lifetime = m_mem.group(4).strip()
            loc_raw = (m_mem.group(5) or "").strip()
            flags_raw = (m_mem.group(6) or "").strip()
            desc_val = (m_mem.group(7) or "").strip()
            assigned_raw = (m_mem.group(8) or "").strip()

            path_val: Optional[str] = None
            native_scope: Optional[str] = None
            mcp_srv_id: Optional[str] = None
            write_scope_val: Optional[str] = None
            if loc_raw:
                m_p = re.search(r"\bpath:\s*`([^`]+)`", loc_raw)
                if m_p:
                    path_val = m_p.group(1).strip()
                m_sc = re.search(r"\bscope:\s*`([^`]+)`", loc_raw)
                if m_sc:
                    native_scope = m_sc.group(1).strip()
                m_mc = re.search(r"\bmcp:\s*`([^`]+)`", loc_raw)
                if m_mc:
                    mcp_srv_id = m_mc.group(1).strip()
                m_ws = re.search(r"\bwrite_scope:\s*`([^`]+)`", loc_raw)
                if m_ws:
                    write_scope_val = m_ws.group(1).strip().rstrip("/") or None

            flush_compact = "flush_on_compact=True" in flags_raw
            flush_stop = "flush_on_stop=True" in flags_raw
            track_git = "track_in_git=True" in flags_raw
            preload_val: Optional[bool] = (
                True
                if "preload_in_context=True" in flags_raw
                else (False if "preload_in_context=False" in flags_raw else None)
            )
            try:
                result["memory_stores"].append(
                    MemoryStoreSpec(
                        id=mid,
                        name=mid,
                        description=desc_val,
                        backend=backend,  # type: ignore[arg-type]
                        kind=kind,  # type: ignore[arg-type]
                        lifetime=lifetime,  # type: ignore[arg-type]
                        path=path_val,
                        format="json" if (path_val and path_val.endswith(".json")) else "markdown",
                        track_in_git=track_git,
                        preload_in_context=preload_val,
                        native_scope=native_scope,  # type: ignore[arg-type]
                        mcp_server_id=mcp_srv_id,
                        mcp_write_scope=write_scope_val,
                        flush_on_compact=flush_compact,
                        flush_on_stop=flush_stop,
                    )
                )
            except Exception:
                continue
            for ag_id, acc in re.findall(r"`([^`]+)`\s*\(`(read|read_write)`\)", assigned_raw):
                result["agent_memory_bindings"].setdefault(ag_id, []).append(
                    AgentMemoryBinding(memory_id=mid, access=acc)  # type: ignore[arg-type]
                )

        flow_re = re.compile(
            r"^-\s+\*\*`([^`]+)`\*\*\s*\(`([^`]+)`\s*->\s*`([^`]+)`\)\s*"
            r"\[`([^`]+)`,\s*trigger=`([^`]+)`\](.*)$"
        )
        for line in sec6c.splitlines():
            m_fl = flow_re.match(line.strip())
            if not m_fl:
                continue
            fid, src_mid, tgt_mid, ftype, ftrig, rest = (g.strip() for g in m_fl.groups())
            exec_ag: Optional[str] = None
            req_stop = False
            m_ex = re.search(r"\|\s*\*\*Executor\*\*:\s*`([^`]+)`", rest)
            if m_ex:
                exec_ag = m_ex.group(1).strip()
            m_gt = re.search(r"\|\s*\*\*Require Target Write on Stop\*\*:\s*`(True|False)`", rest)
            if m_gt:
                req_stop = m_gt.group(1).strip() == "True"
            tail = rest
            if "—" in tail:
                instr_val = tail.split("—", 1)[1].strip()
            else:
                instr_val = ""
            try:
                result["memory_flows"].append(
                    MemoryFlowSpec(
                        id=fid,
                        source_memory_id=src_mid,
                        target_memory_id=tgt_mid,
                        flow_type=ftype if ftype in ("promote", "summarize", "sync", "archive") else "promote",  # type: ignore[arg-type]
                        trigger=ftrig if ftrig in ("on_stop_or_compact", "on_stop", "on_compact", "on_demand") else "on_stop_or_compact",  # type: ignore[arg-type]
                        executor_agent_id=exec_ag,
                        require_target_write_on_stop=req_stop,
                        instructions=instr_val,
                    )
                )
            except Exception:
                continue

    return result


def _extract_subagent_body_sections(raw_body: str, fallback_id: str) -> Dict[str, Any]:
    """Strip heading + Section 7 and parse HarnessForge-generated subagent sections."""
    cleaned = _strip_section_7(raw_body).strip()
    extracted_name: Optional[str] = None

    # Strip leading `# Name (`id`)` or `# Name` if followed by content
    lines = cleaned.splitlines()
    if lines:
        m_h1 = re.match(r"^#\s+(.+?)\s*\(`([^`]+)`\)\s*$", lines[0].strip())
        if m_h1:
            extracted_name = m_h1.group(1).strip()
            cleaned = "\n".join(lines[1:]).lstrip()

    target_headings = {
        "Role Definition",
        "Pattern Role Constraints",
        "Agent Runtime Specification",
        "Assigned Skills",
        "Assigned Commands",
        "Assigned MCP Servers",
        "Memory Access",
    }
    body_lines = cleaned.splitlines()
    annotated = _iter_non_fenced_lines(cleaned)
    splits: List[tuple[int, str]] = []
    for idx, line, in_fence in annotated:
        if in_fence:
            continue
        m_h2 = re.match(r"^##\s+(.+?)\s*$", line.strip())
        if m_h2 and m_h2.group(1).strip() in target_headings:
            splits.append((idx, m_h2.group(1).strip()))

    if splits:
        system_prompt = "\n".join(body_lines[: splits[0][0]]).strip()
        sec_map: Dict[str, str] = {}
        for pos, (start_idx, sec_name) in enumerate(splits):
            end_idx = splits[pos + 1][0] if pos + 1 < len(splits) else len(body_lines)
            sec_map[sec_name] = "\n".join(body_lines[start_idx + 1 : end_idx]).strip()
    else:
        system_prompt = cleaned.strip()
        sec_map = {}

    out: Dict[str, Any] = {
        "name": extracted_name,
        "system_prompt": system_prompt,
        "role_spec": None,
        "role_id": None,
        "role_description": None,
        "resolved_model": None,
        "model_tier": None,
        "max_turns": None,
        "tools": None,
        "allow_write": None,
        "allow_shell": None,
        "allow_network": None,
        "allowed_commands": None,
        "blocked_commands": None,
        "assigned_skills": [],
        "skill_details": {},
        "skill_edge_conditions": {},
        "assigned_commands": [],
        "shared_mcps": [],
        "embedded_mcps": [],
    }

    # Parse ## Role Definition
    role_sec = sec_map.get("Role Definition", "")
    if role_sec:
        r_lines = role_sec.splitlines()
        r_id: Optional[str] = None
        r_name: Optional[str] = None
        r_desc = ""
        instr_start = 0
        for idx, line in enumerate(r_lines):
            s = line.strip()
            m_r = re.match(r"^-\s+\*\*Role\*\*:\s*(.+?)\s*\(`([^`]+)`\)\s*$", s)
            if m_r:
                r_name = m_r.group(1).strip()
                r_id = m_r.group(2).strip()
                instr_start = idx + 1
                continue
            m_d = re.match(r"^-\s+\*\*Description\*\*:\s*(.*)$", s)
            if m_d:
                r_desc = m_d.group(1).strip()
                instr_start = idx + 1
                continue
            if instr_start > 0 and s == "":
                instr_start = idx + 1
                continue
            if instr_start > 0:
                break
        r_instr = "\n".join(r_lines[instr_start:]).strip()
        if r_id:
            out["role_id"] = r_id
            out["role_spec"] = RoleSpec(
                id=r_id,
                name=r_name or r_id,
                description=r_desc,
                instructions=r_instr,
            )

    # Parse ## Agent Runtime Specification
    rt_sec = sec_map.get("Agent Runtime Specification", "")
    if rt_sec:
        m_id_role = re.search(
            r"-\s+\*\*Agent ID\*\*:\s*`([^`]+)`\s*\|\s*\*\*Role\*\*:\s*(.*)$",
            rt_sec,
            re.MULTILINE,
        )
        if m_id_role:
            out["role_description"] = m_id_role.group(2).strip()
        m_mod = re.search(
            r"-\s+\*\*Model\*\*:\s*`([^`]+)`\s*\(Tier:\s*`([^`]+)`\)",
            rt_sec,
        )
        if m_mod:
            out["resolved_model"] = m_mod.group(1).strip()
            out["model_tier"] = m_mod.group(2).strip()
        m_mt = re.search(r"-\s+\*\*Max Turns\*\*:\s*`(\d+)`", rt_sec)
        if m_mt:
            out["max_turns"] = int(m_mt.group(1))
        m_tools = re.search(r"-\s+\*\*Tools\*\*:\s*(.+)$", rt_sec, re.MULTILINE)
        if m_tools:
            raw_t = m_tools.group(1).strip()
            out["tools"] = [] if raw_t == "None" else re.findall(r"`([^`]+)`", raw_t)
        # Optional parenthetical tolerates scoped-memory write notices emitted by
        # render_agent_runtime_constraints_markdown() after allow_write=(True|False).
        m_perms = re.search(
            r"-\s+\*\*Permissions\*\*:\s*`allow_write=(True|False)`(?:\s*\([^)]*\))?,\s*`allow_shell=(True|False)`,\s*`allow_network=(True|False)`",
            rt_sec,
        )
        if m_perms:
            out["allow_write"] = _parse_bool_str(m_perms.group(1), True)
            out["allow_shell"] = _parse_bool_str(m_perms.group(2), True)
            out["allow_network"] = _parse_bool_str(m_perms.group(3), False)
        m_ac = re.search(r"-\s+\*\*Allowed Shell Commands\*\*:\s*(.+)$", rt_sec, re.MULTILINE)
        if m_ac:
            out["allowed_commands"] = re.findall(r"`([^`]+)`", m_ac.group(1))
        m_bc = re.search(r"-\s+\*\*Blocked Shell Commands\*\*:\s*(.+)$", rt_sec, re.MULTILINE)
        if m_bc:
            out["blocked_commands"] = re.findall(r"`([^`]+)`", m_bc.group(1))

    # Parse ## Assigned Skills
    sk_sec = sec_map.get("Assigned Skills", "")
    if sk_sec:
        for line in sk_sec.splitlines():
            m_sk = re.match(
                r"^-\s+\*\*`/([^`]+)`\*\*\s*\(`([^`]+)`\):\s*(.*)$",
                line.strip(),
            )
            if m_sk:
                slug = m_sk.group(1).strip()
                raw_rest = m_sk.group(3).strip()
                parts = re.split(r"\s*\|\s*\*Trigger\*:\s*", raw_rest, maxsplit=1)
                desc = parts[0].strip()
                out["assigned_skills"].append(slug)
                detail: Dict[str, str] = {
                    "name": m_sk.group(2).strip(),
                    "description": desc,
                }
                if len(parts) > 1 and parts[1].strip():
                    cond = parts[1].strip()
                    detail["condition"] = cond
                    out["skill_edge_conditions"][slug] = cond
                out["skill_details"][slug] = detail

    # Parse ## Assigned Commands
    cmd_sec = sec_map.get("Assigned Commands", "")
    if cmd_sec:
        for line in cmd_sec.splitlines():
            m_acmd = re.match(
                r"^-\s+\*\*`/([^`]+)`\*\*(?:\s*\*\(([^)]+)\)\*)?(?::\s*(.*))?$",
                line.strip(),
            )
            if m_acmd:
                c_slug = normalize_command_id(m_acmd.group(1))
                if c_slug and c_slug not in out["assigned_commands"]:
                    out["assigned_commands"].append(c_slug)

    # Parse ## Assigned MCP Servers
    mcp_sec = sec_map.get("Assigned MCP Servers", "")
    if mcp_sec:
        shared, emb = _parse_mcp_badges_list(mcp_sec)
        out["shared_mcps"] = shared
        out["embedded_mcps"] = emb

    return out


def _normalize_mcp_entry_from_dict(raw_id: str, cfg: Dict[str, Any]) -> MCPServerSpec:
    url_val = cfg.get("url") or cfg.get("serverUrl")
    raw_type = str(cfg.get("type") or cfg.get("transport") or "").lower().strip()
    if raw_type in ("stdio", "sse", "http"):
        transport: Literal["stdio", "sse", "http"] = raw_type  # type: ignore[assignment]
    elif raw_type == "local":
        transport = "stdio"
    elif raw_type == "remote" or url_val:
        transport = "sse" if (url_val and "/sse" in str(url_val).lower()) else "http"
    else:
        transport = "stdio"

    raw_cmd = cfg.get("command")
    raw_args = cfg.get("args")
    raw_cwd = cfg.get("cwd")
    cwd = str(raw_cwd).strip() if isinstance(raw_cwd, str) and raw_cwd.strip() else None

    if isinstance(raw_cmd, list) and raw_cmd:
        cmd_str, args, unwrapped_cwd = _unwrap_opencode_local_command([str(x) for x in raw_cmd])
        if unwrapped_cwd and not cwd:
            cwd = unwrapped_cwd
        command: Optional[str] = cmd_str
    else:
        command = str(raw_cmd) if raw_cmd is not None else None
        args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []

    if transport == "stdio" and not command:
        command = "npx"

    raw_env = cfg.get("env") if isinstance(cfg.get("env"), dict) else cfg.get("environment")
    env = (
        {str(k).strip(): str(v if v is not None else "") for k, v in raw_env.items() if str(k).strip()}
        if isinstance(raw_env, dict)
        else {}
    )
    raw_headers = cfg.get("headers")
    headers = (
        {str(k).strip(): str(v if v is not None else "") for k, v in raw_headers.items() if str(k).strip()}
        if isinstance(raw_headers, dict)
        else {}
    )

    return MCPServerSpec(
        id=raw_id,
        description=str(cfg.get("description") or "").strip(),
        transport=transport,
        command=command if transport == "stdio" else None,
        args=args if transport == "stdio" else [],
        cwd=cwd if transport == "stdio" else None,
        url=str(url_val).strip() if (transport != "stdio" and url_val) else None,
        headers=headers if transport != "stdio" else {},
        env=env,
        timeout=parse_optional_mcp_timeout(cfg.get("timeout"), strict=False),
    )


def _unwrap_opencode_local_command(cmd_list: List[str]) -> tuple[Optional[str], List[str], Optional[str]]:
    """Unwrap OpenCode `build_opencode_local_command` shell wrappers back into (command, args, cwd)."""
    if not cmd_list:
        return None, [], None

    # POSIX sh -c 'cd -- "$1" && shift && exec "$@"' -- <cwd> <command> <args...>
    if (
        len(cmd_list) >= 6
        and cmd_list[0] in ("sh", "/bin/sh", "bash")
        and cmd_list[1] == "-c"
        and cmd_list[3] == "--"
        and "cd --" in cmd_list[2]
    ):
        cwd = cmd_list[4]
        command = cmd_list[5]
        args = cmd_list[6:]
        return command, args, cwd

    # Windows PowerShell wrapper:
    # ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference = 'Stop'; Set-Location -LiteralPath '...'; & '...' '...'"]
    if (
        len(cmd_list) >= 4
        and Path(cmd_list[0]).name.lower() in ("powershell", "powershell.exe", "pwsh", "pwsh.exe")
        and "-Command" in cmd_list
    ):
        cmd_idx = cmd_list.index("-Command")
        if cmd_idx + 1 < len(cmd_list):
            script = cmd_list[cmd_idx + 1]
            m_ps = re.search(
                r"Set-Location\s+-LiteralPath\s+'((?:''|[^'])*)'\s*;\s*&\s*(.+)$",
                script,
                re.DOTALL,
            )
            if m_ps:
                cwd = m_ps.group(1).replace("''", "'")
                rest = m_ps.group(2).strip()
                tokens: List[str] = []
                for m_tok in re.finditer(r"'((?:''|[^'])*)'|(\S+)", rest):
                    if m_tok.group(1) is not None:
                        tokens.append(m_tok.group(1).replace("''", "'"))
                    elif m_tok.group(2) is not None:
                        tokens.append(m_tok.group(2))
                if tokens:
                    return tokens[0], tokens[1:], cwd

    return cmd_list[0], cmd_list[1:], None


def _extract_mcp_map_from_json(
    data: Any,
    warnings: List[str],
    source_label: str,
    is_opencode: bool = False,
) -> Dict[str, MCPServerSpec]:
    if not isinstance(data, dict):
        return {}
    raw_map: Any = None
    if is_opencode:
        raw_oc_mcp = data.get("mcp")
        if isinstance(raw_oc_mcp, dict) and isinstance(raw_oc_mcp.get("servers"), dict):
            raw_map = raw_oc_mcp.get("servers")
        else:
            raw_map = raw_oc_mcp
    else:
        raw_map = data.get("mcpServers") or data.get("mcp_servers") or data.get("mcp")
        if raw_map is None and any(
            isinstance(v, dict) and ("command" in v or "url" in v or "serverUrl" in v)
            for v in data.values()
        ):
            raw_map = data

    if not isinstance(raw_map, dict):
        return {}

    parsed: Dict[str, MCPServerSpec] = {}
    for mid, cfg in raw_map.items():
        clean_id = str(mid).strip()
        if not clean_id or not isinstance(cfg, dict):
            continue
        if is_opencode and clean_id == "playwright" and cfg.get("enabled") is False:
            # Skip default disabled playwright stub generated by OpenCodeAdapter
            continue
        try:
            parsed[clean_id] = _normalize_mcp_entry_from_dict(clean_id, cfg)
        except Exception as exc:
            warnings.append(f"Skipped invalid MCP entry '{clean_id}' in '{source_label}': {exc}")
    return parsed


def redact_mcp_server_secrets(
    mcp_servers_or_bp: Union[AgentArchitecture, Sequence[MCPServerSpec]],
    orchestrator: Optional[OrchestratorSpec] = None,
    subagents: Optional[Sequence[SubagentSpec]] = None,
) -> List[RedactedSecretEntry]:
    """Redact literal sensitive values in MCP server `env` and `headers` into `${ENV_VAR}` placeholders."""
    entries: List[RedactedSecretEntry] = []

    def _redact_server(srv: MCPServerSpec) -> MCPServerSpec:
        new_env = dict(srv.env)
        env_changed = False
        for k, v in list(new_env.items()):
            if not _SECRET_KEY_RE.search(k):
                continue
            val = (v or "").strip()
            if not val or _ALREADY_TEMPLATED_RE.search(val):
                continue
            var_name = re.sub(r"[^A-Za-z0-9_]+", "_", k.strip()).strip("_").upper() or "SECRET_VALUE"
            replacement = f"${{{var_name}}}"
            new_env[k] = replacement
            env_changed = True
            entries.append(
                RedactedSecretEntry(mcp_id=srv.id, field="env", key=k, replacement=replacement)
            )

        new_headers = dict(srv.headers)
        headers_changed = False
        for k, v in list(new_headers.items()):
            if not _SECRET_KEY_RE.search(k):
                continue
            val = (v or "").strip()
            if not val or _ALREADY_TEMPLATED_RE.search(val):
                continue
            clean_key = re.sub(r"[^A-Za-z0-9_]+", "_", k.strip()).strip("_").upper() or "HEADER"
            m_bearer = _BEARER_VALUE_RE.match(val)
            if m_bearer:
                if clean_key == "AUTHORIZATION":
                    replacement = "Bearer ${AUTHORIZATION_TOKEN}"
                else:
                    replacement = f"Bearer ${{{clean_key}_TOKEN}}"
            else:
                replacement = f"${{{clean_key}}}"
            new_headers[k] = replacement
            headers_changed = True
            entries.append(
                RedactedSecretEntry(mcp_id=srv.id, field="headers", key=k, replacement=replacement)
            )

        if env_changed or headers_changed:
            return srv.model_copy(update={"env": new_env, "headers": new_headers})
        return srv

    if isinstance(mcp_servers_or_bp, AgentArchitecture):
        bp = mcp_servers_or_bp
        bp.mcp_servers = [_redact_server(s) for s in bp.mcp_servers]
        bp.orchestrator.embedded_mcp_servers = [
            _redact_server(s) for s in bp.orchestrator.embedded_mcp_servers
        ]
        for sa in bp.subagents:
            sa.embedded_mcp_servers = [_redact_server(s) for s in sa.embedded_mcp_servers]
        return entries

    # Sequence[MCPServerSpec] mode (updates list in-place if mutable, plus optional agents)
    if isinstance(mcp_servers_or_bp, list):
        mcp_servers_or_bp[:] = [_redact_server(s) for s in mcp_servers_or_bp]
    else:
        for s in mcp_servers_or_bp:
            _redact_server(s)

    if orchestrator is not None:
        orchestrator.embedded_mcp_servers = [
            _redact_server(s) for s in orchestrator.embedded_mcp_servers
        ]
    if subagents is not None:
        for sa in subagents:
            sa.embedded_mcp_servers = [_redact_server(s) for s in sa.embedded_mcp_servers]

    return entries


def _scan_antigravity_plugins(root: Path, warnings: List[str]) -> List[DetectedPluginInfo]:
    plugins_dir = root / ".agents" / "plugins"
    if not plugins_dir.is_dir():
        return []
    plugins: List[DetectedPluginInfo] = []
    for pdir in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
        if not pdir.is_dir():
            continue
        markers = (
            pdir / "plugin.json",
            pdir / "agents",
            pdir / "rules" / "AGENTS.md",
            pdir / "skills",
            pdir / "mcp_config.json",
            pdir / "hooks.json",
            pdir / ".harness-eval" / "topology_config.json",
        )
        if not any(m.exists() for m in markers):
            continue
        meta = _parse_json_safe(pdir / "plugin.json", warnings, root=root)
        meta_dict = meta if isinstance(meta, dict) else {}
        plugins.append(
            DetectedPluginInfo(
                id=pdir.name,
                name=str(meta_dict.get("name") or pdir.name).strip(),
                version=str(meta_dict.get("version") or "1.0.0").strip(),
                description=str(meta_dict.get("description") or "").strip(),
                plugin_dir=_to_posix_rel(pdir, root),
                has_topology_config=(pdir / ".harness-eval" / "topology_config.json").is_file(),
            )
        )
    return plugins


def _detect_harnesses_and_scores(
    root: Path,
    plugins: List[DetectedPluginInfo],
) -> tuple[List[ResolvedImportHarness], Dict[ResolvedImportHarness, int]]:
    detected: List[ResolvedImportHarness] = []
    scores: Dict[ResolvedImportHarness, int] = {}

    # Antigravity
    agy_loose_dirs = [
        root / ".agents" / sub
        for sub in ("agents", "skills", "rules", "hooks.json", "mcp_config.json")
    ] + [
        root / ".agent" / sub
        for sub in ("agents", "skills", "rules", "hooks.json", "mcp_config.json")
    ]
    if (root / "GEMINI.md").is_file() or plugins or any(p.exists() for p in agy_loose_dirs):
        detected.append("antigravity")
        sa_cnt = sum(
            len(list((root / p.plugin_dir / "agents").glob("*.md")))
            for p in plugins
            if (root / p.plugin_dir / "agents").is_dir()
        )
        sa_cnt += sum(
            len(list(d.glob("*.md")))
            for d in (root / ".agents" / "agents", root / ".agent" / "agents")
            if d.is_dir()
        )
        sk_cnt = sum(
            len(list((root / p.plugin_dir / "skills").glob("*/SKILL.md")))
            for p in plugins
            if (root / p.plugin_dir / "skills").is_dir()
        )
        sk_cnt += sum(
            len(list(d.glob("*/SKILL.md")))
            for d in (root / ".agents" / "skills", root / ".agent" / "skills")
            if d.is_dir()
        )
        cfg_cnt = (
            (1 if (root / "GEMINI.md").is_file() else 0)
            + len(plugins) * 2
            + sum(1 for p in agy_loose_dirs if p.exists())
        )
        scores["antigravity"] = sa_cnt * 10 + sk_cnt * 3 + cfg_cnt

    # Claude Code
    cc_markers = [
        root / ".claude" / sub
        for sub in ("agents", "skills", "commands", "settings.local.json", "settings.json")
    ]
    if (root / "CLAUDE.md").is_file() or (root / ".mcp.json").is_file() or any(p.exists() for p in cc_markers):
        detected.append("claude_code")
        sa_cnt = len(list((root / ".claude" / "agents").glob("*.md"))) if (root / ".claude" / "agents").is_dir() else 0
        sk_cnt = len(list((root / ".claude" / "skills").glob("*/SKILL.md"))) if (root / ".claude" / "skills").is_dir() else 0
        cmd_cnt = len(list((root / ".claude" / "commands").glob("*.md"))) if (root / ".claude" / "commands").is_dir() else 0
        cfg_cnt = (
            (1 if (root / "CLAUDE.md").is_file() else 0)
            + (1 if (root / ".mcp.json").is_file() else 0)
            + (1 if (root / ".claude" / "settings.local.json").is_file() else 0)
            + (1 if (root / ".claude" / "settings.json").is_file() else 0)
        )
        scores["claude_code"] = sa_cnt * 10 + sk_cnt * 3 + cmd_cnt * 2 + cfg_cnt

    # OpenCode (V1 and V2)
    oc_markers = [
        root / ".opencode" / sub
        for sub in ("agent", "agents", "command", "commands", "plugin", "plugins", "skills")
    ]
    if (root / "opencode.json").is_file() or any(p.exists() for p in oc_markers):
        oc_data: Dict[str, Any] = {}
        if (root / "opencode.json").is_file():
            try:
                parsed_oc = json_loads_sanitized(read_text_sanitized(root / "opencode.json"))
                if isinstance(parsed_oc, dict):
                    oc_data = parsed_oc
            except Exception:
                oc_data = {}

        oc_v2_signals = (
            (root / ".opencode" / "agents").is_dir()
            or (root / ".opencode" / "commands").is_dir()
            or (root / ".opencode" / "plugins").is_dir()
            or isinstance(oc_data.get("agents"), dict)
            or isinstance(oc_data.get("permissions"), list)
            or "default_agent" in oc_data
            or (isinstance(oc_data.get("mcp"), dict) and isinstance(oc_data["mcp"].get("servers"), dict))
        )
        oc_harness: ResolvedImportHarness = "opencode_v2" if oc_v2_signals else "opencode"
        detected.append(oc_harness)

        sa_cnt = (
            (len(list((root / ".opencode" / "agent").glob("*.md"))) if (root / ".opencode" / "agent").is_dir() else 0)
            + (len(list((root / ".opencode" / "agents").glob("*.md"))) if (root / ".opencode" / "agents").is_dir() else 0)
        )
        if sa_cnt == 0 and oc_data:
            if isinstance(oc_data.get("agents"), dict):
                sa_cnt = len(oc_data["agents"])
            elif isinstance(oc_data.get("agent"), dict):
                sa_cnt = len(oc_data["agent"])
        sk_cnt = len(list((root / ".opencode" / "skills").glob("*/SKILL.md"))) if (root / ".opencode" / "skills").is_dir() else 0
        cmd_cnt = (
            (len(list((root / ".opencode" / "command").glob("*.md"))) if (root / ".opencode" / "command").is_dir() else 0)
            + (len(list((root / ".opencode" / "commands").glob("*.md"))) if (root / ".opencode" / "commands").is_dir() else 0)
        )
        cfg_cnt = (1 if (root / "opencode.json").is_file() else 0) + (1 if (root / "AGENTS.md").is_file() else 0)
        scores[oc_harness] = sa_cnt * 10 + sk_cnt * 3 + cmd_cnt * 2 + cfg_cnt

    # Generic fallback when no specialized harness was found
    generic_files = [
        root / "AGENTS.md",
        root / "GEMINI.md",
        root / "CLAUDE.md",
        root / "mcp.json",
    ]
    if not detected and any(f.is_file() for f in generic_files):
        detected.append("generic")
        scores["generic"] = sum(1 for f in generic_files if f.is_file())

    return detected, scores


def _load_topology_config(
    root: Path,
    selected_plugin: Optional[DetectedPluginInfo],
    warnings: List[str],
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    candidates: List[Path] = []
    if selected_plugin is not None:
        candidates.append(root / selected_plugin.plugin_dir / ".harness-eval" / "topology_config.json")
    candidates.extend(
        [
            root / ".harness-eval" / "topology_config.json",
            root / ".agents" / ".harness-eval" / "topology_config.json",
            root / ".agent" / ".harness-eval" / "topology_config.json",
        ]
    )
    for cand in candidates:
        if cand.is_file():
            data = _parse_json_safe(cand, warnings, root=root)
            if isinstance(data, dict):
                return data, _to_posix_rel(cand, root)
    return None, None


def _extract_command_callouts(body: str) -> tuple[Optional[str], List[str], str]:
    """Strip leading Primary/Target Agent and Assigned Agents blockquotes from a command markdown body."""
    lines = (body or "").splitlines()
    idx = 0
    n = len(lines)
    primary_agent: Optional[str] = None
    assigned_agents: List[str] = []
    seen_assigned: set[str] = set()

    while idx < n:
        stripped = lines[idx].strip()
        if stripped == "":
            idx += 1
            continue
        m_prim = re.match(
            r"^>\s*(?:Primary|Target)\s+Agent:\s*`([^`]+)`\s*$",
            stripped,
            re.IGNORECASE,
        )
        if m_prim:
            val = m_prim.group(1).strip()
            if val:
                primary_agent = val
            idx += 1
            continue
        m_ass = re.match(
            r"^>\s*Assigned\s+Agents:\s*(.+)$",
            stripped,
            re.IGNORECASE,
        )
        if m_ass:
            for ag in re.findall(r"`([^`]+)`", m_ass.group(1)):
                cleaned_ag = ag.strip()
                if cleaned_ag and cleaned_ag not in seen_assigned:
                    seen_assigned.add(cleaned_ag)
                    assigned_agents.append(cleaned_ag)
            idx += 1
            continue
        break

    return primary_agent, assigned_agents, "\n".join(lines[idx:]).strip()


def _seed_commands_from_contract(
    contract: Dict[str, Any],
) -> tuple[Dict[str, CommandSpec], Dict[str, Dict[str, Any]], set[str]]:
    """Seed parsed CommandSpec map from routing contract Section 5b metadata."""
    commands_by_id: Dict[str, CommandSpec] = {}
    contract_cmd_meta: Dict[str, Dict[str, Any]] = {}
    for c_item in contract.get("commands", []):
        cid = normalize_command_id(str(c_item.get("id") or ""))
        if not cid:
            continue
        contract_cmd_meta[cid] = c_item
        commands_by_id[cid] = CommandSpec(
            id=cid,
            description=(
                str(c_item.get("description") or "")
                if c_item.get("has_unified_marker")
                else (str(c_item.get("description") or "") or f"Command /{cid}")
            ),
            prompt=str(c_item.get("description") or "") or f"Execute /{cid}",
            agent=c_item.get("agent"),
            assigned_agents=list(c_item.get("assigned_agents") or []),
            bypass_stop_gates=c_item.get("bypass_stop_gates"),
        )
    return commands_by_id, contract_cmd_meta, set(contract_cmd_meta.keys())


def _merge_command_file_spec(
    commands_by_id: Dict[str, CommandSpec],
    contract_cmd_meta: Dict[str, Dict[str, Any]],
    c_slug: str,
    meta: Dict[str, Any],
    body: str,
) -> None:
    """Merge a parsed command markdown file with existing Section 5b metadata."""
    callout_agent, callout_assigned, cleaned_prompt = _extract_command_callouts(body)
    prev = commands_by_id.get(c_slug)
    c_meta = contract_cmd_meta.get(c_slug, {})
    has_unified = bool(c_meta.get("has_unified_marker"))

    if "description" in meta and meta["description"] is not None:
        desc = str(meta["description"]).strip()
        if not desc and not has_unified:
            desc = (
                (prev.description if prev else "")
                or _extract_first_summary_line(cleaned_prompt)
                or f"Custom command /{c_slug}"
            )
    else:
        desc = (
            (prev.description if prev else "")
            or _extract_first_summary_line(cleaned_prompt)
            or f"Custom command /{c_slug}"
        )

    fm_agent = str(meta.get("agent")).strip() if meta.get("agent") else None
    if callout_agent:
        agent_val = callout_agent
    elif has_unified:
        agent_val = prev.agent if prev else None
    else:
        agent_val = (prev.agent if prev else None) or fm_agent

    if prev and prev.assigned_agents:
        assigned_agents = list(prev.assigned_agents)
    else:
        assigned_agents = callout_assigned

    commands_by_id[c_slug] = CommandSpec(
        id=c_slug,
        description=desc,
        prompt=cleaned_prompt or desc,
        agent=agent_val,
        assigned_agents=assigned_agents,
        enabled=True,
        bypass_stop_gates=prev.bypass_stop_gates if prev else None,
    )


def _parse_skill_directory(
    skill_dir: Path,
    root: Path,
    discovered_files: List[str],
    link_skill_source_dirs: bool,
    is_hf_origin: bool,
    contract_skill_meta: Dict[str, Dict[str, str]],
) -> Optional[tuple[Optional[SkillSpec], Optional[CommandSpec]]]:
    """Parse `<skill_dir>/SKILL.md`, returning (SkillSpec, None) or (None, CommandSpec) for Antigravity command skills."""
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return None
    discovered_files.append(_to_posix_rel(skill_md, root))

    raw = read_text_sanitized(skill_md)
    meta, body = _parse_md_frontmatter_robust(raw)
    slug = _slugify_skill_id(str(meta.get("name") or skill_dir.name))
    clean_body = body.strip()

    # Antigravity encodes CommandSpec as SKILL.md beginning with `# Command: /<slug>`
    m_cmd = re.match(
        r"^#\s+Command:\s+/([a-z0-9_-]+)\s*(?:(?:\r?\n)+([\s\S]*))?$",
        clean_body,
    )
    if m_cmd:
        cmd_id = m_cmd.group(1).strip()
        raw_cmd_body = (m_cmd.group(2) or "").strip()
        cmd_agent, cmd_assigned, cmd_prompt = _extract_command_callouts(raw_cmd_body)
        if "description" in meta and meta["description"] is not None:
            cmd_desc = str(meta["description"]).strip()
        else:
            cmd_desc = f"Command /{cmd_id}"
        return None, CommandSpec(
            id=cmd_id,
            description=cmd_desc,
            prompt=cmd_prompt or cmd_desc,
            agent=cmd_agent,
            assigned_agents=cmd_assigned,
        )

    # Discover supporting files inside skill bundle
    extra_files: List[Path] = []
    embedded_files: List[SkillFileSpec] = []
    seen_embedded_lower: set[str] = set()
    total_embedded_bytes = 0
    for fpath in sorted(skill_dir.rglob("*")):
        if not fpath.is_file():
            continue
        rel_parts = fpath.relative_to(skill_dir).parts
        if any(p in _IGNORED_SKILL_DIRS for p in rel_parts):
            continue
        rel_posix = "/".join(rel_parts)
        if rel_posix.lower() != "skill.md":
            extra_files.append(fpath)
            discovered_files.append(_to_posix_rel(fpath, root))
            spec, _skip = read_skill_file_spec(fpath, rel_posix)
            if (
                spec is not None
                and spec.path.lower() not in seen_embedded_lower
                and len(embedded_files) < MAX_SKILL_FILES
                and total_embedded_bytes + spec.decoded_byte_size() <= MAX_SKILL_BUNDLE_BYTES
            ):
                seen_embedded_lower.add(spec.path.lower())
                total_embedded_bytes += spec.decoded_byte_size()
                embedded_files.append(spec)

    # Derive display name and strip compiler-injected `# <Title>` header on inline skills
    extracted_title: Optional[str] = None
    m_h1 = re.match(r"^#\s+([^\r\n]+)\s*(?:\r?\n){1,2}([\s\S]*)$", clean_body)
    if m_h1:
        heading_text = m_h1.group(1).strip()
        rest_body = m_h1.group(2).strip()
        if is_hf_origin or _slugify_skill_id(heading_text) == slug or str(meta.get("title") or "").strip() == heading_text:
            extracted_title = heading_text
            if rest_body and not extra_files:
                clean_body = rest_body

    sk_name = (
        str(meta.get("title") or "").strip()
        or extracted_title
        or slug.replace("-", " ").replace("_", " ").title()
    )
    sk_desc = (
        str(meta.get("description") or "").strip()
        or contract_skill_meta.get(slug, {}).get("description", "").strip()
    )
    if not sk_desc:
        first_line = next(
            (ln.strip() for ln in clean_body.splitlines() if ln.strip() and not ln.strip().startswith("#")),
            "",
        )
        sk_desc = first_line[:240] if first_line else f"Imported skill `{slug}`"

    source_dir: Optional[str] = None
    if link_skill_source_dirs and (extra_files or embedded_files):
        source_dir = sanitize_surrogates(str(skill_dir.resolve()).replace("\\", "/"))

    return (
        SkillSpec(
            id=slug,
            name=sk_name,
            description=sk_desc,
            instructions=clean_body,
            source_dir=source_dir,
            files=embedded_files,
        ),
        None,
    )


def _merge_mcp_hints_from_section6b(
    mcp_specs: Dict[str, MCPServerSpec],
    mcp_scopes: Dict[str, Dict[str, Any]],
) -> None:
    """Enrich parsed MCPServerSpecs with descriptions/cwd or synthesize missing ones if declared in Section 6b."""
    for cid, info in mcp_scopes.items():
        if cid in mcp_specs:
            updates: Dict[str, Any] = {}
            if info.get("description") and not mcp_specs[cid].description:
                updates["description"] = info["description"]
            if info.get("cwd") and not mcp_specs[cid].cwd:
                updates["cwd"] = info["cwd"]
            if updates:
                mcp_specs[cid] = mcp_specs[cid].model_copy(update=updates)


def _resolve_mcp_scopes_into_blueprint(
    orchestrator: OrchestratorSpec,
    subagents: List[SubagentSpec],
    raw_mcp_specs: Dict[str, MCPServerSpec],
    contract_mcp_scopes: Dict[str, Dict[str, Any]],
    agent_shared_hints: Dict[str, List[str]],
    agent_embedded_hints: Dict[str, List[tuple[str, str]]],
    attach_unassigned_to_orchestrator: bool = False,
    out_memory_mcp_specs: Optional[Dict[str, MCPServerSpec]] = None,
) -> tuple[List[MCPServerSpec], List[str]]:
    """Separate independent shared MCPs, per-agent embedded MCPs, and memory-store inline MCPs."""
    warnings: List[str] = []
    _merge_mcp_hints_from_section6b(raw_mcp_specs, contract_mcp_scopes)

    all_agents: List[Union[OrchestratorSpec, SubagentSpec]] = [orchestrator, *subagents]
    agent_by_id: Dict[str, Union[OrchestratorSpec, SubagentSpec]] = {ag.id: ag for ag in all_agents}

    # Build compiled_id -> (owner_agent_id, raw_id) map for embedded MCPs
    embedded_map: Dict[str, tuple[str, str]] = {}
    memory_scoped_ids: set[str] = set()
    for cid, info in contract_mcp_scopes.items():
        if info.get("scope") == "embedded" and info.get("owner_agent_id") in agent_by_id:
            embedded_map[cid] = (str(info["owner_agent_id"]), str(info.get("raw_id") or cid))
        elif info.get("scope") == "memory":
            memory_scoped_ids.add(cid)

    for ag_id, pairs in agent_embedded_hints.items():
        if ag_id not in agent_by_id:
            continue
        for cid, raw_id in pairs:
            if cid not in embedded_map:
                embedded_map[cid] = (ag_id, raw_id or cid)

    # Heuristic fallback: `<agent_id>__<raw_id>` namespaced MCP in config JSON when not marked shared or memory
    for cid in raw_mcp_specs:
        if cid in embedded_map or cid in memory_scoped_ids:
            continue
        sc_info = contract_mcp_scopes.get(cid)
        if sc_info and sc_info.get("scope") in ("shared", "memory"):
            continue
        if "__" in cid:
            prefix, raw_part = cid.split("__", 1)
            if prefix in agent_by_id and raw_part:
                embedded_map[cid] = (prefix, raw_part)

    independent_specs: List[MCPServerSpec] = []
    independent_ids: set[str] = set()

    for cid, srv in raw_mcp_specs.items():
        if cid in memory_scoped_ids:
            if out_memory_mcp_specs is not None:
                out_memory_mcp_specs[cid] = srv.model_copy(deep=True)
        elif cid in embedded_map:
            owner_id, raw_id = embedded_map[cid]
            owner = agent_by_id[owner_id]
            existing_emb_ids = {s.id for s in owner.embedded_mcp_servers}
            if raw_id not in existing_emb_ids:
                owner.embedded_mcp_servers.append(srv.model_copy(deep=True, update={"id": raw_id}))
        else:
            independent_specs.append(srv.model_copy(deep=True))
            independent_ids.add(cid)

    # Wire independent MCP bindings to agents
    for ag in all_agents:
        ordered_shared: List[str] = []
        seen_shared: set[str] = set()
        for mid in [*ag.mcp_servers, *agent_shared_hints.get(ag.id, [])]:
            if mid in embedded_map or mid in memory_scoped_ids:
                continue
            if mid not in independent_ids:
                # Keep warning rather than silently breaking if referenced in agent prompt
                if mid not in seen_shared:
                    warnings.append(
                        f"Agent '{ag.id}' references MCP '{mid}' which was not found in MCP config files."
                    )
                continue
            if mid not in seen_shared:
                seen_shared.add(mid)
                ordered_shared.append(mid)
        ag.mcp_servers = ordered_shared

    # Also apply explicit shared assignments from Section 6b
    for cid, info in contract_mcp_scopes.items():
        if info.get("scope") == "shared" and cid in independent_ids:
            for ag_id in info.get("assigned_agents", []):
                ag = agent_by_id.get(ag_id)
                if ag is not None and cid not in ag.mcp_servers:
                    ag.mcp_servers.append(cid)

    if attach_unassigned_to_orchestrator and independent_specs:
        for srv in independent_specs:
            if srv.id not in orchestrator.mcp_servers:
                orchestrator.mcp_servers.append(srv.id)

    return independent_specs, warnings


def _infer_edges_and_pattern(
    orchestrator: OrchestratorSpec,
    subagents: List[SubagentSpec],
    has_hooks_or_runtime: bool,
) -> tuple[TopologyPattern, List[TopologyEdge], PatternConfig, str]:
    """Heuristically infer workflow edges, TopologyPattern, and PatternConfig for native directories."""
    if not subagents:
        return (
            "solo",
            [],
            PatternConfig(),
            "Single primary agent detected with zero subagents -> inferred 'solo' pattern.",
        )

    sa_ids = [sa.id for sa in subagents]
    sa_id_set = set(sa_ids)
    agent_ids = {orchestrator.id, *sa_id_set}

    combined_text = "\n".join(
        [orchestrator.system_prompt, orchestrator.role, *(f"{sa.role}\n{sa.system_prompt}" for sa in subagents)]
    )
    lower_all = combined_text.lower()
    lower_ids = [sid.lower() for sid in sa_ids]

    # 1. Extract explicit `src -> tgt` arrows across prompts
    inferred_pairs: List[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    arrow_re = re.compile(r"`?([A-Za-z0-9_-]+)`?\s*(?:->|→|-->|⇒)\s*`?([A-Za-z0-9_-]+)`?")
    for m in arrow_re.finditer(combined_text):
        src, tgt = m.group(1), m.group(2)
        if src in agent_ids and tgt in agent_ids and src != tgt:
            if (src, tgt) not in seen_pairs:
                seen_pairs.add((src, tgt))
                inferred_pairs.append((src, tgt))

    # 2. If no explicit arrows found, check orchestrator prompt mentions in order
    if not inferred_pairs:
        mentioned: List[tuple[int, str]] = []
        for sid in sa_ids:
            m_pos = re.search(rf"\b{re.escape(sid)}\b", orchestrator.system_prompt, re.IGNORECASE)
            if m_pos:
                mentioned.append((m_pos.start(), sid))
        mentioned.sort(key=lambda item: item[0])

        # Check if orchestrator prompt implies a sequential pipeline or retry loop
        mentions_retry = any(
            kw in lower_all
            for kw in ("verdict: fail", "retry", "loop back", "until pass", "remediate", "send back")
        )
        mentions_sequence = any(
            kw in lower_all for kw in ("first ", "then ", "finally", "step 1", "1.", "pipeline", "in order")
        )
        if len(mentioned) >= 2 and (mentions_sequence or mentions_retry):
            ordered_sas = [sid for _, sid in mentioned]
            inferred_pairs.append((orchestrator.id, ordered_sas[0]))
            for idx in range(len(ordered_sas) - 1):
                inferred_pairs.append((ordered_sas[idx], ordered_sas[idx + 1]))
            if mentions_retry and len(ordered_sas) >= 2:
                # Last critic/verifier loops back to previous builder
                inferred_pairs.append((ordered_sas[-1], ordered_sas[-2]))
        else:
            for sid in sa_ids:
                inferred_pairs.append((orchestrator.id, sid))

    # Ensure orchestrator connects into the graph if explicit arrows only covered subagents
    if inferred_pairs and not any(s == orchestrator.id for s, _ in inferred_pairs):
        targets = {t for _, t in inferred_pairs}
        roots = [s for s, _ in inferred_pairs if s not in targets]
        entry_target = roots[0] if roots else inferred_pairs[0][0]
        inferred_pairs.insert(0, (orchestrator.id, entry_target))

    # Convert pairs into TopologyEdge objects, detecting back-edges / cycles
    edges: List[TopologyEdge] = []
    visited_order: Dict[str, int] = {orchestrator.id: 0}
    has_cycle = False
    for idx, (src, tgt) in enumerate(inferred_pairs, start=1):
        if src not in visited_order:
            visited_order[src] = idx
        is_back_edge = tgt in visited_order and visited_order[tgt] < visited_order[src] and tgt != orchestrator.id
        if is_back_edge:
            has_cycle = True
            edges.append(
                TopologyEdge(
                    id=f"edge_{src}_{tgt}_{idx}",
                    source=src,
                    target=tgt,
                    condition="Retry / feedback loop on failure",
                    order=idx,
                    required=False,
                    max_loops=3,
                    edge_type="loopback",
                )
            )
        else:
            if tgt not in visited_order:
                visited_order[tgt] = idx
            edges.append(
                TopologyEdge(
                    id=f"edge_{src}_{tgt}_{idx}",
                    source=src,
                    target=tgt,
                    condition=f"Delegate to {tgt}",
                    order=idx,
                    required=True,
                    max_loops=1,
                    edge_type="handoff",
                )
            )

    # 3. Classify closest TopologyPattern
    is_fanout = all(e.source == orchestrator.id for e in edges) and len(subagents) >= 2
    has_judge = any("judge" in s for s in lower_ids)
    has_adversarial = any(k in s for s in lower_ids for k in ("proposer", "critic", "red", "blue", "debate"))
    has_blackboard = "blackboard" in lower_all or "decentralized" in lower_all
    has_gate = any("gate" in s for s in lower_ids) or "score_threshold" in lower_all or "decision gate" in lower_all
    has_planner_worker = (
        any("planner" in s for s in lower_ids)
        and any("worker" in s for s in lower_ids)
        and any(k in lower_all for k in ("subtree", "and/or/leaf", "isolated worker", "context-bounded"))
    )
    has_neuro_symbolic = (
        any(k in s for s in lower_ids for k in ("harness", "compiler", "symbolic"))
        and any(k in lower_all for k in ("exit_code", "stderr", "ast_diff", "sast"))
    )

    if has_judge and has_adversarial:
        pattern: TopologyPattern = "debate-consensus"
        reason = "Detected adversarial proposer/critic and judge roles -> inferred 'debate-consensus'."
    elif has_neuro_symbolic:
        pattern = "neuro-symbolic"
        reason = "Detected deterministic compiler/harness verifier signals -> inferred 'neuro-symbolic'."
    elif has_blackboard and not is_fanout:
        pattern = "swarm-p2p"
        reason = "Detected decentralized peer collaboration / blackboard references -> inferred 'swarm-p2p'."
    elif has_gate and has_cycle:
        pattern = "gated-verification"
        reason = "Detected decision gate and bounded verification loop -> inferred 'gated-verification'."
    elif has_planner_worker:
        pattern = "planner-worker"
        reason = "Detected planner + context-bounded worker decomposition -> inferred 'planner-worker'."
    elif has_cycle:
        pattern = "generator-verifier-loop"
        reason = "Detected cyclic review/retry handoff between subagents -> inferred 'generator-verifier-loop'."
    elif is_fanout:
        pattern = "orchestrator-workers"
        reason = f"Detected orchestrator dispatching to {len(subagents)} parallel subagent(s) -> inferred 'orchestrator-workers'."
    elif len(subagents) >= 2 and not has_cycle:
        pattern = "sequential-pipeline"
        reason = "Detected ordered multi-stage subagent chain without retry cycles -> inferred 'sequential-pipeline'."
    else:
        pattern = "hierarchical-custom"
        reason = f"Detected orchestrator with {len(subagents)} subagent(s) -> inferred 'hierarchical-custom'."

    return pattern, edges, PatternConfig(), reason


def _build_non_overlapping_layout(bp: AgentArchitecture) -> VisualLayout:
    """Place orchestrator, subagents, skills, hooks, and independent MCPs on a clean non-overlapping grid."""
    nodes: Dict[str, NodePosition] = {}
    sa_count = len(bp.subagents)
    cols = max(1, min(4, sa_count))
    orch_x = 80.0 + (cols - 1) * 150.0
    nodes[bp.orchestrator.id] = NodePosition(x=orch_x, y=40.0)

    for idx, sa in enumerate(bp.subagents):
        col = idx % 4
        row = idx // 4
        nodes[sa.id] = NodePosition(x=80.0 + col * 300.0, y=260.0 + row * 220.0)

    sa_rows = ((sa_count + 3) // 4) if sa_count > 0 else 0
    skills_y = 260.0 + sa_rows * 220.0 + (40.0 if sa_count > 0 else 0.0)
    agent_ids = {bp.orchestrator.id} | {sa.id for sa in bp.subagents}
    skill_ids = {sk.id for sk in bp.skills}
    hook_ids = {hk.id for hk in bp.hooks}

    for idx, sk in enumerate(bp.skills):
        col = idx % 4
        row = idx // 4
        key = f"skill:{sk.id}" if sk.id in agent_ids else sk.id
        nodes[key] = NodePosition(x=80.0 + col * 280.0, y=skills_y + row * 150.0)

    max_left_cols = max(2, min(4, max(sa_count, len(bp.skills))))
    right_x = 80.0 + max_left_cols * 300.0 + 60.0

    for idx, hk in enumerate(bp.hooks):
        col = idx // 4
        row = idx % 4
        key = f"hook:{hk.id}" if hk.id in (agent_ids | skill_ids) else hk.id
        nodes[key] = NodePosition(x=right_x + col * 280.0, y=40.0 + row * 140.0)

    hooks_rows = min(4, len(bp.hooks))
    mcp_start_y = 40.0 + hooks_rows * 140.0 + (40.0 if bp.hooks else 0.0)
    for idx, srv in enumerate(bp.mcp_servers):
        col = idx // 4
        row = idx % 4
        # Independent MCPs live in visual_layout.nodes (embedded_mcp_servers are NEVER placed here)
        nodes[f"mcp:{srv.id}"] = NodePosition(x=right_x + col * 280.0, y=mcp_start_y + row * 140.0)

    mcp_rows = min(4, len(bp.mcp_servers))
    mem_start_y = mcp_start_y + mcp_rows * 140.0 + (40.0 if bp.mcp_servers else 0.0)
    for idx, mem in enumerate(bp.memory_stores):
        col = idx // 4
        row = idx % 4
        nodes[f"memory:{mem.id}"] = NodePosition(x=right_x + col * 280.0, y=mem_start_y + row * 140.0)

    return VisualLayout(nodes=nodes)


def _extract_claude_settings_hooks_and_perms(
    settings_data: Any,
    warnings: List[str],
) -> tuple[List[HookSpec], Optional[AgentPermissions], List[str]]:
    hooks: List[HookSpec] = []
    perms: Optional[AgentPermissions] = None
    mcp_allows: List[str] = []
    if not isinstance(settings_data, dict):
        return hooks, perms, mcp_allows

    raw_perms = settings_data.get("permissions")
    if isinstance(raw_perms, dict):
        allow_list = raw_perms.get("allow") if isinstance(raw_perms.get("allow"), list) else []
        deny_list = raw_perms.get("deny") if isinstance(raw_perms.get("deny"), list) else []
        allow_write = any(str(x) in ("Write", "Edit", "MultiEdit") for x in allow_list)
        allowed_cmds: List[str] = []
        allow_shell = False
        for item in allow_list:
            s = str(item).strip()
            if s.startswith("Bash(") and s.endswith(")"):
                allow_shell = True
                inner = s[5:-1].rstrip("*").strip()
                if inner:
                    allowed_cmds.append(inner)
            elif s == "Bash":
                allow_shell = True
            elif s.startswith("mcp__"):
                parts = s.split("__")
                if len(parts) >= 2 and parts[1] not in mcp_allows:
                    mcp_allows.append(parts[1])
        blocked_cmds: List[str] = []
        for item in deny_list:
            s = str(item).strip()
            if s.startswith("Bash(") and s.endswith(")"):
                inner = s[5:-1].rstrip("*").strip()
                if inner:
                    blocked_cmds.append(inner)
        perms = AgentPermissions(
            allow_shell=allow_shell,
            allow_write=allow_write,
            allow_network=False,
            allowed_commands=allowed_cmds,
            blocked_commands=blocked_cmds or ["rm -rf /", "git push --force"],
        )

    raw_hooks = settings_data.get("hooks")
    if isinstance(raw_hooks, dict):
        for event_name, matchers in raw_hooks.items():
            if event_name not in ("PreToolUse", "PostToolUse", "SubagentStop", "Stop", "UserPromptSubmit"):
                continue
            if not isinstance(matchers, list):
                continue
            for idx, entry in enumerate(matchers):
                if not isinstance(entry, dict):
                    continue
                matcher = str(entry.get("matcher") or ".*")
                inner_hooks = entry.get("hooks")
                if not isinstance(inner_hooks, list):
                    continue
                for h_idx, h_obj in enumerate(inner_hooks):
                    if not isinstance(h_obj, dict):
                        continue
                    cmd = str(h_obj.get("command") or "").strip()
                    if not cmd or ".harness-eval/hook_runner.py" in cmd or "hook_runner.py" in cmd:
                        continue
                    hooks.append(
                        HookSpec(
                            id=f"claude_{event_name.lower()}_{idx}_{h_idx}",
                            event=event_name,  # type: ignore[arg-type]
                            matcher=matcher,
                            target_agent="*",
                            action="run_command",
                            command=cmd,
                            message=f"Run command `{cmd}` on {event_name}",
                        )
                    )
    return hooks, perms, mcp_allows


def _extract_agy_hooks(hooks_data: Any) -> List[HookSpec]:
    hooks: List[HookSpec] = []
    if not isinstance(hooks_data, dict):
        return hooks
    for bundle_id, bundle_cfg in hooks_data.items():
        if bundle_id == "harnessforge-telemetry" or not isinstance(bundle_cfg, dict):
            continue
        for event_name, matchers in bundle_cfg.items():
            if event_name not in ("PreToolUse", "PostToolUse", "SubagentStop", "Stop", "UserPromptSubmit"):
                continue
            if not isinstance(matchers, list):
                continue
            for idx, entry in enumerate(matchers):
                if not isinstance(entry, dict):
                    continue
                matcher = str(entry.get("matcher") or ".*")
                inner_hooks = entry.get("hooks")
                if not isinstance(inner_hooks, list):
                    continue
                for h_idx, h_obj in enumerate(inner_hooks):
                    if not isinstance(h_obj, dict):
                        continue
                    cmd = str(h_obj.get("command") or "").strip()
                    if not cmd or ".harness-eval/hook_runner.py" in cmd or "hook_runner.py" in cmd:
                        continue
                    hooks.append(
                        HookSpec(
                            id=f"{_slugify_id(bundle_id)}_{event_name.lower()}_{idx}_{h_idx}",
                            event=event_name,  # type: ignore[arg-type]
                            matcher=matcher,
                            target_agent="*",
                            action="run_command",
                            command=cmd,
                            message=f"Run command `{cmd}` on {event_name}",
                        )
                    )
    return hooks


def _extract_first_summary_line(md_text: str) -> str:
    for line in md_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s.startswith("---") or s.startswith("|"):
            continue
        if s.startswith("- **"):
            continue
        return s[:280]
    return ""


def _parse_claude_code_directory(
    root: Path,
    discovered_files: List[str],
    warnings: List[str],
    link_skill_source_dirs: bool,
) -> Dict[str, Any]:
    claude_md_path = root / "CLAUDE.md"
    contract: Dict[str, Any] = {}
    claude_raw = ""
    if claude_md_path.is_file():
        discovered_files.append(_to_posix_rel(claude_md_path, root))
        claude_raw = read_text_sanitized(claude_md_path)
        contract = _parse_routing_contract_markdown(claude_raw, "claude_code")

    settings_hooks: List[HookSpec] = []
    settings_perms: Optional[AgentPermissions] = None
    claude_auto_memory_enabled: Optional[bool] = None
    for s_rel in (".claude/settings.local.json", ".claude/settings.json"):
        s_path = root / s_rel
        if s_path.is_file():
            discovered_files.append(_to_posix_rel(s_path, root))
            s_data = _parse_json_safe(s_path, warnings, root=root)
            if isinstance(s_data, dict) and isinstance(s_data.get("autoMemoryEnabled"), bool) and claude_auto_memory_enabled is None:
                claude_auto_memory_enabled = bool(s_data["autoMemoryEnabled"])
            h_list, p_obj, _ = _extract_claude_settings_hooks_and_perms(s_data, warnings)
            settings_hooks.extend(h_list)
            if settings_perms is None and p_obj is not None:
                settings_perms = p_obj

    is_hf_origin = bool(contract.get("is_contract")) or (root / ".harness-eval" / "hook_runner.py").is_file()

    # Orchestrator
    orch_c = contract.get("orchestrator", {})
    orch_id = str(orch_c.get("id") or "root_orchestrator").strip()
    orch_name = str(orch_c.get("name") or "Lead Orchestrator").strip()
    orch_role = str(orch_c.get("role") or "Root coordinator and task router").strip()
    orch_model, orch_hmodels = _infer_model_tier(
        str(orch_c.get("resolved_model") or ""),
        orch_c.get("model_tier"),
        "claude_code",
        is_orchestrator=True,
    )
    orch_sys_prompt = str(orch_c.get("system_prompt") or "").strip()
    if not orch_sys_prompt and claude_raw:
        orch_sys_prompt = _strip_section_7(claude_raw).strip()
    if not orch_sys_prompt:
        orch_sys_prompt = "You are the Lead Orchestrator. Coordinate subagents according to the workflow."

    orch_perms_c = orch_c.get("permissions")
    if isinstance(orch_perms_c, dict):
        orch_perms = AgentPermissions(**orch_perms_c)
    elif settings_perms is not None and not contract.get("is_contract"):
        orch_perms = settings_perms
    else:
        orch_perms = AgentPermissions()

    orch_budgets = ExecutionBudgets(**orch_c["budgets"]) if isinstance(orch_c.get("budgets"), dict) else ExecutionBudgets()
    orch_tools = orch_c.get("tools") or ["read", "grep", "glob", "bash", "subagent"]

    agent_shared_hints: Dict[str, List[str]] = {}
    agent_embedded_hints: Dict[str, List[tuple[str, str]]] = {}
    if orch_c.get("mcp_servers"):
        agent_shared_hints[orch_id] = list(orch_c["mcp_servers"])
    if orch_c.get("embedded_mcp_hints"):
        agent_embedded_hints[orch_id] = list(orch_c["embedded_mcp_hints"])

    orchestrator = OrchestratorSpec(
        id=orch_id,
        name=orch_name,
        role=orch_role,
        model=orch_model,
        harness_models=orch_hmodels,
        system_prompt=orch_sys_prompt,
        tools=list(orch_tools),
        mcp_servers=list(orch_c.get("mcp_servers") or []),
        permissions=orch_perms,
        budgets=orch_budgets,
    )

    # Subagents from .claude/agents/*.md + Section 3 fallback
    roster_by_id = {sa["id"]: sa for sa in contract.get("subagents", [])}
    subagents: List[SubagentSpec] = []
    roles_by_id: Dict[str, RoleSpec] = {}
    skill_edges: List[tuple[str, str]] = list(contract.get("skill_edges", []))
    skill_edge_conditions: Dict[tuple[str, str], str] = dict(contract.get("skill_edge_conditions") or {})
    for sk_id in orch_c.get("skill_ids", []):
        skill_edges.append((orch_id, sk_id))

    seen_sa_ids: set[str] = set()
    agent_cmd_hints: List[tuple[str, str]] = [
        (orch_id, c_slug) for c_slug in (orch_c.get("assigned_commands") or [])
    ]
    agents_dir = root / ".claude" / "agents"
    tool_norm_map = {
        "read": "read",
        "write": "write",
        "edit": "edit",
        "multiedit": "edit",
        "grep": "grep",
        "glob": "glob",
        "bash": "bash",
        "task": "subagent",
        "agent": "subagent",
        "subagent": "subagent",
    }

    if agents_dir.is_dir():
        for md_path in sorted(agents_dir.glob("*.md"), key=lambda p: p.name.lower()):
            discovered_files.append(_to_posix_rel(md_path, root))
            raw = read_text_sanitized(md_path)
            meta, body = _parse_md_frontmatter_robust(raw)
            sa_id = str(meta.get("name") or md_path.stem).strip()
            roster_info = roster_by_id.get(sa_id, {})
            body_info = _extract_subagent_body_sections(body, sa_id)
            for c_slug in body_info.get("assigned_commands") or []:
                agent_cmd_hints.append((sa_id, c_slug))

            if body_info["role_spec"] is not None:
                rspec: RoleSpec = body_info["role_spec"]
                roles_by_id.setdefault(rspec.id, rspec)

            # Tools & MCP globs from frontmatter
            raw_fm_tools = str(meta.get("tools") or "")
            fm_tools: List[str] = []
            fm_mcps: List[str] = []
            for tok in [t.strip() for t in raw_fm_tools.split(",") if t.strip()]:
                if tok.startswith("mcp__"):
                    parts = tok.split("__")
                    if len(parts) >= 2 and parts[1] and parts[1] not in fm_mcps:
                        fm_mcps.append(parts[1])
                else:
                    norm_t = tool_norm_map.get(tok.lower(), tok.lower())
                    if norm_t not in fm_tools:
                        fm_tools.append(norm_t)

            # Prefer explicit Runtime Spec -> Section 3 roster -> frontmatter
            sa_tools = (
                body_info["tools"]
                if body_info["tools"] is not None
                else (roster_info.get("tools") if "tools" in roster_info else (fm_tools or ["read", "write", "edit", "grep", "glob", "bash"]))
            )
            allow_write = (
                body_info["allow_write"]
                if body_info["allow_write"] is not None
                else (roster_info.get("allow_write") if "allow_write" in roster_info else any(t in ("write", "edit") for t in sa_tools))
            )
            allow_shell = (
                body_info["allow_shell"]
                if body_info["allow_shell"] is not None
                else (roster_info.get("allow_shell") if "allow_shell" in roster_info else ("bash" in sa_tools))
            )
            allow_network = body_info["allow_network"] if body_info["allow_network"] is not None else False
            allowed_cmds = body_info["allowed_commands"] if body_info["allowed_commands"] is not None else []
            blocked_cmds = (
                body_info["blocked_commands"]
                if body_info["blocked_commands"] is not None
                else ["rm -rf /", "git push --force"]
            )

            resolved_model = str(body_info["resolved_model"] or roster_info.get("resolved_model") or meta.get("model") or "")
            sa_model, sa_hmodels = _infer_model_tier(
                resolved_model,
                body_info["model_tier"],
                "claude_code",
                is_orchestrator=False,
            )

            try:
                max_turns = int(body_info["max_turns"] or roster_info.get("max_turns") or meta.get("max_turns") or 20)
            except Exception:
                max_turns = 20

            sa_name = body_info["name"] or roster_info.get("name") or sa_id.replace("_", " ").replace("-", " ").title()
            sa_role = (
                roster_info.get("role")
                or body_info["role_description"]
                or str(meta.get("description") or "").strip()
            )
            if body_info["role_spec"] is not None and not roster_info.get("role"):
                sa_role = body_info["role_spec"].description or sa_role

            sa_shared = list(body_info["shared_mcps"] or roster_info.get("mcp_servers") or [])
            sa_emb = list(body_info["embedded_mcps"] or roster_info.get("embedded_mcp_hints") or [])
            emb_compiled_ids = {cid for cid, _ in sa_emb}
            for mid in fm_mcps:
                if mid not in emb_compiled_ids and mid not in sa_shared:
                    sa_shared.append(mid)

            agent_shared_hints[sa_id] = sa_shared
            if sa_emb:
                agent_embedded_hints[sa_id] = sa_emb

            for sk_slug in [*body_info["assigned_skills"], *roster_info.get("skill_ids", [])]:
                skill_edges.append((sa_id, sk_slug))
            for sk_slug, cond in (body_info.get("skill_edge_conditions") or {}).items():
                if cond:
                    skill_edge_conditions[(sa_id, sk_slug)] = cond

            sa_prompt = body_info["system_prompt"] or f"Execute tasks assigned to {sa_name}."
            raw_fm_mem = str(meta.get("memory") or "").strip().lower()
            sa_native_scope: Optional[str] = raw_fm_mem if raw_fm_mem in ("project", "user", "local") else None
            subagents.append(
                SubagentSpec(
                    id=sa_id,
                    name=sa_name,
                    role_id=body_info["role_id"],
                    role=sa_role,
                    model=sa_model,
                    harness_models=sa_hmodels,
                    system_prompt=sa_prompt,
                    tools=list(sa_tools),
                    mcp_servers=sa_shared,
                    native_memory_scope=sa_native_scope,  # type: ignore[arg-type]
                    permissions=AgentPermissions(
                        allow_shell=bool(allow_shell),
                        allow_write=bool(allow_write),
                        allow_network=bool(allow_network),
                        allowed_commands=list(allowed_cmds),
                        blocked_commands=list(blocked_cmds),
                    ),
                    max_turns=max(1, min(200, max_turns)),
                )
            )
            seen_sa_ids.add(sa_id)

    # Fallback subagents from Section 3 if .claude/agents/ missed any
    for sa_id, r_info in roster_by_id.items():
        if sa_id in seen_sa_ids:
            continue
        sa_model, sa_hmodels = _infer_model_tier(r_info.get("resolved_model", ""), None, "claude_code")
        agent_shared_hints[sa_id] = list(r_info.get("mcp_servers") or [])
        if r_info.get("embedded_mcp_hints"):
            agent_embedded_hints[sa_id] = list(r_info["embedded_mcp_hints"])
        for sk_slug in r_info.get("skill_ids", []):
            skill_edges.append((sa_id, sk_slug))
        subagents.append(
            SubagentSpec(
                id=sa_id,
                name=r_info.get("name") or sa_id,
                role=r_info.get("role") or "",
                model=sa_model,
                harness_models=sa_hmodels,
                system_prompt=f"Execute tasks assigned to {r_info.get('name') or sa_id}.",
                tools=list(r_info.get("tools") or ["read", "write", "edit", "grep", "glob", "bash"]),
                mcp_servers=list(r_info.get("mcp_servers") or []),
                permissions=AgentPermissions(
                    allow_write=bool(r_info.get("allow_write", True)),
                    allow_shell=bool(r_info.get("allow_shell", True)),
                ),
                max_turns=max(1, min(200, int(r_info.get("max_turns") or 20))),
            )
        )

    # Skills from .claude/skills/*/SKILL.md
    skills: List[SkillSpec] = []
    skill_ids_seen: set[str] = set()
    contract_skill_meta = contract.get("skills_meta", {})
    commands_by_id, contract_cmd_meta, contract_cmd_ids = _seed_commands_from_contract(contract)

    skills_dir = root / ".claude" / "skills"
    if skills_dir.is_dir():
        for sk_dir in sorted(skills_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sk_dir.is_dir():
                continue
            parsed_sk = _parse_skill_directory(
                sk_dir,
                root,
                discovered_files,
                link_skill_source_dirs,
                is_hf_origin,
                contract_skill_meta,
            )
            if not parsed_sk:
                continue
            sk_spec, cmd_spec = parsed_sk
            if sk_spec is not None:
                if (
                    is_hf_origin
                    and sk_spec.id in BUILTIN_COMMAND_IDS
                    and sk_spec.id not in contract_skill_meta
                ):
                    continue
                if sk_spec.id not in skill_ids_seen:
                    skills.append(sk_spec)
                    skill_ids_seen.add(sk_spec.id)
            elif cmd_spec is not None:
                prev = commands_by_id.get(cmd_spec.id)
                commands_by_id[cmd_spec.id] = CommandSpec(
                    id=cmd_spec.id,
                    description=cmd_spec.description,
                    prompt=cmd_spec.prompt,
                    agent=cmd_spec.agent or (prev.agent if prev else None),
                    assigned_agents=cmd_spec.assigned_agents or (prev.assigned_agents if prev else []),
                    bypass_stop_gates=prev.bypass_stop_gates if prev else None,
                )

    # Commands from .claude/commands/*.md (skipping pure skill mirrors)
    cmds_dir = root / ".claude" / "commands"
    if cmds_dir.is_dir():
        for cmd_path in sorted(cmds_dir.glob("*.md"), key=lambda p: p.name.lower()):
            discovered_files.append(_to_posix_rel(cmd_path, root))
            raw_cmd = read_text_sanitized(cmd_path)
            meta, body = _parse_md_frontmatter_robust(raw_cmd)
            c_slug = _slugify_skill_id(cmd_path.stem)
            if c_slug in skill_ids_seen and not meta:
                # Mirror file generated by ClaudeCodeAdapter for SkillSpec
                continue
            if c_slug in skill_ids_seen and c_slug not in contract_cmd_ids and is_hf_origin:
                continue
            _merge_command_file_spec(commands_by_id, contract_cmd_meta, c_slug, meta, body)

    # MCP config from .mcp.json (or mcp.json fallback)
    mcp_specs: Dict[str, MCPServerSpec] = {}
    for mcp_rel in (".mcp.json", "mcp.json"):
        m_path = root / mcp_rel
        if m_path.is_file():
            discovered_files.append(_to_posix_rel(m_path, root))
            m_data = _parse_json_safe(m_path, warnings, root=root)
            for k, v in _extract_mcp_map_from_json(m_data, warnings, mcp_rel, is_opencode=False).items():
                mcp_specs.setdefault(k, v)

    hooks = list(contract.get("hooks", []))
    seen_hk_ids = {h.id for h in hooks}
    for sh in settings_hooks:
        if sh.id not in seen_hk_ids:
            hooks.append(sh)
            seen_hk_ids.add(sh.id)

    # Heuristic memory discovery for Claude Code directories
    heuristic_mem_stores: List[MemoryStoreSpec] = list(contract.get("memory_stores", []))
    heuristic_agent_bindings: Dict[str, List[AgentMemoryBinding]] = {
        k: list(v) for k, v in (contract.get("agent_memory_bindings", {}) or {}).items()
    }
    known_paths = {
        resolve_effective_memory_path(m)
        for m in heuristic_mem_stores
        if resolve_effective_memory_path(m)
    }
    known_mem_ids = {m.id for m in heuristic_mem_stores}
    claude_mem_candidates: List[str] = list(contract.get("claude_memory_imports", []))
    for rel_cand in ("MEMORY.md", "CLAUDE.local.md", ".claude/MEMORY.md"):
        if (root / rel_cand).is_file():
            discovered_files.append(rel_cand)
            if rel_cand not in claude_mem_candidates:
                claude_mem_candidates.append(rel_cand)
    for rel_cand in claude_mem_candidates:
        if rel_cand in known_paths:
            continue
        base_id = _slugify_skill_id(Path(rel_cand).stem or "memory")
        cand_id = base_id
        suffix = 2
        while cand_id in known_mem_ids:
            cand_id = f"{base_id}_{suffix}"
            suffix += 1
        known_mem_ids.add(cand_id)
        known_paths.add(rel_cand)
        heuristic_mem_stores.append(
            MemoryStoreSpec(
                id=cand_id,
                name=Path(rel_cand).name,
                description=f"Imported Claude Code memory file `{rel_cand}`",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path=rel_cand,
                format="json" if rel_cand.endswith(".json") else "markdown",
                auto_memory_enabled=claude_auto_memory_enabled,
            )
        )
        heuristic_agent_bindings.setdefault(orch_id, []).append(
            AgentMemoryBinding(memory_id=cand_id, access="read_write")
        )
    if claude_auto_memory_enabled and orchestrator.native_memory_scope is None:
        orchestrator.native_memory_scope = "project"

    return {
        "metadata": contract.get("metadata", {}),
        "fallback_description": _extract_first_summary_line(claude_raw),
        "orchestrator": orchestrator,
        "subagents": subagents,
        "roles": list(roles_by_id.values()),
        "skills": skills,
        "commands": list(commands_by_id.values()),
        "agent_command_hints": agent_cmd_hints,
        "is_hf_origin": is_hf_origin,
        "hooks": hooks,
        "mcp_specs": mcp_specs,
        "contract": contract,
        "skill_edges": skill_edges,
        "skill_edge_conditions": skill_edge_conditions,
        "agent_shared_hints": agent_shared_hints,
        "agent_embedded_hints": agent_embedded_hints,
        "memory_stores": heuristic_mem_stores,
        "agent_memory_bindings": heuristic_agent_bindings,
        "has_hooks_or_runtime": bool(hooks) or (root / ".harness-eval" / "hook_runner.py").is_file(),
    }


def _parse_antigravity_directory(
    root: Path,
    selected_plugin: Optional[DetectedPluginInfo],
    discovered_files: List[str],
    warnings: List[str],
    link_skill_source_dirs: bool,
) -> Dict[str, Any]:
    gemini_path = root / "GEMINI.md"
    gemini_raw = ""
    contract: Dict[str, Any] = {}
    if gemini_path.is_file():
        discovered_files.append(_to_posix_rel(gemini_path, root))
        gemini_raw = read_text_sanitized(gemini_path)
        contract = _parse_routing_contract_markdown(gemini_raw, "antigravity")

    plugin_root = (root / selected_plugin.plugin_dir) if selected_plugin else None
    plugin_rules_raw = ""
    plugin_author_is_hf = False
    if plugin_root is not None:
        p_json = plugin_root / "plugin.json"
        if p_json.is_file():
            discovered_files.append(_to_posix_rel(p_json, root))
            p_meta = _parse_json_safe(p_json, warnings, root=root)
            if isinstance(p_meta, dict) and str(p_meta.get("author") or "").strip() == "HarnessForge":
                plugin_author_is_hf = True
        rules_agents = plugin_root / "rules" / "AGENTS.md"
        if rules_agents.is_file():
            discovered_files.append(_to_posix_rel(rules_agents, root))
            plugin_rules_raw = read_text_sanitized(rules_agents)
            if not contract.get("is_contract"):
                contract = _parse_routing_contract_markdown(plugin_rules_raw, "antigravity")
            elif not contract.get("agy_define_subagents"):
                # Merge recovered define_subagent blocks if GEMINI.md lacked them
                rules_contract = _parse_routing_contract_markdown(plugin_rules_raw, "antigravity")
                contract["agy_define_subagents"] = rules_contract.get("agy_define_subagents", {})
                for k_ec, v_ec in (rules_contract.get("skill_edge_conditions") or {}).items():
                    contract.setdefault("skill_edge_conditions", {}).setdefault(k_ec, v_ec)

    # Also check loose .agents/rules/ or .agent/rules/ if no contract yet
    loose_rules_texts: List[str] = []
    for base_dir_name in (".agents", ".agent"):
        rules_dir = root / base_dir_name / "rules"
        if rules_dir.is_dir():
            for r_md in sorted(rules_dir.glob("*.md"), key=lambda p: p.name.lower()):
                discovered_files.append(_to_posix_rel(r_md, root))
                txt = read_text_sanitized(r_md)
                loose_rules_texts.append(txt)
                if not contract.get("is_contract"):
                    parsed_c = _parse_routing_contract_markdown(txt, "antigravity")
                    if parsed_c.get("is_contract"):
                        contract = parsed_c

    is_hf_origin = (
        bool(contract.get("is_contract"))
        or (root / ".harness-eval" / "hook_runner.py").is_file()
        or (plugin_root is not None and (plugin_root / ".harness-eval" / "hook_runner.py").is_file())
        or plugin_author_is_hf
    )

    orch_c = contract.get("orchestrator", {})
    orch_id = str(orch_c.get("id") or "root_orchestrator").strip()
    orch_name = str(orch_c.get("name") or "Lead Orchestrator").strip()
    orch_role = str(orch_c.get("role") or "Root coordinator and task router").strip()
    orch_model, orch_hmodels = _infer_model_tier(
        str(orch_c.get("resolved_model") or ""),
        orch_c.get("model_tier"),
        "antigravity",
        is_orchestrator=True,
    )
    orch_sys_prompt = str(orch_c.get("system_prompt") or "").strip()
    if not orch_sys_prompt:
        fallback_txt = plugin_rules_raw or gemini_raw or ("\n\n".join(loose_rules_texts))
        if fallback_txt:
            orch_sys_prompt = _strip_section_7(fallback_txt).strip()
    if not orch_sys_prompt:
        orch_sys_prompt = "You are the Lead Orchestrator. Coordinate subagents according to the workflow."

    orch_perms = (
        AgentPermissions(**orch_c["permissions"])
        if isinstance(orch_c.get("permissions"), dict)
        else AgentPermissions()
    )
    orch_budgets = (
        ExecutionBudgets(**orch_c["budgets"])
        if isinstance(orch_c.get("budgets"), dict)
        else ExecutionBudgets()
    )
    orch_tools = orch_c.get("tools") or ["read", "grep", "glob", "bash", "subagent"]

    agent_shared_hints: Dict[str, List[str]] = {}
    agent_embedded_hints: Dict[str, List[tuple[str, str]]] = {}
    if orch_c.get("mcp_servers"):
        agent_shared_hints[orch_id] = list(orch_c["mcp_servers"])
    if orch_c.get("embedded_mcp_hints"):
        agent_embedded_hints[orch_id] = list(orch_c["embedded_mcp_hints"])

    orchestrator = OrchestratorSpec(
        id=orch_id,
        name=orch_name,
        role=orch_role,
        model=orch_model,
        harness_models=orch_hmodels,
        system_prompt=orch_sys_prompt,
        tools=list(orch_tools),
        mcp_servers=list(orch_c.get("mcp_servers") or []),
        permissions=orch_perms,
        budgets=orch_budgets,
    )

    # Subagents: plugin agents/ + loose .agents/agents/ + .agent/agents/ + define_subagent + Section 3
    roster_by_id = {sa["id"]: sa for sa in contract.get("subagents", [])}
    define_by_id = contract.get("agy_define_subagents", {})
    subagents: List[SubagentSpec] = []
    roles_by_id: Dict[str, RoleSpec] = {}
    skill_edges: List[tuple[str, str]] = list(contract.get("skill_edges", []))
    skill_edge_conditions: Dict[tuple[str, str], str] = dict(contract.get("skill_edge_conditions") or {})
    for sk_id in orch_c.get("skill_ids", []):
        skill_edges.append((orch_id, sk_id))

    agent_dirs: List[Path] = []
    if plugin_root is not None and (plugin_root / "agents").is_dir():
        agent_dirs.append(plugin_root / "agents")
    for base_dir_name in (".agents", ".agent"):
        d = root / base_dir_name / "agents"
        if d.is_dir():
            agent_dirs.append(d)

    seen_sa_ids: set[str] = set()
    agent_cmd_hints: List[tuple[str, str]] = [
        (orch_id, c_slug) for c_slug in (orch_c.get("assigned_commands") or [])
    ]
    for ag_dir in agent_dirs:
        for md_path in sorted(ag_dir.glob("*.md"), key=lambda p: p.name.lower()):
            discovered_files.append(_to_posix_rel(md_path, root))
            raw = read_text_sanitized(md_path)
            meta, body = _parse_md_frontmatter_robust(raw)
            sa_id = str(meta.get("name") or md_path.stem).strip()
            if sa_id in seen_sa_ids:
                continue
            roster_info = roster_by_id.get(sa_id, {})
            def_info = define_by_id.get(sa_id, {})
            body_info = _extract_subagent_body_sections(body, sa_id)
            for c_slug in body_info.get("assigned_commands") or []:
                agent_cmd_hints.append((sa_id, c_slug))

            if body_info["role_spec"] is not None:
                rspec: RoleSpec = body_info["role_spec"]
                roles_by_id.setdefault(rspec.id, rspec)

            fm_tools = [t.strip().lower() for t in str(meta.get("tools") or "").split(",") if t.strip()]
            sa_tools = (
                body_info["tools"]
                if body_info["tools"] is not None
                else (roster_info.get("tools") if "tools" in roster_info else (fm_tools or ["read", "write", "edit", "grep", "glob", "bash"]))
            )
            allow_write = (
                body_info["allow_write"]
                if body_info["allow_write"] is not None
                else (
                    roster_info["allow_write"]
                    if "allow_write" in roster_info
                    else (
                        bool(meta["enable_write_tools"])
                        if "enable_write_tools" in meta
                        else def_info.get("allow_write", True)
                    )
                )
            )
            allow_shell = (
                body_info["allow_shell"]
                if body_info["allow_shell"] is not None
                else (
                    roster_info["allow_shell"]
                    if "allow_shell" in roster_info
                    else (
                        bool(meta["allow_shell"])
                        if "allow_shell" in meta
                        else def_info.get("allow_shell", True)
                    )
                )
            )
            allow_network = (
                body_info["allow_network"]
                if body_info["allow_network"] is not None
                else bool(meta.get("allow_network", False))
            )
            allowed_cmds = body_info["allowed_commands"] if body_info["allowed_commands"] is not None else []
            blocked_cmds = (
                body_info["blocked_commands"]
                if body_info["blocked_commands"] is not None
                else ["rm -rf /", "git push --force"]
            )

            resolved_model = str(
                body_info["resolved_model"]
                or roster_info.get("resolved_model")
                or def_info.get("resolved_model")
                or meta.get("model")
                or ""
            )
            sa_model, sa_hmodels = _infer_model_tier(
                resolved_model,
                body_info["model_tier"],
                "antigravity",
                is_orchestrator=False,
            )
            try:
                max_turns = int(
                    body_info["max_turns"]
                    or roster_info.get("max_turns")
                    or def_info.get("max_turns")
                    or meta.get("max_turns")
                    or 20
                )
            except Exception:
                max_turns = 20

            # Antigravity frontmatter description is `f"{sa.name} — {eff_role}"`
            fm_desc = str(meta.get("description") or "").strip()
            fm_name_guess: Optional[str] = None
            fm_role_guess = fm_desc
            if " — " in fm_desc:
                parts = fm_desc.split(" — ", 1)
                fm_name_guess = parts[0].strip()
                fm_role_guess = parts[1].strip()

            sa_name = (
                body_info["name"]
                or roster_info.get("name")
                or def_info.get("name")
                or fm_name_guess
                or sa_id.replace("_", " ").replace("-", " ").title()
            )
            sa_role = (
                roster_info.get("role")
                or body_info["role_description"]
                or def_info.get("role")
                or fm_role_guess
            )
            if body_info["role_spec"] is not None and not roster_info.get("role"):
                sa_role = body_info["role_spec"].description or sa_role

            sa_shared = list(body_info["shared_mcps"] or roster_info.get("mcp_servers") or [])
            sa_emb = list(body_info["embedded_mcps"] or roster_info.get("embedded_mcp_hints") or [])
            if not sa_shared and not sa_emb and def_info.get("mcp_ids"):
                sa_shared = list(def_info["mcp_ids"])

            agent_shared_hints[sa_id] = sa_shared
            if sa_emb:
                agent_embedded_hints[sa_id] = sa_emb

            for sk_slug in [*body_info["assigned_skills"], *roster_info.get("skill_ids", [])]:
                skill_edges.append((sa_id, sk_slug))
            for sk_slug, cond in (body_info.get("skill_edge_conditions") or {}).items():
                if cond:
                    skill_edge_conditions[(sa_id, sk_slug)] = cond

            sa_prompt = body_info["system_prompt"] or f"Execute tasks assigned to {sa_name}."
            raw_fm_mem = str(meta.get("memory") or "").strip().lower()
            sa_native_scope: Optional[str] = raw_fm_mem if raw_fm_mem in ("project", "user", "local") else None
            subagents.append(
                SubagentSpec(
                    id=sa_id,
                    name=sa_name,
                    role_id=body_info["role_id"],
                    role=sa_role,
                    model=sa_model,
                    harness_models=sa_hmodels,
                    system_prompt=sa_prompt,
                    tools=list(sa_tools),
                    mcp_servers=sa_shared,
                    native_memory_scope=sa_native_scope,  # type: ignore[arg-type]
                    permissions=AgentPermissions(
                        allow_shell=bool(allow_shell),
                        allow_write=bool(allow_write),
                        allow_network=bool(allow_network),
                        allowed_commands=list(allowed_cmds),
                        blocked_commands=list(blocked_cmds),
                    ),
                    max_turns=max(1, min(200, max_turns)),
                )
            )
            seen_sa_ids.add(sa_id)

    # Fallback: recover missing subagents from define_subagent appendix or Section 3
    for sa_id in [*define_by_id.keys(), *roster_by_id.keys()]:
        if sa_id in seen_sa_ids:
            continue
        def_info = define_by_id.get(sa_id, {})
        r_info = roster_by_id.get(sa_id, {})
        raw_prompt_body = def_info.get("prompt_body", "")
        body_info = _extract_subagent_body_sections(raw_prompt_body, sa_id) if raw_prompt_body else None
        if body_info:
            for c_slug in body_info.get("assigned_commands") or []:
                agent_cmd_hints.append((sa_id, c_slug))
            for sk_slug, cond in (body_info.get("skill_edge_conditions") or {}).items():
                if cond:
                    skill_edge_conditions[(sa_id, sk_slug)] = cond
        if body_info and body_info["role_spec"] is not None:
            roles_by_id.setdefault(body_info["role_spec"].id, body_info["role_spec"])

        resolved_m = str(
            (body_info["resolved_model"] if body_info else None)
            or def_info.get("resolved_model")
            or r_info.get("resolved_model")
            or ""
        )
        sa_model, sa_hmodels = _infer_model_tier(
            resolved_m,
            body_info["model_tier"] if body_info else None,
            "antigravity",
        )
        sa_shared = list(
            (body_info["shared_mcps"] if body_info else [])
            or r_info.get("mcp_servers")
            or def_info.get("mcp_ids")
            or []
        )
        sa_emb = list(
            (body_info["embedded_mcps"] if body_info else [])
            or r_info.get("embedded_mcp_hints")
            or []
        )
        agent_shared_hints[sa_id] = sa_shared
        if sa_emb:
            agent_embedded_hints[sa_id] = sa_emb
        for sk_slug in [*(body_info["assigned_skills"] if body_info else []), *r_info.get("skill_ids", [])]:
            skill_edges.append((sa_id, sk_slug))

        sa_name = str(def_info.get("name") or r_info.get("name") or sa_id)
        subagents.append(
            SubagentSpec(
                id=sa_id,
                name=sa_name,
                role_id=body_info["role_id"] if body_info else None,
                role=str(r_info.get("role") or def_info.get("role") or ""),
                model=sa_model,
                harness_models=sa_hmodels,
                system_prompt=(body_info["system_prompt"] if body_info and body_info["system_prompt"] else f"Execute tasks assigned to {sa_name}."),
                tools=list((body_info["tools"] if body_info and body_info["tools"] is not None else None) or r_info.get("tools") or ["read", "write", "edit", "grep", "glob", "bash"]),
                mcp_servers=sa_shared,
                permissions=AgentPermissions(
                    allow_write=bool(
                        body_info["allow_write"]
                        if body_info and body_info["allow_write"] is not None
                        else def_info.get("allow_write", r_info.get("allow_write", True))
                    ),
                    allow_shell=bool(
                        body_info["allow_shell"]
                        if body_info and body_info["allow_shell"] is not None
                        else def_info.get("allow_shell", r_info.get("allow_shell", True))
                    ),
                    allow_network=bool(body_info["allow_network"] if body_info and body_info["allow_network"] is not None else False),
                    allowed_commands=list(
                        body_info["allowed_commands"]
                        if body_info and body_info["allowed_commands"] is not None
                        else []
                    ),
                    blocked_commands=list(
                        body_info["blocked_commands"]
                        if body_info and body_info["blocked_commands"] is not None
                        else ["rm -rf /", "git push --force"]
                    ),
                ),
                max_turns=max(1, min(200, int(def_info.get("max_turns") or r_info.get("max_turns") or 20))),
            )
        )
        seen_sa_ids.add(sa_id)

    # Skills & reconstructed CommandSpecs from plugin skills/ and loose .agents/skills/ / .agent/skills/
    skills: List[SkillSpec] = []
    skill_ids_seen: set[str] = set()
    contract_skill_meta = contract.get("skills_meta", {})
    commands_by_id, contract_cmd_meta, _ = _seed_commands_from_contract(contract)

    skill_roots: List[Path] = []
    if plugin_root is not None and (plugin_root / "skills").is_dir():
        skill_roots.append(plugin_root / "skills")
    for base_dir_name in (".agents", ".agent"):
        sd = root / base_dir_name / "skills"
        if sd.is_dir():
            skill_roots.append(sd)

    for s_root in skill_roots:
        for sk_dir in sorted(s_root.iterdir(), key=lambda p: p.name.lower()):
            if not sk_dir.is_dir():
                continue
            parsed_sk = _parse_skill_directory(
                sk_dir,
                root,
                discovered_files,
                link_skill_source_dirs,
                is_hf_origin,
                contract_skill_meta,
            )
            if not parsed_sk:
                continue
            sk_spec, cmd_spec = parsed_sk
            if cmd_spec is not None:
                prev = commands_by_id.get(cmd_spec.id)
                c_meta = contract_cmd_meta.get(cmd_spec.id, {})
                has_unified = bool(c_meta.get("has_unified_marker"))
                desc_val = (
                    cmd_spec.description
                    if (cmd_spec.description or has_unified or not prev)
                    else prev.description
                )
                commands_by_id[cmd_spec.id] = CommandSpec(
                    id=cmd_spec.id,
                    description=desc_val,
                    prompt=cmd_spec.prompt,
                    agent=cmd_spec.agent or (prev.agent if prev else None),
                    assigned_agents=(
                        (prev.assigned_agents if prev and prev.assigned_agents else cmd_spec.assigned_agents)
                    ),
                    enabled=True,
                    bypass_stop_gates=prev.bypass_stop_gates if prev else None,
                )
            elif sk_spec is not None:
                if (
                    is_hf_origin
                    and sk_spec.id in BUILTIN_COMMAND_IDS
                    and sk_spec.id not in contract_skill_meta
                ):
                    continue
                if sk_spec.id not in skill_ids_seen:
                    skills.append(sk_spec)
                    skill_ids_seen.add(sk_spec.id)

    # Hooks from hooks.json (skipping harnessforge-telemetry)
    hooks = list(contract.get("hooks", []))
    seen_hk_ids = {h.id for h in hooks}
    hook_paths: List[Path] = []
    if plugin_root is not None:
        hook_paths.append(plugin_root / "hooks.json")
    hook_paths.extend([root / ".agents" / "hooks.json", root / ".agent" / "hooks.json"])
    for h_path in hook_paths:
        if h_path.is_file():
            discovered_files.append(_to_posix_rel(h_path, root))
            h_data = _parse_json_safe(h_path, warnings, root=root)
            for hk in _extract_agy_hooks(h_data):
                if hk.id not in seen_hk_ids:
                    hooks.append(hk)
                    seen_hk_ids.add(hk.id)

    # MCP servers from mcp_config.json / mcp.json
    mcp_specs: Dict[str, MCPServerSpec] = {}
    mcp_paths: List[Path] = []
    if plugin_root is not None:
        mcp_paths.extend([plugin_root / "mcp_config.json", plugin_root / "mcp.json"])
    mcp_paths.extend(
        [
            root / ".agents" / "mcp_config.json",
            root / ".agents" / "mcp.json",
            root / ".agent" / "mcp_config.json",
            root / ".agent" / "mcp.json",
            root / "mcp.json",
        ]
    )
    for mp in mcp_paths:
        if mp.is_file():
            rel = _to_posix_rel(mp, root)
            discovered_files.append(rel)
            m_data = _parse_json_safe(mp, warnings, root=root)
            for k, v in _extract_mcp_map_from_json(m_data, warnings, rel, is_opencode=False).items():
                mcp_specs.setdefault(k, v)

    meta_out = dict(contract.get("metadata", {}))
    if selected_plugin is not None:
        meta_out.setdefault("id", selected_plugin.id)
        meta_out.setdefault("name", selected_plugin.name)
        meta_out.setdefault("version", selected_plugin.version)
        if selected_plugin.description:
            meta_out.setdefault("description", selected_plugin.description)

    # Heuristic memory discovery for Antigravity directories (rules/MEMORY.md, .agents/memory/*, root MEMORY.md)
    heuristic_mem_stores: List[MemoryStoreSpec] = list(contract.get("memory_stores", []))
    heuristic_agent_bindings: Dict[str, List[AgentMemoryBinding]] = {
        k: list(v) for k, v in (contract.get("agent_memory_bindings", {}) or {}).items()
    }
    if plugin_root is not None and (plugin_root / "rules" / "MEMORY.md").is_file():
        discovered_files.append(_to_posix_rel(plugin_root / "rules" / "MEMORY.md", root))
    known_paths = {
        resolve_effective_memory_path(m)
        for m in heuristic_mem_stores
        if resolve_effective_memory_path(m)
    }
    known_mem_ids = {m.id for m in heuristic_mem_stores}
    agy_mem_paths: List[str] = []
    if (root / "MEMORY.md").is_file():
        discovered_files.append("MEMORY.md")
        agy_mem_paths.append("MEMORY.md")
    if (root / ".agents" / "memory").is_dir():
        for mf in sorted((root / ".agents" / "memory").iterdir(), key=lambda p: p.name.lower()):
            if mf.is_file() and mf.suffix.lower() in (".md", ".json"):
                rel_m = _to_posix_rel(mf, root)
                discovered_files.append(rel_m)
                agy_mem_paths.append(rel_m)
    for rel_cand in agy_mem_paths:
        if rel_cand in known_paths:
            continue
        base_id = _slugify_skill_id(Path(rel_cand).stem or "memory")
        cand_id = base_id
        suffix = 2
        while cand_id in known_mem_ids:
            cand_id = f"{base_id}_{suffix}"
            suffix += 1
        known_mem_ids.add(cand_id)
        known_paths.add(rel_cand)
        heuristic_mem_stores.append(
            MemoryStoreSpec(
                id=cand_id,
                name=Path(rel_cand).name,
                description=f"Imported Antigravity memory file `{rel_cand}`",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path=rel_cand,
                format="json" if rel_cand.endswith(".json") else "markdown",
            )
        )
        heuristic_agent_bindings.setdefault(orch_id, []).append(
            AgentMemoryBinding(memory_id=cand_id, access="read_write")
        )

    return {
        "metadata": meta_out,
        "fallback_description": (selected_plugin.description if selected_plugin else "") or _extract_first_summary_line(plugin_rules_raw or gemini_raw),
        "orchestrator": orchestrator,
        "subagents": subagents,
        "roles": list(roles_by_id.values()),
        "skills": skills,
        "commands": list(commands_by_id.values()),
        "agent_command_hints": agent_cmd_hints,
        "is_hf_origin": is_hf_origin,
        "hooks": hooks,
        "mcp_specs": mcp_specs,
        "contract": contract,
        "skill_edges": skill_edges,
        "skill_edge_conditions": skill_edge_conditions,
        "agent_shared_hints": agent_shared_hints,
        "agent_embedded_hints": agent_embedded_hints,
        "memory_stores": heuristic_mem_stores,
        "agent_memory_bindings": heuristic_agent_bindings,
        "has_hooks_or_runtime": bool(hooks)
        or (root / ".harness-eval" / "hook_runner.py").is_file()
        or (plugin_root is not None and (plugin_root / ".harness-eval" / "hook_runner.py").is_file()),
    }


def _parse_opencode_directory(
    root: Path,
    discovered_files: List[str],
    warnings: List[str],
    link_skill_source_dirs: bool,
    harness_id: str = "opencode",
) -> Dict[str, Any]:
    oc_json_path = root / "opencode.json"
    oc_data: Dict[str, Any] = {}
    if oc_json_path.is_file():
        discovered_files.append(_to_posix_rel(oc_json_path, root))
        parsed_oc = _parse_json_safe(oc_json_path, warnings, root=root)
        if isinstance(parsed_oc, dict):
            oc_data = parsed_oc

    # Determine root instruction markdown (AGENTS.md or opencode.json["instructions"])
    agents_md_raw = ""
    contract: Dict[str, Any] = {}
    instr_candidates = [root / "AGENTS.md"]
    if isinstance(oc_data.get("instructions"), list):
        for rel in oc_data["instructions"]:
            if isinstance(rel, str) and rel.strip():
                p = root / rel.strip()
                if p not in instr_candidates:
                    instr_candidates.append(p)
    for cand in instr_candidates:
        if cand.is_file():
            discovered_files.append(_to_posix_rel(cand, root))
            agents_md_raw = read_text_sanitized(cand)
            contract = _parse_routing_contract_markdown(agents_md_raw, harness_id)
            break

    is_hf_origin = (
        bool(contract.get("is_contract"))
        or (root / ".harness-eval" / "hook_runner.py").is_file()
        or (root / ".opencode" / "plugin" / "harness_eval_telemetry.ts").is_file()
        or (root / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file()
    )

    # Collect agent definitions from .opencode/agent(s)/*.md and opencode.json["agents"|"agent"]
    md_agents: Dict[str, Dict[str, Any]] = {}
    for sub_dir_name in ("agents", "agent"):
        ag_dir = root / ".opencode" / sub_dir_name
        if ag_dir.is_dir():
            for md_path in sorted(ag_dir.glob("*.md"), key=lambda p: p.name.lower()):
                discovered_files.append(_to_posix_rel(md_path, root))
                raw = read_text_sanitized(md_path)
                meta, body = _parse_md_frontmatter_robust(raw)
                ag_id = md_path.stem.strip()
                md_agents.setdefault(ag_id, {"id": ag_id, "meta": meta, "body": body})

    raw_json_agents: Dict[str, Any] = {}
    if isinstance(oc_data.get("agents"), dict):
        raw_json_agents = oc_data["agents"]
    elif isinstance(oc_data.get("agent"), dict):
        raw_json_agents = oc_data["agent"]
    json_agents: Dict[str, Dict[str, Any]] = {
        str(k).strip(): v
        for k, v in raw_json_agents.items()
        if str(k).strip() and isinstance(v, dict)
    }

    all_agent_keys: List[str] = list(dict.fromkeys([*md_agents.keys(), *json_agents.keys()]))

    # Identify orchestrator ID
    orch_c = contract.get("orchestrator", {})
    orch_id: Optional[str] = orch_c.get("id")
    if not orch_id:
        for ak in all_agent_keys:
            mode_val = str(
                md_agents.get(ak, {}).get("meta", {}).get("mode")
                or json_agents.get(ak, {}).get("mode")
                or ""
            ).lower().strip()
            if mode_val == "primary":
                orch_id = ak
                break
    if not orch_id and isinstance(oc_data.get("default_agent"), str):
        default_ag = oc_data["default_agent"].strip()
        if default_ag and default_ag in all_agent_keys:
            orch_id = default_ag
    if not orch_id:
        orch_id = "root_orchestrator"

    def _split_opencode_tools(tools_obj: Any) -> tuple[List[str], List[str], bool, bool, bool]:
        std_tools: List[str] = []
        mcp_ids: List[str] = []
        allow_write = False
        allow_shell = False
        allow_network = False
        if isinstance(tools_obj, dict):
            for tk, tv in tools_obj.items():
                tk_str = str(tk).strip()
                enabled = bool(tv)
                if tk_str.endswith("*"):
                    if enabled:
                        mid = tk_str[:-1].strip()
                        if mid and mid not in mcp_ids:
                            mcp_ids.append(mid)
                elif enabled:
                    t_low = tk_str.lower()
                    if t_low in ("write", "edit"):
                        allow_write = True
                    if t_low in ("bash", "shell"):
                        allow_shell = True
                    if t_low == "webfetch":
                        allow_network = True
                    norm_t = "bash" if t_low == "shell" else t_low
                    if norm_t not in ("webfetch", "execute") and norm_t not in std_tools:
                        std_tools.append(norm_t)
        return std_tools, mcp_ids, allow_write, allow_shell, allow_network

    _SYNTHETIC_SHELL_METACHAR_RESOURCES = frozenset({"*&&*", "*||*", "*;*", "*|*", "*`*", "*$(*"})

    def _split_opencode_v2_permissions(
        perms_list: Any,
        known_mcp_ids: Sequence[str] = (),
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(perms_list, list) or not perms_list:
            return None
        sorted_known = sorted(
            {str(m).strip().lower() for m in known_mcp_ids if str(m).strip()},
            key=len,
            reverse=True,
        )
        std_tools: List[str] = []
        mcp_ids: List[str] = []
        allow_write: Optional[bool] = None
        allow_shell: Optional[bool] = None
        allow_network: Optional[bool] = None
        allowed_cmds: List[str] = []
        blocked_cmds: List[str] = []
        for rule in perms_list:
            if not isinstance(rule, dict):
                continue
            action = str(rule.get("action") or "").strip().lower()
            resource = str(rule.get("resource") or "*").strip()
            effect = str(rule.get("effect") or "").strip().lower()
            if not action or effect not in ("allow", "deny"):
                continue
            if action.endswith("_*") or action.endswith("*"):
                prefix = action[:-2] if action.endswith("_*") else action[:-1]
                matched_mcp = next((mid for mid in sorted_known if prefix.startswith(f"{mid}_")), prefix)
                if matched_mcp and matched_mcp != "playwright" and effect == "allow" and matched_mcp not in mcp_ids:
                    mcp_ids.append(matched_mcp)
                continue
            matched_mcp = next((mid for mid in sorted_known if action.startswith(f"{mid}_")), None)
            if matched_mcp:
                if matched_mcp != "playwright" and effect == "allow" and matched_mcp not in mcp_ids:
                    mcp_ids.append(matched_mcp)
                continue
            if action in ("write", "edit"):
                if resource in ("", "*"):
                    if effect == "allow":
                        allow_write = True
                        if action not in std_tools:
                            std_tools.append(action)
                    elif allow_write is None:
                        allow_write = False
            elif action in ("shell", "bash"):
                if resource in ("", "*"):
                    if effect == "allow":
                        allow_shell = True
                        if "bash" not in std_tools:
                            std_tools.append("bash")
                    else:
                        allow_shell = False
                elif resource in _SYNTHETIC_SHELL_METACHAR_RESOURCES:
                    continue
                else:
                    if resource.endswith(" *"):
                        cmd_pat = resource[:-2].strip()
                    elif resource.endswith("*"):
                        cmd_pat = resource[:-1].strip()
                    else:
                        cmd_pat = resource.strip()
                    if cmd_pat:
                        if effect == "allow":
                            allow_shell = True
                            if "bash" not in std_tools:
                                std_tools.append("bash")
                            if cmd_pat not in allowed_cmds:
                                allowed_cmds.append(cmd_pat)
                        elif cmd_pat not in blocked_cmds:
                            blocked_cmds.append(cmd_pat)
            elif action == "webfetch":
                allow_network = effect == "allow"
            elif action in ("execute", "external_directory"):
                continue
            elif effect == "allow" and action not in std_tools:
                std_tools.append(action)
        if allow_shell is False and allowed_cmds:
            allow_shell = True
        return {
            "std_tools": std_tools,
            "mcp_ids": mcp_ids,
            "allow_write": False if allow_write is None else allow_write,
            "allow_shell": False if allow_shell is None else allow_shell,
            "allow_network": False if allow_network is None else allow_network,
            "allowed_commands": allowed_cmds,
            "blocked_commands": blocked_cmds,
        }

    def _split_opencode_v1_permission_map(
        perm_obj: Any,
        known_mcp_ids: Sequence[str] = (),
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(perm_obj, dict) or not perm_obj:
            return None
        sorted_known = sorted(
            {str(m).strip().lower() for m in known_mcp_ids if str(m).strip()},
            key=len,
            reverse=True,
        )
        allow_write: Optional[bool] = None
        allow_shell: Optional[bool] = None
        allow_network: Optional[bool] = None
        std_tools: List[str] = []
        mcp_ids: List[str] = []
        for pk, pv in perm_obj.items():
            p_low = str(pk).strip().lower()
            eff = (
                str(pv.get("*", "deny")).strip().lower()
                if isinstance(pv, dict)
                else str(pv).strip().lower()
            )
            is_allow = eff == "allow"
            if p_low.endswith("_*") or p_low.endswith("*"):
                prefix = p_low[:-2] if p_low.endswith("_*") else p_low[:-1]
                matched_mcp = next((mid for mid in sorted_known if prefix.startswith(f"{mid}_")), prefix)
                if matched_mcp and matched_mcp != "playwright" and is_allow and matched_mcp not in mcp_ids:
                    mcp_ids.append(matched_mcp)
                continue
            matched_mcp = next((mid for mid in sorted_known if p_low.startswith(f"{mid}_")), None)
            if matched_mcp:
                if matched_mcp != "playwright" and is_allow and matched_mcp not in mcp_ids:
                    mcp_ids.append(matched_mcp)
                continue
            if p_low in ("write", "edit"):
                if is_allow:
                    allow_write = True
                    if p_low not in std_tools:
                        std_tools.append(p_low)
                elif allow_write is None:
                    allow_write = False
            elif p_low in ("bash", "shell"):
                allow_shell = is_allow
                if is_allow and "bash" not in std_tools:
                    std_tools.append("bash")
            elif p_low == "webfetch":
                allow_network = is_allow
            elif p_low not in ("external_directory", "execute") and is_allow and p_low not in std_tools:
                std_tools.append(p_low)
        return {
            "std_tools": std_tools,
            "mcp_ids": mcp_ids,
            "allow_write": allow_write,
            "allow_shell": allow_shell,
            "allow_network": allow_network,
        }

    raw_oc_mcp = oc_data.get("mcp")
    if isinstance(raw_oc_mcp, dict):
        raw_srv_map = raw_oc_mcp.get("servers") if isinstance(raw_oc_mcp.get("servers"), dict) else raw_oc_mcp
        known_oc_mcp_ids = [
            str(k).strip()
            for k in raw_srv_map.keys()
            if str(k).strip() and str(k).strip() != "playwright"
        ]
    else:
        known_oc_mcp_ids = []

    orch_md_info = md_agents.get(orch_id, {})
    orch_json_info = json_agents.get(orch_id, {})
    orch_meta = orch_md_info.get("meta", {})
    orch_tools_dict = orch_meta.get("tools") if isinstance(orch_meta.get("tools"), dict) else orch_json_info.get("tools")
    oc_orch_tools, oc_orch_mcps, oc_orch_w, oc_orch_sh, oc_orch_net = _split_opencode_tools(orch_tools_dict)
    orch_v2_perms = _split_opencode_v2_permissions(
        orch_meta.get("permissions") if isinstance(orch_meta.get("permissions"), list) else orch_json_info.get("permissions"),
        known_mcp_ids=known_oc_mcp_ids,
    )
    orch_v1_perm = _split_opencode_v1_permission_map(
        orch_meta.get("permission") if isinstance(orch_meta.get("permission"), dict) else orch_json_info.get("permission"),
        known_mcp_ids=known_oc_mcp_ids,
    )
    if orch_v2_perms is not None:
        if not oc_orch_tools:
            oc_orch_tools = orch_v2_perms["std_tools"]
        for mid in orch_v2_perms["mcp_ids"]:
            if mid not in oc_orch_mcps:
                oc_orch_mcps.append(mid)
        if not orch_tools_dict:
            oc_orch_w = orch_v2_perms["allow_write"]
            oc_orch_sh = orch_v2_perms["allow_shell"]
            oc_orch_net = orch_v2_perms["allow_network"]

    # Description fallback for orchestrator from `Name — Role`
    orch_desc_str = str(orch_meta.get("description") or orch_json_info.get("description") or "").strip()
    orch_name_fb = orch_id.replace("_", " ").replace("-", " ").title()
    orch_role_fb = orch_desc_str or "Root coordinator and task router"
    if " — " in orch_desc_str:
        p0, p1 = orch_desc_str.split(" — ", 1)
        orch_name_fb, orch_role_fb = p0.strip(), p1.strip()

    orch_name = str(orch_c.get("name") or orch_name_fb).strip()
    orch_role = str(orch_c.get("role") or orch_role_fb).strip()
    orch_resolved_model = str(
        orch_c.get("resolved_model")
        or orch_meta.get("model")
        or orch_json_info.get("model")
        or oc_data.get("model")
        or ""
    )
    orch_model, orch_hmodels = _infer_model_tier(
        orch_resolved_model,
        orch_c.get("model_tier"),
        harness_id,
        is_orchestrator=True,
    )
    orch_sys_prompt = str(orch_c.get("system_prompt") or "").strip()
    if not orch_sys_prompt:
        raw_p = str(orch_md_info.get("body") or orch_json_info.get("prompt") or agents_md_raw or "").strip()
        if raw_p:
            sub_contract = _parse_routing_contract_markdown(raw_p, harness_id)
            if sub_contract.get("is_contract") and sub_contract.get("orchestrator", {}).get("system_prompt"):
                orch_sys_prompt = sub_contract["orchestrator"]["system_prompt"]
            else:
                orch_sys_prompt = _strip_section_7(raw_p).strip()
    if not orch_sys_prompt:
        orch_sys_prompt = "You are the Lead Orchestrator. Coordinate subagents according to the workflow."

    if isinstance(orch_c.get("permissions"), dict):
        orch_perms = AgentPermissions(**orch_c["permissions"])
    elif orch_v2_perms is not None:
        orch_perms = AgentPermissions(
            allow_write=orch_v2_perms["allow_write"],
            allow_shell=orch_v2_perms["allow_shell"],
            allow_network=orch_v2_perms["allow_network"],
            allowed_commands=orch_v2_perms["allowed_commands"],
            blocked_commands=orch_v2_perms["blocked_commands"] or ["rm -rf /", "git push --force"],
        )
    else:
        oc_perm_cfg = oc_data.get("permission") if isinstance(oc_data.get("permission"), dict) else {}
        root_v2_perms = _split_opencode_v2_permissions(
            oc_data.get("permissions"), known_mcp_ids=known_oc_mcp_ids
        )
        if orch_v1_perm is not None:
            w_val = orch_v1_perm["allow_write"] if orch_v1_perm["allow_write"] is not None else (oc_orch_w if orch_tools_dict else True)
            sh_val = orch_v1_perm["allow_shell"] if orch_v1_perm["allow_shell"] is not None else (oc_orch_sh if orch_tools_dict else True)
            net_val = orch_v1_perm["allow_network"] if orch_v1_perm["allow_network"] is not None else oc_orch_net
        elif root_v2_perms is not None and not orch_tools_dict:
            w_val = root_v2_perms["allow_write"]
            sh_val = root_v2_perms["allow_shell"]
            net_val = root_v2_perms["allow_network"]
        else:
            w_val = (oc_perm_cfg.get("edit") == "allow") if "edit" in oc_perm_cfg else (oc_orch_w if orch_tools_dict else True)
            sh_val = (oc_perm_cfg.get("bash") == "allow") if "bash" in oc_perm_cfg else (oc_orch_sh if orch_tools_dict else True)
            net_val = (oc_perm_cfg.get("webfetch") == "allow") if "webfetch" in oc_perm_cfg else oc_orch_net
        orch_perms = AgentPermissions(
            allow_write=bool(w_val),
            allow_shell=bool(sh_val),
            allow_network=bool(net_val),
        )

    raw_orch_steps = (
        orch_meta.get("steps")
        or orch_json_info.get("steps")
        or orch_meta.get("max_turns")
        or orch_json_info.get("max_turns")
        or orch_meta.get("maxSteps")
        or orch_json_info.get("maxSteps")
    )
    if isinstance(orch_c.get("budgets"), dict):
        orch_budgets = ExecutionBudgets(**orch_c["budgets"])
    elif raw_orch_steps is not None:
        try:
            orch_budgets = ExecutionBudgets(max_turns=max(1, min(200, int(raw_orch_steps))))
        except Exception:
            orch_budgets = ExecutionBudgets()
    else:
        orch_budgets = ExecutionBudgets()
    orch_tools = orch_c.get("tools") or (oc_orch_tools if oc_orch_tools else ["read", "grep", "glob", "bash", "subagent"])

    agent_shared_hints: Dict[str, List[str]] = {}
    agent_embedded_hints: Dict[str, List[tuple[str, str]]] = {}
    orch_shared = list(orch_c.get("mcp_servers") or [])
    for mid in oc_orch_mcps:
        if mid not in orch_shared and mid not in {c for c, _ in orch_c.get("embedded_mcp_hints", [])}:
            orch_shared.append(mid)
    agent_shared_hints[orch_id] = orch_shared
    if orch_c.get("embedded_mcp_hints"):
        agent_embedded_hints[orch_id] = list(orch_c["embedded_mcp_hints"])

    orchestrator = OrchestratorSpec(
        id=orch_id,
        name=orch_name,
        role=orch_role,
        model=orch_model,
        harness_models=orch_hmodels,
        system_prompt=orch_sys_prompt,
        tools=list(orch_tools),
        mcp_servers=orch_shared,
        permissions=orch_perms,
        budgets=orch_budgets,
    )

    # Subagents
    roster_by_id = {sa["id"]: sa for sa in contract.get("subagents", [])}
    subagents: List[SubagentSpec] = []
    roles_by_id: Dict[str, RoleSpec] = {}
    skill_edges: List[tuple[str, str]] = list(contract.get("skill_edges", []))
    skill_edge_conditions: Dict[tuple[str, str], str] = dict(contract.get("skill_edge_conditions") or {})
    for sk_id in orch_c.get("skill_ids", []):
        skill_edges.append((orch_id, sk_id))

    seen_sa_ids: set[str] = set()
    agent_cmd_hints: List[tuple[str, str]] = [
        (orch_id, c_slug) for c_slug in (orch_c.get("assigned_commands") or [])
    ]
    for ag_id in all_agent_keys:
        if ag_id == orch_id:
            continue
        md_info = md_agents.get(ag_id, {})
        json_info = json_agents.get(ag_id, {})
        meta = md_info.get("meta", {})
        mode_val = str(meta.get("mode") or json_info.get("mode") or "").lower().strip()
        if mode_val == "primary":
            continue

        roster_info = roster_by_id.get(ag_id, {})
        raw_body = str(md_info.get("body") or json_info.get("prompt") or "")
        body_info = _extract_subagent_body_sections(raw_body, ag_id)
        for c_slug in body_info.get("assigned_commands") or []:
            agent_cmd_hints.append((ag_id, c_slug))
        if body_info["role_spec"] is not None:
            roles_by_id.setdefault(body_info["role_spec"].id, body_info["role_spec"])

        tools_dict = meta.get("tools") if isinstance(meta.get("tools"), dict) else json_info.get("tools")
        oc_tools, oc_mcps, oc_w, oc_sh, oc_net = _split_opencode_tools(tools_dict)
        sa_v2_perms = _split_opencode_v2_permissions(
            meta.get("permissions") if isinstance(meta.get("permissions"), list) else json_info.get("permissions"),
            known_mcp_ids=known_oc_mcp_ids,
        )
        sa_v1_perm = _split_opencode_v1_permission_map(
            meta.get("permission") if isinstance(meta.get("permission"), dict) else json_info.get("permission"),
            known_mcp_ids=known_oc_mcp_ids,
        )
        has_sa_perm_info = bool(tools_dict) or (sa_v2_perms is not None) or (sa_v1_perm is not None)
        if sa_v2_perms is not None:
            if not oc_tools:
                oc_tools = sa_v2_perms["std_tools"]
            for mid in sa_v2_perms["mcp_ids"]:
                if mid not in oc_mcps:
                    oc_mcps.append(mid)
            if not tools_dict:
                oc_w = sa_v2_perms["allow_write"]
                oc_sh = sa_v2_perms["allow_shell"]
                oc_net = sa_v2_perms["allow_network"]
        elif sa_v1_perm is not None:
            if sa_v1_perm["allow_write"] is False:
                oc_w = False
            for mid in sa_v1_perm["mcp_ids"]:
                if mid not in oc_mcps:
                    oc_mcps.append(mid)
            if not tools_dict:
                if sa_v1_perm["allow_write"] is not None:
                    oc_w = bool(sa_v1_perm["allow_write"])
                oc_sh = bool(sa_v1_perm["allow_shell"]) if sa_v1_perm["allow_shell"] is not None else True
                oc_net = bool(sa_v1_perm["allow_network"]) if sa_v1_perm["allow_network"] is not None else False
                if not oc_tools:
                    oc_tools = sa_v1_perm["std_tools"]

        sa_tools = (
            body_info["tools"]
            if body_info["tools"] is not None
            else (roster_info.get("tools") if "tools" in roster_info else (oc_tools or ["read", "write", "edit", "grep", "glob", "bash"]))
        )
        allow_write = (
            body_info["allow_write"]
            if body_info["allow_write"] is not None
            else (roster_info["allow_write"] if "allow_write" in roster_info else (oc_w if has_sa_perm_info else True))
        )
        allow_shell = (
            body_info["allow_shell"]
            if body_info["allow_shell"] is not None
            else (roster_info["allow_shell"] if "allow_shell" in roster_info else (oc_sh if has_sa_perm_info else True))
        )
        allow_network = (
            body_info["allow_network"]
            if body_info["allow_network"] is not None
            else (oc_net if has_sa_perm_info else False)
        )
        allowed_cmds = (
            body_info["allowed_commands"]
            if body_info["allowed_commands"] is not None
            else (sa_v2_perms["allowed_commands"] if sa_v2_perms is not None else [])
        )
        blocked_cmds = (
            body_info["blocked_commands"]
            if body_info["blocked_commands"] is not None
            else (
                sa_v2_perms["blocked_commands"]
                if (sa_v2_perms is not None and sa_v2_perms["blocked_commands"])
                else ["rm -rf /", "git push --force"]
            )
        )

        resolved_m = str(
            body_info["resolved_model"]
            or roster_info.get("resolved_model")
            or meta.get("model")
            or json_info.get("model")
            or ""
        )
        sa_model, sa_hmodels = _infer_model_tier(
            resolved_m,
            body_info["model_tier"],
            harness_id,
            is_orchestrator=False,
        )
        try:
            max_turns = int(
                body_info["max_turns"]
                or roster_info.get("max_turns")
                or meta.get("steps")
                or json_info.get("steps")
                or meta.get("max_turns")
                or json_info.get("max_turns")
                or meta.get("maxSteps")
                or json_info.get("maxSteps")
                or 20
            )
        except Exception:
            max_turns = 20

        desc_str = str(meta.get("description") or json_info.get("description") or "").strip()
        name_guess: Optional[str] = None
        role_guess = desc_str
        if " — " in desc_str:
            p0, p1 = desc_str.split(" — ", 1)
            name_guess, role_guess = p0.strip(), p1.strip()

        sa_name = body_info["name"] or roster_info.get("name") or name_guess or ag_id.replace("_", " ").replace("-", " ").title()
        sa_role = (
            roster_info.get("role")
            or body_info["role_description"]
            or role_guess
        )
        if body_info["role_spec"] is not None and not roster_info.get("role"):
            sa_role = body_info["role_spec"].description or sa_role

        sa_shared = list(body_info["shared_mcps"] or roster_info.get("mcp_servers") or [])
        sa_emb = list(body_info["embedded_mcps"] or roster_info.get("embedded_mcp_hints") or [])
        emb_cids = {cid for cid, _ in sa_emb}
        for mid in oc_mcps:
            if mid not in emb_cids and mid not in sa_shared:
                sa_shared.append(mid)

        agent_shared_hints[ag_id] = sa_shared
        if sa_emb:
            agent_embedded_hints[ag_id] = sa_emb

        for sk_slug in [*body_info["assigned_skills"], *roster_info.get("skill_ids", [])]:
            skill_edges.append((ag_id, sk_slug))
        for sk_slug, cond in (body_info.get("skill_edge_conditions") or {}).items():
            if cond:
                skill_edge_conditions[(ag_id, sk_slug)] = cond

        sa_prompt = body_info["system_prompt"] or f"Execute tasks assigned to {sa_name}."
        subagents.append(
            SubagentSpec(
                id=ag_id,
                name=sa_name,
                role_id=body_info["role_id"],
                role=sa_role,
                model=sa_model,
                harness_models=sa_hmodels,
                system_prompt=sa_prompt,
                tools=list(sa_tools),
                mcp_servers=sa_shared,
                permissions=AgentPermissions(
                    allow_shell=bool(allow_shell),
                    allow_write=bool(allow_write),
                    allow_network=bool(allow_network),
                    allowed_commands=list(allowed_cmds),
                    blocked_commands=list(blocked_cmds),
                ),
                max_turns=max(1, min(200, max_turns)),
            )
        )
        seen_sa_ids.add(ag_id)

    for sa_id, r_info in roster_by_id.items():
        if sa_id in seen_sa_ids:
            continue
        sa_model, sa_hmodels = _infer_model_tier(r_info.get("resolved_model", ""), None, harness_id)
        agent_shared_hints[sa_id] = list(r_info.get("mcp_servers") or [])
        if r_info.get("embedded_mcp_hints"):
            agent_embedded_hints[sa_id] = list(r_info["embedded_mcp_hints"])
        for sk_slug in r_info.get("skill_ids", []):
            skill_edges.append((sa_id, sk_slug))
        subagents.append(
            SubagentSpec(
                id=sa_id,
                name=r_info.get("name") or sa_id,
                role=r_info.get("role") or "",
                model=sa_model,
                harness_models=sa_hmodels,
                system_prompt=f"Execute tasks assigned to {r_info.get('name') or sa_id}.",
                tools=list(r_info.get("tools") or ["read", "write", "edit", "grep", "glob", "bash"]),
                mcp_servers=list(r_info.get("mcp_servers") or []),
                permissions=AgentPermissions(
                    allow_write=bool(r_info.get("allow_write", True)),
                    allow_shell=bool(r_info.get("allow_shell", True)),
                ),
                max_turns=max(1, min(200, int(r_info.get("max_turns") or 20))),
            )
        )

    # Skills from .opencode/skills/*/SKILL.md
    skills: List[SkillSpec] = []
    skill_ids_seen: set[str] = set()
    contract_skill_meta = contract.get("skills_meta", {})
    commands_by_id, contract_cmd_meta, contract_cmd_ids = _seed_commands_from_contract(contract)

    skills_dir = root / ".opencode" / "skills"
    if skills_dir.is_dir():
        for sk_dir in sorted(skills_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sk_dir.is_dir():
                continue
            parsed_sk = _parse_skill_directory(
                sk_dir,
                root,
                discovered_files,
                link_skill_source_dirs,
                is_hf_origin,
                contract_skill_meta,
            )
            if not parsed_sk:
                continue
            sk_spec, cmd_spec = parsed_sk
            if sk_spec is not None:
                if sk_spec.id in BUILTIN_COMMAND_IDS and sk_spec.id not in contract_skill_meta:
                    continue
                if sk_spec.id not in skill_ids_seen:
                    skills.append(sk_spec)
                    skill_ids_seen.add(sk_spec.id)
            elif cmd_spec is not None:
                prev = commands_by_id.get(cmd_spec.id)
                commands_by_id[cmd_spec.id] = CommandSpec(
                    id=cmd_spec.id,
                    description=cmd_spec.description,
                    prompt=cmd_spec.prompt,
                    agent=cmd_spec.agent or (prev.agent if prev else None),
                    assigned_agents=cmd_spec.assigned_agents or (prev.assigned_agents if prev else []),
                    bypass_stop_gates=prev.bypass_stop_gates if prev else None,
                )

    # Commands from .opencode/command/*.md and .opencode/commands/*.md (skipping pure skill mirrors)
    for cmd_dir_name in ("commands", "command"):
        cmds_dir = root / ".opencode" / cmd_dir_name
        if cmds_dir.is_dir():
            for cmd_path in sorted(cmds_dir.glob("*.md"), key=lambda p: p.name.lower()):
                discovered_files.append(_to_posix_rel(cmd_path, root))
                raw_cmd = read_text_sanitized(cmd_path)
                meta, body = _parse_md_frontmatter_robust(raw_cmd)
                c_slug = _slugify_skill_id(cmd_path.stem)
                if c_slug in skill_ids_seen and c_slug not in contract_cmd_ids:
                    continue
                _merge_command_file_spec(commands_by_id, contract_cmd_meta, c_slug, meta, body)

    mcp_specs = _extract_mcp_map_from_json(oc_data, warnings, "opencode.json", is_opencode=True)

    # Heuristic memory discovery for OpenCode directories (`opencode.json["instructions"]` beyond AGENTS.md, or MEMORY.md)
    heuristic_mem_stores: List[MemoryStoreSpec] = list(contract.get("memory_stores", []))
    heuristic_agent_bindings: Dict[str, List[AgentMemoryBinding]] = {
        k: list(v) for k, v in (contract.get("agent_memory_bindings", {}) or {}).items()
    }
    known_paths = {
        resolve_effective_memory_path(m)
        for m in heuristic_mem_stores
        if resolve_effective_memory_path(m)
    }
    known_mem_ids = {m.id for m in heuristic_mem_stores}
    oc_instructions = oc_data.get("instructions") if isinstance(oc_data, dict) else []
    oc_mem_cands: List[str] = []
    if isinstance(oc_instructions, list):
        for item in oc_instructions:
            if isinstance(item, str) and item.strip():
                norm_i = re.sub(r"^(?:\./)+", "", item.strip().replace("\\", "/"))
                if norm_i.lower() != "agents.md":
                    oc_mem_cands.append(norm_i)
    if (root / "MEMORY.md").is_file():
        discovered_files.append("MEMORY.md")
        if "MEMORY.md" not in oc_mem_cands:
            oc_mem_cands.append("MEMORY.md")
    for rel_cand in oc_mem_cands:
        if rel_cand in known_paths:
            continue
        base_id = _slugify_skill_id(Path(rel_cand).stem or "memory")
        cand_id = base_id
        suffix = 2
        while cand_id in known_mem_ids:
            cand_id = f"{base_id}_{suffix}"
            suffix += 1
        known_mem_ids.add(cand_id)
        known_paths.add(rel_cand)
        heuristic_mem_stores.append(
            MemoryStoreSpec(
                id=cand_id,
                name=Path(rel_cand).name,
                description=f"Imported OpenCode instruction/memory file `{rel_cand}`",
                backend="file",
                kind="semantic",
                lifetime="persistent",
                path=rel_cand,
                format="json" if rel_cand.endswith(".json") else "markdown",
            )
        )
        heuristic_agent_bindings.setdefault(orch_id, []).append(
            AgentMemoryBinding(memory_id=cand_id, access="read_write")
        )

    return {
        "metadata": contract.get("metadata", {}),
        "fallback_description": _extract_first_summary_line(agents_md_raw),
        "orchestrator": orchestrator,
        "subagents": subagents,
        "roles": list(roles_by_id.values()),
        "skills": skills,
        "commands": list(commands_by_id.values()),
        "agent_command_hints": agent_cmd_hints,
        "is_hf_origin": is_hf_origin,
        "hooks": list(contract.get("hooks", [])),
        "mcp_specs": mcp_specs,
        "contract": contract,
        "skill_edges": skill_edges,
        "skill_edge_conditions": skill_edge_conditions,
        "agent_shared_hints": agent_shared_hints,
        "agent_embedded_hints": agent_embedded_hints,
        "memory_stores": heuristic_mem_stores,
        "agent_memory_bindings": heuristic_agent_bindings,
        "has_hooks_or_runtime": bool(contract.get("hooks"))
        or (root / ".harness-eval" / "hook_runner.py").is_file()
        or (root / ".opencode" / "plugin" / "harness_eval_telemetry.ts").is_file()
        or (root / ".opencode" / "plugins" / "harness_eval_telemetry.ts").is_file(),
    }


def _parse_generic_directory(
    root: Path,
    discovered_files: List[str],
    warnings: List[str],
    link_skill_source_dirs: bool = True,
) -> Dict[str, Any]:
    raw_doc = ""
    contract: Dict[str, Any] = {}
    for fname in ("AGENTS.md", "GEMINI.md", "CLAUDE.md"):
        fpath = root / fname
        if fpath.is_file():
            discovered_files.append(_to_posix_rel(fpath, root))
            txt = read_text_sanitized(fpath)
            if not raw_doc:
                raw_doc = txt
                contract = _parse_routing_contract_markdown(txt, "generic")

    orch_c = contract.get("orchestrator", {})
    orch_id = str(orch_c.get("id") or "root_orchestrator").strip()
    orch_name = str(orch_c.get("name") or "Lead Orchestrator").strip()
    orch_role = str(orch_c.get("role") or "Solo architecture agent").strip()
    orch_sys_prompt = str(orch_c.get("system_prompt") or "").strip()
    if not orch_sys_prompt:
        orch_sys_prompt = _strip_section_7(raw_doc).strip() or "Follow workspace instructions carefully."

    orchestrator = OrchestratorSpec(
        id=orch_id,
        name=orch_name,
        role=orch_role,
        model="default",
        system_prompt=orch_sys_prompt,
        tools=list(orch_c.get("tools") or ["read", "write", "edit", "grep", "glob", "bash"]),
        permissions=(
            AgentPermissions(**orch_c["permissions"])
            if isinstance(orch_c.get("permissions"), dict)
            else AgentPermissions()
        ),
        budgets=(
            ExecutionBudgets(**orch_c["budgets"])
            if isinstance(orch_c.get("budgets"), dict)
            else ExecutionBudgets()
        ),
    )

    skills: List[SkillSpec] = []
    skill_ids_seen: set[str] = set()
    commands: List[CommandSpec] = []
    contract_skill_meta = contract.get("skills_meta", {})
    is_hf_origin = bool(contract.get("is_contract"))
    generic_skills_dir = root / "skills"
    if generic_skills_dir.is_dir():
        for sk_dir in sorted(generic_skills_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sk_dir.is_dir():
                continue
            parsed_sk = _parse_skill_directory(
                sk_dir,
                root,
                discovered_files,
                link_skill_source_dirs,
                is_hf_origin,
                contract_skill_meta,
            )
            if not parsed_sk:
                continue
            sk_spec, cmd_spec = parsed_sk
            if sk_spec is not None and sk_spec.id not in skill_ids_seen:
                skills.append(sk_spec)
                skill_ids_seen.add(sk_spec.id)
            elif cmd_spec is not None:
                commands.append(cmd_spec)

    mcp_specs: Dict[str, MCPServerSpec] = {}
    for mcp_rel in ("mcp.json", ".mcp.json"):
        mp = root / mcp_rel
        if mp.is_file():
            discovered_files.append(_to_posix_rel(mp, root))
            m_data = _parse_json_safe(mp, warnings, root=root)
            for k, v in _extract_mcp_map_from_json(m_data, warnings, mcp_rel, is_opencode=False).items():
                mcp_specs.setdefault(k, v)

    skill_edges: List[tuple[str, str]] = list(contract.get("skill_edges", []))
    for sk_id in orch_c.get("skill_ids", []):
        if (orch_id, sk_id) not in skill_edges:
            skill_edges.append((orch_id, sk_id))
    skill_edge_conditions: Dict[tuple[str, str], str] = dict(contract.get("skill_edge_conditions") or {})

    return {
        "metadata": contract.get("metadata", {}),
        "fallback_description": _extract_first_summary_line(raw_doc),
        "orchestrator": orchestrator,
        "subagents": [],
        "roles": [],
        "skills": skills,
        "commands": commands,
        "agent_command_hints": [],
        "is_hf_origin": is_hf_origin,
        "hooks": list(contract.get("hooks", [])),
        "mcp_specs": mcp_specs,
        "contract": contract,
        "skill_edges": skill_edges,
        "skill_edge_conditions": skill_edge_conditions,
        "agent_shared_hints": {orch_id: list(mcp_specs.keys())},
        "agent_embedded_hints": {},
        "has_hooks_or_runtime": False,
        "attach_unassigned_to_orchestrator": True,
    }


def _apply_topology_config_fast_path(
    tc: Dict[str, Any],
    tc_rel_path: str,
    orchestrator: OrchestratorSpec,
    subagents: List[SubagentSpec],
    skill_edges: List[TopologyEdge],
) -> tuple[
    TopologySpec,
    List[HookSpec],
    str,
    List[MemoryStoreSpec],
    List[MemoryFlowSpec],
    bool,
    Optional[List[CommandSpec]],
]:
    """Restore exact topology, pattern_config, enforcement_mode, permissions, edges, hooks, memory, and commands from topology_config.json."""
    tc_orch = tc.get("orchestrator") if isinstance(tc.get("orchestrator"), dict) else {}
    if tc_orch:
        orchestrator.permissions = AgentPermissions(
            allow_shell=bool(tc_orch.get("allow_shell", orchestrator.permissions.allow_shell)),
            allow_write=bool(tc_orch.get("allow_write", orchestrator.permissions.allow_write)),
            allow_network=orchestrator.permissions.allow_network,
            allowed_commands=list(tc_orch.get("allowed_commands") or []),
            blocked_commands=list(tc_orch.get("blocked_commands") or []),
        )
    if tc.get("context_compaction_threshold_pct") is not None:
        try:
            pct_val = int(tc["context_compaction_threshold_pct"])
            orchestrator.budgets.context_compaction_threshold_pct = max(20, min(99, pct_val))
        except Exception:
            pass

    tc_subs = tc.get("subagents") if isinstance(tc.get("subagents"), dict) else {}
    for sa in subagents:
        s_cfg = tc_subs.get(sa.id)
        if isinstance(s_cfg, dict):
            sa.permissions = AgentPermissions(
                allow_shell=bool(s_cfg.get("allow_shell", sa.permissions.allow_shell)),
                allow_write=bool(s_cfg.get("allow_write", sa.permissions.allow_write)),
                allow_network=sa.permissions.allow_network,
                allowed_commands=list(s_cfg.get("allowed_commands") or []),
                blocked_commands=list(s_cfg.get("blocked_commands") or []),
            )

    raw_pattern = str(tc.get("pattern") or "generator-verifier-loop").strip()
    pattern: TopologyPattern = (
        raw_pattern if raw_pattern in _ALL_TOPOLOGY_PATTERNS else "generator-verifier-loop"  # type: ignore[assignment]
    )
    raw_enf = str(tc.get("enforcement_mode") or "dual").strip()
    enforcement_mode: Literal["prompt", "hook", "dual"] = (
        raw_enf if raw_enf in ("prompt", "hook", "dual") else "dual"  # type: ignore[assignment]
    )
    entry_node = str(tc.get("entry_node") or orchestrator.id).strip() or orchestrator.id

    pattern_cfg = PatternConfig()
    if isinstance(tc.get("pattern_config"), dict):
        pattern_cfg = PatternConfig.model_validate(tc["pattern_config"])

    workflow_edges: List[TopologyEdge] = []
    for idx, raw_e in enumerate(tc.get("edges") or [], start=1):
        if not isinstance(raw_e, dict):
            continue
        try:
            workflow_edges.append(TopologyEdge.model_validate(raw_e))
        except Exception:
            src = str(raw_e.get("source") or "").strip()
            tgt = str(raw_e.get("target") or "").strip()
            if src and tgt:
                workflow_edges.append(
                    TopologyEdge(
                        id=str(raw_e.get("id") or f"edge_{src}_{tgt}_{idx}"),
                        source=src,
                        target=tgt,
                        condition=str(raw_e.get("condition") or "Always"),
                        order=idx,
                    )
                )

    hooks: List[HookSpec] = []
    for raw_h in tc.get("hooks") or []:
        if isinstance(raw_h, dict):
            try:
                hooks.append(HookSpec.model_validate(raw_h))
            except Exception:
                continue

    tc_memory_stores: List[MemoryStoreSpec] = []
    for raw_m in tc.get("memory_stores") or []:
        if isinstance(raw_m, dict):
            try:
                tc_memory_stores.append(MemoryStoreSpec.model_validate(raw_m))
            except Exception:
                continue
    tc_memory_flows: List[MemoryFlowSpec] = []
    for raw_f in tc.get("memory_flows") or []:
        if isinstance(raw_f, dict):
            try:
                tc_memory_flows.append(MemoryFlowSpec.model_validate(raw_f))
            except Exception:
                continue
    tc_auto_gen = bool(tc.get("auto_generate_memory_skills", False))

    tc_agent_mems = tc.get("agent_memories") if isinstance(tc.get("agent_memories"), dict) else {}
    for ag in (orchestrator, *subagents):
        am = tc_agent_mems.get(ag.id)
        if not isinstance(am, dict):
            continue
        raw_scope = am.get("native_memory_scope")
        if raw_scope in ("project", "user", "local"):
            ag.native_memory_scope = raw_scope  # type: ignore[assignment]
        restored_bindings: List[AgentMemoryBinding] = []
        for raw_b in am.get("memory_access") or []:
            if isinstance(raw_b, dict):
                try:
                    restored_bindings.append(AgentMemoryBinding.model_validate(raw_b))
                except Exception:
                    continue
        if restored_bindings:
            ag.memory_access = restored_bindings
        restored_privs: List[MemoryStoreSpec] = []
        for raw_p in am.get("private_memory") or []:
            if isinstance(raw_p, dict):
                try:
                    restored_privs.append(MemoryStoreSpec.model_validate(raw_p))
                except Exception:
                    continue
        if restored_privs:
            ag.private_memory = restored_privs

    tc_commands: Optional[List[CommandSpec]] = None
    if "commands" in tc and isinstance(tc.get("commands"), list):
        raw_tc_cmds = [c for c in (tc.get("commands") or []) if isinstance(c, dict)]
        has_resolved_flags = any(("is_builtin" in c or "source" in c) for c in raw_tc_cmds)
        if has_resolved_flags:
            tc_commands = []
            present_ids: set[str] = set()
            for raw_c in raw_tc_cmds:
                try:
                    cid = normalize_command_id(str(raw_c.get("id") or ""))
                    if cid:
                        present_ids.add(cid)
                    if bool(raw_c.get("is_builtin")) and not bool(raw_c.get("is_customized")):
                        continue
                    tc_commands.append(CommandSpec.model_validate(raw_c))
                except Exception:
                    continue
            for bid in sorted(BUILTIN_COMMAND_IDS):
                if bid not in present_ids:
                    tc_commands.append(CommandSpec(id=bid, enabled=False))
        else:
            tc_commands = []
            for raw_c in raw_tc_cmds:
                try:
                    tc_commands.append(CommandSpec.model_validate(raw_c))
                except Exception:
                    continue

    topo = TopologySpec(
        pattern=pattern,
        enforcement_mode=enforcement_mode,
        entry_node=entry_node,
        edges=[*workflow_edges, *skill_edges],
        pattern_config=pattern_cfg,
    )
    reason = f"Restored losslessly from `{tc_rel_path}` (pattern: `{pattern}`, enforcement: `{enforcement_mode}`)."
    return topo, hooks, reason, tc_memory_stores, tc_memory_flows, tc_auto_gen, tc_commands


def _reconcile_heuristic_commands(
    bp: AgentArchitecture,
    parsed: Dict[str, Any],
    contract: Dict[str, Any],
    selected_harness: str,
) -> List[CommandSpec]:
    """Prune unmodified shipped built-ins while preserving customized/disabled built-ins and custom commands."""
    commands = list(bp.commands or [])
    has_unified_sec5b = bool(contract.get("has_unified_sec5b"))
    has_sec5b = bool(contract.get("has_sec5b"))
    is_hf_origin = bool(parsed.get("is_hf_origin") or contract.get("is_contract"))

    cmds_by_id: Dict[str, CommandSpec] = {c.id: c for c in commands}
    for ag_id, cmd_id in parsed.get("agent_command_hints") or []:
        cid = normalize_command_id(cmd_id)
        target = cmds_by_id.get(cid)
        if target is None:
            continue
        if (not target.assigned_agents or not has_unified_sec5b) and ag_id not in target.assigned_agents:
            target.assigned_agents.append(ag_id)

    if not is_hf_origin:
        return commands

    contract_cmd_ids = {normalize_command_id(str(c.get("id") or "")) for c in (contract.get("commands") or [])}
    disabled_builtins: List[CommandSpec] = []
    if has_unified_sec5b or (
        selected_harness in ("opencode", "opencode_v2", "antigravity")
        and bool(contract.get("is_contract"))
        and not has_sec5b
        and not any(c.id in BUILTIN_COMMAND_IDS for c in commands)
    ):
        for builtin in BUILTIN_COMMANDS:
            if builtin.id not in cmds_by_id:
                disabled_builtins.append(CommandSpec(id=builtin.id, enabled=False))

    tmp_bp = bp.model_copy(deep=True)
    tmp_bp.commands = [*commands, *disabled_builtins]
    eff_cmds_tmp = resolve_effective_commands(tmp_bp, include_disabled=False)
    target_h = selected_harness if selected_harness in ("claude_code", "antigravity", "opencode", "opencode_v2") else None
    eff_skills_tmp, _ = resolve_effective_skills_with_memory(tmp_bp, target_harness=target_h)  # type: ignore[arg-type]

    reconciled: List[CommandSpec] = []
    for cmd in commands:
        if cmd.id not in BUILTIN_COMMAND_IDS:
            reconciled.append(cmd)
            continue

        builtin = BUILTIN_COMMANDS_BY_ID[cmd.id]
        rendered_desc = render_command_template(
            builtin.description,
            tmp_bp,
            selected_harness,
            effective_commands=eff_cmds_tmp,
            effective_skills=eff_skills_tmp,
        )
        rendered_prompt = render_command_template(
            builtin.prompt,
            tmp_bp,
            selected_harness,
            effective_commands=eff_cmds_tmp,
            effective_skills=eff_skills_tmp,
        )
        if is_command_override_default(
            cmd,
            rendered_description=rendered_desc,
            rendered_prompt=rendered_prompt,
        ):
            continue

        # Also ignore pre-unified legacy HarnessForge boilerplate built-ins when absent from legacy Section 5b
        if (
            not has_unified_sec5b
            and bool(contract.get("is_contract"))
            and cmd.id not in contract_cmd_ids
            and (
                "Perform a 3-step installation health check using file read tools" in (cmd.prompt or "")
                or "Switch to HarnessForge Studio and click `2. Evaluate Project`" in (cmd.prompt or "")
            )
            and not cmd.agent
            and not cmd.assigned_agents
        ):
            continue

        if (cmd.description or "").strip() == rendered_desc.strip():
            cmd.description = ""
        if (cmd.prompt or "").strip() == rendered_prompt.strip():
            cmd.prompt = ""
        reconciled.append(cmd)

    reconciled.extend(disabled_builtins)
    return reconciled


def preview_import_directory(
    directory_path: str,
    harness: ImportHarnessOption = "auto",
    plugin_id: Optional[str] = None,
    blueprint_id: Optional[str] = None,
    name: Optional[str] = None,
    redact_secrets: bool = True,
    link_skill_source_dirs: bool = True,
) -> DirectoryImportPreview:
    """Scan an existing project directory and reverse-compile it into an AgentArchitecture preview."""
    if harness not in ("auto", "antigravity", "claude_code", "opencode", "opencode_v2", "generic"):
        raise ValueError(
            f"Unsupported harness option '{harness}'. Expected one of: auto, antigravity, claude_code, opencode, opencode_v2, generic."
        )

    explicit_bp_id: Optional[str] = None
    if blueprint_id is not None and blueprint_id.strip():
        explicit_bp_id = validate_safe_slug_id(blueprint_id, kind="blueprint")

    root = _resolve_target_directory(directory_path)
    warnings: List[str] = []
    discovered_files: List[str] = []

    available_plugins = _scan_antigravity_plugins(root, warnings)
    detected_harnesses, scores = _detect_harnesses_and_scores(root, available_plugins)
    if not detected_harnesses:
        raise ValueError(
            f"No recognized agent architecture files (Claude Code, Antigravity, OpenCode, or generic AGENTS.md/mcp.json) found in {root}."
        )

    # Peek at root/any plugin topology_config.json when harness == 'auto'
    root_tc_data, _ = _load_topology_config(root, None, [])
    tc_harness_hint = (
        str(root_tc_data.get("harness")).strip()
        if isinstance(root_tc_data, dict) and root_tc_data.get("harness")
        else None
    )
    tc_arch_hint = (
        str(root_tc_data.get("architecture_id")).strip()
        if isinstance(root_tc_data, dict) and root_tc_data.get("architecture_id")
        else None
    )

    if harness == "auto":
        if tc_harness_hint and tc_harness_hint in detected_harnesses:
            selected_harness: ResolvedImportHarness = tc_harness_hint  # type: ignore[assignment]
        else:
            selected_harness = max(
                detected_harnesses,
                key=lambda h: (scores.get(h, 0), _HARNESS_TIE_BREAK.get(h, 0)),
            )
        if len(detected_harnesses) > 1:
            warnings.append(
                f"Multiple harnesses detected ({', '.join(detected_harnesses)}); selected '{selected_harness}'."
            )
    else:
        selected_harness = harness  # type: ignore[assignment]
        if selected_harness not in detected_harnesses:
            if selected_harness == "generic" and any(
                (root / fn).is_file() for fn in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", "mcp.json", ".mcp.json")
            ):
                pass
            elif selected_harness in ("opencode", "opencode_v2") and any(
                h in detected_harnesses for h in ("opencode", "opencode_v2")
            ):
                pass
            else:
                raise ValueError(
                    f"Requested harness '{selected_harness}' artifacts were not found in {root}. "
                    f"Detected harnesses: {', '.join(detected_harnesses)}."
                )

    # Antigravity multi-plugin selection
    selected_plugin_obj: Optional[DetectedPluginInfo] = None
    if selected_harness == "antigravity" and available_plugins:
        cleaned_plugin_id = (plugin_id or "").strip()
        if cleaned_plugin_id:
            for p in available_plugins:
                if p.id == cleaned_plugin_id or p.name == cleaned_plugin_id:
                    selected_plugin_obj = p
                    break
            if selected_plugin_obj is None:
                avail_ids = ", ".join(p.id for p in available_plugins)
                raise ValueError(
                    f"Plugin '{cleaned_plugin_id}' not found under .agents/plugins/. Available plugins: {avail_ids}"
                )
        else:
            gemini_plugin_ref: Optional[str] = None
            if (root / "GEMINI.md").is_file():
                try:
                    gem_txt = read_text_sanitized(root / "GEMINI.md")
                    m_p = re.search(r"\.agents/plugins/([^/`\s]+)/?", gem_txt)
                    if m_p:
                        gemini_plugin_ref = m_p.group(1).strip()
                except Exception:
                    pass
            if gemini_plugin_ref:
                selected_plugin_obj = next(
                    (p for p in available_plugins if p.id == gemini_plugin_ref), None
                )
            if selected_plugin_obj is None and tc_arch_hint:
                selected_plugin_obj = next(
                    (p for p in available_plugins if p.id == tc_arch_hint or p.name == tc_arch_hint), None
                )
            if selected_plugin_obj is None:
                selected_plugin_obj = available_plugins[0]
            if len(available_plugins) > 1:
                others = [p.id for p in available_plugins if p.id != selected_plugin_obj.id]
                warnings.append(
                    f"Multiple Antigravity plugins detected; selected '{selected_plugin_obj.id}'. Other plugins: {', '.join(others)}."
                )

    # Parse harness files
    if selected_harness == "claude_code":
        parsed = _parse_claude_code_directory(root, discovered_files, warnings, link_skill_source_dirs)
    elif selected_harness == "antigravity":
        parsed = _parse_antigravity_directory(
            root, selected_plugin_obj, discovered_files, warnings, link_skill_source_dirs
        )
    elif selected_harness in ("opencode", "opencode_v2"):
        parsed = _parse_opencode_directory(
            root,
            discovered_files,
            warnings,
            link_skill_source_dirs,
            harness_id=selected_harness,
        )
    else:
        parsed = _parse_generic_directory(
            root,
            discovered_files,
            warnings,
            link_skill_source_dirs=link_skill_source_dirs,
        )

    orchestrator: OrchestratorSpec = parsed["orchestrator"]
    subagents: List[SubagentSpec] = parsed["subagents"]
    roles: List[RoleSpec] = parsed["roles"]
    skills: List[SkillSpec] = parsed["skills"]
    commands: List[CommandSpec] = parsed["commands"]
    hooks: List[HookSpec] = parsed["hooks"]
    mcp_specs: Dict[str, MCPServerSpec] = parsed["mcp_specs"]
    contract: Dict[str, Any] = parsed["contract"]
    raw_skill_edges: List[tuple[str, str]] = parsed["skill_edges"]
    skill_edge_conditions: Dict[tuple[str, str], str] = dict(
        parsed.get("skill_edge_conditions") or contract.get("skill_edge_conditions") or {}
    )
    agent_shared_hints: Dict[str, List[str]] = parsed["agent_shared_hints"]
    agent_embedded_hints: Dict[str, List[tuple[str, str]]] = parsed["agent_embedded_hints"]
    has_hooks_or_runtime: bool = parsed["has_hooks_or_runtime"]

    # Resolve embedded vs independent vs memory-store inline MCP servers
    memory_mcp_specs: Dict[str, MCPServerSpec] = {}
    independent_mcps, mcp_warnings = _resolve_mcp_scopes_into_blueprint(
        orchestrator=orchestrator,
        subagents=subagents,
        raw_mcp_specs=mcp_specs,
        contract_mcp_scopes=contract.get("mcp_scopes", {}),
        agent_shared_hints=agent_shared_hints,
        agent_embedded_hints=agent_embedded_hints,
        attach_unassigned_to_orchestrator=bool(parsed.get("attach_unassigned_to_orchestrator", False)),
        out_memory_mcp_specs=memory_mcp_specs,
    )
    warnings.extend(mcp_warnings)

    # Strip synthesized auto-memory skills (`<!-- harnessforge:auto-memory-skill -->`) so re-import stays lossless
    stripped_auto_skill_ids: set[str] = set()
    kept_skills: List[SkillSpec] = []
    for sk in skills:
        if AUTO_MEMORY_SKILL_MARKER in (sk.instructions or ""):
            stripped_auto_skill_ids.add(sk.id)
        else:
            kept_skills.append(sk)
    skills = kept_skills

    # Ensure every skill referenced in skill_edges exists in skills (recover from Section 5 / agent hints if missing)
    skills_by_id = {sk.id: sk for sk in skills}
    for _, sk_slug in raw_skill_edges:
        if sk_slug in stripped_auto_skill_ids:
            continue
        if sk_slug not in skills_by_id:
            sk_meta = contract.get("skills_meta", {}).get(sk_slug, {})
            if sk_meta or not (sk_slug in _BUILTIN_HARNESSFORGE_SKILLS):
                recovered_sk = SkillSpec(
                    id=sk_slug,
                    name=sk_slug.replace("-", " ").replace("_", " ").title(),
                    description=sk_meta.get("description") or f"Imported skill `{sk_slug}`",
                    instructions=sk_meta.get("description") or f"Apply `{sk_slug}` instructions.",
                )
                skills.append(recovered_sk)
                skills_by_id[sk_slug] = recovered_sk

    skill_binding_edges: List[TopologyEdge] = []
    seen_skill_pairs: set[tuple[str, str]] = set()
    for ag_id, sk_slug in raw_skill_edges:
        if sk_slug in stripped_auto_skill_ids:
            continue
        if sk_slug in skills_by_id and (ag_id, sk_slug) not in seen_skill_pairs:
            seen_skill_pairs.add((ag_id, sk_slug))
            skill_binding_edges.append(
                TopologyEdge(
                    id=f"skill_edge_{ag_id}_{sk_slug}",
                    source=ag_id,
                    target=sk_slug,
                    condition=skill_edge_conditions.get((ag_id, sk_slug)) or f"Applies /{sk_slug}",
                    order=len(skill_binding_edges) + 1,
                    required=False,
                    max_loops=1,
                )
            )

    # Lossless topology_config.json discovery + canonical subagent ordering
    tc_data, tc_rel_path = _load_topology_config(root, selected_plugin_obj, warnings)
    order_ref: List[str] = []
    if isinstance(tc_data, dict) and isinstance(tc_data.get("subagents"), dict):
        order_ref = [str(k) for k in tc_data["subagents"].keys()]
    elif contract.get("subagents"):
        order_ref = [str(sa["id"]) for sa in contract["subagents"] if sa.get("id")]
    elif contract.get("agy_define_subagents"):
        order_ref = [str(k) for k in contract["agy_define_subagents"].keys()]
    if order_ref and subagents:
        rank = {sid: idx for idx, sid in enumerate(order_ref)}
        subagents.sort(key=lambda sa: (rank.get(sa.id, len(rank)), sa.id.lower()))

    used_topology_config = False
    imported_memory_stores: List[MemoryStoreSpec] = []
    imported_memory_flows: List[MemoryFlowSpec] = []
    imported_auto_memory_skills = False
    tc_commands: Optional[List[CommandSpec]] = None
    if tc_data is not None and tc_rel_path is not None:
        discovered_files.append(tc_rel_path)
        used_topology_config = True
        (
            topology,
            tc_hooks,
            inferred_reason,
            imported_memory_stores,
            imported_memory_flows,
            imported_auto_memory_skills,
            tc_commands,
        ) = _apply_topology_config_fast_path(
            tc=tc_data,
            tc_rel_path=tc_rel_path,
            orchestrator=orchestrator,
            subagents=subagents,
            skill_edges=skill_binding_edges,
        )
        if tc_commands is not None:
            commands = list(tc_commands)
        if tc_hooks:
            hooks = tc_hooks
        # Strip inline memory MCPs from independent_mcps/agent.mcp_servers even if Section 6b was absent
        inline_mem_ids: set[str] = set()
        for ms in imported_memory_stores:
            if ms.backend == "mcp" and ms.mcp_server is not None:
                inline_mem_ids.add(ms.mcp_server.id)
                inline_mem_ids.add(f"mem__{ms.id}__{ms.mcp_server.id}")
        for ag in (orchestrator, *subagents):
            for pm in ag.private_memory:
                if pm.backend == "mcp" and pm.mcp_server is not None:
                    inline_mem_ids.add(pm.mcp_server.id)
                    inline_mem_ids.add(f"{ag.id}__mem__{pm.id}__{pm.mcp_server.id}")
        shared_6b_ids = {
            cid
            for cid, info in (contract.get("mcp_scopes") or {}).items()
            if info.get("scope") == "shared"
        }
        strip_ids = inline_mem_ids - shared_6b_ids
        if strip_ids:
            independent_mcps = [srv for srv in independent_mcps if srv.id not in strip_ids]
            for ag in (orchestrator, *subagents):
                ag.mcp_servers = [mid for mid in ag.mcp_servers if mid not in strip_ids]
    else:
        contract_topo = contract.get("topology", {})
        contract_edges: List[TopologyEdge] = contract.get("edges", [])
        if contract_topo.get("pattern") and (contract_edges or not subagents):
            c_pattern: TopologyPattern = contract_topo["pattern"]
            c_enf = contract_topo.get("enforcement_mode") or ("dual" if has_hooks_or_runtime else "prompt")
            c_cfg = contract_topo.get("pattern_config") or PatternConfig()
            topology = TopologySpec(
                pattern=c_pattern,
                enforcement_mode=c_enf,
                entry_node=orchestrator.id,
                edges=[*contract_edges, *skill_binding_edges],
                pattern_config=c_cfg,
            )
            inferred_reason = f"Restored from markdown Section 4 topology contract (`{c_pattern}`)."
        else:
            inf_pattern, inf_edges, inf_cfg, inferred_reason = _infer_edges_and_pattern(
                orchestrator=orchestrator,
                subagents=subagents,
                has_hooks_or_runtime=has_hooks_or_runtime,
            )
            topology = TopologySpec(
                pattern=inf_pattern,
                enforcement_mode="dual" if has_hooks_or_runtime else "prompt",
                entry_node=orchestrator.id,
                edges=[*inf_edges, *skill_binding_edges],
                pattern_config=inf_cfg,
            )

        imported_memory_stores = list(parsed.get("memory_stores") or contract.get("memory_stores") or [])
        imported_memory_flows = list(contract.get("memory_flows") or [])
        imported_auto_memory_skills = bool(
            contract.get("auto_generate_memory_skills") or stripped_auto_skill_ids
        )
        agent_by_id = {ag.id: ag for ag in (orchestrator, *subagents)}
        raw_mem_bindings = parsed.get("agent_memory_bindings") or contract.get("agent_memory_bindings") or {}
        for ag_id, b_list in raw_mem_bindings.items():
            target_ag = agent_by_id.get(ag_id)
            if target_ag is None:
                continue
            existing_mids = {b.memory_id for b in target_ag.memory_access}
            for b in b_list:
                if b.memory_id not in existing_mids:
                    target_ag.memory_access.append(b)
                    existing_mids.add(b.memory_id)

        # Reattach inline MemoryStoreSpec.mcp_server specs recovered via Section 6b scope="memory"
        if memory_mcp_specs:
            mem_by_id = {m.id: m for m in imported_memory_stores}
            for cid, info in (contract.get("mcp_scopes") or {}).items():
                if info.get("scope") != "memory" or cid not in memory_mcp_specs:
                    continue
                srv_copy = memory_mcp_specs[cid].model_copy(
                    deep=True, update={"id": str(info.get("raw_id") or cid)}
                )
                owner_mem_id = info.get("owner_memory_id")
                owner_ag_id = info.get("owner_agent_id")
                if owner_ag_id and owner_ag_id in agent_by_id:
                    target_ag = agent_by_id[owner_ag_id]
                    existing_pm = next((pm for pm in target_ag.private_memory if pm.id == owner_mem_id), None)
                    if existing_pm is not None:
                        existing_pm.mcp_server = srv_copy
                        existing_pm.mcp_server_id = srv_copy.id
                    elif owner_mem_id:
                        target_ag.private_memory.append(
                            MemoryStoreSpec(
                                id=owner_mem_id,
                                name=f"{srv_copy.id} Private Memory",
                                description=srv_copy.description or f"Private MCP memory store `{srv_copy.id}`",
                                backend="mcp",
                                kind="semantic",
                                lifetime="persistent",
                                format="markdown",
                                mcp_server_id=srv_copy.id,
                                mcp_server=srv_copy,
                            )
                        )
                elif owner_mem_id and owner_mem_id in mem_by_id:
                    target_store = mem_by_id[owner_mem_id]
                    target_store.mcp_server = srv_copy
                    target_store.mcp_server_id = srv_copy.id

        # Heuristic MCP memory detection (e.g., server-memory, memory-kg, mem0, obsidian, mcpvault)
        def _is_memory_mcp_server(srv: MCPServerSpec) -> bool:
            srv_id_lower = (srv.id or "").lower()
            srv_cmd_lower = (srv.command or "").lower()
            srv_args_lower = " ".join(str(a).lower() for a in (srv.args or []))
            srv_desc_lower = (srv.description or "").lower()
            env_keys_lower = [str(k).lower() for k in (srv.env or {}).keys()]
            combined = f"{srv_id_lower} {srv_cmd_lower} {srv_args_lower} {srv_desc_lower}"
            return (
                "memory" in srv_id_lower
                or "server-memory" in srv_args_lower
                or "mem0" in combined
                or "obsidian" in combined
                or "mcpvault" in combined
                or any(k.startswith("obsidian_") for k in env_keys_lower)
            )

        linked_mcp_ids = {
            mid_val
            for m in imported_memory_stores
            for mid_val in (resolve_memory_mcp_server_id(m),)
            if mid_val
        }
        known_mem_ids = {m.id for m in imported_memory_stores}
        for srv in independent_mcps:
            if srv.id not in linked_mcp_ids and _is_memory_mcp_server(srv):
                base_mid = _slugify_skill_id(f"{srv.id}_memory")
                cand_mid = base_mid
                suffix = 2
                while cand_mid in known_mem_ids:
                    cand_mid = f"{base_mid}_{suffix}"
                    suffix += 1
                known_mem_ids.add(cand_mid)
                linked_mcp_ids.add(srv.id)
                imported_memory_stores.append(
                    MemoryStoreSpec(
                        id=cand_mid,
                        name=f"{srv.id} Memory",
                        description=srv.description or f"MCP-backed memory store via `{srv.id}`",
                        backend="mcp",
                        kind="semantic",
                        lifetime="persistent",
                        format="markdown",
                        mcp_server_id=srv.id,
                    )
                )
                assigned_any = False
                for ag in (orchestrator, *subagents):
                    if srv.id in ag.mcp_servers:
                        ag.memory_access.append(AgentMemoryBinding(memory_id=cand_mid, access="read_write"))
                        assigned_any = True
                if not assigned_any:
                    orchestrator.memory_access.append(AgentMemoryBinding(memory_id=cand_mid, access="read_write"))

        for ag in (orchestrator, *subagents):
            ag_linked_mcps = {
                mid_val
                for pm in ag.private_memory
                for mid_val in (resolve_memory_mcp_server_id(pm),)
                if mid_val
            } | linked_mcp_ids
            ag_known_mem_ids = {pm.id for pm in ag.private_memory} | known_mem_ids
            for srv in ag.embedded_mcp_servers:
                if srv.id not in ag_linked_mcps and _is_memory_mcp_server(srv):
                    base_mid = _slugify_skill_id(f"{srv.id}_memory")
                    cand_mid = base_mid
                    suffix = 2
                    while cand_mid in ag_known_mem_ids:
                        cand_mid = f"{base_mid}_{suffix}"
                        suffix += 1
                    ag_known_mem_ids.add(cand_mid)
                    ag_linked_mcps.add(srv.id)
                    ag.private_memory.append(
                        MemoryStoreSpec(
                            id=cand_mid,
                            name=f"{srv.id} Memory",
                            description=srv.description or f"Private MCP-backed memory store via `{srv.id}`",
                            backend="mcp",
                            kind="semantic",
                            lifetime="persistent",
                            format="markdown",
                            mcp_server_id=srv.id,
                        )
                    )
                    ag.memory_access.append(AgentMemoryBinding(memory_id=cand_mid, access="read_write"))

    # Blueprint metadata
    meta_parsed = parsed.get("metadata", {})
    raw_id_candidate = (
        explicit_bp_id
        or meta_parsed.get("id")
        or (tc_data.get("architecture_id") if isinstance(tc_data, dict) else None)
        or (selected_plugin_obj.id if selected_plugin_obj else None)
        or root.name
    )
    final_bp_id = explicit_bp_id or _slugify_blueprint_id(str(raw_id_candidate))
    final_name = (
        name.strip()
        if name and name.strip()
        else str(
            meta_parsed.get("name")
            or (selected_plugin_obj.name if selected_plugin_obj and selected_plugin_obj.name != selected_plugin_obj.id else None)
            or final_bp_id.replace("-", " ").replace("_", " ").title()
        ).strip()
    )
    final_version = str(meta_parsed.get("version") or (selected_plugin_obj.version if selected_plugin_obj else "1.0.0") or "1.0.0").strip()
    final_desc = str(
        meta_parsed.get("description")
        or parsed.get("fallback_description")
        or f"Imported {selected_harness} architecture from {root.name}"
    ).strip()

    bp = AgentArchitecture(
        metadata=BlueprintMetadata(
            id=final_bp_id,
            name=final_name,
            version=final_version,
            description=final_desc,
            tags=["imported", selected_harness],
            author="HarnessForge Directory Importer",
        ),
        orchestrator=orchestrator,
        subagents=subagents,
        roles=roles,
        skills=skills,
        commands=commands,
        hooks=hooks,
        mcp_servers=independent_mcps,
        memory_stores=imported_memory_stores,
        memory_flows=imported_memory_flows,
        auto_generate_memory_skills=imported_auto_memory_skills,
        topology=topology,
    )

    # Redact literal MCP secrets if requested
    redacted_secrets: List[RedactedSecretEntry] = []
    if redact_secrets:
        redacted_secrets = redact_mcp_server_secrets(bp)
        if redacted_secrets:
            warnings.append(
                f"Redacted {len(redacted_secrets)} literal secret value(s) in MCP env/headers into ${{...}} placeholders."
            )

    bp.normalize_topology_edges()
    if tc_commands is None:
        bp.commands = _reconcile_heuristic_commands(bp, parsed, contract, selected_harness)
    bp.visual_layout = _build_non_overlapping_layout(bp)
    raw_yaml = blueprint_to_yaml(bp)

    existing = get_blueprint(bp.metadata.id)
    already_exists = existing is not None
    existing_path = str(existing[2]) if existing else None

    unique_files = list(dict.fromkeys(discovered_files))
    diagnostics = DirectoryImportDiagnostics(
        source_directory=sanitize_surrogates(str(root).replace("\\", "/")),
        detected_harnesses=list(detected_harnesses),
        selected_harness=selected_harness,
        available_plugins=available_plugins,
        selected_plugin=selected_plugin_obj.id if selected_plugin_obj else None,
        used_topology_config=used_topology_config,
        inferred_pattern_reason=inferred_reason,
        discovered_files=unique_files,
        redacted_secrets=redacted_secrets,
        warnings=warnings,
    )

    return DirectoryImportPreview(
        blueprint=bp,
        raw_yaml=raw_yaml,
        already_exists=already_exists,
        existing_blueprint_path=existing_path,
        diagnostics=diagnostics,
    )


def import_architecture_from_directory(
    directory_path: str,
    harness: ImportHarnessOption = "auto",
    plugin_id: Optional[str] = None,
    blueprint_id: Optional[str] = None,
    name: Optional[str] = None,
    overwrite: bool = False,
    redact_secrets: bool = True,
    link_skill_source_dirs: bool = True,
    save: bool = True,
) -> DirectoryImportResult:
    """Reverse-compile a directory into an AgentArchitecture blueprint and optionally persist to blueprints/*.yaml."""
    preview = preview_import_directory(
        directory_path=directory_path,
        harness=harness,
        plugin_id=plugin_id,
        blueprint_id=blueprint_id,
        name=name,
        redact_secrets=redact_secrets,
        link_skill_source_dirs=link_skill_source_dirs,
    )
    if not save:
        return DirectoryImportResult(
            blueprint=preview.blueprint,
            raw_yaml=preview.raw_yaml,
            file_path="",
            action="preview",
            diagnostics=preview.diagnostics,
        )

    if preview.already_exists and not overwrite:
        raise FileExistsError(
            f"Blueprint '{preview.blueprint.metadata.id}' already exists at {preview.existing_blueprint_path}. "
            "Pass overwrite=True or choose a different blueprint_id."
        )

    saved_bp, saved_yaml, saved_path = save_blueprint(preview.blueprint)
    action: Literal["created", "updated"] = "updated" if preview.already_exists else "created"
    return DirectoryImportResult(
        blueprint=saved_bp,
        raw_yaml=saved_yaml,
        file_path=str(saved_path),
        action=action,
        diagnostics=preview.diagnostics,
    )
