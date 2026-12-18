"""Disk YAML storage manager for Architecture Blueprints and Task Specs."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
from typing import Any, List, Optional, Tuple
import yaml

from app.config import BLUEPRINTS_DIR, TASKS_DIR, ensure_directories
from app.schemas.blueprint import AgentArchitecture, compact_pattern_config_dict, validate_safe_slug_id
from app.schemas.task import TaskSpec
from app.utils.unicode import (
    read_text_sanitized,
    sanitize_surrogates,
    sanitize_unicode_data,
    yaml_safe_load_sanitized,
)


def _resolve_safe_yaml_path(base_dir: Path, raw_id: str, kind: str) -> Path:
    """Resolve `<base_dir>/<clean_id>.yaml` safely, rejecting traversal or invalid slug IDs."""
    clean_id = validate_safe_slug_id(raw_id, kind=kind)
    base_resolved = base_dir.resolve()
    candidate = (base_dir / f"{clean_id}.yaml").resolve()
    if candidate.parent != base_resolved:
        raise ValueError(f"Unsafe {kind} path resolved outside storage directory for {raw_id!r}.")
    return candidate


def _atomic_write_text(target_path: Path, content: str) -> None:
    """Write text atomically via a temporary file in the same directory and `os.replace`."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_name = tmp_file.name
            tmp_file.write(content)
            tmp_file.flush()
        os.replace(tmp_name, target_path)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def blueprint_to_yaml(blueprint: AgentArchitecture) -> str:
    data = sanitize_unicode_data(blueprint.model_dump(mode="json"))

    def _compact_mcp_server_dict(srv_dict: Any) -> None:
        if not isinstance(srv_dict, dict):
            return
        if srv_dict.get("timeout") is None:
            srv_dict.pop("timeout", None)

    def _compact_mcp_server_list(raw_list: Any) -> None:
        if not isinstance(raw_list, list):
            return
        for srv in raw_list:
            _compact_mcp_server_dict(srv)

    def _compact_memory_store_list(raw_list: Any) -> None:
        if not isinstance(raw_list, list):
            return
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            if item.get("mcp_server") is None:
                item.pop("mcp_server", None)
            else:
                _compact_mcp_server_dict(item.get("mcp_server"))
            if item.get("preload_in_context") is None:
                item.pop("preload_in_context", None)

    def _compact_command_list(raw_list: Any) -> None:
        if not isinstance(raw_list, list):
            return
        from app.commands.catalog import BUILTIN_COMMAND_IDS, normalize_command_id

        for item in raw_list:
            if not isinstance(item, dict):
                continue
            cid = normalize_command_id(str(item.get("id") or ""))
            is_builtin = cid in BUILTIN_COMMAND_IDS
            if item.get("agent") is None:
                item.pop("agent", None)
            if not item.get("assigned_agents"):
                item.pop("assigned_agents", None)
            if item.get("enabled", True) is True:
                item.pop("enabled", None)
            if item.get("bypass_stop_gates") is None:
                item.pop("bypass_stop_gates", None)
            if is_builtin:
                if not str(item.get("description") or "").strip():
                    item.pop("description", None)
                if not str(item.get("prompt") or "").strip():
                    item.pop("prompt", None)
            else:
                if item.get("description") == "":
                    item.pop("description", None)
                if item.get("prompt") == "":
                    item.pop("prompt", None)

    _compact_command_list(data.get("commands"))

    if isinstance(data.get("skills"), list):
        for sk_item in data["skills"]:
            if not isinstance(sk_item, dict):
                continue
            raw_files = sk_item.get("files")
            if not raw_files:
                sk_item.pop("files", None)
            elif isinstance(raw_files, list):
                for bf in raw_files:
                    if isinstance(bf, dict):
                        if bf.get("encoding") == "utf-8":
                            bf.pop("encoding", None)
                        if bf.get("executable") is None:
                            bf.pop("executable", None)

    _compact_mcp_server_list(data.get("mcp_servers"))

    if not data.get("memory_stores"):
        data.pop("memory_stores", None)
    else:
        _compact_memory_store_list(data.get("memory_stores"))
    if not data.get("memory_flows"):
        data.pop("memory_flows", None)
    if not data.get("auto_generate_memory_skills"):
        data.pop("auto_generate_memory_skills", None)

    def _compact_agent_memory_fields(agent_dict: Any) -> None:
        if not isinstance(agent_dict, dict):
            return
        _compact_mcp_server_list(agent_dict.get("embedded_mcp_servers"))
        if not agent_dict.get("memory_access"):
            agent_dict.pop("memory_access", None)
        if not agent_dict.get("private_memory"):
            agent_dict.pop("private_memory", None)
        else:
            _compact_memory_store_list(agent_dict.get("private_memory"))
        if agent_dict.get("native_memory_scope") is None:
            agent_dict.pop("native_memory_scope", None)

    _compact_agent_memory_fields(data.get("orchestrator"))
    if isinstance(data.get("subagents"), list):
        for sa in data["subagents"]:
            _compact_agent_memory_fields(sa)

    topo = data.get("topology")
    if isinstance(topo, dict):
        compacted_cfg = compact_pattern_config_dict(
            blueprint.topology.pattern,
            blueprint.topology.pattern_config,
        )
        if compacted_cfg:
            topo["pattern_config"] = compacted_cfg
        else:
            topo.pop("pattern_config", None)
        edges = topo.get("edges")
        if isinstance(edges, list):
            for edge in edges:
                if isinstance(edge, dict):
                    if edge.get("edge_type") == "handoff":
                        edge.pop("edge_type", None)
                    if edge.get("artifact_schema") is None:
                        edge.pop("artifact_schema", None)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def yaml_to_blueprint(raw_yaml: str) -> AgentArchitecture:
    data = yaml_safe_load_sanitized(raw_yaml)
    return AgentArchitecture.model_validate(data)


def list_blueprints() -> List[AgentArchitecture]:
    ensure_directories()
    blueprints: List[AgentArchitecture] = []
    for path in sorted(BLUEPRINTS_DIR.glob("*.yaml")):
        try:
            raw = read_text_sanitized(path)
            blueprints.append(yaml_to_blueprint(raw))
        except Exception as exc:
            print(f"[WARN] Failed to load blueprint {path}: {exc}")
    return blueprints


def get_blueprint(architecture_id: str) -> Optional[Tuple[AgentArchitecture, str, Path]]:
    ensure_directories()
    try:
        direct_path = _resolve_safe_yaml_path(BLUEPRINTS_DIR, architecture_id, "blueprint")
    except ValueError:
        return None
    clean_id = direct_path.stem
    if direct_path.exists():
        raw = read_text_sanitized(direct_path)
        return yaml_to_blueprint(raw), raw, direct_path
    for path in sorted(BLUEPRINTS_DIR.glob("*.yaml")):
        try:
            raw = read_text_sanitized(path)
            bp = yaml_to_blueprint(raw)
            if bp.metadata.id == clean_id:
                return bp, raw, path
        except Exception:
            continue
    return None


def save_blueprint(blueprint: AgentArchitecture, raw_yaml_override: Optional[str] = None) -> Tuple[AgentArchitecture, str, Path]:
    ensure_directories()
    if raw_yaml_override is not None:
        clean_override = sanitize_surrogates(raw_yaml_override)
        blueprint = yaml_to_blueprint(clean_override)
    blueprint.normalize_topology_edges()
    yaml_str = blueprint_to_yaml(blueprint)
    target_path = _resolve_safe_yaml_path(BLUEPRINTS_DIR, blueprint.metadata.id, "blueprint")
    _atomic_write_text(target_path, sanitize_surrogates(yaml_str))
    return blueprint, yaml_str, target_path


def delete_blueprint(architecture_id: str) -> bool:
    try:
        _resolve_safe_yaml_path(BLUEPRINTS_DIR, architecture_id, "blueprint")
    except ValueError:
        return False
    found = get_blueprint(architecture_id)
    if not found:
        return False
    _, _, path = found
    path.unlink(missing_ok=True)
    return True


def task_to_yaml(task: TaskSpec) -> str:
    data = sanitize_unicode_data(task.model_dump(mode="json"))
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def yaml_to_task(raw_yaml: str) -> TaskSpec:
    data = yaml_safe_load_sanitized(raw_yaml)
    return TaskSpec.model_validate(data)


def list_tasks() -> List[TaskSpec]:
    ensure_directories()
    tasks: List[TaskSpec] = []
    for path in sorted(TASKS_DIR.glob("*.yaml")):
        try:
            raw = read_text_sanitized(path)
            tasks.append(yaml_to_task(raw))
        except Exception as exc:
            print(f"[WARN] Failed to load task {path}: {exc}")
    return tasks


def get_task(task_id: str) -> Optional[Tuple[TaskSpec, str, Path]]:
    ensure_directories()
    try:
        direct_path = _resolve_safe_yaml_path(TASKS_DIR, task_id, "task")
    except ValueError:
        return None
    clean_id = direct_path.stem
    if direct_path.exists():
        raw = read_text_sanitized(direct_path)
        return yaml_to_task(raw), raw, direct_path
    for path in sorted(TASKS_DIR.glob("*.yaml")):
        try:
            raw = read_text_sanitized(path)
            t = yaml_to_task(raw)
            if t.id == clean_id:
                return t, raw, path
        except Exception:
            continue
    return None


def save_task(task: TaskSpec, raw_yaml_override: Optional[str] = None) -> Tuple[TaskSpec, str, Path]:
    ensure_directories()
    if raw_yaml_override is not None:
        clean_override = sanitize_surrogates(raw_yaml_override)
        task = yaml_to_task(clean_override)
        yaml_str = clean_override
    else:
        yaml_str = task_to_yaml(task)
    target_path = _resolve_safe_yaml_path(TASKS_DIR, task.id, "task")
    _atomic_write_text(target_path, sanitize_surrogates(yaml_str))
    return task, yaml_str, target_path


def delete_task(task_id: str) -> bool:
    try:
        _resolve_safe_yaml_path(TASKS_DIR, task_id, "task")
    except ValueError:
        return False
    found = get_task(task_id)
    if not found:
        return False
    _, _, path = found
    path.unlink(missing_ok=True)
    return True
