"""Tests for Multi-File Skill Bundles (References, Scripts & Assets) across schema, compiler, importer, API, and MCP."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.compilers import compile_architecture, deploy_compiled_files
from app.compilers.base import (
    CompiledFile,
    find_missing_skill_references,
    inspect_skill_directory,
    load_skill_bundle_files,
    parse_uploaded_skill_bundle,
    read_skill_file_spec,
)
from app.db.database import init_db
from app.db.storage import blueprint_to_yaml, delete_blueprint, get_blueprint, yaml_to_blueprint
from app.importers.directory_importer import preview_import_directory
from app.main import app
from app.mcp.server import (
    _collect_blueprint_warnings,
    describe_and_build_system,
    import_skill_directory,
    mcp_server,
)
from app.schemas.blueprint import (
    AgentArchitecture,
    BlueprintMetadata,
    CompilationResult,
    MAX_SKILL_BUNDLE_BYTES,
    MAX_SKILL_FILES,
    MAX_SKILL_FILE_BYTES,
    OrchestratorSpec,
    SkillFileSpec,
    SkillSpec,
    SubagentSpec,
)

# Valid 1x1 transparent PNG bytes
PNG_1X1_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _sample_bp(skills: list[SkillSpec] | None = None, bp_id: str = "skill-bundle-arch") -> AgentArchitecture:
    return AgentArchitecture(
        metadata=BlueprintMetadata(id=bp_id, name="Skill Bundle Arch", version="1.0.0"),
        orchestrator=OrchestratorSpec(
            id="lead",
            name="Lead",
            role="Coordinator",
            system_prompt="Coordinate coder.",
        ),
        subagents=[
            SubagentSpec(
                id="coder",
                name="Coder",
                role="Developer",
                system_prompt="Implement code cleanly.",
            )
        ],
        skills=skills or [],
    )


def test_skill_file_schema_path_validation_caps_and_yaml_roundtrip():
    """Step 1: Verify relative path normalization/rejection, base64 & size caps, duplicate rejection, and zero-bloat YAML."""
    sf_norm = SkillFileSpec(path=r" .\references\api-guide.md ", content="# Guide\n")
    assert sf_norm.path == "references/api-guide.md"
    assert sf_norm.encoding == "utf-8"

    for bad_path in (
        "",
        "   ",
        "./",
        "bad\x00file.md",
        "/etc/passwd",
        "~/secret.txt",
        "C:\\Windows\\win.ini",
        "foo:bar.txt",
        "../escape.txt",
        "references/../secret.txt",
        "references//guide.md",
        ".git/config",
        "scripts/__pycache__/x.pyc",
        "assets/node_modules/pkg.json",
        ".venv/pyvenv.cfg",
        ".pytest_cache/v",
        "SKILL.md",
        "./skill.md",
    ):
        with pytest.raises((ValidationError, ValueError)):
            SkillFileSpec(path=bad_path, content="x")

    # Invalid base64 rejected
    with pytest.raises(ValidationError):
        SkillFileSpec(path="assets/bad.bin", content="not-valid-b64!!!", encoding="base64")

    # Per-file 1 MB cap (utf-8 & base64)
    with pytest.raises(ValidationError):
        SkillFileSpec(path="references/big.txt", content="a" * (MAX_SKILL_FILE_BYTES + 1))

    oversized_b64 = base64.b64encode(b"\x01" * (MAX_SKILL_FILE_BYTES + 1)).decode("ascii")
    with pytest.raises(ValidationError):
        SkillFileSpec(path="assets/big.bin", content=oversized_b64, encoding="base64")

    # Case-insensitive duplicate rejection inside SkillSpec
    with pytest.raises(ValidationError):
        SkillSpec(
            id="dup-skill",
            name="Dup Skill",
            description="Duplicate test",
            instructions="Body",
            files=[
                SkillFileSpec(path="references/Guide.md", content="a"),
                SkillFileSpec(path="references/guide.md", content="b"),
            ],
        )

    # Max 100 files cap
    with pytest.raises(ValidationError):
        SkillSpec(
            id="many-files",
            name="Many Files",
            description="Too many",
            instructions="Body",
            files=[SkillFileSpec(path=f"references/f{i}.md", content="x") for i in range(MAX_SKILL_FILES + 1)],
        )

    # Max 5 MB bundle cap (6 x 900 KB = 5.4 MB > 5 MB)
    chunk_b64 = base64.b64encode(b"x" * 900_000).decode("ascii")
    with pytest.raises(ValidationError):
        SkillSpec(
            id="huge-bundle",
            name="Huge Bundle",
            description="Too big",
            instructions="Body",
            files=[SkillFileSpec(path=f"assets/chunk_{i}.bin", content=chunk_b64, encoding="base64") for i in range(6)],
        )

    # YAML roundtrip preserves files & compacts defaults / empty lists
    png_b64 = base64.b64encode(PNG_1X1_BYTES).decode("ascii")
    bp = _sample_bp(
        skills=[
            SkillSpec(id="plain-skill", name="Plain", description="No files", instructions="Simple"),
            SkillSpec(
                id="portable-skill",
                name="Portable",
                description="With bundle",
                instructions="Use `references/spec.md`.",
                files=[
                    SkillFileSpec(path="references/spec.md", content="# Spec\n"),
                    SkillFileSpec(path="scripts/run.sh", content="#!/bin/sh\necho ok\n", executable=True),
                    SkillFileSpec(path="assets/icon.png", content=png_b64, encoding="base64"),
                ],
            ),
        ]
    )
    yaml_str = blueprint_to_yaml(bp)
    plain_block = yaml_str.split("id: plain-skill")[1].split("id: portable-skill")[0]
    assert "files:" not in plain_block
    assert "encoding: utf-8" not in yaml_str

    reloaded = yaml_to_blueprint(yaml_str)
    re_portable = next(s for s in reloaded.skills if s.id == "portable-skill")
    assert len(re_portable.files) == 3
    assert re_portable.files[2].encoding == "base64"
    assert base64.b64decode(re_portable.files[2].content) == PNG_1X1_BYTES


@pytest.mark.parametrize("harness", ["claude_code", "antigravity", "opencode", "opencode_v2"])
def test_4_harness_skill_bundle_compilation_overlay_and_binary_deploy(tmp_path: Path, harness: str):
    """Steps 2 & 3: Compile embedded + overlaid bundles across all 4 harnesses and deploy binary/text cleanly."""
    src_dir = tmp_path / "src_skill"
    (src_dir / "references").mkdir(parents=True)
    (src_dir / "SKILL.md").write_text("---\nname: overlaid\ndescription: Disk desc\n---\n\nDisk body\n", encoding="utf-8")
    (src_dir / "references" / "Guide.md").write_text("From disk (old)", encoding="utf-8")
    (src_dir / "references" / "extra.md").write_text("Disk extra", encoding="utf-8")

    png_b64 = base64.b64encode(PNG_1X1_BYTES).decode("ascii")
    standalone_sk = SkillSpec(
        id="standalone",
        name="Standalone Skill",
        description="Portable binary & script bundle",
        instructions="Read `references/api.md`, run `scripts/check.sh`, inspect `assets/logo.png`.",
        files=[
            SkillFileSpec(path="references/api.md", content="# API\n"),
            SkillFileSpec(path="scripts/check.sh", content="#!/bin/sh\nexit 0\n", executable=True),
            SkillFileSpec(path="assets/logo.png", content=png_b64, encoding="base64"),
        ],
    )
    overlay_sk = SkillSpec(
        id="overlaid",
        name="Overlaid Skill",
        description="Overlay test",
        instructions="Edited instructions using `references/guide.md` and `references/extra.md`.",
        source_dir=str(src_dir),
        files=[
            # Case-insensitive override of references/Guide.md from disk
            SkillFileSpec(path="references/guide.md", content="From embedded overlay (wins)"),
        ],
    )

    bp = _sample_bp(skills=[standalone_sk, overlay_sk])
    ws = tmp_path / f"deploy_{harness}"
    res = compile_architecture(bp, harness=harness, workspace_dir=str(ws))  # type: ignore[arg-type]

    prefix_map = {
        "claude_code": ".claude/skills",
        "antigravity": f".agents/plugins/{bp.metadata.id}/skills",
        "opencode": ".opencode/skills",
        "opencode_v2": ".opencode/skills",
    }
    sk_root = prefix_map[harness]
    fmap = {f.relative_path: f for f in res.files}

    assert f"{sk_root}/standalone/SKILL.md" in fmap
    assert f"{sk_root}/standalone/references/api.md" in fmap
    assert fmap[f"{sk_root}/standalone/scripts/check.sh"].executable is True
    assert fmap[f"{sk_root}/standalone/assets/logo.png"].encoding == "base64"

    # Overlay won over disk Guide.md and edited instructions updated SKILL.md
    assert fmap[f"{sk_root}/overlaid/references/guide.md"].content == "From embedded overlay (wins)"
    assert fmap[f"{sk_root}/overlaid/references/extra.md"].content == "Disk extra"
    assert "Edited instructions" in fmap[f"{sk_root}/overlaid/SKILL.md"].content
    assert "Disk body" not in fmap[f"{sk_root}/overlaid/SKILL.md"].content

    # Deploy and verify exact binary PNG bytes on disk
    deploy_compiled_files(res, ws)
    deployed_png = ws / sk_root / "standalone" / "assets" / "logo.png"
    assert deployed_png.read_bytes() == PNG_1X1_BYTES

    # Existing frontmatter preservation check when instructions start with `---`
    fm_sk = SkillSpec(
        id="raw-fm",
        name="Raw FM",
        description="Ignored desc",
        instructions="---\nname: raw-fm\ndescription: Exact custom frontmatter\n---\n\nCustom body\n",
        files=[SkillFileSpec(path="resources/data.json", content="{}")],
    )
    compiled_fm, eff_body = load_skill_bundle_files(fm_sk, ".claude/skills/raw-fm")
    assert compiled_fm[0].content.startswith("---\nname: raw-fm\ndescription: Exact custom frontmatter")
    assert eff_body == "Custom body"


def test_deploy_hardening_traversal_rejection_and_stale_skill_sweep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Step 3: Reject unsafe output paths (.. / drive / symlink escape), set 0o755 on POSIX, and sweep stale skill dirs."""
    ws = tmp_path / "hardened_ws"
    ws.mkdir()

    for bad_rel in ("../outside.txt", "C:/evil.txt", ".claude/skills/../../escape.txt"):
        bad_comp = CompilationResult(
            architecture_id="bad",
            architecture_version="1.0.0",
            harness="claude_code",
            files=[CompiledFile(relative_path=bad_rel, content="bad", description="bad")],
            cli_preview_command="claude",
            interactive_launch_command="claude",
        )
        with pytest.raises(ValueError):
            deploy_compiled_files(bad_comp, ws)

    # POSIX chmod verified via monkeypatch when running on Windows
    chmod_calls: list[tuple[Path, int]] = []
    real_chmod = os.chmod

    def _spy_chmod(path: Any, mode: int) -> None:
        chmod_calls.append((Path(path), mode))
        real_chmod(path, mode)

    monkeypatch.setattr("app.compilers.os.name", "posix")
    monkeypatch.setattr("app.compilers.os.chmod", _spy_chmod)

    bp = _sample_bp(
        skills=[
            SkillSpec(
                id="exec-sk",
                name="Exec Skill",
                description="Script test",
                instructions="Run `scripts/tool.sh`",
                files=[SkillFileSpec(path="scripts/tool.sh", content="#!/bin/sh\necho hi\n", executable=True)],
            )
        ]
    )
    cc_res = compile_architecture(bp, "claude_code", workspace_dir=str(ws))
    deploy_compiled_files(cc_res, ws)
    assert any(p.name == "tool.sh" and m == 0o755 for p, m in chmod_calls)

    # Stale skill cleanup across claude_code and antigravity
    stale_cc_skill = ws / ".claude" / "skills" / "obsolete-skill" / "SKILL.md"
    stale_cc_skill.parent.mkdir(parents=True, exist_ok=True)
    stale_cc_skill.write_text("old", encoding="utf-8")

    bp_no_skills = _sample_bp(skills=[])
    deploy_compiled_files(compile_architecture(bp_no_skills, "claude_code", workspace_dir=str(ws)), ws)
    assert not stale_cc_skill.exists()

    agy_stale = ws / ".agents" / "plugins" / bp_no_skills.metadata.id / "skills" / "obsolete-skill" / "SKILL.md"
    agy_stale.parent.mkdir(parents=True, exist_ok=True)
    agy_stale.write_text("old agy", encoding="utf-8")
    deploy_compiled_files(compile_architecture(bp_no_skills, "antigravity", workspace_dir=str(ws)), ws)
    assert not agy_stale.exists()


def test_inspect_skill_directory_and_parse_uploaded_skill_bundle(tmp_path: Path):
    """Step 2: Untruncated instructions >6000 chars, binary base64, ignored dirs, oversized skip, and upload root strip."""
    sk_dir = tmp_path / "deep-skill"
    (sk_dir / "references").mkdir(parents=True)
    (sk_dir / "scripts").mkdir(parents=True)
    (sk_dir / "assets").mkdir(parents=True)
    (sk_dir / ".git").mkdir()
    (sk_dir / "__pycache__").mkdir()

    long_body = "# Deep Skill\n" + ("word " * 1500)  # > 7500 chars
    assert len(long_body) > 6000
    (sk_dir / "SKILL.md").write_text(
        f"---\nname: deep-skill\ndescription: Deep bundle\n---\n\n{long_body}",
        encoding="utf-8",
    )
    (sk_dir / "references" / "notes.md").write_text("# Notes\nDetails", encoding="utf-8")
    (sk_dir / "scripts" / "check.py").write_text("print(1)\n", encoding="utf-8")
    (sk_dir / "assets" / "pixel.png").write_bytes(PNG_1X1_BYTES)
    (sk_dir / "assets" / "too_big.bin").write_bytes(b"\x00" * (MAX_SKILL_FILE_BYTES + 128))
    (sk_dir / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
    (sk_dir / "__pycache__" / "mod.pyc").write_bytes(b"\x00\x01")

    # read_skill_file_spec direct check
    png_spec, skip_err = read_skill_file_spec(sk_dir / "assets" / "pixel.png", "assets/pixel.png")
    assert skip_err is None and png_spec is not None
    assert png_spec.encoding == "base64"
    assert base64.b64decode(png_spec.content) == PNG_1X1_BYTES

    insp = inspect_skill_directory(str(sk_dir), include_contents=True)
    assert len(insp["instructions"]) > 6000
    assert len(insp["instructions_preview"]) == 6000
    assert insp["counts"] == {"references": 1, "scripts": 1, "assets": 1, "resources": 0, "other": 0}
    assert any("too_big.bin" in msg for msg in insp["skipped_files"])
    assert not any(".git" in p or "__pycache__" in p for p in insp["files"])
    b_map = {bf["path"]: bf for bf in insp["bundle_files"]}
    assert b_map["assets/pixel.png"]["encoding"] == "base64"
    assert b_map["scripts/check.py"]["executable"] is True

    # include_contents=False omits bundle_files payload
    insp_light = inspect_skill_directory(str(sk_dir), include_contents=False)
    assert insp_light["bundle_files"] == []
    assert len(insp_light["instructions"]) > 6000

    # parse_uploaded_skill_bundle strips shared root folder (e.g. `uploaded-pkg/...`)
    parsed_up = parse_uploaded_skill_bundle(
        [
            {"path": "uploaded-pkg/SKILL.md", "content": "---\nname: uploaded-pkg\ndescription: Up desc\n---\n\nBody text"},
            {"path": "uploaded-pkg/references/ref.md", "content": "# Ref\n"},
            {"path": "uploaded-pkg/assets/img.png", "content": base64.b64encode(PNG_1X1_BYTES).decode("ascii"), "encoding": "base64"},
            {"path": "uploaded-pkg/.git/config", "content": "[core]"},
            {"path": "uploaded-pkg/../evil.txt", "content": "nope"},
        ]
    )
    assert parsed_up["id"] == "uploaded-pkg"
    assert parsed_up["description"] == "Up desc"
    assert parsed_up["instructions"] == "Body text"
    assert [f["path"] for f in parsed_up["bundle_files"]] == ["assets/img.png", "references/ref.md"]
    assert any("evil.txt" in msg for msg in parsed_up["skipped_files"])

    # Bare `references/`-only upload without SKILL.md must NOT strip `references/`
    bare_up = parse_uploaded_skill_bundle(
        [{"path": "references/a.md", "content": "# A"}, {"path": "references/b.md", "content": "# B"}],
        fallback_name="bare-skill",
    )
    assert [f["path"] for f in bare_up["bundle_files"]] == ["references/a.md", "references/b.md"]


def test_directory_importer_preserves_embedded_files_without_source_dir_and_generic_skills(tmp_path: Path):
    """Step 4: Importer embeds files regardless of link_skill_source_dirs and parses generic `skills/` dirs."""
    ws = tmp_path / "portable_import_ws"
    sk_dir = ws / ".claude" / "skills" / "api-checklist"
    (sk_dir / "references").mkdir(parents=True)
    (sk_dir / "assets").mkdir(parents=True)
    (ws / "CLAUDE.md").write_text("# App Lead\nCoordinate tasks.\n", encoding="utf-8")
    (sk_dir / "SKILL.md").write_text(
        "---\nname: api-checklist\ndescription: API rules\n---\n\nCheck `references/rules.md`.\n",
        encoding="utf-8",
    )
    (sk_dir / "references" / "rules.md").write_text("# Rules\nAlways validate inputs.\n", encoding="utf-8")
    (sk_dir / "assets" / "badge.png").write_bytes(PNG_1X1_BYTES)

    prev = preview_import_directory(str(ws), harness="claude_code", link_skill_source_dirs=False)
    sk = next(s for s in prev.blueprint.skills if s.id == "api-checklist")
    assert sk.source_dir is None
    assert {f.path for f in sk.files} == {"references/rules.md", "assets/badge.png"}

    # Even after deleting the original workspace, compiling the imported blueprint preserves all files!
    import shutil

    shutil.rmtree(ws)
    compiled = compile_architecture(prev.blueprint, "opencode_v2")
    cpaths = {f.relative_path for f in compiled.files}
    assert ".opencode/skills/api-checklist/references/rules.md" in cpaths
    assert ".opencode/skills/api-checklist/assets/badge.png" in cpaths

    # Generic workspace with root `AGENTS.md` and `skills/<slug>/SKILL.md`
    gen_ws = tmp_path / "generic_skills_ws"
    (gen_ws / "skills" / "repo-guide" / "scripts").mkdir(parents=True)
    (gen_ws / "AGENTS.md").write_text("# Solo Assistant\nHelp user cleanly.\n", encoding="utf-8")
    (gen_ws / "skills" / "repo-guide" / "SKILL.md").write_text(
        "---\nname: repo-guide\ndescription: Repo scripts\n---\n\nUse `scripts/lint.sh`.\n",
        encoding="utf-8",
    )
    (gen_ws / "skills" / "repo-guide" / "scripts" / "lint.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    gen_prev = preview_import_directory(str(gen_ws), harness="generic", link_skill_source_dirs=False)
    gen_sk = next(s for s in gen_prev.blueprint.skills if s.id == "repo-guide")
    assert gen_sk.source_dir is None
    assert [f.path for f in gen_sk.files] == ["scripts/lint.sh"]


def test_find_missing_skill_references_backtick_and_markdown_links():
    """Step 2.5: Detect missing backtick and Markdown link paths across references/scripts/assets/resources."""
    bundle = [
        CompiledFile(relative_path=".claude/skills/s/references/present.md", content="ok", description="ok"),
        CompiledFile(relative_path=".claude/skills/s/scripts/ok.py", content="ok", description="ok"),
    ]
    body = (
        "Check `references/present.md`, `references/missing.md`, "
        "[Script](./scripts/missing.sh#main), [Good](scripts/ok.py), "
        "[Img](assets/diagram.png?raw=1), and `resources/schema.json`."
    )
    missing = find_missing_skill_references(bundle, body)
    assert missing == [
        "references/missing.md",
        "scripts/missing.sh",
        "assets/diagram.png",
        "resources/schema.json",
    ]


def test_api_yaml_and_mcp_skill_bundle_flows(tmp_path: Path):
    """Step 5: REST `/inspect-skill-dir`, `/parse-skill-upload`, `/api/blueprints` persistence, and MCP tools."""
    init_db()
    client = TestClient(app)

    sk_dir = tmp_path / "mcp-skill-folder"
    (sk_dir / "references").mkdir(parents=True)
    (sk_dir / "scripts").mkdir(parents=True)
    (sk_dir / "SKILL.md").write_text(
        "---\nname: api-patterns\ndescription: REST API patterns\n---\n\nUse [Guide](references/rest.md) and `scripts/check.sh`.",
        encoding="utf-8",
    )
    (sk_dir / "references" / "rest.md").write_text("# REST Guide\n", encoding="utf-8")
    (sk_dir / "scripts" / "check.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    # 1. REST inspect-skill-dir (with include_contents=True and False)
    r_insp = client.post("/api/blueprints/inspect-skill-dir", json={"source_dir": str(sk_dir), "include_contents": True})
    assert r_insp.status_code == 200
    insp_data = r_insp.json()
    assert len(insp_data["bundle_files"]) == 2

    r_light = client.post("/api/blueprints/inspect-skill-dir", json={"source_dir": str(sk_dir), "include_contents": False})
    assert r_light.status_code == 200
    assert r_light.json()["bundle_files"] == []

    # 2. REST parse-skill-upload
    r_up = client.post(
        "/api/blueprints/parse-skill-upload",
        json={
            "files": [
                {"path": "api-patterns/SKILL.md", "content": (sk_dir / "SKILL.md").read_text(encoding="utf-8")},
                {"path": "api-patterns/references/rest.md", "content": "# REST Guide\n"},
                {
                    "path": "api-patterns/assets/logo.png",
                    "content": base64.b64encode(PNG_1X1_BYTES).decode("ascii"),
                    "encoding": "base64",
                },
            ]
        },
    )
    assert r_up.status_code == 200
    up_data = r_up.json()
    assert up_data["id"] == "api-patterns"
    assert {f["path"] for f in up_data["bundle_files"]} == {"assets/logo.png", "references/rest.md"}

    # 3. REST save blueprint with SkillSpec.files & reload
    bp_id = "api-skill-bundle-save"
    try:
        bp_payload = _sample_bp(
            bp_id=bp_id,
            skills=[
                SkillSpec(
                    id="api-patterns",
                    name="API Patterns",
                    description="REST API patterns",
                    instructions=up_data["instructions"],
                    files=[SkillFileSpec.model_validate(f) for f in up_data["bundle_files"]],
                )
            ],
        ).model_dump(mode="json")
        r_save = client.post("/api/blueprints", json={"blueprint": bp_payload})
        assert r_save.status_code == 200
        loaded = get_blueprint(bp_id)
        assert loaded is not None
        assert len(loaded[0].skills[0].files) == 2
    finally:
        delete_blueprint(bp_id)

    # 4. MCP describe_and_build_system with `files` + _collect_blueprint_warnings
    mcp_bp_id = "mcp-skill-bundle-team"
    try:
        build_out = json.loads(
            describe_and_build_system(
                description="Backend API design team with embedded multi-file skill bundles.",
                target_harness="opencode_v2",
                system_id=mcp_bp_id,
                skills_json=[
                    {
                        "id": "inline-ref-skill",
                        "name": "Inline Ref Skill",
                        "description": "Has reference file",
                        "instructions": "See `references/spec.md`.",
                        "files": [{"path": "references/spec.md", "content": "# Spec\n"}],
                    }
                ],
            )
        )
        assert build_out["status"] == "success"

        # Add local skill folder via MCP `import_skill_directory`
        imp_res: Dict[str, Any] = import_skill_directory(
            architecture_id=mcp_bp_id,
            source_dir=str(sk_dir),
            embed_files=True,
            link_source_dir=False,
            assign_to_agents=["developer_architect"],
        )
        assert imp_res["status"] == "success"
        assert imp_res["skill_id"] == "api-patterns"
        assert imp_res["embedded_file_count"] == 2
        assert imp_res["source_dir"] is None

        # Verify MCP CallToolResult dispatch works too
        tool_res = asyncio.run(
            mcp_server.call_tool(
                "import_skill_directory",
                {
                    "architecture_id": mcp_bp_id,
                    "source_dir": str(sk_dir),
                    "embed_files": True,
                    "link_source_dir": False,
                },
            )
        )
        assert tool_res.is_error is False

        # _collect_blueprint_warnings catches unresolved source_dir and missing refs
        warn_bp = _sample_bp(
            skills=[
                SkillSpec(
                    id="broken-src",
                    name="Broken Source",
                    description="Missing source",
                    instructions="Check [Missing](scripts/missing.sh).",
                    source_dir=str(tmp_path / "does_not_exist_dir"),
                )
            ]
        )
        bp_warnings = _collect_blueprint_warnings(warn_bp)
        assert any("unresolved source_dir" in w for w in bp_warnings)
        assert any("scripts/missing.sh" in w for w in bp_warnings)
    finally:
        delete_blueprint(mcp_bp_id)
