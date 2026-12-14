"""Harness compilers package. Provides adapter factories and compilation orchestrator."""

from __future__ import annotations

import base64
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
from typing import Any, Dict, List, Optional, Type

from app.compilers.antigravity import AntigravityAdapter
from app.compilers.base import HarnessAdapter
from app.compilers.claude_code import ClaudeCodeAdapter
from app.compilers.opencode import OpenCodeAdapter, OpenCodeV2Adapter
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    HarnessType,
    _validate_safe_relative_memory_path,
)
from app.utils.unicode import json_loads_sanitized, read_text_sanitized

_ADAPTERS: Dict[HarnessType, Type[HarnessAdapter]] = {
    "claude_code": ClaudeCodeAdapter,
    "antigravity": AntigravityAdapter,
    "opencode": OpenCodeAdapter,
    "opencode_v2": OpenCodeV2Adapter,
}


def get_adapter(harness: HarnessType) -> HarnessAdapter:
    adapter_cls = _ADAPTERS.get(harness)
    if not adapter_cls:
        raise ValueError(f"Unsupported harness: {harness}. Supported: {list(_ADAPTERS.keys())}")
    return adapter_cls()


def compile_architecture(
    blueprint: AgentArchitecture,
    harness: HarnessType,
    run_id: str = "preview-run",
    server_url: str = "http://127.0.0.1:8765",
    workspace_dir: str | None = None,
    skip_global_mcp_duplicates: bool = True,
) -> CompilationResult:
    adapter = get_adapter(harness)
    return adapter.compile(
        blueprint=blueprint,
        run_id=run_id,
        server_url=server_url,
        workspace_dir=workspace_dir,
        skip_global_mcp_duplicates=skip_global_mcp_duplicates,
    )


def _is_reparse_link(path: Path) -> bool:
    """Return True if `path` is a symlink or Windows NTFS junction (without following it)."""
    return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _remove_reparse_link(path: Path) -> None:
    """Remove a symlink or Windows directory junction without deleting its target contents."""
    try:
        path.unlink(missing_ok=True)
        return
    except OSError:
        pass
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    try:
        path.unlink(missing_ok=True)
    except OSError:
        try:
            path.rmdir()
        except FileNotFoundError:
            pass


def _force_remove_file(path: Path) -> None:
    """Remove a regular file (or reparse link), clearing Windows read-only bits if needed."""
    if _is_reparse_link(path):
        _remove_reparse_link(path)
        return
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        path.unlink(missing_ok=True)


def _force_rmtree(path: Path) -> None:
    """Recursively remove a directory tree (or unlink reparse link), clearing read-only attributes."""
    if _is_reparse_link(path):
        _remove_reparse_link(path)
        return
    if not path.is_dir():
        return

    def _handle_remove_error(func: Any, target_path: str, exc: Any) -> None:
        exc_val = exc[1] if isinstance(exc, tuple) and len(exc) >= 2 else exc
        if isinstance(exc_val, FileNotFoundError):
            return
        try:
            os.chmod(target_path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        func(target_path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_remove_error)
    else:
        shutil.rmtree(path, onerror=_handle_remove_error)


def _cleanup_path(path: Path) -> None:
    """Safely delete a reparse link, directory tree, or regular file."""
    if _is_reparse_link(path):
        _remove_reparse_link(path)
    elif path.is_dir():
        _force_rmtree(path)
    elif path.is_file() or path.exists():
        _force_remove_file(path)


def _resolve_safe_workspace_memory_path(workspace_root: Path, raw_rel: Any) -> Optional[Path]:
    """Validate and resolve a workspace-relative memory path, rejecting escapes and `.git` paths."""
    if not isinstance(raw_rel, str):
        return None
    try:
        norm = _validate_safe_relative_memory_path(raw_rel)
    except ValueError:
        return None
    if not norm:
        return None
    parts = PurePosixPath(norm).parts
    if not parts or parts[0].lower() == ".git":
        return None

    resolved_root = workspace_root.resolve()
    candidate = resolved_root / norm
    try:
        if not candidate.parent.resolve().is_relative_to(resolved_root):
            return None
    except OSError:
        return None

    if _is_reparse_link(candidate):
        return candidate
    try:
        resolved_cand = candidate.resolve()
    except OSError:
        return None
    if not resolved_cand.is_relative_to(resolved_root) or resolved_cand == resolved_root:
        return None
    return candidate


def _resolve_safe_workspace_output_path(workspace_root: Path, rel_path: str) -> Path:
    """Validate and resolve a compiled output file path strictly inside `workspace_root`."""
    if not isinstance(rel_path, str):
        raise ValueError(f"Invalid compiled output path {rel_path!r}: expected string.")
    cleaned = rel_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if (
        not cleaned
        or "\x00" in cleaned
        or cleaned.startswith("/")
        or cleaned.startswith("~")
        or re.match(r"^[A-Za-z]:", cleaned)
        or ":" in cleaned
        or PurePosixPath(cleaned).is_absolute()
    ):
        raise ValueError(
            f"Unsafe compiled output path {rel_path!r}: must be a relative path inside the workspace."
        )
    parts = cleaned.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(
            f"Unsafe compiled output path {rel_path!r}: empty, '.', or '..' segments are disallowed."
        )

    resolved_root = workspace_root.resolve()
    probe = resolved_root
    for part in parts[:-1]:
        probe = probe / part
        if _is_reparse_link(probe):
            raise ValueError(f"Unsafe compiled output path {rel_path!r}: traverses symlink/reparse directory.")
        try:
            if probe.exists() and not probe.resolve().is_relative_to(resolved_root):
                raise ValueError(f"Unsafe compiled output path {rel_path!r}: parent escapes workspace root.")
        except OSError as exc:
            raise ValueError(f"Unsafe compiled output path {rel_path!r}: {exc}") from exc

    candidate = resolved_root / cleaned
    if _is_reparse_link(candidate):
        return candidate
    try:
        resolved_cand = candidate.resolve()
    except OSError as exc:
        raise ValueError(f"Unsafe compiled output path {rel_path!r}: {exc}") from exc
    if not resolved_cand.is_relative_to(resolved_root) or resolved_cand == resolved_root:
        raise ValueError(f"Unsafe compiled output path {rel_path!r}: resolves outside workspace root.")
    return candidate


def deploy_compiled_files(
    compilation: CompilationResult,
    workspace_dir: Path,
    preserve_existing_memory: bool = True,
) -> Dict[str, List[str]]:
    """Write all compiled harness files into the target workspace directory with clean sweep of stale dirs."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    workspace_root = workspace_dir.resolve()

    files_written: List[str] = []
    preserved_memory_files: List[str] = []
    purged_memory_files: List[str] = []
    seen_written: set[str] = set()
    seen_preserved: set[str] = set()
    seen_purged: set[str] = set()

    def _record_written(rel_path: str) -> None:
        if rel_path not in seen_written:
            seen_written.add(rel_path)
            files_written.append(rel_path)

    def _record_preserved(rel_path: str) -> None:
        if rel_path not in seen_preserved:
            seen_preserved.add(rel_path)
            preserved_memory_files.append(rel_path)

    def _record_purged(rel_path: str) -> None:
        if rel_path not in seen_purged:
            seen_purged.add(rel_path)
            purged_memory_files.append(rel_path)

    if compilation.harness == "antigravity":
        # Clean purge legacy and conflicting directories
        for stale_path in (
            workspace_dir / ".agent",
            workspace_dir / ".agents" / "agents",
            workspace_dir / ".agents" / "rules",
            workspace_dir / ".agents" / "skills",
            workspace_dir / ".agents" / "hooks.json",
            workspace_dir / ".agents" / "mcp_config.json",
            workspace_dir / ".agents" / ".harness-eval",
            workspace_dir / ".agents" / "plugins" / compilation.architecture_id / "skills",
            workspace_dir / "mcp.json",
        ):
            _cleanup_path(stale_path)
        compiled_paths = {f.relative_path for f in compilation.files}
        plugin_mcp_rel = f".agents/plugins/{compilation.architecture_id}/mcp_config.json"
        if plugin_mcp_rel not in compiled_paths:
            stale_plugin_mcp = (
                workspace_dir / ".agents" / "plugins" / compilation.architecture_id / "mcp_config.json"
            )
            _cleanup_path(stale_plugin_mcp)
    elif compilation.harness == "claude_code":
        for stale_rel in (".claude/agents", ".claude/commands", ".claude/skills", ".agent"):
            _cleanup_path(workspace_dir / stale_rel)
    elif compilation.harness in ("opencode", "opencode_v2"):
        for stale_rel in (
            ".opencode/agent",
            ".opencode/agents",
            ".opencode/command",
            ".opencode/commands",
            ".opencode/plugin",
            ".opencode/plugins",
            ".opencode/skills",
            ".agent",
            "mcp.json",
        ):
            _cleanup_path(workspace_dir / stale_rel)

    if not preserve_existing_memory:
        candidate_memory_paths: List[Any] = []
        topo_cfg_path = workspace_root / ".harness-eval" / "topology_config.json"
        if not _is_reparse_link(topo_cfg_path) and topo_cfg_path.is_file():
            try:
                if (
                    topo_cfg_path.parent.resolve().is_relative_to(workspace_root)
                    and topo_cfg_path.resolve().is_relative_to(workspace_root)
                ):
                    parsed_cfg = json_loads_sanitized(read_text_sanitized(topo_cfg_path))
                    if isinstance(parsed_cfg, dict):
                        prior_paths = parsed_cfg.get("all_memory_paths")
                        if isinstance(prior_paths, list):
                            candidate_memory_paths.extend(prior_paths)
            except (OSError, ValueError, TypeError):
                pass

        candidate_memory_paths.extend(
            f.relative_path for f in compilation.files if f.preserve_if_exists
        )

        mem_dir = workspace_root / ".harness-eval" / "memory"
        mem_parent = mem_dir.parent
        mem_parent_safe = (
            mem_parent.exists()
            and not _is_reparse_link(mem_parent)
            and mem_parent.resolve().is_relative_to(workspace_root)
        )
        if mem_parent_safe:
            if _is_reparse_link(mem_dir):
                _record_purged(".harness-eval/memory")
                _remove_reparse_link(mem_dir)
            elif mem_dir.is_dir():
                for root, dirnames, filenames in os.walk(mem_dir, followlinks=False):
                    root_path = Path(root)
                    kept_dirnames: List[str] = []
                    for dname in dirnames:
                        dpath = root_path / dname
                        if _is_reparse_link(dpath):
                            _record_purged(dpath.relative_to(workspace_root).as_posix())
                        else:
                            kept_dirnames.append(dname)
                    dirnames[:] = kept_dirnames
                    for fname in filenames:
                        fpath = root_path / fname
                        _record_purged(fpath.relative_to(workspace_root).as_posix())
                _force_rmtree(mem_dir)
            elif mem_dir.is_file():
                _record_purged(".harness-eval/memory")
                _force_remove_file(mem_dir)

        for raw_rel in candidate_memory_paths:
            cand = _resolve_safe_workspace_memory_path(workspace_root, raw_rel)
            if cand is None:
                continue
            if _is_reparse_link(cand) or cand.exists():
                _record_purged(cand.relative_to(workspace_root).as_posix())
                _cleanup_path(cand)

    for compiled_file in compilation.files:
        dest = _resolve_safe_workspace_output_path(workspace_root, compiled_file.relative_path)
        if (
            preserve_existing_memory
            and compiled_file.preserve_if_exists
            and dest.exists()
            and not _is_reparse_link(dest)
        ):
            _record_preserved(compiled_file.relative_path)
            continue
        if _is_reparse_link(dest) or dest.is_dir():
            _cleanup_path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        is_binary = getattr(compiled_file, "encoding", "utf-8") == "base64"
        raw_bytes = base64.b64decode(compiled_file.content, validate=True) if is_binary else None

        def _write_dest() -> None:
            if raw_bytes is not None:
                dest.write_bytes(raw_bytes)
            else:
                dest.write_text(compiled_file.content, encoding="utf-8")

        try:
            _write_dest()
        except PermissionError:
            if dest.exists() and not _is_reparse_link(dest):
                try:
                    os.chmod(dest, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
                _write_dest()
            else:
                raise
        if os.name != "nt" and compiled_file.executable:
            try:
                os.chmod(dest, 0o755)
            except OSError:
                pass
        _record_written(compiled_file.relative_path)

    return {
        "files_written": files_written,
        "preserved_memory_files": preserved_memory_files,
        "purged_memory_files": purged_memory_files,
    }
