"""Base HarnessAdapter, User-Configurable Per-Harness Model Registry, and Dual-Mode Prompt Routing Contract generator."""

from __future__ import annotations

from abc import ABC, abstractmethod
import base64
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import Field

from app.config import DATA_DIR, ROOT_DIR, ensure_directories, settings
from app.schemas.blueprint import (
    AgentArchitecture,
    CANONICAL_TOPOLOGY_PATTERNS,
    CompilationResult,
    CompiledFile,
    HarnessType,
    MAX_SKILL_BUNDLE_BYTES,
    MAX_SKILL_FILE_BYTES,
    MAX_SKILL_FILES,
    MCPServerSpec,
    OrchestratorSpec,
    ResolvedMemoryBinding,
    RoleSpec,
    SkillFileSpec,
    SkillSpec,
    SubagentSpec,
    TopologyEdge,
    _IGNORED_SKILL_PATH_PARTS,
    _validate_safe_skill_relative_path,
    canonical_model_harness,
    effective_memory_bindings_for_agent,
    is_opencode_harness,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
)
from app.utils.unicode import (
    SanitizedBaseModel,
    json_dumps_sanitized,
    json_loads_sanitized,
    read_text_sanitized,
    sanitize_surrogates,
    sanitize_unicode_data,
    yaml_safe_load_sanitized,
)

HARNESS_MODELS_PATH = DATA_DIR / "harness_models.json"


def upsert_compiled_file(files: List[CompiledFile], new_file: CompiledFile) -> None:
    """Insert or replace a CompiledFile by relative_path so explicit commands cleanly override skill mirrors."""
    for idx, existing in enumerate(files):
        if existing.relative_path == new_file.relative_path:
            files[idx] = new_file
            return
    files.append(new_file)

DEFAULT_MODEL_TIER_MAP: Dict[HarnessType, Dict[str, str]] = {
    "claude_code": {
        "default": "claude-sonnet-4-20250514",
        "reasoning": "claude-opus-4-20250514",
        "coding": "claude-sonnet-4-20250514",
        "fast": "claude-3-5-haiku-latest",
    },
    "antigravity": {
        "default": "gemini-4-argon-medium",
        "reasoning": "gemini-4-neon-high",
        "coding": "gemini-4-argon-high",
        "fast": "gemini-3.8-flash-medium",
    },
    "opencode": {
        "default": "opencode/big-pickle",
        "reasoning": "opencode/nemotron-3.5-super-vl-free",
        "coding": "opencode/big-pickle",
        "fast": "opencode/deepseek-v4.1-flash-free",
    },
}

DEFAULT_NATIVE_MODELS: Dict[HarnessType, List[Dict[str, str]]] = {
    "claude_code": [
        {"id": "claude-sonnet-4-20250514", "label": "Claude Sonnet 4 (Balanced Coding & Orchestration)", "tier": "coding"},
        {"id": "claude-opus-4-20250514", "label": "Claude Opus 4 (Deep Architecture & Reasoning)", "tier": "reasoning"},
        {"id": "claude-3-7-sonnet-latest", "label": "Claude 3.7 Sonnet (Extended Thinking)", "tier": "coding"},
        {"id": "claude-3-5-haiku-latest", "label": "Claude 3.5 Haiku (Low-Latency QA & Verifier)", "tier": "fast"},
    ],
    "antigravity": [
        {"id": "gemini-4-argon-medium", "label": "Gemini 4 Argon (Medium) — Default Balanced", "tier": "default"},
        {"id": "gemini-4-argon-high", "label": "Gemini 4 Argon (High) — High-Precision Coding", "tier": "coding"},
        {"id": "gemini-4-argon-low", "label": "Gemini 4 Argon (Low) — Fast Execution", "tier": "fast"},
        {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High) — Deep Reasoning & Planning", "tier": "reasoning"},
        {"id": "gemini-4-neon-xhigh", "label": "Gemini 4 Neon (XHigh) — Max Reasoning Effort", "tier": "reasoning"},
        {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)", "tier": "coding"},
        {"id": "gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen (High)", "tier": "reasoning"},
        {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)", "tier": "coding"},
        {"id": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon) — Multi-Agent Coordinator", "tier": "default"},
        {"id": "gemini-pro-orchestrator-g1-pro", "label": "Orchestrator (Argon) — Multi-Agent Coordinator", "tier": "default"},
        {"id": "gemini-3.8-flash-high", "label": "Gemini 3.8 Flash (High) — Fast QA Verifier", "tier": "fast"},
        {"id": "gemini-3.8-flash-medium", "label": "Gemini 3.8 Flash (Medium) — Low-Cost Critic", "tier": "fast"},
        {"id": "gemini-3.8-flash-low", "label": "Gemini 3.8 Flash (Low)", "tier": "fast"},
        {"id": "claude-opus-5-5-high", "label": "Claude Opus 5.5 (High)", "tier": "reasoning"},
        {"id": "claude-opus-5-5-medium", "label": "Claude Opus 5.5 (Medium)", "tier": "reasoning"},
        {"id": "claude-sonnet-5-5-high", "label": "Claude Sonnet 5.5 (High)", "tier": "coding"},
        {"id": "claude-sonnet-5-5-medium", "label": "Claude Sonnet 5.5 (Medium)", "tier": "coding"},
        {"id": "gpt-oss-120b-medium", "label": "GPT-OSS 120B (Medium)", "tier": "coding"},
        {"id": "inherit", "label": "inherit (Use Parent Session Model)", "tier": "default"},
        {"id": "pro", "label": "pro (Antigravity Pro Subagent Tier)", "tier": "reasoning"},
        {"id": "flash", "label": "flash (Antigravity Flash Subagent Tier)", "tier": "fast"},
    ],
    "opencode": [
        {"id": "opencode/big-pickle", "label": "opencode/big-pickle (Primary Coding & Synthesis)", "tier": "coding"},
        {"id": "opencode/nemotron-3.5-super-vl-free", "label": "opencode/nemotron-3.5-super-vl-free (Deep Reasoning)", "tier": "reasoning"},
        {"id": "opencode/deepseek-v4.1-flash-free", "label": "opencode/deepseek-v4.1-flash-free (Fast QA & Verifier)", "tier": "fast"},
        {"id": "opencode/mimo-v2.6-flash-free", "label": "opencode/mimo-v2.6-flash-free (Fast Flash)", "tier": "fast"},
        {"id": "opencode/nemotron-3.5-lightning-free", "label": "opencode/nemotron-3.5-lightning-free (Low Latency)", "tier": "fast"},
        {"id": "opencode/beam-free", "label": "opencode/beam-free", "tier": "coding"},
        {"id": "opencode/flint-40b-free", "label": "opencode/flint-40b-free", "tier": "coding"},
        {"id": "opencode/hy4-flash-free", "label": "opencode/hy4-flash-free", "tier": "fast"},
        {"id": "opencode/iceman-free", "label": "opencode/iceman-free", "tier": "coding"},
        {"id": "opencode/longcat-2.5-free", "label": "opencode/longcat-2.5-free", "tier": "coding"},
        {"id": "opencode/tidepool-alpha-free", "label": "opencode/tidepool-alpha-free", "tier": "reasoning"},
    ],
}

MODEL_BEST_PRACTICES: Dict[str, str] = {
    "orchestrator": (
        "Best Practice (Orchestrator): Use a balanced instruction-following model (`default` / `Orchestrator` / `Sonnet` / `Argon Medium`). "
        "The root coordinator should focus on clean routing and delegation rather than burning heavy reasoning tokens."
    ),
    "reasoning": (
        "Best Practice (`reasoning` tier — Planners, BA Discovery & Security Auditors): Assign your highest-reasoning model "
        "(`Opus` / `Gemini 4 Neon High` / `Nemotron 3.5 Super`) to read-only discovery nodes that analyze complex requirements and edge cases."
    ),
    "coding": (
        "Best Practice (`coding` tier — Coders, Workflow Architects & Story Authors): Assign a high-throughput generation model "
        "(`Sonnet` / `Gemini 4 Argon High` / `opencode/big-pickle`) to nodes that author large code files or detailed specifications."
    ),
    "fast": (
        "Best Practice (`fast` tier — QA Verifiers & Gatekeepers): Assign a fast, low-cost model (`Haiku` / `Gemini 3.8 Flash` / `DeepSeek Flash`) "
        "to critic nodes that execute pytest and verify checklists—reducing multi-loop retry latency and cost by up to 65%."
    ),
}


def get_harness_models_config() -> Dict[str, Any]:
    """Load user-configurable per-harness model tier mappings, native model catalogs, and enterprise OpenAI-compatible providers."""
    ensure_directories()
    if HARNESS_MODELS_PATH.exists():
        try:
            data = json_loads_sanitized(read_text_sanitized(HARNESS_MODELS_PATH))
            if "tier_map" in data and "native_models" in data:
                data.setdefault("custom_providers", [])
                data["best_practices"] = MODEL_BEST_PRACTICES
                return data
        except Exception:
            pass
    default_payload = {
        "tier_map": DEFAULT_MODEL_TIER_MAP,
        "native_models": DEFAULT_NATIVE_MODELS,
        "custom_providers": [],
        "best_practices": MODEL_BEST_PRACTICES,
    }
    HARNESS_MODELS_PATH.write_text(json_dumps_sanitized(default_payload, indent=2), encoding="utf-8")
    return default_payload


def save_harness_models_config(
    tier_map: Dict[str, Dict[str, str]],
    native_models: Dict[str, List[Dict[str, str]]],
    custom_providers: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Persist custom per-harness model tier mappings, model lists, and enterprise OpenAI-compatible providers."""
    ensure_directories()
    if custom_providers is None:
        existing = get_harness_models_config()
        custom_providers = existing.get("custom_providers", [])

    # Ensure every model listed in an enterprise provider is registered in native_models["opencode"]
    oc_list = list(native_models.get("opencode", []))
    existing_oc_ids = {m["id"] for m in oc_list}
    for prov in custom_providers:
        pid = str(prov.get("id", "")).strip()
        pname = str(prov.get("name") or pid).strip()
        if not pid:
            continue
        for raw_m in prov.get("models", []):
            m_id = str(raw_m.get("id") if isinstance(raw_m, dict) else raw_m).strip()
            m_name = str(raw_m.get("name") if isinstance(raw_m, dict) else m_id).strip() or m_id
            if not m_id:
                continue
            full_id = m_id if m_id.startswith(f"{pid}/") else f"{pid}/{m_id}"
            if full_id not in existing_oc_ids:
                oc_list.append(
                    {
                        "id": full_id,
                        "label": f"{pname}: {m_name} ({full_id})",
                        "tier": str(raw_m.get("tier", "coding")) if isinstance(raw_m, dict) else "coding",
                    }
                )
                existing_oc_ids.add(full_id)
    native_models["opencode"] = oc_list

    payload = sanitize_unicode_data(
        {
            "tier_map": tier_map,
            "native_models": native_models,
            "custom_providers": custom_providers,
            "best_practices": MODEL_BEST_PRACTICES,
        }
    )
    HARNESS_MODELS_PATH.write_text(json_dumps_sanitized(payload, indent=2), encoding="utf-8")
    return payload


def sync_models_from_installed_clis() -> Dict[str, Any]:
    """Query `agy models` and `opencode models` on the host machine to auto-discover available models."""
    cfg = get_harness_models_config()
    native = cfg["native_models"]

    # 1. Discover from `agy models`
    agy_bin = shutil.which(settings.antigravity_binary)
    if agy_bin:
        try:
            proc = subprocess.run(
                [agy_bin, "models"],
                capture_output=True,
                text=True,
                timeout=8,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            if proc.returncode == 0:
                existing_ids = {m["id"] for m in native.get("antigravity", [])}
                for line in sanitize_surrogates(proc.stdout or "").splitlines():
                    line = line.strip()
                    if not line or line.startswith("Fetching"):
                        continue
                    parts = line.split("\t")
                    m_id = parts[0].strip()
                    m_label = f"{parts[1].strip()} ({m_id})" if len(parts) > 1 else m_id
                    if m_id and m_id not in existing_ids:
                        tier_guess = "fast" if "flash" in m_id or "low" in m_id else ("reasoning" if "neon" in m_id or "opus" in m_id else "coding")
                        native.setdefault("antigravity", []).append({"id": m_id, "label": m_label, "tier": tier_guess})
                        existing_ids.add(m_id)
        except Exception:
            pass

    # 2. Discover from `opencode models`
    oc_bin = shutil.which(settings.opencode_binary)
    if oc_bin:
        try:
            proc = subprocess.run(
                [oc_bin, "models"],
                capture_output=True,
                text=True,
                timeout=8,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            if proc.returncode == 0:
                existing_ids = {m["id"] for m in native.get("opencode", [])}
                for line in sanitize_surrogates(proc.stdout or "").splitlines():
                    m_id = line.strip()
                    if m_id and "/" in m_id and m_id not in existing_ids:
                        tier_guess = "fast" if "flash" in m_id or "lightning" in m_id else "coding"
                        native.setdefault("opencode", []).append({"id": m_id, "label": m_id, "tier": tier_guess})
                        existing_ids.add(m_id)
        except Exception:
            pass

    return save_harness_models_config(cfg["tier_map"], native)


_IGNORED_SKILL_DIRS = _IGNORED_SKILL_PATH_PARTS
_SKILL_REF_RE = re.compile(
    r"`(?:\./)?((?:references|scripts|assets|resources)/[^`\s]+)`"
    r"|\]\(\s*(?:\./)?((?:references|scripts|assets|resources)/[^)\s#?]+)"
)


def _count_skill_file_category(rel_path: str, counts: Dict[str, int]) -> None:
    parts = PurePosixPath(rel_path).parts
    top = parts[0].lower() if len(parts) > 1 else "other"
    if top in counts:
        counts[top] += 1
    else:
        counts["other"] += 1


def read_skill_file_spec(fpath: Path, rel_posix: str) -> tuple[Optional[SkillFileSpec], Optional[str]]:
    """Read a supporting skill file as UTF-8 or base64 SkillFileSpec, enforcing path safety and size limits."""
    raw_clean = sanitize_surrogates(rel_posix or "").strip().replace("\\", "/")
    while raw_clean.startswith("./"):
        raw_clean = raw_clean[2:]
    if not raw_clean:
        return None, None
    raw_parts = raw_clean.split("/")
    if any(p in _IGNORED_SKILL_DIRS for p in raw_parts) or raw_clean.lower() == "skill.md":
        return None, None

    try:
        normalized = _validate_safe_skill_relative_path(raw_clean)
    except ValueError as exc:
        return None, f"Skipped '{raw_clean}': {exc}"

    try:
        raw_bytes = fpath.read_bytes()
    except OSError as exc:
        return None, f"Skipped '{normalized}': {exc}"

    if len(raw_bytes) > MAX_SKILL_FILE_BYTES:
        return None, f"Skipped '{normalized}' ({len(raw_bytes)} bytes exceeds 1 MB limit)"

    if b"\x00" not in raw_bytes:
        try:
            decoded = raw_bytes.decode("utf-8")
            encoding: Literal["utf-8", "base64"] = "utf-8"
            content = sanitize_surrogates(decoded)
        except UnicodeDecodeError:
            encoding = "base64"
            content = base64.b64encode(raw_bytes).decode("ascii")
    else:
        encoding = "base64"
        content = base64.b64encode(raw_bytes).decode("ascii")

    norm_parts = PurePosixPath(normalized).parts
    is_exec = norm_parts[0].lower() == "scripts" or fpath.suffix.lower() in (".sh", ".py", ".ps1")
    spec = SkillFileSpec(
        path=normalized,
        content=content,
        encoding=encoding,
        executable=True if is_exec else None,
    )
    return spec, None


def parse_uploaded_skill_bundle(
    raw_files: List[Dict[str, Any]],
    fallback_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse browser/uploaded multi-file skill entries (stripping shared root prefix) into SkillSpec + bundle metadata."""
    normalized_entries: List[tuple[str, str, Optional[str], Optional[bool]]] = []
    skipped_files: List[str] = []

    for item in raw_files or []:
        if not isinstance(item, dict):
            continue
        raw_p = str(item.get("path") or "").strip().replace("\\", "/")
        while raw_p.startswith("./"):
            raw_p = raw_p[2:]
        if not raw_p:
            continue
        raw_c = "" if item.get("content") is None else str(item.get("content"))
        raw_enc = str(item.get("encoding")).strip().lower() if item.get("encoding") else None
        raw_exec = item.get("executable") if isinstance(item.get("executable"), bool) else None
        normalized_entries.append((raw_p, raw_c, raw_enc, raw_exec))

    # Detect and strip a single shared wrapper root directory (e.g. "react-expert/SKILL.md")
    first_segments = {p.split("/")[0] for p, _, _, _ in normalized_entries if "/" in p}
    shared_root: Optional[str] = None
    if normalized_entries and all("/" in p for p, _, _, _ in normalized_entries) and len(first_segments) == 1:
        cand_root = next(iter(first_segments))
        has_root_skill_md = any(p.lower() == f"{cand_root.lower()}/skill.md" for p, _, _, _ in normalized_entries)
        if cand_root not in _IGNORED_SKILL_DIRS and (
            has_root_skill_md or cand_root.lower() not in {"references", "scripts", "assets", "resources"}
        ):
            shared_root = cand_root
            normalized_entries = [
                (p[len(cand_root) + 1 :], c, enc, ex)
                for p, c, enc, ex in normalized_entries
            ]

    has_skill_md = False
    meta: Dict[str, Any] = {}
    body = ""
    supporting_candidates: List[tuple[str, str, Optional[str], Optional[bool]]] = []

    for rel_p, raw_c, raw_enc, raw_exec in normalized_entries:
        parts = rel_p.split("/")
        if any(seg in _IGNORED_SKILL_DIRS for seg in parts):
            continue
        if rel_p.lower() == "skill.md":
            has_skill_md = True
            if raw_enc == "base64":
                try:
                    raw_md = base64.b64decode(raw_c, validate=True).decode("utf-8", errors="replace")
                except Exception:
                    raw_md = raw_c
            else:
                raw_md = raw_c
            meta, body = _parse_skill_frontmatter(raw_md)
        else:
            supporting_candidates.append((rel_p, raw_c, raw_enc, raw_exec))

    counts = {"references": 0, "scripts": 0, "assets": 0, "resources": 0, "other": 0}
    bundle_specs: List[SkillFileSpec] = []
    discovered_files: List[str] = ["SKILL.md"] if has_skill_md else []
    seen_lower: set[str] = set()
    total_bytes = 0

    for rel_p, raw_c, raw_enc, raw_exec in sorted(supporting_candidates, key=lambda x: x[0].lower()):
        try:
            clean_p = _validate_safe_skill_relative_path(rel_p)
        except ValueError as exc:
            skipped_files.append(f"Skipped '{rel_p}': {exc}")
            continue

        if clean_p.lower() in seen_lower:
            skipped_files.append(f"Skipped duplicate '{clean_p}'")
            continue

        enc: Literal["utf-8", "base64"] = "base64" if raw_enc == "base64" else "utf-8"
        content_val = raw_c if enc == "base64" else sanitize_surrogates(raw_c)
        parts = PurePosixPath(clean_p).parts
        is_exec = (
            raw_exec
            if raw_exec is not None
            else (True if (parts[0].lower() == "scripts" or PurePosixPath(clean_p).suffix.lower() in (".sh", ".py", ".ps1")) else None)
        )
        try:
            spec = SkillFileSpec(path=clean_p, content=content_val, encoding=enc, executable=is_exec)
        except Exception as exc:
            skipped_files.append(f"Skipped '{clean_p}': {exc}")
            continue

        if len(bundle_specs) >= MAX_SKILL_FILES:
            skipped_files.append(f"Skipped '{clean_p}' (exceeds {MAX_SKILL_FILES} file limit)")
            continue
        f_bytes = spec.decoded_byte_size()
        if total_bytes + f_bytes > MAX_SKILL_BUNDLE_BYTES:
            skipped_files.append(f"Skipped '{clean_p}' (would exceed 5 MB bundle limit)")
            continue

        seen_lower.add(clean_p.lower())
        total_bytes += f_bytes
        bundle_specs.append(spec)
        discovered_files.append(clean_p)
        _count_skill_file_category(clean_p, counts)

    root_label = shared_root or (fallback_name or "").strip() or "uploaded-skill"
    skill_slug = _sanitize_skill_slug(str(meta.get("name") or root_label))
    raw_title = str(meta.get("title") or meta.get("name") or root_label).strip()
    skill_title = sanitize_surrogates(raw_title).replace("-", " ").title() if raw_title else skill_slug.replace("-", " ").title()
    skill_desc = sanitize_surrogates(str(meta.get("description") or f"Skill bundle loaded from {root_label}")).strip()
    full_instructions = sanitize_surrogates(body).strip()

    return {
        "has_skill_md": has_skill_md,
        "id": skill_slug,
        "name": skill_title,
        "description": skill_desc,
        "instructions": full_instructions,
        "instructions_preview": full_instructions[:6000],
        "files": discovered_files,
        "bundle_files": [bf.model_dump(mode="json") for bf in bundle_specs],
        "skipped_files": skipped_files,
        "counts": counts,
    }


def _parse_skill_frontmatter(raw_md: str) -> tuple[Dict[str, Any], str]:
    """Extract YAML frontmatter (if present) and markdown body from a SKILL.md file."""
    clean_md = sanitize_surrogates(raw_md)
    m = re.match(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n?([\s\S]*)$", clean_md)
    if not m:
        return {}, clean_md
    try:
        meta = yaml_safe_load_sanitized(m.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    return meta, sanitize_surrogates(m.group(2))


def resolve_skill_source_dir(source_dir: str) -> Optional[Path]:
    raw = (source_dir or "").strip()
    if not raw:
        return None
    cand = Path(raw)
    resolved = cand.resolve() if cand.is_absolute() else (ROOT_DIR / cand).resolve()
    return resolved if resolved.exists() and resolved.is_dir() else None


def inspect_skill_directory(source_dir: str, include_contents: bool = True) -> Dict[str, Any]:
    """Inspect a local skill folder containing SKILL.md + references/, scripts/, assets/, resources/."""
    resolved = resolve_skill_source_dir(source_dir)
    if not resolved:
        raise ValueError(f"Skill folder '{source_dir}' does not exist or is not a directory")

    skill_md_path = resolved / "SKILL.md"
    meta: Dict[str, Any] = {}
    body = ""
    if skill_md_path.exists():
        meta, body = _parse_skill_frontmatter(read_text_sanitized(skill_md_path))

    discovered_files: List[str] = []
    bundle_specs: List[SkillFileSpec] = []
    skipped_files: List[str] = []
    total_bytes = 0
    counts = {"references": 0, "scripts": 0, "assets": 0, "resources": 0, "other": 0}
    for fpath in sorted(resolved.rglob("*")):
        if not fpath.is_file():
            continue
        rel_parts = fpath.relative_to(resolved).parts
        if any(p in _IGNORED_SKILL_DIRS for p in rel_parts):
            continue
        rel_posix = sanitize_surrogates("/".join(rel_parts))
        if rel_posix.lower() == "skill.md":
            discovered_files.append(rel_posix)
            continue

        spec, skip_reason = read_skill_file_spec(fpath, rel_posix)
        if spec is None:
            if skip_reason:
                skipped_files.append(skip_reason)
            continue
        if len(bundle_specs) >= MAX_SKILL_FILES:
            skipped_files.append(f"Skipped '{spec.path}' (exceeds {MAX_SKILL_FILES} file limit)")
            continue
        f_bytes = spec.decoded_byte_size()
        if total_bytes + f_bytes > MAX_SKILL_BUNDLE_BYTES:
            skipped_files.append(f"Skipped '{spec.path}' (would exceed 5 MB bundle limit)")
            continue

        total_bytes += f_bytes
        discovered_files.append(spec.path)
        _count_skill_file_category(spec.path, counts)
        bundle_specs.append(spec)

    skill_slug = sanitize_surrogates(str(meta.get("name") or resolved.name)).strip().lower().replace(" ", "-")
    skill_title = sanitize_surrogates(str(meta.get("title") or meta.get("name") or resolved.name)).replace("-", " ").title()
    skill_desc = sanitize_surrogates(str(meta.get("description") or f"Folder-backed skill loaded from {resolved.name}")).strip()
    full_instructions = sanitize_surrogates(body).strip()

    return {
        "source_dir": sanitize_surrogates(str(resolved).replace("\\", "/")),
        "has_skill_md": skill_md_path.exists(),
        "id": skill_slug,
        "name": skill_title,
        "description": skill_desc,
        "instructions": full_instructions,
        "instructions_preview": full_instructions[:6000],
        "files": discovered_files,
        "bundle_files": [bf.model_dump(mode="json") for bf in bundle_specs] if include_contents else [],
        "skipped_files": skipped_files,
        "counts": counts,
    }


def _sanitize_skill_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-")
    return slug or "custom-skill"


def resolve_effective_skill_slug(sk: SkillSpec) -> str:
    """Resolve the canonical directory/command slug for a skill.

    If `source_dir` is set and `sk.id` is still a generic placeholder (e.g. `ba-template-2` or
    `custom-skill-1`), automatically adopt the skill's real `name:` from `SKILL.md` frontmatter
    (or the folder name) so deployed directories and `SKILL.md` never drift out of sync.
    """
    current_slug = _sanitize_skill_slug(sk.id)
    is_placeholder = bool(re.match(r"^(ba-template|custom-skill|skill)[-_]?\d*$", current_slug))
    resolved = resolve_skill_source_dir(sk.source_dir or "")
    if resolved and is_placeholder:
        skill_md_path = resolved / "SKILL.md"
        if skill_md_path.exists():
            meta, _ = _parse_skill_frontmatter(read_text_sanitized(skill_md_path))
            fm_name = str(meta.get("name") or "").strip()
            if fm_name:
                return _sanitize_skill_slug(fm_name)
        return _sanitize_skill_slug(resolved.name)
    return current_slug


_GENERIC_SKILL_DESCRIPTION_EXACT = {"reusable domain skill, workflow, or document template for subagents"}
_GENERIC_SKILL_DESCRIPTION_PREFIXES = ("use when <",)
_GENERIC_SKILL_CONDITION_RE = re.compile(r"^(?:always|step\s+\d+\s+handoff)$", re.IGNORECASE)


def is_generic_skill_description(description: Optional[str]) -> bool:
    """Return True when a skill description is empty or still uses generic placeholder boilerplate."""
    norm = normalize_single_line(description or "").strip().lower()
    if not norm:
        return True
    if norm in _GENERIC_SKILL_DESCRIPTION_EXACT:
        return True
    return any(norm.startswith(prefix) for prefix in _GENERIC_SKILL_DESCRIPTION_PREFIXES)


def is_custom_skill_edge_condition(condition: Optional[str], skill_slug: str) -> bool:
    """Return True when a skill-binding edge carries a meaningful non-default trigger condition."""
    cleaned = normalize_single_line(condition or "").strip()
    if not cleaned:
        return False
    if _GENERIC_SKILL_CONDITION_RE.match(cleaned):
        return False
    slug_clean = (skill_slug or "").strip().lstrip("/").lower()
    low = cleaned.lower()
    if low in {f"applies /{slug_clean}", f"applies {slug_clean}"}:
        return False
    return True


def find_missing_skill_references(bundle_files: List[CompiledFile], body: str) -> List[str]:
    """Scan backtick and Markdown link `references|scripts|assets|resources/...` paths in skill instructions and return any missing from `bundle_files`."""
    referenced: List[str] = []
    seen_refs: set[str] = set()
    for match in _SKILL_REF_RE.findall(body or ""):
        raw_match = match[0] or match[1]
        cleaned = raw_match.lstrip("./")
        if cleaned and cleaned not in seen_refs:
            seen_refs.add(cleaned)
            referenced.append(cleaned)
    if not referenced:
        return []

    emitted_paths = [f.relative_path.replace("\\", "/") for f in bundle_files]
    missing: List[str] = []
    for ref_path in referenced:
        if not any(p == ref_path or p.endswith(f"/{ref_path}") for p in emitted_paths):
            missing.append(ref_path)
    return missing


def find_skill_filename_warnings(bundle_files: List[CompiledFile]) -> List[str]:
    """Return non-blocking hygiene warnings for bundled skill filenames containing spaces."""
    warnings: List[str] = []
    for cf in bundle_files:
        norm_path = cf.relative_path.replace("\\", "/")
        fname = PurePosixPath(norm_path).name
        if fname.lower() == "skill.md":
            continue
        if " " in fname:
            warnings.append(
                f"Hygiene note: bundled skill file `{norm_path}` contains spaces in its filename; consider kebab-case or snake_case."
            )
    return warnings


def load_skill_bundle_files(sk: SkillSpec, target_skill_root: str) -> tuple[List[CompiledFile], str]:
    """Compile a SkillSpec into CompiledFiles, layering optional `source_dir` with portable embedded `sk.files`."""
    root = target_skill_root.rstrip("/")
    slug = resolve_effective_skill_slug(sk)
    resolved = resolve_skill_source_dir(sk.source_dir or "")

    supporting_by_lower: Dict[str, CompiledFile] = {}
    disk_skill_raw: Optional[str] = None
    disk_body = ""

    if resolved:
        for fpath in sorted(resolved.rglob("*")):
            if not fpath.is_file():
                continue
            rel_parts = fpath.relative_to(resolved).parts
            if any(p in _IGNORED_SKILL_DIRS for p in rel_parts):
                continue
            rel_posix = sanitize_surrogates("/".join(rel_parts))
            if rel_posix.lower() == "skill.md":
                try:
                    disk_skill_raw = read_text_sanitized(fpath)
                    _, disk_body = _parse_skill_frontmatter(disk_skill_raw)
                except Exception:
                    disk_skill_raw = None
                    disk_body = ""
                continue

            spec, _skip = read_skill_file_spec(fpath, rel_posix)
            if spec is None:
                continue
            supporting_by_lower[spec.path.lower()] = CompiledFile(
                relative_path=f"{root}/{spec.path}",
                content=spec.content,
                encoding=spec.encoding,
                description=f"Bundled skill file `{spec.path}` for skill `{slug}`",
                executable=bool(spec.executable),
            )

    for sf in sk.files:
        parts = PurePosixPath(sf.path).parts
        is_exec = (
            bool(sf.executable)
            if sf.executable is not None
            else (parts[0].lower() == "scripts" or PurePosixPath(sf.path).suffix.lower() in (".sh", ".py", ".ps1"))
        )
        supporting_by_lower[sf.path.lower()] = CompiledFile(
            relative_path=f"{root}/{sf.path}",
            content=sf.content,
            encoding=sf.encoding,
            description=f"Bundled skill file `{sf.path}` for skill `{slug}`",
            executable=is_exec,
        )

    instr_clean = sanitize_surrogates(sk.instructions or "").strip()
    preserve_disk_skill = (
        resolved is not None
        and not sk.files
        and disk_skill_raw is not None
        and (not instr_clean or instr_clean == disk_body.strip())
    )

    if preserve_disk_skill and disk_skill_raw is not None:
        skill_md_file = CompiledFile(
            relative_path=f"{root}/SKILL.md",
            content=disk_skill_raw,
            description=f"Bundled skill file `SKILL.md` for skill `{slug}`",
        )
        effective_body = disk_body if disk_body.strip() else instr_clean
    else:
        effective_source = instr_clean or disk_body.strip()
        if effective_source.startswith("---") and re.match(
            r"^---\s*\r?\n[\s\S]*?\r?\n---\s*(?:\r?\n|$)",
            effective_source,
        ):
            skill_md_content = f"{effective_source}\n"
            _, fm_body = _parse_skill_frontmatter(effective_source)
            effective_body = fm_body.strip() or effective_source
        else:
            body_section = (
                effective_source
                if re.match(r"^#\s+", effective_source)
                else f"# {sk.name}\n\n{effective_source}".rstrip()
            )
            skill_md_content = (
                "---\n"
                f"name: {slug}\n"
                f"description: {json_dumps_sanitized(sk.description)}\n"
                "---\n\n"
                f"{body_section}\n"
            )
            effective_body = effective_source

        skill_md_file = CompiledFile(
            relative_path=f"{root}/SKILL.md",
            content=skill_md_content,
            description=f"Skill definition `SKILL.md` for `{slug}`",
        )

    compiled: List[CompiledFile] = [
        skill_md_file,
        *sorted(supporting_by_lower.values(), key=lambda cf: cf.relative_path.lower()),
    ]
    return compiled, effective_body


_MCP_WORKSPACE_PLACEHOLDER_RE = re.compile(
    r"\$\{WORKSPACE\}|\$\{workspaceFolder\}|\$\{PROJECT_DIR\}|\$WORKSPACE(?![A-Za-z0-9_])"
)


def resolve_mcp_placeholder(value: str, workspace_dir: Optional[str] = None) -> str:
    """Resolve dynamic workspace path placeholders (${WORKSPACE}, ${workspaceFolder}, ${PROJECT_DIR}, $WORKSPACE).

    Always normalizes resolved workspace paths to forward slashes (e.g. D:/MyProject) for cross-platform JSON & Node/npx safety.
    When `workspace_dir` is None (e.g. Studio live preview), placeholders and literal paths are preserved verbatim.
    """
    if not workspace_dir:
        return value
    resolved_posix = str(Path(workspace_dir).resolve()).replace("\\", "/")
    return _MCP_WORKSPACE_PLACEHOLDER_RE.sub(lambda _m: resolved_posix, value)


def resolve_mcp_command(command: Optional[str], workspace_dir: Optional[str] = None) -> str:
    """Resolve optional MCP command executable, defaulting blank values to 'npx' and expanding workspace placeholders."""
    cleaned = (command or "").strip() or "npx"
    return resolve_mcp_placeholder(cleaned, workspace_dir)


def resolve_mcp_env(env: Optional[Dict[str, str]], workspace_dir: Optional[str] = None) -> Dict[str, str]:
    """Resolve workspace placeholders in MCP environment variable values while preserving other vars verbatim."""
    if not env:
        return {}
    return {k: resolve_mcp_placeholder(v, workspace_dir) for k, v in env.items()}


def resolve_mcp_args(args: List[str], workspace_dir: Optional[str] = None) -> List[str]:
    """Resolve dynamic workspace path placeholders (${WORKSPACE}, ${workspaceFolder}, ${PROJECT_DIR}) in MCP args.

    Always normalizes resolved paths to forward slashes (e.g. D:/MyProject) for cross-platform JSON & Node/npx safety.
    When `workspace_dir` is None (e.g. Studio live preview), placeholders are preserved verbatim.
    """
    return [resolve_mcp_placeholder(raw_arg, workspace_dir) for raw_arg in args]


def resolve_mcp_cwd(cwd: Optional[str], workspace_dir: Optional[str] = None) -> Optional[str]:
    """Resolve optional MCP working directory, preserving literal paths verbatim and returning None when blank."""
    if cwd is None:
        return None
    stripped = cwd.strip()
    if not stripped:
        return None
    return resolve_mcp_placeholder(stripped, workspace_dir)


def build_standard_mcp_servers_map(
    servers: List[MCPServerSpec],
    workspace_dir: Optional[str] = None,
    include_remote_type: bool = True,
) -> Dict[str, Any]:
    """Build standard mcpServers map for Claude Code (.mcp.json) and Antigravity (mcp_config.json)."""
    mcp_servers_map: Dict[str, Any] = {}
    for srv in servers:
        if srv.transport in ("sse", "http") and srv.url:
            entry: Dict[str, Any] = {}
            if include_remote_type:
                entry["type"] = srv.transport
            entry["url"] = resolve_mcp_placeholder(srv.url, workspace_dir)
            if srv.headers:
                entry["headers"] = {
                    k: resolve_mcp_placeholder(v, workspace_dir)
                    for k, v in srv.headers.items()
                }
            if srv.env:
                entry["env"] = resolve_mcp_env(srv.env, workspace_dir)
            if srv.timeout is not None:
                entry["timeout"] = srv.timeout
            mcp_servers_map[srv.id] = entry
        else:
            entry = {
                "command": resolve_mcp_command(srv.command, workspace_dir),
                "args": resolve_mcp_args(srv.args, workspace_dir),
            }
            resolved_cwd = resolve_mcp_cwd(srv.cwd, workspace_dir)
            if resolved_cwd:
                entry["cwd"] = resolved_cwd
            if srv.env:
                entry["env"] = resolve_mcp_env(srv.env, workspace_dir)
            if srv.timeout is not None:
                entry["timeout"] = srv.timeout
            mcp_servers_map[srv.id] = entry
    return mcp_servers_map


def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_opencode_local_command(
    command: str,
    args: List[str],
    cwd: Optional[str] = None,
) -> List[str]:
    """Build OpenCode local MCP command array, wrapping with shell cwd emulation when cwd is set."""
    if not cwd:
        return [command, *args]
    is_windows = (
        (len(cwd) >= 2 and cwd[1] == ":")
        or cwd.startswith("\\\\")
        or ("\\" in cwd)
        or (os.name == "nt" and not cwd.startswith("/"))
    )
    if is_windows:
        cmd_parts = " ".join(_ps_single_quote(p) for p in [command, *args])
        ps_script = (
            f"$ErrorActionPreference = 'Stop'; "
            f"Set-Location -LiteralPath {_ps_single_quote(cwd)}; & {cmd_parts}"
        )
        return ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script]
    return ["sh", "-c", 'cd -- "$1" && shift && exec "$@"', "--", cwd, command, *args]


def is_tba_architecture(bp: AgentArchitecture) -> bool:
    """Return True only when the blueprint represents a Technical Business Analyst (TBA) architecture."""
    bp_id = (bp.metadata.id or "").lower()
    if "technical-business-analyst" in bp_id or bp_id.startswith("tba-") or "-tba" in bp_id:
        return True
    tba_agent_ids = {"requirements_elicitor", "workflow_architect", "user_story_author", "ba_qa_gatekeeper"}
    subagent_ids = {sa.id for sa in bp.subagents}
    return len(tba_agent_ids & subagent_ids) >= 2


def normalize_single_line(text: str, escape_pipes: bool = False) -> str:
    """Collapse multiline text into a single normalized line, optionally escaping markdown table pipes."""
    collapsed = " ".join((text or "").splitlines()).strip()
    if escape_pipes:
        collapsed = collapsed.replace("|", "\\|")
    return collapsed


class CompiledMcpEntry(SanitizedBaseModel):
    """Resolved compiled MCP server entry (shared independent, per-agent embedded, or memory-store inline)."""

    spec: MCPServerSpec
    raw_id: str
    compiled_id: str
    scope: Literal["independent", "embedded", "memory"]
    owner_agent_id: Optional[str] = None
    owner_memory_id: Optional[str] = None
    assigned_agent_ids: List[str] = Field(default_factory=list)
    was_namespaced: bool = False


class CompiledMcpRegistry(SanitizedBaseModel):
    """Registry of all compiled MCP servers (independent, embedded, and memory-inline) and per-agent bindings."""

    entries: List[CompiledMcpEntry] = Field(default_factory=list)
    agent_shared_ids: Dict[str, List[str]] = Field(default_factory=dict)

    @property
    def all_compiled_specs(self) -> List[MCPServerSpec]:
        return [entry.spec for entry in self.entries]

    def entries_for_agent(self, agent_id: str) -> List[CompiledMcpEntry]:
        return [
            entry
            for entry in self.entries
            if (entry.scope == "independent" and agent_id in entry.assigned_agent_ids)
            or (entry.scope == "embedded" and entry.owner_agent_id == agent_id)
            or (entry.scope == "memory" and agent_id in entry.assigned_agent_ids)
        ]

    def agent_compiled_ids(self, agent_id: str) -> List[str]:
        """Return ordered deduplicated union of an agent's independent, embedded, and bound memory MCP compiled_ids."""
        ordered: List[str] = []
        seen: set[str] = set()
        shared_ids = (
            self.agent_shared_ids[agent_id]
            if agent_id in self.agent_shared_ids
            else [
                e.compiled_id
                for e in self.entries
                if e.scope == "independent" and agent_id in e.assigned_agent_ids
            ]
        )
        for mid in shared_ids:
            cleaned = (mid or "").strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                ordered.append(cleaned)
        for entry in self.entries:
            if entry.scope == "embedded" and entry.owner_agent_id == agent_id:
                if entry.compiled_id not in seen:
                    seen.add(entry.compiled_id)
                    ordered.append(entry.compiled_id)
        for entry in self.entries:
            if entry.scope == "memory" and agent_id in entry.assigned_agent_ids:
                if entry.compiled_id not in seen:
                    seen.add(entry.compiled_id)
                    ordered.append(entry.compiled_id)
        return ordered

    def compiled_id_for_memory_store(
        self,
        store_id: str,
        owner_agent_id: Optional[str] = None,
    ) -> Optional[str]:
        """Return the compiled MCP server ID for an inline memory-store MCP entry, if present."""
        for entry in self.entries:
            if (
                entry.scope == "memory"
                and entry.owner_memory_id == store_id
                and entry.owner_agent_id == owner_agent_id
            ):
                return entry.compiled_id
        return None


def resolve_compiled_mcp_registry(blueprint: AgentArchitecture) -> CompiledMcpRegistry:
    """Resolve independent, embedded, and inline memory-store MCP servers with collision auto-namespacing."""
    all_agents: List[Union[OrchestratorSpec, SubagentSpec]] = [
        blueprint.orchestrator,
        *blueprint.subagents,
    ]
    indep_ids = [srv.id for srv in blueprint.mcp_servers]
    used_compiled_ids: set[str] = set(indep_ids)

    id_counts: Dict[str, int] = {}
    for srv in blueprint.mcp_servers:
        id_counts[srv.id] = id_counts.get(srv.id, 0) + 1
    for ag in all_agents:
        for srv in ag.embedded_mcp_servers:
            id_counts[srv.id] = id_counts.get(srv.id, 0) + 1
    for store in blueprint.memory_stores:
        if store.backend == "mcp" and store.mcp_server is not None:
            id_counts[store.mcp_server.id] = id_counts.get(store.mcp_server.id, 0) + 1
    for ag in all_agents:
        for pm in ag.private_memory:
            if pm.backend == "mcp" and pm.mcp_server is not None:
                id_counts[pm.mcp_server.id] = id_counts.get(pm.mcp_server.id, 0) + 1

    entries: List[CompiledMcpEntry] = []
    for srv in blueprint.mcp_servers:
        assigned = [ag.id for ag in all_agents if srv.id in ag.mcp_servers]
        entries.append(
            CompiledMcpEntry(
                spec=srv.model_copy(deep=True),
                raw_id=srv.id,
                compiled_id=srv.id,
                scope="independent",
                owner_agent_id=None,
                owner_memory_id=None,
                assigned_agent_ids=assigned,
                was_namespaced=False,
            )
        )

    for ag in all_agents:
        for srv in ag.embedded_mcp_servers:
            raw_id = srv.id
            if id_counts.get(raw_id, 0) == 1 and raw_id not in used_compiled_ids:
                compiled_id = raw_id
                was_namespaced = False
            else:
                base_id = f"{ag.id}__{raw_id}"
                compiled_id = base_id
                suffix = 2
                while compiled_id in used_compiled_ids:
                    compiled_id = f"{base_id}_{suffix}"
                    suffix += 1
                was_namespaced = True
            used_compiled_ids.add(compiled_id)
            entries.append(
                CompiledMcpEntry(
                    spec=srv.model_copy(deep=True, update={"id": compiled_id}),
                    raw_id=raw_id,
                    compiled_id=compiled_id,
                    scope="embedded",
                    owner_agent_id=ag.id,
                    owner_memory_id=None,
                    assigned_agent_ids=[ag.id],
                    was_namespaced=was_namespaced,
                )
            )

    for store in blueprint.memory_stores:
        if store.backend != "mcp" or store.mcp_server is None:
            continue
        srv = store.mcp_server
        raw_id = srv.id
        assigned = [
            ag.id
            for ag in all_agents
            if any(
                not b.is_private and b.store.id == store.id
                for b in effective_memory_bindings_for_agent(blueprint, ag.id)
            )
        ]
        if id_counts.get(raw_id, 0) == 1 and raw_id not in used_compiled_ids:
            compiled_id = raw_id
            was_namespaced = False
        else:
            base_id = f"mem__{store.id}__{raw_id}"
            compiled_id = base_id
            suffix = 2
            while compiled_id in used_compiled_ids:
                compiled_id = f"{base_id}_{suffix}"
                suffix += 1
            was_namespaced = True
        used_compiled_ids.add(compiled_id)
        entries.append(
            CompiledMcpEntry(
                spec=srv.model_copy(deep=True, update={"id": compiled_id}),
                raw_id=raw_id,
                compiled_id=compiled_id,
                scope="memory",
                owner_agent_id=None,
                owner_memory_id=store.id,
                assigned_agent_ids=assigned,
                was_namespaced=was_namespaced,
            )
        )

    for ag in all_agents:
        for pm in ag.private_memory:
            if pm.backend != "mcp" or pm.mcp_server is None:
                continue
            srv = pm.mcp_server
            raw_id = srv.id
            if id_counts.get(raw_id, 0) == 1 and raw_id not in used_compiled_ids:
                compiled_id = raw_id
                was_namespaced = False
            else:
                base_id = f"{ag.id}__mem__{pm.id}__{raw_id}"
                compiled_id = base_id
                suffix = 2
                while compiled_id in used_compiled_ids:
                    compiled_id = f"{base_id}_{suffix}"
                    suffix += 1
                was_namespaced = True
            used_compiled_ids.add(compiled_id)
            entries.append(
                CompiledMcpEntry(
                    spec=srv.model_copy(deep=True, update={"id": compiled_id}),
                    raw_id=raw_id,
                    compiled_id=compiled_id,
                    scope="memory",
                    owner_agent_id=ag.id,
                    owner_memory_id=pm.id,
                    assigned_agent_ids=[ag.id],
                    was_namespaced=was_namespaced,
                )
            )

    agent_shared_ids = {ag.id: list(ag.mcp_servers) for ag in all_agents}
    return CompiledMcpRegistry(entries=entries, agent_shared_ids=agent_shared_ids)


def _format_agent_mcp_badges(
    agent_spec: Union[OrchestratorSpec, SubagentSpec],
    compiled_registry: Optional[CompiledMcpRegistry] = None,
) -> List[str]:
    """Format an agent's shared, embedded, and memory-bound MCP servers with explicit scope annotations."""
    badges: List[str] = []
    seen_shared: set[str] = set()
    for m in agent_spec.mcp_servers:
        cleaned = (m or "").strip()
        if cleaned and cleaned not in seen_shared:
            seen_shared.add(cleaned)
            badges.append(f"`{cleaned}` (shared)")

    if compiled_registry is not None:
        for entry in compiled_registry.entries:
            if entry.scope == "embedded" and entry.owner_agent_id == agent_spec.id:
                if entry.was_namespaced:
                    badges.append(f"`{entry.compiled_id}` (embedded, raw ID: `{entry.raw_id}`)")
                else:
                    badges.append(f"`{entry.compiled_id}` (embedded)")
            elif entry.scope == "memory" and agent_spec.id in entry.assigned_agent_ids:
                if entry.was_namespaced:
                    badges.append(
                        f"`{entry.compiled_id}` (memory: `{entry.owner_memory_id}`, raw ID: `{entry.raw_id}`)"
                    )
                else:
                    badges.append(f"`{entry.compiled_id}` (memory: `{entry.owner_memory_id}`)")
    else:
        for srv in getattr(agent_spec, "embedded_mcp_servers", []) or []:
            badges.append(f"`{srv.id}` (embedded)")
    return badges


def render_role_definition_markdown(role: Optional[RoleSpec]) -> str:
    """Render a linked RoleSpec as a markdown `## Role Definition` section."""
    if role is None:
        return ""
    lines: List[str] = [
        "## Role Definition",
        f"- **Role**: {role.name} (`{role.id}`)",
    ]
    desc = (role.description or "").strip()
    if desc:
        lines.append(f"- **Description**: {desc}")
    instructions = (role.instructions or "").strip()
    if instructions:
        lines.append("")
        lines.append(instructions)
    return "\n".join(lines) + "\n"


AUTO_MEMORY_SKILL_MARKER = "<!-- harnessforge:auto-memory-skill -->"


def _is_obsidian_mcp_store(
    store: Any,
    bp: Optional[AgentArchitecture] = None,
) -> bool:
    """Return True if a memory store points to an Obsidian MCP server."""
    if getattr(store, "backend", None) != "mcp":
        return False

    def _srv_matches_obsidian(srv: MCPServerSpec) -> bool:
        combined = " ".join(
            [
                srv.id or "",
                srv.command or "",
                *(srv.args or []),
                srv.description or "",
            ]
        ).lower()
        return (
            "obsidian" in combined
            or "mcpvault" in combined
            or any(str(k).lower().startswith("obsidian_") for k in (srv.env or {}))
        )

    inline_srv = getattr(store, "mcp_server", None)
    if isinstance(inline_srv, MCPServerSpec):
        if _srv_matches_obsidian(inline_srv):
            return True
        srv_id = (inline_srv.id or "").strip()
    else:
        srv_id = (getattr(store, "mcp_server_id", None) or "").strip()

    if not srv_id:
        return False
    srv_low = srv_id.lower()
    if "obsidian" in srv_low or "mcpvault" in srv_low:
        return True
    if bp is None:
        return False
    candidates: List[MCPServerSpec] = list(bp.mcp_servers)
    for ag in (bp.orchestrator, *bp.subagents):
        candidates.extend(ag.embedded_mcp_servers)
    for srv in candidates:
        if srv.id == srv_id and _srv_matches_obsidian(srv):
            return True
    return False


def _rerender_builtin_command_skills(
    bp: AgentArchitecture,
    skills: List[SkillSpec],
    target_harness: Optional[HarnessType],
) -> List[SkillSpec]:
    """Re-render built-in command skills (`evaluate-project`, `verify-setup`) for `target_harness`."""
    if target_harness is None:
        return skills
    from app.commands.catalog import (
        BUILTIN_COMMANDS_BY_ID,
        render_command_template,
        resolve_effective_commands,
    )

    eff_commands = resolve_effective_commands(bp, include_disabled=False)
    eff_cmds_by_id = {cmd.id: cmd for cmd in eff_commands}
    base_skills_snapshot = list(skills)
    rerendered: List[SkillSpec] = []
    for sk in skills:
        slug = resolve_effective_skill_slug(sk)
        if slug in BUILTIN_COMMANDS_BY_ID:
            builtin_cmd = BUILTIN_COMMANDS_BY_ID[slug]
            active_cmd = eff_cmds_by_id.get(slug)
            raw_desc = active_cmd.description if active_cmd else builtin_cmd.description
            raw_prompt = active_cmd.prompt if active_cmd else builtin_cmd.prompt
            rendered_desc = render_command_template(
                raw_desc,
                bp,
                target_harness,
                effective_commands=eff_commands,
                effective_skills=base_skills_snapshot,
            )
            rendered_instr = render_command_template(
                raw_prompt,
                bp,
                target_harness,
                effective_commands=eff_commands,
                effective_skills=base_skills_snapshot,
            )
            rerendered.append(
                sk.model_copy(
                    update={
                        "id": slug,
                        "description": rendered_desc,
                        "instructions": rendered_instr,
                        "source_dir": None,
                    }
                )
            )
        else:
            rerendered.append(sk)
    return rerendered


def resolve_effective_skills_with_memory(
    bp: AgentArchitecture,
    target_harness: Optional[HarnessType] = None,
) -> tuple[List[SkillSpec], List[TopologyEdge]]:
    """Return effective skills and agent->skill edges, synthesizing /recall and /remember when enabled.

    Never mutates `bp` in place. Preserves any user-defined skill with id/slug `'recall'` or `'remember'`.
    When `target_harness` is provided, built-in command skills (`evaluate-project`, `verify-setup`) are
    dynamically re-rendered for that target harness with `source_dir=None` so descriptions and SKILL.md
    instructions always stay synchronized with the active harness, orchestrator, subagents, and skills.
    """
    skills = list(bp.skills)
    skill_edges = list(bp.skill_binding_edges())

    any_store_auto = any(m.auto_generate_skills for m in bp.memory_stores) or any(
        pm.auto_generate_skills
        for ag in (bp.orchestrator, *bp.subagents)
        for pm in ag.private_memory
    )
    if not bp.auto_generate_memory_skills and not any_store_auto:
        return _rerender_builtin_command_skills(bp, skills, target_harness), skill_edges

    all_agents: List[Union[OrchestratorSpec, SubagentSpec]] = [bp.orchestrator, *bp.subagents]
    read_agents: List[str] = []
    write_agents: List[str] = []
    recall_store_lines: List[str] = []
    remember_store_lines: List[str] = []
    seen_recall_ids: set[str] = set()
    seen_remember_ids: set[str] = set()
    has_obsidian_mcp = False
    scoped_recall_notes: List[str] = []
    scoped_remember_notes: List[str] = []
    seen_scoped_recall: set[str] = set()
    seen_scoped_remember: set[str] = set()

    for ag in all_agents:
        bindings = effective_memory_bindings_for_agent(bp, ag.id)
        qualifying: List[ResolvedMemoryBinding] = (
            bindings
            if bp.auto_generate_memory_skills
            else [b for b in bindings if b.store.auto_generate_skills]
        )
        if qualifying:
            read_agents.append(ag.id)
            for b in qualifying:
                if _is_obsidian_mcp_store(b.store, bp):
                    has_obsidian_mcp = True
                eff_mcp_id = resolve_memory_mcp_server_id(b.store)
                if b.resolved_path:
                    target_desc = f"`{b.resolved_path}`"
                elif b.store.backend == "mcp" and eff_mcp_id:
                    scope_note = (
                        f" (writes scoped to `{b.store.mcp_write_scope}/`)"
                        if b.store.mcp_write_scope
                        else ""
                    )
                    target_desc = f"MCP server `{eff_mcp_id}`{scope_note}"
                elif b.store.backend == "mcp":
                    target_desc = "MCP server (unassigned)"
                else:
                    target_desc = "native memory"

                if b.store.id not in seen_recall_ids:
                    seen_recall_ids.add(b.store.id)
                    recall_store_lines.append(f"- `{b.store.id}` ({b.store.backend}, {b.store.kind}): {target_desc}")
                if b.store.backend == "mcp" and b.store.mcp_write_scope and b.store.id not in seen_scoped_recall:
                    seen_scoped_recall.add(b.store.id)
                    scoped_recall_notes.append(f"`{b.store.id}` -> `{b.store.mcp_write_scope}/`")
                if b.access == "read_write":
                    if b.store.id not in seen_remember_ids:
                        seen_remember_ids.add(b.store.id)
                        remember_store_lines.append(f"- `{b.store.id}` ({b.store.backend}, {b.store.kind}): {target_desc}")
                    if b.store.backend == "mcp" and b.store.mcp_write_scope and b.store.id not in seen_scoped_remember:
                        seen_scoped_remember.add(b.store.id)
                        scoped_remember_notes.append(f"`{b.store.id}` -> `{b.store.mcp_write_scope}/`")
            if any(b.access == "read_write" for b in qualifying):
                write_agents.append(ag.id)
        elif bp.auto_generate_memory_skills and ag.native_memory_scope:
            read_agents.append(ag.id)
            write_agents.append(ag.id)

    if not read_agents and not write_agents:
        return _rerender_builtin_command_skills(bp, skills, target_harness), skill_edges

    existing_slugs = {sk.id for sk in skills} | {resolve_effective_skill_slug(sk) for sk in skills}
    next_order = (max((e.order for e in skill_edges), default=0)) + 1

    if "recall" not in existing_slugs and read_agents:
        stores_block = "\n".join(recall_store_lines) if recall_store_lines else "- Configured project/native memory stores"
        recall_steps: List[str] = [
            "1. Check both shared team/project memory and your agent-private memory (if configured).",
            "2. Respect `read` vs `read_write` bounds; when an MCP write scope is configured, full-store reads remain allowed while all writes must stay inside the scoped folder.",
            "3. Apply recalled conventions, prior decisions, and linked context consistently throughout execution.",
        ]
        if scoped_recall_notes:
            recall_steps.append(
                f"4. **Scoped MCP Reads**: Full-store reads and searches are allowed across scoped stores ({', '.join(scoped_recall_notes)})."
            )
        if has_obsidian_mcp:
            recall_steps.append(
                f"{len(recall_steps) + 1}. **Obsidian Vault Recall**: Search notes by tags, YAML frontmatter properties, and `[[wikilinks]]` across the vault."
            )
        recall_skill = SkillSpec(
            id="recall",
            name="Recall Memory",
            description="Consult configured persistent/session memory stores before acting to retrieve prior decisions, conventions, and context.",
            instructions=(
                f"{AUTO_MEMORY_SKILL_MARKER}\n\n"
                "# /recall — Memory Recall Procedure\n\n"
                "Before starting discovery, drafting deliverables, or making changes, consult relevant entries from your authorized memory stores:\n"
                f"{stores_block}\n\n"
                + "\n".join(recall_steps)
                + "\n"
            ),
        )
        skills.append(recall_skill)
        for aid in read_agents:
            skill_edges.append(
                TopologyEdge(
                    id=f"auto-memory-{aid}-recall",
                    source=aid,
                    target="recall",
                    condition="Applies /recall",
                    order=next_order,
                    required=False,
                    max_loops=1,
                    edge_type="handoff",
                )
            )
            next_order += 1

    if "remember" not in existing_slugs and write_agents:
        stores_block = "\n".join(remember_store_lines) if remember_store_lines else "- Authorized read_write memory stores"
        remember_steps: List[str] = [
            "1. Never write secrets or noisy raw logs.",
            "2. Keep entries concise, factual, and deduplicated against existing entries.",
            "3. Before context compaction or task completion, flush unsaved durable learnings to stores marked `flush_on_compact` or `flush_on_stop`.",
        ]
        if scoped_remember_notes:
            remember_steps.append(
                f"4. **Scoped MCP Writes**: Keep all writes, edits, appends, deletions, and moves/renames strictly inside the configured `mcp_write_scope` folder ({', '.join(scoped_remember_notes)}); never use pathless active-file write tools."
            )
        if has_obsidian_mcp:
            remember_steps.append(
                f"{len(remember_steps) + 1}. **Obsidian Vault Notes**: Structure notes cleanly with YAML frontmatter (e.g., `tags`, `updated`, `author`) and `[[wikilinks]]` to connect related concepts and decisions, honoring `mcp_write_scope`."
            )
        flow_lines: List[str] = []
        if bp.memory_flows:
            flow_lines.extend(["", "## Memory-to-Memory Flows", "Execute configured promotion, summarization, sync, and archival flows between stores:"])
            for fl in bp.memory_flows:
                exec_note = f", executor: `{fl.executor_agent_id}`" if fl.executor_agent_id else ""
                gate_note = ", target write required before Stop" if fl.require_target_write_on_stop else ""
                instr_note = f": {fl.instructions.strip()}" if fl.instructions.strip() else ""
                flow_lines.append(
                    f"- **`{fl.id}`** (`{fl.source_memory_id}` -> `{fl.target_memory_id}`, `{fl.flow_type}`, `{fl.trigger}`{exec_note}{gate_note}){instr_note}"
                )
        flows_block = ("\n" + "\n".join(flow_lines)) if flow_lines else ""
        remember_skill = SkillSpec(
            id="remember",
            name="Remember Insight",
            description="Persist verified architecture decisions, conventions, bug fixes, and lessons learned into authorized read_write memory stores.",
            instructions=(
                f"{AUTO_MEMORY_SKILL_MARKER}\n\n"
                "# /remember — Memory Persistence Procedure\n\n"
                "When you establish verified conventions, synthesize key findings, resolve root causes, or finish key milestones, persist concise structured notes into authorized writable stores:\n"
                f"{stores_block}\n\n"
                + "\n".join(remember_steps)
                + flows_block
                + "\n"
            ),
        )
        skills.append(remember_skill)
        for aid in write_agents:
            skill_edges.append(
                TopologyEdge(
                    id=f"auto-memory-{aid}-remember",
                    source=aid,
                    target="remember",
                    condition="Applies /remember",
                    order=next_order,
                    required=False,
                    max_loops=1,
                    edge_type="handoff",
                )
            )
            next_order += 1

    skill_edges.sort(key=lambda e: (e.source.lower(), e.target.lower()))
    return _rerender_builtin_command_skills(bp, skills, target_harness), skill_edges


_READONLY_MEMORY_GUIDANCE_RE = re.compile(
    r"\b(?:never\s+(?:mutate|modify|write\s+to)|without\s+modifying|read[- ]only|read\s+graph\s+context\s+only|do\s+not\s+(?:mutate|modify|write\s+to))\b",
    re.IGNORECASE,
)
_SHARED_MEMORY_READONLY_ROLE_RE = re.compile(
    r"\b(?:read[- ]only\s+shared\s+memory|never\s+modify[^.\n]*shared\s+memory|never\s+mutate[^.\n]*shared\s+memory)\b",
    re.IGNORECASE,
)


def reconcile_memory_binding_instructions(
    binding: ResolvedMemoryBinding,
    agent_id: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Reconcile read-only prohibition wording when a binding grants `read_write` access."""
    raw = (binding.instructions or "").strip()
    if binding.access == "read_write" and _READONLY_MEMORY_GUIDANCE_RE.search(raw):
        reconciled = (
            "Query existing graph/MCP context and record only verified, concise, deduplicated entries."
            if binding.store.backend == "mcp"
            else "Recall prior context and persist only verified, concise, deduplicated decisions and findings."
        )
        owner = agent_id or binding.owner_agent_id or "shared"
        warn = (
            f"Memory binding '{binding.store.id}' on agent '{owner}' grants read_write "
            f"access with read-only guidance wording ({raw!r}); reconciled to write-enabled guidance."
        )
        return reconciled, warn
    return raw, None


def detect_memory_grant_contradictions(blueprint: AgentArchitecture) -> List[str]:
    """Detect conflicting read-only wording in bindings, roles, or prompts when `read_write` is granted."""
    warnings: List[str] = []
    for ag in (blueprint.orchestrator, *blueprint.subagents):
        bindings = effective_memory_bindings_for_agent(blueprint, ag.id)
        rw_shared_ids: List[str] = []
        for b in bindings:
            _, warn = reconcile_memory_binding_instructions(b, agent_id=ag.id)
            if warn:
                warnings.append(warn)
            if not b.is_private and b.access == "read_write":
                rw_shared_ids.append(b.store.id)

        if rw_shared_ids:
            eff_role = blueprint.effective_role_description(ag) if isinstance(ag, SubagentSpec) else ag.role
            haystack = "\n".join(part for part in (ag.role, eff_role, ag.system_prompt) if part)
            if _SHARED_MEMORY_READONLY_ROLE_RE.search(haystack):
                warnings.append(
                    f"Agent '{ag.id}' has authorized read_write shared memory grant(s) ({', '.join(rw_shared_ids)}) "
                    "that conflict with read-only shared memory wording in its role or system_prompt."
                )
    return warnings


def render_agent_memory_access_markdown(
    bp: AgentArchitecture,
    agent_id: str,
) -> str:
    """Render `## Memory Access` markdown block for an agent when it has memory bindings, private stores, or native scope."""
    agent_spec: Optional[Union[OrchestratorSpec, SubagentSpec]] = (
        bp.orchestrator
        if bp.orchestrator.id == agent_id
        else next((sa for sa in bp.subagents if sa.id == agent_id), None)
    )
    if agent_spec is None:
        return ""
    bindings = effective_memory_bindings_for_agent(bp, agent_id)
    native_scope = agent_spec.native_memory_scope
    bound_store_ids = {b.store.id for b in bindings}
    relevant_flows = [
        fl
        for fl in bp.memory_flows
        if fl.executor_agent_id == agent_id
        or fl.source_memory_id in bound_store_ids
        or fl.target_memory_id in bound_store_ids
    ]
    if not bindings and not native_scope and not relevant_flows:
        return ""

    lines: List[str] = ["", "## Memory Access"]
    if native_scope:
        lines.append(f"- **Native Memory Scope**: `{native_scope}`")
    has_readonly = False
    has_rw_shared = False
    scoped_rw_rules: List[str] = []
    has_obsidian_binding = False
    for b in bindings:
        mode_badge = "READ-WRITE" if b.access == "read_write" else "READ-ONLY (writes blocked)"
        if b.access == "read":
            has_readonly = True
        elif not b.is_private:
            has_rw_shared = True
        scope_badge = "private" if b.is_private else "shared"
        if b.store.backend == "file" and b.resolved_path:
            target_part = f"path `{b.resolved_path}` (`{b.store.format}`)"
        elif b.store.backend == "mcp":
            eff_mcp_id = resolve_memory_mcp_server_id(b.store)
            target_part = f"MCP server `{eff_mcp_id or 'unassigned'}`"
            if b.store.mcp_write_scope:
                target_part += f" (writes scoped to `{b.store.mcp_write_scope}/`)"
                if b.access == "read_write":
                    scoped_rw_rules.append(
                        f"Full-store reads are allowed on `{b.store.id}`, while all writes/edits/moves MUST stay inside `{b.store.mcp_write_scope}/` (never use pathless active-file write tools)."
                    )
            if _is_obsidian_mcp_store(b.store, bp):
                has_obsidian_binding = True
        else:
            eff_native = b.store.native_scope or native_scope or "project"
            target_part = f"native scope `{eff_native}`"
        desc = b.store.description.strip() or b.store.name
        lifecycle_flags: List[str] = [b.store.kind, b.store.lifetime, scope_badge]
        if b.store.flush_on_compact:
            lifecycle_flags.append("flush_on_compact")
        if b.store.flush_on_stop:
            lifecycle_flags.append("flush_on_stop")
        lines.append(
            f"- **`{b.store.id}`** (`{b.access}` — {mode_badge}): {desc} | {target_part} [{', '.join(lifecycle_flags)}]"
        )
        effective_instr, _ = reconcile_memory_binding_instructions(b, agent_id=agent_id)
        if effective_instr:
            lines.append(f"  - *Guidance*: {effective_instr}")
    if relevant_flows:
        lines.append("- **Memory Flows**:")
        for fl in relevant_flows:
            exec_txt = f", executor: `{fl.executor_agent_id}`" if fl.executor_agent_id else ""
            gate_txt = ", GATE: target write required on Stop" if fl.require_target_write_on_stop else ""
            instr_txt = f": {fl.instructions.strip()}" if fl.instructions.strip() else ""
            lines.append(
                f"  - **`{fl.id}`** (`{fl.source_memory_id}` -> `{fl.target_memory_id}`, `{fl.flow_type}`, `{fl.trigger}`{exec_txt}{gate_txt}){instr_txt}"
            )
    if has_readonly:
        lines.append("- **Constraint**: Do NOT modify or overwrite read-only memory stores; writes to them are blocked.")
    if has_rw_shared:
        eff_role = bp.effective_role_description(agent_spec) if isinstance(agent_spec, SubagentSpec) else agent_spec.role
        haystack = "\n".join(part for part in (agent_spec.role, eff_role, agent_spec.system_prompt) if part)
        if _SHARED_MEMORY_READONLY_ROLE_RE.search(haystack):
            lines.append(
                "- **Shared Memory Write Precedence**: Authorized `read_write` shared memory grants take precedence "
                "over general read-only source-code wording; persist only verified, concise, deduplicated entries."
            )
    for rule_txt in scoped_rw_rules:
        lines.append(f"- **Scoped MCP Write Constraint**: {rule_txt}")
    if has_obsidian_binding:
        lines.append(
            "- **Obsidian Vault Guidance**: Use YAML frontmatter (`tags`, `updated`, `author`) and `[[wikilinks]]` when navigating or writing notes, and honor any configured `mcp_write_scope/` folder bounds."
        )
    return "\n".join(lines) + "\n"


def render_agent_runtime_constraints_markdown(
    agent_spec: Union[OrchestratorSpec, SubagentSpec],
    assigned_skills: List[SkillSpec],
    resolved_model: str,
    role_description: Optional[str] = None,
    compiled_registry: Optional[CompiledMcpRegistry] = None,
    blueprint: Optional[AgentArchitecture] = None,
    assigned_commands: Optional[List[Any]] = None,
    harness: str = "claude_code",
    skill_conditions: Optional[Dict[str, str]] = None,
) -> str:
    """Render complete canvas-configured runtime constraints (tools, permissions, commands, skills, MCP, memory) for an agent."""
    effective_role = role_description if role_description is not None else agent_spec.role
    lines: List[str] = ["", "## Agent Runtime Specification"]
    lines.append(f"- **Agent ID**: `{agent_spec.id}` | **Role**: {effective_role}")
    lines.append(f"- **Model**: `{resolved_model}` (Tier: `{agent_spec.model}`)")
    if isinstance(agent_spec, SubagentSpec):
        lines.append(f"- **Max Turns**: `{agent_spec.max_turns}`")
    else:
        lines.append(
            f"- **Budgets**: Max Turns `{agent_spec.budgets.max_turns}` | "
            f"Max Cost `${agent_spec.budgets.max_cost_usd:.2f}` | Timeout `{agent_spec.budgets.timeout_seconds}s`"
        )
    tools_str = ", ".join(f"`{t}`" for t in agent_spec.tools) if agent_spec.tools else "None"
    lines.append(f"- **Tools**: {tools_str}")
    perms = agent_spec.permissions
    writable_file_paths: List[str] = []
    if not perms.allow_write and blueprint is not None:
        for b in effective_memory_bindings_for_agent(blueprint, agent_spec.id):
            if b.access == "read_write" and b.resolved_path and b.resolved_path not in writable_file_paths:
                writable_file_paths.append(b.resolved_path)
    if not perms.allow_write and writable_file_paths:
        paths_fmt = ", ".join(f"`{p}`" for p in writable_file_paths)
        lines.append(
            f"- **Permissions**: `allow_write={perms.allow_write}` "
            f"(source/workspace files read-only; writes permitted ONLY to declared `read_write` memory paths: {paths_fmt}), "
            f"`allow_shell={perms.allow_shell}`, `allow_network={perms.allow_network}`"
        )
    else:
        lines.append(
            f"- **Permissions**: `allow_write={perms.allow_write}`, `allow_shell={perms.allow_shell}`, `allow_network={perms.allow_network}`"
        )
    if perms.allowed_commands:
        lines.append(
            "- **Allowed Shell Commands**: " + ", ".join(f"`{c}`" for c in perms.allowed_commands)
        )
    if perms.blocked_commands:
        lines.append(
            "- **Blocked Shell Commands**: " + ", ".join(f"`{c}`" for c in perms.blocked_commands)
        )

    if assigned_skills:
        lines.append("")
        lines.append("## Assigned Skills")
        lines.append("Consult and apply an assigned skill ONLY when the task matches its trigger condition or description:")
        for sk in sorted(assigned_skills, key=lambda s: resolve_effective_skill_slug(s)):
            slug = resolve_effective_skill_slug(sk)
            raw_cond = (skill_conditions or {}).get(sk.id) or (skill_conditions or {}).get(slug) or ""
            if is_custom_skill_edge_condition(raw_cond, slug):
                lines.append(
                    f"- **`/{slug}`** (`{sk.name}`): {sk.description} | *Trigger*: {normalize_single_line(raw_cond)}"
                )
            else:
                lines.append(f"- **`/{slug}`** (`{sk.name}`): {sk.description}")

    eff_commands = list(assigned_commands) if assigned_commands is not None else []
    if assigned_commands is None and blueprint is not None:
        from app.commands.catalog import resolve_commands_for_agent

        eff_commands = resolve_commands_for_agent(blueprint, agent_spec.id)

    if eff_commands:
        from app.commands.catalog import render_command_template

        lines.append("")
        lines.append("## Assigned Commands")
        lines.append("Handle or participate in the following slash commands assigned to this agent:")
        for cmd in eff_commands:
            rendered_desc = (
                render_command_template(cmd.description, blueprint, harness)
                if blueprint is not None
                else cmd.description
            )
            badges: List[str] = []
            if (cmd.agent or "").strip() == agent_spec.id:
                badges.append("Primary target")
            if cmd.bypass_stop_gates:
                badges.append("Stop-gate bypass")
            badge_str = f" *({' | '.join(badges)})*" if badges else ""
            desc_part = f": {rendered_desc}" if rendered_desc else ""
            lines.append(f"- **`/{cmd.id}`**{badge_str}{desc_part}")

    mcp_badges = _format_agent_mcp_badges(agent_spec, compiled_registry)
    if mcp_badges:
        lines.append("")
        lines.append("## Assigned MCP Servers")
        lines.append(
            "You are authorized to use MCP tools from: "
            + ", ".join(mcp_badges)
            + "."
        )

    if blueprint is not None:
        mem_md = render_agent_memory_access_markdown(blueprint, agent_spec.id).strip()
        if mem_md:
            lines.append("")
            lines.append(mem_md)
    elif agent_spec.memory_access or agent_spec.private_memory or agent_spec.native_memory_scope:
        lines.append("")
        lines.append("## Memory Access")
        if agent_spec.native_memory_scope:
            lines.append(f"- **Native Memory Scope**: `{agent_spec.native_memory_scope}`")
        for b in agent_spec.memory_access:
            lines.append(f"- **`{b.memory_id}`** (`{b.access}`)" + (f": {b.instructions}" if b.instructions else ""))
        for pm in agent_spec.private_memory:
            lines.append(f"- **`{pm.id}`** (`read_write`, private): {pm.description or pm.name}")

    return "\n".join(lines) + "\n"


def render_pattern_protocol_markdown(bp: AgentArchitecture) -> str:
    """Render pattern-specific execution protocol & capabilities block for the 7 canonical patterns."""
    pattern = bp.topology.pattern
    cfg = bp.topology.pattern_config
    if pattern not in CANONICAL_TOPOLOGY_PATTERNS:
        return ""

    lines: List[str] = ["", "### Pattern Execution Protocol & Capabilities"]
    if pattern == "orchestrator-workers":
        lines.extend(
            [
                f"- **Control Topology**: Centralised Top-Down (`parallel_dispatch={cfg.parallel_dispatch}`)",
                f"- **Aggregation Strategy**: `{cfg.aggregation_strategy}` via return channel `{cfg.return_channel}`",
                "- **Protocol**: Dispatch independent sub-tasks in parallel across workers, collect structured results in the task ledger, and synthesize the final output.",
            ]
        )
    elif pattern == "gated-verification":
        checks = ", ".join(f"`{c}`" for c in cfg.deterministic_checks) if cfg.deterministic_checks else "None"
        cmds = ", ".join(f"`{c}`" for c in cfg.verification_commands) if cfg.verification_commands else "None"
        lines.extend(
            [
                f"- **Control Topology**: Conditional Validation Loop (`score_threshold={cfg.score_threshold:.2f}`, `max_iterations={cfg.max_iterations}`)",
                f"- **Escalation Target**: `{cfg.escalation_target}` | **Deterministic Gate**: `{cfg.run_deterministic_gate}`",
                f"- **Checks**: {checks} | **Verification Commands**: {cmds}",
                "- **Protocol**: Evaluate generated drafts at the decision gate; remediate on failure while iterations remain below cap, otherwise escalate.",
            ]
        )
    elif pattern == "planner-worker":
        node_types = ", ".join(f"`{t}`" for t in cfg.tree_node_types) if cfg.tree_node_types else "`AND`, `OR`, `LEAF`"
        lines.extend(
            [
                f"- **Control Topology**: Two-phase Context-Bounded Decomposition (`context_bounded_trees={cfg.context_bounded_trees}`)",
                f"- **Tree Node Types**: {node_types} | **Max Tree Depth**: `{cfg.max_tree_depth}` | **Isolated Worker Context**: `{cfg.isolated_worker_context}`",
                "- **Protocol**: Partition root objectives across isolated workers so each expands a bounded subtree before final tree synthesis.",
            ]
        )
    elif pattern == "artifact-only-pipeline":
        lines.extend(
            [
                f"- **Control Topology**: Role-Specialized Staged Sequential (`strict_schema_handoff={cfg.strict_schema_handoff}`, `no_shared_history={cfg.no_shared_history}`)",
                "- **Protocol**: Pass ONLY compact schema-conforming stage outputs forward; do not propagate shared conversational history across stages.",
            ]
        )
        if cfg.artifact_schemas:
            schema_summary = "; ".join(f"`{stage}` -> `{schema}`" for stage, schema in cfg.artifact_schemas.items())
            lines.append(f"- **Stage Artifact Schemas**: {schema_summary}")
    elif pattern == "swarm-p2p":
        lines.extend(
            [
                f"- **Control Topology**: Decentralized Peer-to-Peer (`decentralized_entry={cfg.decentralized_entry}`)",
                f"- **Shared Blackboard**: `blackboard_enabled={cfg.blackboard_enabled}` (`{cfg.blackboard_path}`)",
                f"- **Deadlock Guard**: `deadlock_guard={cfg.deadlock_guard}` | **Max Peer Handoffs**: `{cfg.max_peer_handoffs}`",
                "- **Protocol**: Collaborate dynamically via direct peer handoffs and pub/sub blackboard notes without exceeding the peer handoff cap.",
            ]
        )
    elif pattern == "debate-consensus":
        lines.extend(
            [
                f"- **Control Topology**: Multi-Turn Adversarial Deliberation (`max_debate_rounds={cfg.max_debate_rounds}`)",
                f"- **Consensus Rule**: `{cfg.consensus_rule}` | **Require Adversarial Challenge**: `{cfg.require_adversarial_challenge}`",
                "- **Protocol**: Proposer and Critic challenge assumptions across bounded rounds before submitting transcripts to the Consensus Judge for final verdict.",
            ]
        )
    elif pattern == "neuro-symbolic":
        signals = ", ".join(f"`{s}`" for s in cfg.signal_types) if cfg.signal_types else "`exit_code`, `stderr`"
        cmds = ", ".join(f"`{c}`" for c in cfg.verification_commands) if cfg.verification_commands else "None"
        lines.extend(
            [
                f"- **Control Topology**: Hybrid Neuro-Symbolic Tool-Execution Loop (`max_repair_cycles={cfg.max_repair_cycles}`)",
                f"- **Execution Signals**: {signals} | **Deterministic Gate**: `{cfg.run_deterministic_gate}`",
                f"- **Verification Commands**: {cmds}",
                "- **Protocol**: Synthesize candidate artifacts, run deterministic compiler/test/SAST checks, and repair iteratively from exact tool signals until passing.",
            ]
        )
    return "\n".join(lines) + "\n"


def _render_subagent_pattern_role_constraints(bp: AgentArchitecture, sa: SubagentSpec) -> str:
    """Render concise pattern-specific role constraints for subagents in canonical architectures."""
    pattern = bp.topology.pattern
    if pattern not in CANONICAL_TOPOLOGY_PATTERNS:
        return ""
    cfg = bp.topology.pattern_config
    lines: List[str] = ["## Pattern Role Constraints"]
    if pattern == "orchestrator-workers":
        lines.append(
            f"- Report structured sub-task results back via `{cfg.return_channel}` for `{cfg.aggregation_strategy}` aggregation (`parallel_dispatch={cfg.parallel_dispatch}`)."
        )
    elif pattern == "gated-verification":
        lines.append(
            f"- Enforce objective gate threshold `score >= {cfg.score_threshold:.2f}` within at most `{cfg.max_iterations}` iterations; escalate to `{cfg.escalation_target}` if unresolved."
        )
    elif pattern == "planner-worker":
        types_str = "/".join(cfg.tree_node_types) if cfg.tree_node_types else "AND/OR/LEAF"
        lines.append(
            f"- Execute within an isolated worker context (`isolated_worker_context={cfg.isolated_worker_context}`) using bounded `{types_str}` subtrees (max depth `{cfg.max_tree_depth}`)."
        )
    elif pattern == "artifact-only-pipeline":
        schema_name = cfg.artifact_schemas.get(sa.id)
        schema_part = f" conforming to `{schema_name}`" if schema_name else ""
        lines.append(
            f"- Emit ONLY a compact structured artifact{schema_part} (`strict_schema_handoff={cfg.strict_schema_handoff}`, `no_shared_history={cfg.no_shared_history}`)."
        )
    elif pattern == "swarm-p2p":
        lines.append(
            f"- Coordinate directly with peers and publish shared state to `{cfg.blackboard_path}` (`blackboard_enabled={cfg.blackboard_enabled}`, `max_peer_handoffs={cfg.max_peer_handoffs}`)."
        )
    elif pattern == "debate-consensus":
        lines.append(
            f"- Follow multi-turn deliberation (`require_adversarial_challenge={cfg.require_adversarial_challenge}`, `consensus_rule={cfg.consensus_rule}`, `max_debate_rounds={cfg.max_debate_rounds}`)."
        )
    elif pattern == "neuro-symbolic":
        sigs = ", ".join(f"`{s}`" for s in cfg.signal_types) if cfg.signal_types else "`exit_code`, `stderr`"
        lines.append(
            f"- Ground all reasoning and repairs in deterministic harness signals ({sigs}) within `max_repair_cycles={cfg.max_repair_cycles}`."
        )
    return "\n".join(lines) + "\n"


def render_subagent_system_prompt_body(
    blueprint: AgentArchitecture,
    sa: SubagentSpec,
    resolved_model: str,
    compiled_registry: Optional[CompiledMcpRegistry] = None,
    harness: str = "claude_code",
) -> str:
    """Combine subagent system prompt, optional linked Role definition, and runtime constraints."""
    registry = compiled_registry or resolve_compiled_mcp_registry(blueprint)
    linked_role = blueprint.role_for_subagent(sa)
    eff_role = blueprint.effective_role_description(sa)
    effective_skills, effective_skill_edges = resolve_effective_skills_with_memory(
        blueprint,
        target_harness=harness if harness in ("claude_code", "antigravity", "opencode", "opencode_v2") else None,  # type: ignore[arg-type]
    )
    bound_skill_ids = {e.target for e in effective_skill_edges if e.source == sa.id}
    sa_skills = sorted(
        [sk for sk in effective_skills if sk.id in bound_skill_ids],
        key=lambda sk: sk.id.lower(),
    )
    skill_by_id = {sk.id: sk for sk in effective_skills}
    sa_skill_conditions: Dict[str, str] = {}
    for e in effective_skill_edges:
        if e.source == sa.id and (e.condition or "").strip():
            sa_skill_conditions[e.target] = e.condition
            sk_obj = skill_by_id.get(e.target)
            if sk_obj is not None:
                sa_skill_conditions[resolve_effective_skill_slug(sk_obj)] = e.condition

    sections: List[str] = []
    sys_prompt = (sa.system_prompt or "").strip()
    if sys_prompt:
        sections.append(sys_prompt)
    role_md = render_role_definition_markdown(linked_role).strip()
    if role_md:
        sections.append(role_md)
    pattern_role_md = _render_subagent_pattern_role_constraints(blueprint, sa).strip()
    if pattern_role_md:
        sections.append(pattern_role_md)
    constraints_md = render_agent_runtime_constraints_markdown(
        sa,
        sa_skills,
        resolved_model,
        role_description=eff_role,
        compiled_registry=registry,
        blueprint=blueprint,
        harness=harness,
        skill_conditions=sa_skill_conditions,
    ).strip()
    if constraints_md:
        sections.append(constraints_md)

    return "\n\n".join(sections) + "\n" if sections else ""


def discover_and_inject_external_docs(compilation: CompilationResult, docs_path: Path) -> List[str]:
    """Discover supported reference docs under `docs_path` and inject Section 7 into compiled rules and agents."""
    resolved_docs = docs_path.resolve()
    if not resolved_docs.exists() or not resolved_docs.is_dir():
        return []

    abs_docs: List[str] = []
    rel_docs: List[str] = []
    for doc_file in sorted(resolved_docs.rglob("*")):
        if not doc_file.is_file():
            continue
        if doc_file.suffix.lower() not in (".md", ".txt", ".json", ".csv", ".yaml"):
            continue
        rel_posix = doc_file.relative_to(resolved_docs).as_posix()
        if ".harness-eval" in rel_posix or ".opencode" in rel_posix:
            continue
        abs_docs.append(str(doc_file.resolve()).replace("\\", "/"))
        rel_docs.append(rel_posix)

    if not rel_docs:
        return []

    docs_root_posix = str(resolved_docs).replace("\\", "/")
    manifest_lines = [
        "",
        "---",
        "## 7. External Reference Documentation Directory (Authorized Read Access)",
        f"- **External Documentation Root Path**: `{docs_root_posix}`",
        "- **Access Rule**: All agents and subagents have `external_directory: allow` and `read: allow` permissions to read every file in this external folder.",
        "- **Discovered Reference Documents**:",
    ]
    for dp in abs_docs[:40]:
        manifest_lines.append(f"  - `{dp}`")
    manifest_block = "\n".join(manifest_lines) + "\n"

    for cf in compilation.files:
        rel_path = cf.relative_path
        is_target = (
            rel_path in (
                "AGENTS.md",
                "CLAUDE.md",
                "GEMINI.md",
                ".agent/rules/orchestrator.md",
                ".agents/rules/orchestrator.md",
            )
            or rel_path.endswith("/rules/AGENTS.md")
            or rel_path.startswith((".opencode/agent/", ".opencode/agents/", ".claude/agents/", ".agent/agents/", ".agents/agents/"))
            or (rel_path.startswith(".agents/plugins/") and "/agents/" in rel_path)
        )
        if is_target:
            cf.content = cf.content.rstrip() + "\n" + manifest_block

    return sorted(rel_docs)


class HarnessAdapter(ABC):
    """Abstract base compiler for translating an AgentArchitecture into native harness files."""

    harness_type: HarnessType

    def resolve_model(self, model_tier_or_id: str, harness_overrides: Optional[Dict[str, str]] = None) -> str:
        """Resolve an agent's model for this harness: checks explicit per-harness override first, then tier_map."""
        canonical = canonical_model_harness(self.harness_type)
        if harness_overrides:
            exact_override = harness_overrides.get(self.harness_type)
            if exact_override and exact_override.strip():
                return exact_override.strip()
            if canonical != self.harness_type:
                canon_override = harness_overrides.get(canonical)
                if canon_override and canon_override.strip():
                    return canon_override.strip()
        cfg = get_harness_models_config()
        tier_maps = cfg.get("tier_map", DEFAULT_MODEL_TIER_MAP)
        tier_map = tier_maps.get(self.harness_type) or {}
        if model_tier_or_id in tier_map:
            return tier_map[model_tier_or_id]
        if canonical != self.harness_type:
            canon_map = tier_maps.get(canonical) or DEFAULT_MODEL_TIER_MAP.get(canonical, {})  # type: ignore[arg-type]
            if model_tier_or_id in canon_map:
                return canon_map[model_tier_or_id]
        default_canon_map = DEFAULT_MODEL_TIER_MAP.get(canonical, {})  # type: ignore[arg-type]
        return default_canon_map.get(model_tier_or_id, model_tier_or_id)

    def resolve_agent_model(self, agent_spec: Union[OrchestratorSpec, SubagentSpec]) -> str:
        return self.resolve_model(agent_spec.model, getattr(agent_spec, "harness_models", None))

    def render_routing_contract_markdown(
        self,
        bp: AgentArchitecture,
        compiled_registry: Optional[CompiledMcpRegistry] = None,
    ) -> str:
        """Compile the visual graph topology, subagent roster, permissions, and hooks into an explicit routing contract."""
        bp.normalize_topology_edges()
        registry = compiled_registry or resolve_compiled_mcp_registry(bp)
        effective_skills, skill_edges = resolve_effective_skills_with_memory(
            bp, target_harness=self.harness_type
        )
        orch_resolved_model = self.resolve_agent_model(bp.orchestrator)
        orch_tools_str = ", ".join(f"`{t}`" for t in bp.orchestrator.tools) if bp.orchestrator.tools else "None"
        orch_mcp_badges = _format_agent_mcp_badges(bp.orchestrator, registry)
        orch_mcp_str = ", ".join(orch_mcp_badges) if orch_mcp_badges else "None"
        orch_bound_ids = {e.target for e in skill_edges if e.source == bp.orchestrator.id}
        orch_skills = sorted(
            [sk for sk in effective_skills if sk.id in orch_bound_ids],
            key=lambda sk: sk.id.lower(),
        )
        orch_skills_str = (
            ", ".join(f"`/{resolve_effective_skill_slug(sk)}`" for sk in orch_skills) if orch_skills else "None"
        )
        orch_perms = bp.orchestrator.permissions

        is_swarm = bp.topology.pattern == "swarm-p2p"
        sec1_heading = (
            "## 1. Entry Peer Role & Decentralized Coordination"
            if is_swarm
            else "## 1. Root Orchestrator Role & System Instructions"
        )
        sec1_role_line = (
            f"- **Entry Peer (Decentralized Coordinator)**: {bp.orchestrator.name} (`{bp.orchestrator.id}`) — {bp.orchestrator.role}"
            if is_swarm
            else f"- **Orchestrator**: {bp.orchestrator.name} (`{bp.orchestrator.id}`) — {bp.orchestrator.role}"
        )

        from app.commands.catalog import (
            render_command_template,
            resolve_commands_for_agent,
            resolve_effective_commands,
        )

        orch_cmds = resolve_commands_for_agent(bp, bp.orchestrator.id)
        orch_cmds_line = (
            [f"- **Assigned Commands**: {', '.join(f'`/{c.id}`' for c in orch_cmds)}"]
            if orch_cmds
            else []
        )

        lines: List[str] = [
            f"# Architecture Blueprint: {bp.metadata.name} (`{bp.metadata.id}` v{bp.metadata.version})",
            "",
            sec1_heading,
            sec1_role_line,
            f"- **Target Harness**: `{self.harness_type}` | **Orchestrator Model**: `{orch_resolved_model}` (Tier: `{bp.orchestrator.model}`)",
            f"- **Tools**: {orch_tools_str} | **Assigned Skills**: {orch_skills_str} | **MCP Servers**: {orch_mcp_str}",
            *orch_cmds_line,
            "",
            bp.orchestrator.system_prompt.strip(),
            "",
            "## 2. Execution Budgets & Constraints",
            f"- **Max Turns**: `{bp.orchestrator.budgets.max_turns}`",
            f"- **Max Budget (USD)**: `${bp.orchestrator.budgets.max_cost_usd:.2f}`",
            f"- **Timeout**: `{bp.orchestrator.budgets.timeout_seconds}s`",
            f"- **Context Compaction Threshold**: `{bp.orchestrator.budgets.context_compaction_threshold_pct}%`",
            f"- **Orchestrator Direct File Write Allowed**: `{orch_perms.allow_write}`",
            f"- **Orchestrator Direct Shell Execution Allowed**: `{orch_perms.allow_shell}`",
            f"- **Orchestrator Network Access Allowed**: `{orch_perms.allow_network}`",
        ]
        if orch_perms.allowed_commands:
            lines.append(
                "- **Orchestrator Allowed Commands**: " + ", ".join(f"`{c}`" for c in orch_perms.allowed_commands)
            )
        if orch_perms.blocked_commands:
            lines.append(
                "- **Orchestrator Blocked Commands**: " + ", ".join(f"`{c}`" for c in orch_perms.blocked_commands)
            )
        lines.append("")

        if bp.subagents:
            lines.append("## 3. Deployed Subagent Roster")
            lines.append(
                "| Subagent ID | Name | Role | Resolved Model | Tools | Assigned Skills | MCP Servers | Max Turns | Write | Shell |"
            )
            lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
            for sa in bp.subagents:
                sa_tools_str = ", ".join(f"`{t}`" for t in sa.tools) if sa.tools else "None"
                sa_bound_ids = {e.target for e in skill_edges if e.source == sa.id}
                sa_skills = sorted(
                    [sk for sk in effective_skills if sk.id in sa_bound_ids],
                    key=lambda sk: sk.id.lower(),
                )
                sa_skills_str = (
                    ", ".join(f"`/{resolve_effective_skill_slug(sk)}`" for sk in sa_skills) if sa_skills else "None"
                )
                sa_mcp_badges = _format_agent_mcp_badges(sa, registry)
                mcp_str = ", ".join(sa_mcp_badges) if sa_mcp_badges else "None"
                sa_role_cell = normalize_single_line(
                    bp.effective_role_description(sa),
                    escape_pipes=True,
                )
                lines.append(
                    f"| `{sa.id}` | {sa.name} | {sa_role_cell} | `{self.resolve_agent_model(sa)}` "
                    f"| {sa_tools_str} | {sa_skills_str} | {mcp_str} | `{sa.max_turns}` "
                    f"| `{sa.permissions.allow_write}` | `{sa.permissions.allow_shell}` |"
                )
            lines.append("")

        bp.normalize_topology_edges()
        workflow_edges = bp.workflow_handoff_edges()

        if workflow_edges or bp.topology.pattern in CANONICAL_TOPOLOGY_PATTERNS:
            lines.append(
                f"## 4. Mandatory Workflow Topology (`{bp.topology.pattern}` — Enforcement: `{bp.topology.enforcement_mode}`)"
            )
            if workflow_edges:
                lines.append(
                    "You MUST adhere to the following directed agent-to-agent handoff sequence when delegating across subagents:"
                )
                for idx, edge in enumerate(workflow_edges, start=1):
                    req_badge = "REQUIRED" if edge.required else "CONDITIONAL"
                    type_badge = f" [{edge.edge_type}]" if edge.edge_type != "handoff" else ""
                    schema_badge = f" | Schema: `{edge.artifact_schema}`" if edge.artifact_schema else ""
                    lines.append(
                        f"{idx}. **`{edge.source}` -> `{edge.target}`** [{req_badge}]{type_badge} "
                        f"— *Trigger*: {edge.condition} (Max loops: `{edge.max_loops}`){schema_badge}"
                    )
            protocol_md = render_pattern_protocol_markdown(bp).strip()
            if protocol_md:
                lines.append(protocol_md)
            lines.append("")

        if effective_skills:
            lines.append("## 5. Available Skills & Workflows")
            if is_opencode_harness(self.harness_type):
                cmd_mirror_dir = ".opencode/commands/" if self.harness_type == "opencode_v2" else ".opencode/command/"
                lines.append(
                    f"> Note: Skills below are also mirrored as `/<slug>` slash commands under `{cmd_mirror_dir}`."
                )
            lines.append("Consult and apply a skill ONLY when the task matches its description or trigger condition:")
            for sk in effective_skills:
                slug = resolve_effective_skill_slug(sk)
                cmd = f" (`/{slug}`)"
                assigned_agents = sorted(
                    {f"`{e.source}`" for e in skill_edges if e.target == sk.id},
                    key=str.lower,
                )
                assigned_str = (
                    f" | **Assigned to**: {', '.join(assigned_agents)}"
                    if assigned_agents
                    else " | **Assigned to**: *Available to all agents*"
                )
                lines.append(f"- **`{slug}`**{cmd}: {sk.description}{assigned_str}")
                for edge in sorted(
                    [e for e in skill_edges if e.target == sk.id],
                    key=lambda e: e.source.lower(),
                ):
                    if is_custom_skill_edge_condition(edge.condition, slug):
                        lines.append(
                            f"  - *Trigger (`{edge.source}`)*: {normalize_single_line(edge.condition)}"
                        )
            lines.append("")

        effective_commands = resolve_effective_commands(bp, include_disabled=False)
        if effective_commands:
            eff_skills_for_tpl = effective_skills
            lines.append("## 5b. Executable Slash Commands")
            for cmd in effective_commands:
                rendered_desc = render_command_template(
                    cmd.description,
                    bp,
                    self.harness_type,
                    effective_commands=effective_commands,
                    effective_skills=eff_skills_for_tpl,
                )
                meta_parts: List[str] = ["[Built-in]" if cmd.is_builtin else "[Custom]"]
                primary_agent = (cmd.agent or "").strip()
                if primary_agent:
                    meta_parts.append(f"Primary: `{primary_agent}`")
                if cmd.bypass_stop_gates:
                    meta_parts.append("Stop-gate bypass")
                meta_str = f" *({' | '.join(meta_parts)})*"
                if cmd.assigned_agents:
                    assigned_str = ", ".join(f"`{a}`" for a in cmd.assigned_agents)
                else:
                    assigned_str = "*Available to all agents*"
                desc_part = f": {rendered_desc}" if rendered_desc else ""
                lines.append(
                    f"- **`/{cmd.id}`**{meta_str}{desc_part} | **Assigned to**: {assigned_str}"
                )
            lines.append("")

        if bp.hooks:
            lines.append("## 6. Active Runtime Guardrail Hooks")
            for hk in bp.hooks:
                lines.append(
                    f"- **`{hk.id}`** (`{hk.event}` matching `{hk.matcher}` on `{hk.target_agent}` -> `{hk.action}`): {hk.message}"
                )
            lines.append("")

        if registry.entries:
            lines.append("## 6b. Connected MCP Servers & Agent Assignments")
            for entry in registry.entries:
                srv = entry.spec
                is_remote = srv.transport in ("sse", "http") and bool(srv.url)
                endpoint = (
                    f"`{srv.url}`"
                    if is_remote
                    else f"`{' '.join([srv.command or 'npx', *srv.args])}`"
                )
                cwd_val = (srv.cwd or "").strip()
                cwd_part = f" (cwd: `{cwd_val}`)" if (not is_remote and cwd_val) else ""
                desc_part = f" — {srv.description}" if srv.description else ""
                if entry.scope == "embedded":
                    scope_note = (
                        f"embedded on `{entry.owner_agent_id}`, raw ID: `{entry.raw_id}`"
                        if entry.was_namespaced
                        else f"embedded on `{entry.owner_agent_id}`"
                    )
                    assigned_str = f"`{entry.owner_agent_id}` (embedded)"
                elif entry.scope == "memory":
                    mem_label = (
                        f"private memory `{entry.owner_memory_id}` on `{entry.owner_agent_id}`"
                        if entry.owner_agent_id
                        else f"memory store `{entry.owner_memory_id}`"
                    )
                    scope_note = (
                        f"{mem_label}, raw ID: `{entry.raw_id}`"
                        if entry.was_namespaced
                        else mem_label
                    )
                    assigned_agents = [f"`{aid}`" for aid in entry.assigned_agent_ids]
                    assigned_str = ", ".join(assigned_agents) if assigned_agents else "*Unbound*"
                else:
                    scope_note = "shared"
                    assigned_agents = [f"`{aid}`" for aid in entry.assigned_agent_ids]
                    assigned_str = ", ".join(assigned_agents) if assigned_agents else "*Unassigned (workspace-wide)*"
                lines.append(
                    f"- **`{entry.compiled_id}`** [{scope_note}] (`{srv.transport}`: {endpoint}){cwd_part}{desc_part} | **Assigned to**: {assigned_str}"
                )
            lines.append("")

        if bp.has_memory_configuration():
            lines.append("## 6c. Memory Architecture")
            if bp.auto_generate_memory_skills:
                lines.append("- **Auto-Generated Memory Skills**: Enabled (`/recall` and `/remember`)")
            has_obsidian_any = any(_is_obsidian_mcp_store(m, bp) for m in bp.memory_stores) or any(
                _is_obsidian_mcp_store(pm, bp)
                for ag in (bp.orchestrator, *bp.subagents)
                for pm in ag.private_memory
            )
            if bp.memory_stores:
                lines.append("### Shared Memory Stores")
                all_agents = [bp.orchestrator, *bp.subagents]
                for store in bp.memory_stores:
                    eff_path = resolve_effective_memory_path(store)
                    eff_mcp_id = resolve_memory_mcp_server_id(store)
                    loc_parts: List[str] = []
                    if eff_path:
                        loc_parts.append(f"path: `{eff_path}`")
                    if store.backend == "native" and store.native_scope:
                        loc_parts.append(f"scope: `{store.native_scope}`")
                    if store.backend == "mcp" and eff_mcp_id:
                        loc_parts.append(f"mcp: `{eff_mcp_id}`")
                    if store.backend == "mcp" and store.mcp_write_scope:
                        loc_parts.append(f"write_scope: `{store.mcp_write_scope}/`")
                    loc_str = f" ({', '.join(loc_parts)})" if loc_parts else ""
                    flags: List[str] = [f"flush_on_compact={store.flush_on_compact}", f"flush_on_stop={store.flush_on_stop}", f"track_in_git={store.track_in_git}"]
                    if store.backend == "file" and store.preload_in_context is not None:
                        flags.append(f"preload_in_context={store.preload_in_context}")
                    if store.max_entries is not None:
                        flags.append(f"max_entries={store.max_entries}")
                    if store.retention_policy:
                        flags.append(f"retention={store.retention_policy}")
                    bound_desc: List[str] = []
                    for ag in all_agents:
                        for b in effective_memory_bindings_for_agent(bp, ag.id):
                            if not b.is_private and b.store.id == store.id:
                                bound_desc.append(f"`{ag.id}` (`{b.access}`)")
                    access_summary = ", ".join(bound_desc) if bound_desc else "*Unbound*"
                    desc_txt = f" — {store.description.strip()}" if store.description.strip() else ""
                    lines.append(
                        f"- **`{store.id}`** (`{store.backend}`, `{store.kind}`, `{store.lifetime}`){loc_str} "
                        f"[{', '.join(flags)}]{desc_txt} | **Assigned to**: {access_summary}"
                    )
                    if store.backend == "mcp" and store.mcp_write_scope:
                        lines.append(
                            f"  - MCP server `{eff_mcp_id or 'unassigned'}` (writes scoped to `{store.mcp_write_scope}/`): "
                            f"full-store reads are allowed across the store, while all writes/edits/moves must stay inside `{store.mcp_write_scope}/` "
                            "(never use pathless active-file write tools)."
                        )

            agent_mem_rows: List[str] = []
            for ag in (bp.orchestrator, *bp.subagents):
                bindings = effective_memory_bindings_for_agent(bp, ag.id)
                if not bindings and not ag.native_memory_scope:
                    continue
                parts: List[str] = []
                if ag.native_memory_scope:
                    parts.append(f"native_scope=`{ag.native_memory_scope}`")
                for b in bindings:
                    scope_tag = "private" if b.is_private else "shared"
                    if b.resolved_path:
                        path_note = f" -> `{b.resolved_path}`"
                    elif b.store.backend == "mcp" and b.store.mcp_write_scope:
                        b_mcp_id = resolve_memory_mcp_server_id(b.store)
                        path_note = f" -> MCP server `{b_mcp_id or 'unassigned'}` / writes scoped to `{b.store.mcp_write_scope}/`"
                    else:
                        path_note = ""
                    parts.append(f"`{b.store.id}` (`{b.access}`, {scope_tag}{path_note})")
                agent_mem_rows.append(f"- **`{ag.id}`**: {'; '.join(parts)}")
            if agent_mem_rows:
                lines.append("### Agent Memory Bindings & Private Stores")
                lines.extend(agent_mem_rows)
            if bp.memory_flows:
                lines.append("### Memory-to-Memory Flows")
                for fl in bp.memory_flows:
                    exec_part = f" | **Executor**: `{fl.executor_agent_id}`" if fl.executor_agent_id else ""
                    gate_part = (
                        " | **Require Target Write on Stop**: `True`"
                        if fl.require_target_write_on_stop
                        else ""
                    )
                    instr_part = (
                        f" — {normalize_single_line(fl.instructions)}"
                        if fl.instructions.strip()
                        else ""
                    )
                    lines.append(
                        f"- **`{fl.id}`** (`{fl.source_memory_id}` -> `{fl.target_memory_id}`) "
                        f"[`{fl.flow_type}`, trigger=`{fl.trigger}`]{exec_part}{gate_part}{instr_part}"
                    )
            if has_obsidian_any:
                lines.append(
                    "- **Obsidian Vault Conventions**: Structure vault notes with YAML frontmatter (`tags`, `updated`, `author`) and `[[wikilinks]]`; honor any configured `mcp_write_scope/` folder bounds on all writes, edits, deletions, and moves/renames."
                )
            lines.append("")

        return "\n".join(lines)

    @abstractmethod
    def compile(
        self,
        blueprint: AgentArchitecture,
        run_id: str = "preview-run",
        server_url: str = "http://127.0.0.1:8765",
        workspace_dir: Optional[str] = None,
        skip_global_mcp_duplicates: bool = True,
    ) -> CompilationResult:
        """Compile blueprint into target harness files and CLI invocation commands."""
        raise NotImplementedError
