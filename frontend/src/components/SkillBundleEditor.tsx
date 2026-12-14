import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  FileCode2,
  FileText,
  FolderInput,
  Image as ImageIcon,
  Link2,
  Plus,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api";
import type { SkillFileSpec, SkillSpec } from "../types";
import {
  MAX_SKILL_BUNDLE_BYTES,
  MAX_SKILL_FILES,
  decodedSkillFileBytes,
  findMissingSkillReferences,
  formatByteSize,
  isImageSkillPath,
  mimeTypeForSkillPath,
  readBrowserFileAsSkillSpec,
  readBrowserFolderToParsedSkill,
  shouldAutoExecutable,
  skillFolderCategory,
} from "../utils/skillBundle";

interface SkillBundleEditorProps {
  skill: SkillSpec;
  onUpdateSkill: (patch: Partial<SkillSpec>) => void;
  onRenameSkill: (oldId: string, rawNewId: string, extraPatch?: Partial<SkillSpec>) => void;
  onInsertReference: (relPath: string) => void;
  notify: (msg: string, tone?: "ok" | "err") => void;
}

const FOLDER_PRESETS = ["references", "scripts", "assets", "resources", "custom"] as const;
const UPLOAD_TARGET_PRESETS = ["references", "scripts", "assets", "resources", "root"] as const;

const CATEGORY_BADGE_CLASS: Record<string, string> = {
  references: "bg-indigo-950/80 text-indigo-300 border-indigo-700/60",
  scripts: "bg-amber-950/80 text-amber-300 border-amber-700/60",
  assets: "bg-cyan-950/80 text-cyan-300 border-cyan-700/60",
  resources: "bg-emerald-950/80 text-emerald-300 border-emerald-700/60",
  other: "bg-slate-800 text-slate-300 border-slate-700",
};

function sanitizeRelativeBundlePath(raw: string): string {
  return raw
    .trim()
    .replace(/\\/g, "/")
    .replace(/^(?:\.\/)+/, "")
    .replace(/^\/+/, "");
}

function starterContentForPath(relPath: string): string {
  const low = relPath.toLowerCase();
  if (low.endsWith(".sh")) return "#!/usr/bin/env bash\nset -euo pipefail\n\n";
  if (low.endsWith(".py")) return "#!/usr/bin/env python3\n\ndef main() -> None:\n    pass\n\nif __name__ == \"__main__\":\n    main()\n";
  if (low.endsWith(".json")) return "{\n  \n}\n";
  return `# ${relPath.split("/").pop() || relPath}\n\n`;
}

export const SkillBundleEditor: React.FC<SkillBundleEditorProps> = ({
  skill,
  onUpdateSkill,
  onRenameSkill,
  onInsertReference,
  notify,
}) => {
  const bundleFiles = useMemo(() => skill.files || [], [skill.files]);
  const missingRefs = useMemo(
    () => findMissingSkillReferences(skill.instructions || "", bundleFiles),
    [skill.instructions, bundleFiles]
  );

  const [selectedFilePath, setSelectedFilePath] = useState<string>("");
  const [keepLinkedToDisk, setKeepLinkedToDisk] = useState<boolean>(Boolean(skill.source_dir));
  const [isImporting, setIsImporting] = useState<boolean>(false);

  const [showNewFileBar, setShowNewFileBar] = useState<boolean>(false);
  const [newFolderPreset, setNewFolderPreset] = useState<(typeof FOLDER_PRESETS)[number]>("references");
  const [newFileName, setNewFileName] = useState<string>("");
  const [uploadFolderPreset, setUploadFolderPreset] = useState<(typeof UPLOAD_TARGET_PRESETS)[number]>("references");
  const [draftPath, setDraftPath] = useState<string>("");

  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const uploadFilesInputRef = useRef<HTMLInputElement | null>(null);

  const attachFolderInputRef = (el: HTMLInputElement | null) => {
    folderInputRef.current = el;
    if (el) {
      (el as HTMLInputElement & { webkitdirectory?: boolean }).webkitdirectory = true;
    }
  };

  useEffect(() => {
    setKeepLinkedToDisk(Boolean(skill.source_dir));
  }, [skill.id, skill.source_dir]);

  useEffect(() => {
    if (bundleFiles.length === 0) {
      setSelectedFilePath("");
      return;
    }
    if (!bundleFiles.some((f) => f.path === selectedFilePath)) {
      setSelectedFilePath(bundleFiles[0].path);
    }
  }, [skill.id, bundleFiles, selectedFilePath]);

  const activeFile = useMemo(
    () => bundleFiles.find((f) => f.path === selectedFilePath) || null,
    [bundleFiles, selectedFilePath]
  );

  useEffect(() => {
    setDraftPath(activeFile?.path || "");
  }, [activeFile?.path]);

  const totalBundleBytes = useMemo(
    () => bundleFiles.reduce((sum, f) => sum + decodedSkillFileBytes(f), 0),
    [bundleFiles]
  );

  const updateFiles = (nextFiles: SkillFileSpec[]) => {
    onUpdateSkill({ files: nextFiles });
  };

  const handleBrowserFolderChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;
    setIsImporting(true);
    try {
      const { parsed, skippedFiles } = await readBrowserFolderToParsedSkill(fileList);
      onRenameSkill(skill.id, parsed.id || skill.id, {
        name: parsed.name || skill.name,
        description: parsed.description || skill.description,
        instructions: parsed.instructions || parsed.instructions_preview || skill.instructions,
        files: parsed.bundle_files,
        source_dir: null,
      });
      if (parsed.bundle_files.length > 0) {
        setSelectedFilePath(parsed.bundle_files[0].path);
      }
      setKeepLinkedToDisk(false);
      notify(
        `Embedded '/${parsed.id}' (${parsed.bundle_files.length} bundle files: ${parsed.counts.references} refs, ${parsed.counts.scripts} scripts, ${parsed.counts.assets + parsed.counts.resources} assets/resources)`
      );
      if (skippedFiles.length > 0) {
        notify(`Skipped ${skippedFiles.length} item(s): ${skippedFiles[0]}`, "err");
      }
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : "Failed to import skill folder", "err");
    } finally {
      setIsImporting(false);
      e.target.value = "";
    }
  };

  const handleLocalPathImport = async () => {
    const dir = (skill.source_dir || "").trim();
    if (!dir) {
      notify("Enter a local host skill folder path first.", "err");
      return;
    }
    setIsImporting(true);
    try {
      const info = await api.inspectSkillDir(dir, true);
      const importedFiles = info.bundle_files || [];
      onRenameSkill(skill.id, info.id || skill.id, {
        name: info.name || skill.name,
        description: info.description || skill.description,
        instructions: info.instructions || info.instructions_preview || skill.instructions,
        files: importedFiles,
        source_dir: keepLinkedToDisk ? info.source_dir : null,
      });
      if (importedFiles.length > 0) {
        setSelectedFilePath(importedFiles[0].path);
      }
      notify(
        `${keepLinkedToDisk ? "Linked & embedded" : "Embedded"} '/${info.id}' (${importedFiles.length} supporting file(s))`
      );
      if ((info.skipped_files || []).length > 0) {
        notify(`Skipped ${info.skipped_files!.length} item(s): ${info.skipped_files![0]}`, "err");
      }
    } catch (err: unknown) {
      notify(err instanceof Error ? err.message : "Failed to inspect skill folder", "err");
    } finally {
      setIsImporting(false);
    }
  };

  const handleCreateStubFile = (rawPath: string) => {
    const clean = sanitizeRelativeBundlePath(rawPath);
    if (!clean || clean.includes("..") || clean.toLowerCase() === "skill.md") {
      notify("Provide a valid relative path (not SKILL.md and no '..').", "err");
      return;
    }
    if (bundleFiles.some((f) => f.path.toLowerCase() === clean.toLowerCase())) {
      setSelectedFilePath(bundleFiles.find((f) => f.path.toLowerCase() === clean.toLowerCase())!.path);
      notify(`File '${clean}' already exists.`, "err");
      return;
    }
    if (bundleFiles.length >= MAX_SKILL_FILES) {
      notify(`Maximum ${MAX_SKILL_FILES} files per skill reached.`, "err");
      return;
    }
    const stub: SkillFileSpec = {
      path: clean,
      content: starterContentForPath(clean),
      encoding: "utf-8",
      executable: shouldAutoExecutable(clean) ? true : undefined,
    };
    const next = [...bundleFiles, stub];
    updateFiles(next);
    setSelectedFilePath(clean);
    notify(`Created '${clean}'`);
  };

  const handleConfirmNewFile = () => {
    const rawName = sanitizeRelativeBundlePath(newFileName);
    if (!rawName) {
      notify("Enter a filename.", "err");
      return;
    }
    const targetPath =
      newFolderPreset === "custom"
        ? rawName
        : rawName.includes("/")
          ? rawName
          : `${newFolderPreset}/${rawName}`;
    handleCreateStubFile(targetPath);
    setNewFileName("");
    setShowNewFileBar(false);
  };

  const handleUploadIndividualFiles = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;
    const nextFiles = [...bundleFiles];
    let runningBytes = totalBundleBytes;
    let addedCount = 0;
    let firstAddedPath: string | null = null;
    const skipped: string[] = [];

    for (const file of Array.from(fileList)) {
      const baseName = sanitizeRelativeBundlePath(file.name);
      if (!baseName || baseName.toLowerCase() === "skill.md") {
        skipped.push(file.name);
        continue;
      }
      const targetPath =
        uploadFolderPreset === "root" ? baseName : `${uploadFolderPreset}/${baseName}`;

      const { spec, skipReason, byteSize } = await readBrowserFileAsSkillSpec(file, targetPath);
      if (!spec) {
        skipped.push(skipReason || file.name);
        continue;
      }
      const existingIdx = nextFiles.findIndex((f) => f.path.toLowerCase() === spec.path.toLowerCase());
      const prevBytes = existingIdx >= 0 ? decodedSkillFileBytes(nextFiles[existingIdx]) : 0;
      if (existingIdx < 0 && nextFiles.length >= MAX_SKILL_FILES) {
        skipped.push(`${spec.path} (max ${MAX_SKILL_FILES} files)`);
        continue;
      }
      if (runningBytes - prevBytes + byteSize > MAX_SKILL_BUNDLE_BYTES) {
        skipped.push(`${spec.path} (exceeds 5 MB cap)`);
        continue;
      }
      runningBytes = runningBytes - prevBytes + byteSize;
      if (existingIdx >= 0) {
        nextFiles[existingIdx] = spec;
      } else {
        nextFiles.push(spec);
      }
      addedCount += 1;
      if (!firstAddedPath) firstAddedPath = spec.path;
    }

    if (addedCount > 0) {
      updateFiles(nextFiles);
      if (firstAddedPath) setSelectedFilePath(firstAddedPath);
      notify(`Added ${addedCount} file(s) to skill bundle.`);
    }
    if (skipped.length > 0) {
      notify(`Skipped: ${skipped.join("; ")}`, "err");
    }
    e.target.value = "";
  };

  const handleDeleteFile = (pathToRemove: string) => {
    const next = bundleFiles.filter((f) => f.path !== pathToRemove);
    updateFiles(next);
    if (selectedFilePath === pathToRemove) {
      setSelectedFilePath(next[0]?.path || "");
    }
  };

  const handleActiveFilePathCommit = () => {
    if (!activeFile) return;
    const cleaned = sanitizeRelativeBundlePath(draftPath);
    if (!cleaned || cleaned.includes("..") || cleaned.toLowerCase() === "skill.md") {
      setDraftPath(activeFile.path);
      notify("Invalid relative path.", "err");
      return;
    }
    if (
      cleaned.toLowerCase() !== activeFile.path.toLowerCase() &&
      bundleFiles.some((f) => f.path.toLowerCase() === cleaned.toLowerCase())
    ) {
      setDraftPath(activeFile.path);
      notify(`Another bundled file already uses '${cleaned}'.`, "err");
      return;
    }
    if (cleaned === activeFile.path) return;
    const next = bundleFiles.map((f) =>
      f.path === activeFile.path
        ? { ...f, path: cleaned, executable: f.executable ?? (shouldAutoExecutable(cleaned) ? true : undefined) }
        : f
    );
    updateFiles(next);
    setSelectedFilePath(cleaned);
  };

  return (
    <div className="p-2.5 rounded-xl bg-slate-950 border border-emerald-800/60 space-y-2.5 text-xs">
      {/* Header + Browser Folder Import */}
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">
            Skill Bundle ({bundleFiles.length} file{bundleFiles.length === 1 ? "" : "s"} · {formatByteSize(totalBundleBytes)})
          </div>
          <div className="text-[10px] text-slate-400">
            Portable <code className="text-cyan-300">references/</code>, <code className="text-amber-300">scripts/</code>, <code className="text-emerald-300">assets/</code> stored directly in blueprint
          </div>
        </div>
        <input
          ref={attachFolderInputRef}
          type="file"
          multiple
          onChange={handleBrowserFolderChange}
          className="hidden"
        />
        <button
          type="button"
          disabled={isImporting}
          onClick={() => folderInputRef.current?.click()}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold text-[11px] cursor-pointer shrink-0"
          title="Pick a local skill folder from your browser to embed SKILL.md + supporting files"
        >
          <FolderInput className="w-3.5 h-3.5" />
          Browse Folder
        </button>
      </div>

      {/* Host Local Path Import */}
      <div className="space-y-1.5 pt-1 border-t border-slate-800/80">
        <div className="flex items-center gap-1.5">
          <input
            placeholder="Host folder path (e.g. D:/MySkills/react-expert)"
            value={skill.source_dir || ""}
            onChange={(e) => onUpdateSkill({ source_dir: e.target.value || null })}
            className="flex-1 bg-slate-900 border border-slate-800 rounded-lg px-2 py-1.5 font-mono text-[11px] text-emerald-200"
          />
          <button
            type="button"
            disabled={isImporting}
            onClick={handleLocalPathImport}
            className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold text-[11px] cursor-pointer shrink-0"
            title="Inspect local path and embed SKILL.md + supporting files into this skill"
          >
            Import &amp; Embed
          </button>
        </div>
        <label className="inline-flex items-center gap-1.5 text-[10px] text-slate-400 cursor-pointer">
          <input
            type="checkbox"
            checked={keepLinkedToDisk}
            onChange={(e) => {
              const checked = e.target.checked;
              setKeepLinkedToDisk(checked);
              if (!checked && skill.source_dir) {
                onUpdateSkill({ source_dir: null });
              }
            }}
            className="accent-emerald-500"
          />
          Keep <code className="text-slate-300">source_dir</code> linked to disk after import
        </label>
      </div>

      {/* Missing References Banner */}
      {missingRefs.length > 0 && (
        <div className="p-2 rounded-lg bg-amber-950/35 border border-amber-700/60 space-y-1.5">
          <div className="flex items-center gap-1.5 text-[10px] font-semibold text-amber-300">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            Missing bundled file(s) referenced in SKILL.md ({missingRefs.length}):
          </div>
          <div className="flex flex-wrap gap-1.5">
            {missingRefs.map((refPath) => (
              <div
                key={refPath}
                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-900 border border-amber-700/50 text-[10px] font-mono text-amber-200"
              >
                <span>{refPath}</span>
                <button
                  type="button"
                  onClick={() => handleCreateStubFile(refPath)}
                  className="px-1 py-0.2 rounded bg-amber-600 hover:bg-amber-500 text-white font-sans font-semibold text-[9px] cursor-pointer"
                >
                  + Create
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Actions Row: + New File & + Upload Files */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 pt-1 border-t border-slate-800/80">
        <button
          type="button"
          onClick={() => setShowNewFileBar((v) => !v)}
          className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-900 hover:bg-slate-800 border border-slate-700 text-emerald-300 text-[10px] font-semibold cursor-pointer"
        >
          <Plus className="w-3 h-3" /> New File
        </button>

        <div className="flex items-center gap-1">
          <select
            value={uploadFolderPreset}
            onChange={(e) => setUploadFolderPreset(e.target.value as (typeof UPLOAD_TARGET_PRESETS)[number])}
            aria-label="Target folder for uploaded files"
            className="bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[10px] font-mono text-slate-300"
          >
            <option value="references">references/</option>
            <option value="scripts">scripts/</option>
            <option value="assets">assets/</option>
            <option value="resources">resources/</option>
            <option value="root">(root)</option>
          </select>
          <input
            ref={uploadFilesInputRef}
            type="file"
            multiple
            onChange={handleUploadIndividualFiles}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => uploadFilesInputRef.current?.click()}
            className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-900 hover:bg-slate-800 border border-slate-700 text-cyan-300 text-[10px] font-semibold cursor-pointer"
          >
            <Upload className="w-3 h-3" /> Upload Files
          </button>
        </div>
      </div>

      {/* Inline New File Creator */}
      {showNewFileBar && (
        <div className="flex items-center gap-1.5 p-1.5 rounded-lg bg-slate-900 border border-slate-700">
          <select
            value={newFolderPreset}
            onChange={(e) => setNewFolderPreset(e.target.value as (typeof FOLDER_PRESETS)[number])}
            className="bg-slate-950 border border-slate-700 rounded px-1.5 py-1 text-[10px] font-mono text-cyan-300"
          >
            <option value="references">references/</option>
            <option value="scripts">scripts/</option>
            <option value="assets">assets/</option>
            <option value="resources">resources/</option>
            <option value="custom">custom path</option>
          </select>
          <input
            placeholder={newFolderPreset === "custom" ? "docs/guide.md" : "guide.md"}
            value={newFileName}
            onChange={(e) => setNewFileName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleConfirmNewFile();
              }
            }}
            className="flex-1 bg-slate-950 border border-slate-700 rounded px-2 py-1 font-mono text-[11px] text-white"
          />
          <button
            type="button"
            onClick={handleConfirmNewFile}
            className="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-[10px] cursor-pointer"
          >
            Add
          </button>
        </div>
      )}

      {/* Bundled Files Tree / List */}
      {bundleFiles.length === 0 ? (
        <div className="p-2.5 rounded-lg bg-slate-900/60 border border-dashed border-slate-800 text-[10px] text-slate-400 text-center">
          No bundled supporting files yet. Use <strong>Browse Folder</strong>, <strong>Import &amp; Embed</strong>, <strong>New File</strong>, or <strong>Upload Files</strong>.
        </div>
      ) : (
        <div className="space-y-1 max-h-40 overflow-y-auto pr-0.5">
          {bundleFiles.map((bf) => {
            const cat = skillFolderCategory(bf.path);
            const isSelected = activeFile?.path === bf.path;
            const sizeLabel = formatByteSize(decodedSkillFileBytes(bf));
            return (
              <div
                key={bf.path}
                onClick={() => setSelectedFilePath(bf.path)}
                className={`flex items-center justify-between gap-1.5 px-2 py-1 rounded-lg border cursor-pointer transition-colors ${
                  isSelected
                    ? "bg-indigo-950/50 border-indigo-500/70 text-white"
                    : "bg-slate-900/70 border-slate-800 text-slate-300 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  {bf.encoding === "base64" ? (
                    <ImageIcon className="w-3 h-3 text-cyan-400 shrink-0" />
                  ) : bf.executable ? (
                    <FileCode2 className="w-3 h-3 text-amber-400 shrink-0" />
                  ) : (
                    <FileText className="w-3 h-3 text-indigo-400 shrink-0" />
                  )}
                  <span className="font-mono text-[10px] truncate">{bf.path}</span>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <span className={`px-1 py-0.2 rounded border text-[9px] font-semibold ${CATEGORY_BADGE_CLASS[cat]}`}>
                    {cat}
                  </span>
                  <span className="text-[9px] font-mono text-slate-400">{sizeLabel}</span>
                  {bf.encoding === "base64" && (
                    <span className="px-1 py-0.2 rounded bg-cyan-950 border border-cyan-700/60 text-cyan-300 text-[8px] font-bold">
                      B64
                    </span>
                  )}
                  {bf.executable && (
                    <span className="px-1 py-0.2 rounded bg-amber-950 border border-amber-700/60 text-amber-300 text-[8px] font-bold">
                      EXEC
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDeleteFile(bf.path);
                    }}
                    className="p-0.5 text-slate-500 hover:text-rose-400 cursor-pointer"
                    title={`Delete ${bf.path}`}
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Inline File Editor / Binary Asset Previewer */}
      {activeFile && (
        <div className="p-2 rounded-lg bg-slate-900 border border-slate-800 space-y-2">
          <div className="flex items-center gap-1.5">
            <input
              value={draftPath}
              onChange={(e) => setDraftPath(e.target.value)}
              onBlur={handleActiveFilePathCommit}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  handleActiveFilePathCommit();
                }
              }}
              className="flex-1 bg-slate-950 border border-slate-700 rounded px-2 py-1 font-mono text-[10px] text-cyan-200"
              title="Relative path inside the skill bundle (press Enter or blur to rename)"
            />
            <button
              type="button"
              onClick={() => onInsertReference(activeFile.path)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-indigo-950/90 hover:bg-indigo-900 border border-indigo-700/70 text-indigo-200 text-[10px] font-semibold cursor-pointer shrink-0"
              title="Insert link to this file into SKILL.md instructions"
            >
              <Link2 className="w-3 h-3" /> Insert Link
            </button>
          </div>

          {activeFile.encoding === "base64" ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between text-[10px] text-slate-400">
                <span>
                  Binary asset · <code className="text-cyan-300">{mimeTypeForSkillPath(activeFile.path)}</code> ·{" "}
                  {formatByteSize(decodedSkillFileBytes(activeFile))}
                </span>
                <a
                  href={`data:${mimeTypeForSkillPath(activeFile.path)};base64,${activeFile.content}`}
                  download={activeFile.path.split("/").pop() || "asset.bin"}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-cyan-300 font-semibold"
                >
                  <Download className="w-3 h-3" /> Download
                </a>
              </div>
              {isImageSkillPath(activeFile.path) && (
                <div className="p-2 rounded bg-slate-950 border border-slate-800 flex items-center justify-center">
                  <img
                    src={`data:${mimeTypeForSkillPath(activeFile.path)};base64,${activeFile.content}`}
                    alt={activeFile.path}
                    className="max-h-36 max-w-full object-contain rounded"
                  />
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="inline-flex items-center gap-1.5 text-[10px] text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(activeFile.executable)}
                    onChange={(e) => {
                      const next = bundleFiles.map((f) =>
                        f.path === activeFile.path
                          ? { ...f, executable: e.target.checked ? true : undefined }
                          : f
                      );
                      updateFiles(next);
                    }}
                    className="accent-amber-500"
                  />
                  Executable script (chmod +x on POSIX deploy)
                </label>
                <button
                  type="button"
                  onClick={() => handleDeleteFile(activeFile.path)}
                  className="text-[10px] text-rose-400 hover:text-rose-300 cursor-pointer"
                >
                  Delete File
                </button>
              </div>
              <textarea
                rows={7}
                value={activeFile.content}
                onChange={(e) => {
                  const val = e.target.value;
                  const next = bundleFiles.map((f) =>
                    f.path === activeFile.path ? { ...f, content: val } : f
                  );
                  updateFiles(next);
                }}
                className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2 font-mono text-[11px] text-slate-200 leading-relaxed"
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
};
