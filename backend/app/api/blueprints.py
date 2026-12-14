"""API endpoints for Architecture Blueprints (CRUD, Bidirectional YAML Sync, Multi-Harness Compile Preview, Direct Workspace Export)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from fastapi import APIRouter, HTTPException

from app.commands.catalog import (
    BUILTIN_COMMANDS,
    TEMPLATE_VARIABLES,
    BuiltinCommandSpec,
    CommandTemplateVariable,
    resolve_effective_commands,
)
from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import discover_and_inject_external_docs
from app.config import ROOT_DIR, settings
from app.db.database import save_run, utc_now_iso
from app.db.storage import (
    blueprint_to_yaml,
    delete_blueprint,
    get_blueprint,
    get_task,
    list_blueprints,
    list_tasks,
    save_blueprint,
    yaml_to_blueprint,
)
from app.importers import (
    DirectoryImportDiagnostics,
    ImportHarnessOption,
    import_architecture_from_directory,
    preview_import_directory,
)
from app.patterns import (
    apply_pattern_to_blueprint,
    build_blueprint_from_pattern,
    list_pattern_definitions,
)
from app.schemas.blueprint import (
    AgentArchitecture,
    CompilationResult,
    HarnessType,
    validate_safe_slug_id,
)
from app.schemas.evaluation import RunRecordSchema
from app.utils.unicode import SanitizedBaseModel


router = APIRouter(prefix="/api/blueprints", tags=["blueprints"])


class BlueprintWithYamlResponse(SanitizedBaseModel):
    blueprint: AgentArchitecture
    raw_yaml: str
    file_path: str


class SaveBlueprintRequest(SanitizedBaseModel):
    blueprint: Optional[AgentArchitecture] = None
    raw_yaml: Optional[str] = None
    previous_id: Optional[str] = None


class ExportToDirectoryRequest(SanitizedBaseModel):
    harness: HarnessType
    target_directory: str
    docs_directory: Optional[str] = None
    task_id: Optional[str] = None
    preserve_existing_memory: bool = True
    skip_global_mcp_duplicates: bool = True


class CreateFromPatternRequest(SanitizedBaseModel):
    pattern_id: str
    id: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    target_harness: HarnessType = "antigravity"
    pattern_config: Optional[Dict[str, Any]] = None
    save: bool = True
    existing_blueprint: Optional[AgentArchitecture] = None
    apply_mode: Literal["config_only", "rewire_topology", "full_scaffold"] = "full_scaffold"


class BuiltinCommandsCatalogResponse(SanitizedBaseModel):
    commands: List[BuiltinCommandSpec]
    template_variables: List[CommandTemplateVariable]


class ImportDirectoryRequest(SanitizedBaseModel):
    directory_path: str
    harness: ImportHarnessOption = "auto"
    plugin_id: Optional[str] = None
    blueprint_id: Optional[str] = None
    name: Optional[str] = None
    overwrite: bool = False
    redact_secrets: bool = True
    link_skill_source_dirs: bool = True


class ImportDirectoryPreviewResponse(SanitizedBaseModel):
    blueprint: AgentArchitecture
    raw_yaml: str
    already_exists: bool
    existing_blueprint_path: Optional[str] = None
    diagnostics: DirectoryImportDiagnostics


class ImportDirectoryCommitResponse(SanitizedBaseModel):
    blueprint: AgentArchitecture
    raw_yaml: str
    file_path: str
    action: Literal["created", "updated", "preview"]
    diagnostics: DirectoryImportDiagnostics


@router.get("", response_model=List[AgentArchitecture])
def api_list_blueprints() -> List[AgentArchitecture]:
    return list_blueprints()


@router.get("/patterns")
def api_list_patterns(include_legacy: bool = False) -> Dict[str, Any]:
    """List the 7 canonical agentic architecture patterns (and optionally legacy patterns)."""
    canonical = [p.model_dump(mode="json") for p in list_pattern_definitions(include_legacy=False)]
    legacy = (
        [
            p.model_dump(mode="json")
            for p in list_pattern_definitions(include_legacy=True)
            if p.category == "legacy"
        ]
        if include_legacy
        else []
    )
    return {
        "patterns": canonical,
        "legacy_patterns": legacy,
        "total": len(canonical),
    }


@router.post("/from-pattern", response_model=BlueprintWithYamlResponse)
def api_create_from_pattern(req: CreateFromPatternRequest) -> BlueprintWithYamlResponse:
    """Scaffold a new blueprint from a canonical pattern or apply a pattern to an existing blueprint."""
    try:
        if req.existing_blueprint is not None:
            bp = apply_pattern_to_blueprint(
                req.existing_blueprint,
                pattern_id=req.pattern_id,
                mode=req.apply_mode,
                pattern_config_overrides=req.pattern_config,
            )
            meta_updates: Dict[str, Any] = {}
            if req.id and req.id.strip():
                meta_updates["id"] = validate_safe_slug_id(req.id, kind="blueprint")
            if req.name and req.name.strip():
                meta_updates["name"] = req.name.strip()
            if req.description is not None and req.description.strip():
                meta_updates["description"] = req.description.strip()
            if meta_updates:
                bp.metadata = bp.metadata.model_copy(update=meta_updates)
        else:
            bp = build_blueprint_from_pattern(
                pattern_id=req.pattern_id,
                blueprint_id=req.id,
                name=req.name,
                description=req.description,
                target_harness=req.target_harness,
                pattern_config_overrides=req.pattern_config,
            )

        if req.save:
            saved_bp, yaml_str, path = save_blueprint(bp)
            return BlueprintWithYamlResponse(blueprint=saved_bp, raw_yaml=yaml_str, file_path=str(path))

        bp.normalize_topology_edges()
        raw_yaml = blueprint_to_yaml(bp)
        return BlueprintWithYamlResponse(blueprint=bp, raw_yaml=raw_yaml, file_path="")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid pattern request: {exc}") from exc


@router.get("/mcp-catalog")
def api_get_mcp_catalog(workspace_dir: Optional[str] = None) -> Dict[str, Any]:
    """Return built-in MCP server presets and host-detected MCP servers (from workspace or ROOT_DIR)."""
    from app.mcp.catalog import detect_host_mcp_servers, get_mcp_presets

    target_path = Path(workspace_dir) if workspace_dir and Path(workspace_dir).exists() else ROOT_DIR
    presets = get_mcp_presets()
    host_detected = detect_host_mcp_servers(target_path)

    merged: Dict[str, Dict[str, Any]] = {}
    for srv in presets:
        merged[srv.id] = {**srv.model_dump(), "source": "preset"}
    for srv in host_detected:
        merged[srv.id] = {**srv.model_dump(), "source": "host"}

    return {
        "mcp_servers": list(merged.values()),
        "presets_count": len(presets),
        "host_detected_count": len(host_detected),
    }


@router.post("/import-directory/preview", response_model=ImportDirectoryPreviewResponse)
def api_preview_import_directory(req: ImportDirectoryRequest) -> ImportDirectoryPreviewResponse:
    """Scan an existing project directory and preview the reverse-compiled AgentArchitecture blueprint."""
    try:
        preview = preview_import_directory(
            directory_path=req.directory_path,
            harness=req.harness,
            plugin_id=req.plugin_id,
            blueprint_id=req.blueprint_id,
            name=req.name,
            redact_secrets=req.redact_secrets,
            link_skill_source_dirs=req.link_skill_source_dirs,
        )
        return ImportDirectoryPreviewResponse(
            blueprint=preview.blueprint,
            raw_yaml=preview.raw_yaml,
            already_exists=preview.already_exists,
            existing_blueprint_path=preview.existing_blueprint_path,
            diagnostics=preview.diagnostics,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-directory", response_model=ImportDirectoryCommitResponse)
def api_import_directory(req: ImportDirectoryRequest) -> ImportDirectoryCommitResponse:
    """Reverse-compile an existing project directory and save the resulting blueprint to blueprints/*.yaml."""
    try:
        res = import_architecture_from_directory(
            directory_path=req.directory_path,
            harness=req.harness,
            plugin_id=req.plugin_id,
            blueprint_id=req.blueprint_id,
            name=req.name,
            overwrite=req.overwrite,
            redact_secrets=req.redact_secrets,
            link_skill_source_dirs=req.link_skill_source_dirs,
            save=True,
        )
        return ImportDirectoryCommitResponse(
            blueprint=res.blueprint,
            raw_yaml=res.raw_yaml,
            file_path=res.file_path,
            action=res.action,
            diagnostics=res.diagnostics,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/builtin-commands", response_model=BuiltinCommandsCatalogResponse)
def api_list_builtin_commands() -> BuiltinCommandsCatalogResponse:
    """List shipped built-in slash command definitions and supported template variables."""
    return BuiltinCommandsCatalogResponse(
        commands=list(BUILTIN_COMMANDS),
        template_variables=list(TEMPLATE_VARIABLES),
    )


@router.get("/{architecture_id}", response_model=BlueprintWithYamlResponse)
def api_get_blueprint(architecture_id: str) -> BlueprintWithYamlResponse:
    found = get_blueprint(architecture_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Blueprint '{architecture_id}' not found")
    bp, raw_yaml, path = found
    return BlueprintWithYamlResponse(blueprint=bp, raw_yaml=raw_yaml, file_path=str(path))


@router.post("", response_model=BlueprintWithYamlResponse)
def api_save_blueprint(req: SaveBlueprintRequest) -> BlueprintWithYamlResponse:
    try:
        if req.raw_yaml:
            parsed = yaml_to_blueprint(req.raw_yaml)
            bp, yaml_str, path = save_blueprint(parsed, raw_yaml_override=req.raw_yaml)
        elif req.blueprint:
            bp, yaml_str, path = save_blueprint(req.blueprint)
        else:
            raise ValueError("Either 'blueprint' or 'raw_yaml' must be provided")
        if req.previous_id and req.previous_id != bp.metadata.id:
            delete_blueprint(req.previous_id)
        return BlueprintWithYamlResponse(blueprint=bp, raw_yaml=yaml_str, file_path=str(path))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid architecture blueprint: {exc}") from exc


class InspectSkillDirRequest(SanitizedBaseModel):
    source_dir: str
    include_contents: bool = True


@router.post("/inspect-skill-dir")
def api_inspect_skill_dir(req: InspectSkillDirRequest) -> Dict[str, Any]:
    """Inspect a local skill directory (SKILL.md + references/, scripts/, assets/, resources/) for one-click attachment."""
    from app.compilers.base import inspect_skill_directory

    try:
        return inspect_skill_directory(req.source_dir, include_contents=req.include_contents)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ParseSkillUploadFileItem(SanitizedBaseModel):
    path: str
    content: str = ""
    encoding: Literal["utf-8", "base64"] = "utf-8"
    executable: Optional[bool] = None


class ParseSkillUploadRequest(SanitizedBaseModel):
    files: List[ParseSkillUploadFileItem]
    fallback_name: Optional[str] = None


@router.post("/parse-skill-upload")
def api_parse_skill_upload(req: ParseSkillUploadRequest) -> Dict[str, Any]:
    """Parse browser-uploaded skill bundle files into metadata, instructions, and validated SkillFileSpec items."""
    from app.compilers.base import parse_uploaded_skill_bundle

    try:
        return parse_uploaded_skill_bundle(
            [f.model_dump(mode="json") for f in req.files],
            fallback_name=req.fallback_name,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/convert-yaml", response_model=BlueprintWithYamlResponse)
def api_convert_yaml(req: SaveBlueprintRequest) -> BlueprintWithYamlResponse:
    """Two-way in-memory sync between structured JSON blueprint and raw YAML without writing to disk."""
    try:
        if req.raw_yaml:
            bp = yaml_to_blueprint(req.raw_yaml)
            return BlueprintWithYamlResponse(blueprint=bp, raw_yaml=req.raw_yaml, file_path="")
        if req.blueprint:
            raw_yaml = blueprint_to_yaml(req.blueprint)
            return BlueprintWithYamlResponse(blueprint=req.blueprint, raw_yaml=raw_yaml, file_path="")
        raise ValueError("Provide either blueprint or raw_yaml")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{architecture_id}")
def api_delete_blueprint(architecture_id: str) -> Dict[str, Any]:
    deleted = delete_blueprint(architecture_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Blueprint '{architecture_id}' not found")
    return {"deleted": True, "id": architecture_id}


class InlineCompilePreviewRequest(SanitizedBaseModel):
    blueprint: AgentArchitecture
    harness: HarnessType
    skip_global_mcp_duplicates: bool = True


@router.post("/compile-preview", response_model=CompilationResult)
def api_compile_preview_inline(req: InlineCompilePreviewRequest) -> CompilationResult:
    """Compile an in-memory blueprint (including unsaved studio edits) into native harness files for live preview."""
    return compile_architecture(
        req.blueprint,
        harness=req.harness,
        run_id="preview-run",
        skip_global_mcp_duplicates=req.skip_global_mcp_duplicates,
    )


@router.get("/{architecture_id}/compile/{harness}", response_model=CompilationResult)
def api_compile_preview(
    architecture_id: str,
    harness: HarnessType,
    skip_global_mcp_duplicates: bool = True,
) -> CompilationResult:
    found = get_blueprint(architecture_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Blueprint '{architecture_id}' not found")
    bp, _, _ = found
    return compile_architecture(
        bp,
        harness=harness,
        run_id="preview-run",
        skip_global_mcp_duplicates=skip_global_mcp_duplicates,
    )


@router.post("/{architecture_id}/export")
def api_export_to_directory(architecture_id: str, req: ExportToDirectoryRequest) -> Dict[str, Any]:
    """Compile and deploy the architecture directly into a target project directory and create a tracked RunRecord for live telemetry & evaluation."""
    found = get_blueprint(architecture_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Blueprint '{architecture_id}' not found")
    bp, _, _ = found

    raw_dir = req.target_directory.strip() or "."
    candidate = Path(raw_dir)
    target_path = candidate.resolve() if candidate.is_absolute() else (ROOT_DIR / candidate).resolve()

    # Resolve optional external documentation directory (only linked when explicitly specified)
    raw_docs = (req.docs_directory or "").strip()
    docs_path: Optional[Path] = None
    if raw_docs:
        docs_cand = Path(raw_docs)
        docs_path = (
            docs_cand.resolve() if docs_cand.is_absolute() else (ROOT_DIR / docs_cand).resolve()
        )

    # Determine best matching benchmark task for evaluating this project folder
    chosen_task_id = req.task_id
    if not chosen_task_id or (chosen_task_id == "bugfix-auth-token" and not (target_path / "token_validator.py").exists()):
        if "test_application_docs" in str(target_path) or "technical-business-analyst" in architecture_id:
            chosen_task_id = "tba-focusflow-todo-app" if get_task("tba-focusflow-todo-app") else "tba-chargeback-dispute-system"
        elif "consulting" in architecture_id:
            chosen_task_id = "consulting-saas-turnaround"
        else:
            chosen_task_id = "auto-detected-project-eval"

    task_tuple = get_task(chosen_task_id)
    task_name = (
        task_tuple[0].name
        if task_tuple
        else ("Auto-Detected Project Evaluation" if chosen_task_id == "auto-detected-project-eval" else chosen_task_id)
    )

    run_id = f"deploy-{uuid.uuid4().hex[:8]}"
    server_url = f"http://{settings.host}:{settings.port}"
    compilation = compile_architecture(
        bp,
        harness=req.harness,
        run_id=run_id,
        server_url=server_url,
        workspace_dir=str(target_path),
        skip_global_mcp_duplicates=req.skip_global_mcp_duplicates,
    )

    discovered_docs = (
        discover_and_inject_external_docs(compilation, docs_path)
        if (docs_path and docs_path.exists())
        else []
    )

    deploy_summary = deploy_compiled_files(
        compilation,
        target_path,
        preserve_existing_memory=req.preserve_existing_memory,
    )

    # Create a tracked interactive deployment RunRecord so live hook events from that folder stream to HarnessForge
    deployed_run = RunRecordSchema(
        id=run_id,
        architecture_id=bp.metadata.id,
        architecture_name=bp.metadata.name,
        architecture_version=bp.metadata.version,
        task_id=chosen_task_id,
        task_name=f"[Deployed Project: {target_path.name}] {task_name}",
        harness=req.harness,
        mode="interactive",
        status="waiting_for_user",
        sandbox_path=str(target_path),
        cli_command=compilation.interactive_launch_command,
        started_at=utc_now_iso(),
    )
    save_run(deployed_run, blueprint_snapshot=bp.model_dump(mode="json"))

    from app.compilers.base import (
        resolve_effective_skill_slug,
        resolve_effective_skills_with_memory,
    )

    effective_skills, _ = resolve_effective_skills_with_memory(
        bp, target_harness=req.harness
    )
    effective_commands = resolve_effective_commands(bp, include_disabled=False)
    installed_commands: List[str] = []
    seen_commands: set[str] = set()
    for cmd in effective_commands:
        slash_cmd = f"/{cmd.id}"
        if slash_cmd not in seen_commands:
            seen_commands.add(slash_cmd)
            installed_commands.append(slash_cmd)
    for sk in effective_skills:
        slash_sk = f"/{resolve_effective_skill_slug(sk)}"
        if slash_sk not in seen_commands:
            seen_commands.add(slash_sk)
            installed_commands.append(slash_sk)

    return {
        "exported": True,
        "run_id": run_id,
        "architecture_id": architecture_id,
        "harness": req.harness,
        "target_directory": str(target_path),
        "docs_directory": str(docs_path) if docs_path and docs_path.exists() else None,
        "discovered_docs": discovered_docs,
        "installed_agents": [bp.orchestrator.id, *[sa.id for sa in bp.subagents]],
        "installed_commands": installed_commands,
        "preserve_existing_memory": req.preserve_existing_memory,
        "files_written": deploy_summary["files_written"],
        "preserved_memory_files": deploy_summary["preserved_memory_files"],
        "purged_memory_files": deploy_summary["purged_memory_files"],
        "launch_command": compilation.interactive_launch_command,
        "skipped_global_mcps": compilation.skipped_global_mcps,
        "notes": compilation.notes,
    }
