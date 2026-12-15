import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FolderInput,
  Layers,
  Loader2,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import { api } from "../api";
import type {
  DirectoryImportCommitResponse,
  DirectoryImportPreviewResponse,
  ImportHarnessOption,
} from "../types";
import { PATTERN_META } from "../utils/patterns";

interface Props {
  isOpen: boolean;
  existingBlueprintIds: string[];
  onClose: () => void;
  onImported: (res: DirectoryImportCommitResponse) => void;
}

const HARNESS_OPTIONS: Array<{ value: ImportHarnessOption; label: string; hint: string }> = [
  { value: "auto", label: "Auto-Detect (Recommended)", hint: "Inspects directory markers & topology_config.json" },
  { value: "antigravity", label: "Antigravity (AGY)", hint: "GEMINI.md + .agents/plugins/* or .agents/" },
  { value: "claude_code", label: "Claude Code", hint: "CLAUDE.md + .claude/{agents,skills,commands} + .mcp.json" },
  { value: "opencode", label: "OpenCode v1", hint: "AGENTS.md + opencode.json + .opencode/{agent,command,plugin}" },
  { value: "opencode_v2", label: "OpenCode v2", hint: "AGENTS.md + opencode.json + .opencode/{agents,commands,plugins}" },
  { value: "generic", label: "Generic Markdown / MCP", hint: "Plain AGENTS.md / CLAUDE.md / GEMINI.md + mcp.json" },
];

const HARNESS_DISPLAY: Record<string, string> = {
  antigravity: "Antigravity (AGY)",
  claude_code: "Claude Code",
  opencode: "OpenCode v1",
  opencode_v2: "OpenCode v2",
  generic: "Generic Solo",
};

const slugifyBlueprintId = (raw: string): string =>
  raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "") || "imported-architecture";

export const ImportDirectoryModal: React.FC<Props> = ({
  isOpen,
  existingBlueprintIds,
  onClose,
  onImported,
}) => {
  const [step, setStep] = useState<1 | 2>(1);
  const [directoryPath, setDirectoryPath] = useState<string>("");
  const [harness, setHarness] = useState<ImportHarnessOption>("auto");
  const [selectedPluginId, setSelectedPluginId] = useState<string>("");
  const [redactSecrets, setRedactSecrets] = useState<boolean>(true);
  const [linkSkillSourceDirs, setLinkSkillSourceDirs] = useState<boolean>(true);

  const [isScanning, setIsScanning] = useState<boolean>(false);
  const [isImporting, setIsImporting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [preview, setPreview] = useState<DirectoryImportPreviewResponse | null>(null);

  const [customName, setCustomName] = useState<string>("");
  const [customBlueprintId, setCustomBlueprintId] = useState<string>("");
  const [idTouched, setIdTouched] = useState<boolean>(false);
  const [overwrite, setOverwrite] = useState<boolean>(false);

  const [openSections, setOpenSections] = useState<{
    warnings: boolean;
    secrets: boolean;
    shellPolicies: boolean;
    files: boolean;
    yaml: boolean;
  }>({
    warnings: true,
    secrets: false,
    shellPolicies: false,
    files: false,
    yaml: false,
  });

  useEffect(() => {
    if (!isOpen) return;
    setStep(1);
    setErrorMsg(null);
    setPreview(null);
    setSelectedPluginId("");
    setOverwrite(false);
    setIdTouched(false);
    setIsScanning(false);
    setIsImporting(false);
  }, [isOpen]);

  const syncFormFromPreview = (res: DirectoryImportPreviewResponse) => {
    setPreview(res);
    setCustomName(res.blueprint.metadata.name);
    setCustomBlueprintId(res.blueprint.metadata.id);
    setIdTouched(false);
    setOverwrite(false);
    setSelectedPluginId(res.diagnostics.selected_plugin || "");
    setOpenSections({
      warnings: res.diagnostics.warnings.length > 0,
      secrets: res.diagnostics.redacted_secrets.length > 0,
      shellPolicies: false,
      files: false,
      yaml: false,
    });
  };

  const runPreviewScan = async (opts?: {
    overrideHarness?: ImportHarnessOption;
    overridePluginId?: string;
  }) => {
    const trimmedDir = directoryPath.trim();
    if (!trimmedDir) {
      setErrorMsg("Enter a project directory path to scan.");
      return;
    }
    const targetHarness = opts?.overrideHarness ?? harness;
    const targetPlugin = opts?.overridePluginId !== undefined ? opts.overridePluginId : selectedPluginId;
    setIsScanning(true);
    setErrorMsg(null);
    try {
      const res = await api.previewImportDirectory({
        directory_path: trimmedDir,
        harness: targetHarness,
        plugin_id: targetPlugin || null,
        redact_secrets: redactSecrets,
        link_skill_source_dirs: linkSkillSourceDirs,
      });
      syncFormFromPreview(res);
      if (opts?.overrideHarness) {
        setHarness(opts.overrideHarness);
      }
      setStep(2);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to scan directory.");
    } finally {
      setIsScanning(false);
    }
  };

  const effectiveConflict = useMemo(() => {
    if (!preview) return false;
    const targetId = customBlueprintId.trim();
    if (!targetId) return false;
    if (targetId === preview.blueprint.metadata.id) {
      return preview.already_exists;
    }
    return existingBlueprintIds.includes(targetId);
  }, [preview, customBlueprintId, existingBlueprintIds]);

  const embeddedMcpCount = useMemo(() => {
    if (!preview) return 0;
    const bp = preview.blueprint;
    return (
      (bp.orchestrator.embedded_mcp_servers?.length || 0) +
      bp.subagents.reduce((acc, sa) => acc + (sa.embedded_mcp_servers?.length || 0), 0)
    );
  }, [preview]);

  const shellPolicyAgents = useMemo(() => {
    if (!preview) return [];
    const bp = preview.blueprint;
    return [bp.orchestrator, ...bp.subagents].filter(
      (ag) =>
        (ag.permissions?.allowed_commands?.length || 0) > 0 ||
        (ag.permissions?.blocked_commands?.length || 0) > 0
    );
  }, [preview]);

  const handleCommitImport = async () => {
    if (!preview) return;
    const targetId = customBlueprintId.trim();
    const targetName = customName.trim();
    if (!targetId) {
      setErrorMsg("Blueprint slug ID is required.");
      return;
    }
    if (effectiveConflict && !overwrite) {
      setErrorMsg(
        `Blueprint '${targetId}' already exists. Enable 'Overwrite existing blueprint' or choose a different slug ID.`
      );
      return;
    }
    setIsImporting(true);
    setErrorMsg(null);
    try {
      const res = await api.importDirectory({
        directory_path: directoryPath.trim(),
        harness: preview.diagnostics.selected_harness,
        plugin_id: preview.diagnostics.selected_plugin || null,
        blueprint_id: targetId,
        name: targetName || null,
        overwrite,
        redact_secrets: redactSecrets,
        link_skill_source_dirs: linkSkillSourceDirs,
      });
      onImported(res);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to import architecture.");
    } finally {
      setIsImporting(false);
    }
  };

  if (!isOpen) return null;

  const patternMeta = preview ? PATTERN_META[preview.blueprint.topology.pattern] : null;

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="import-dir-modal-title"
    >
      <div className="w-full max-w-3xl max-h-[90vh] bg-slate-900 border border-slate-700 rounded-2xl shadow-2xl flex flex-col overflow-hidden text-xs">
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between gap-3 bg-slate-900/95">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="p-2 rounded-lg bg-emerald-950/80 border border-emerald-700/60 text-emerald-300 shrink-0">
              <FolderInput className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <h2 id="import-dir-modal-title" className="text-sm font-bold text-white truncate">
                Import Architecture from Directory
              </h2>
              <p className="text-[11px] text-slate-400 truncate">
                Reverse-compile Antigravity, Claude Code, OpenCode, or generic AGENTS.md folders into a studio blueprint.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
              Step {step} of 2
            </span>
            <button
              onClick={onClose}
              aria-label="Close Import Directory Modal"
              className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {errorMsg && (
            <div className="p-3 rounded-lg bg-rose-950/70 border border-rose-700/70 text-rose-200 text-xs flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {step === 1 && (
            <div className="space-y-4">
              <div>
                <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-300 mb-1.5">
                  Target Project Directory Path
                </label>
                <input
                  type="text"
                  autoFocus
                  value={directoryPath}
                  onChange={(e) => setDirectoryPath(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !isScanning) {
                      runPreviewScan();
                    }
                  }}
                  placeholder="e.g. D:\Projects\my-agent-repo or ."
                  className="w-full bg-slate-950 border border-slate-700 focus:border-emerald-500 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none"
                />
                <p className="text-[11px] text-slate-500 mt-1">
                  Accepts an absolute path or a path relative to the HarnessForge repository root.
                </p>
              </div>

              <div>
                <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-300 mb-1.5">
                  Harness Detection Mode
                </label>
                <select
                  value={harness}
                  onChange={(e) => setHarness(e.target.value as ImportHarnessOption)}
                  className="w-full bg-slate-950 border border-slate-700 focus:border-emerald-500 rounded-lg px-3 py-2 text-xs text-white focus:outline-none"
                >
                  {HARNESS_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label} — {opt.hint}
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                <label className="flex items-start gap-2.5 p-3 rounded-xl bg-slate-950/80 border border-slate-800 hover:border-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={redactSecrets}
                    onChange={(e) => setRedactSecrets(e.target.checked)}
                    className="mt-0.5 accent-emerald-500"
                  />
                  <div>
                    <div className="font-semibold text-slate-200">Redact MCP Secrets</div>
                    <div className="text-[11px] text-slate-400">
                      Replace literal keys/tokens in MCP <code className="text-emerald-300">env</code> &amp;{" "}
                      <code className="text-emerald-300">headers</code> with{" "}
                      <code className="text-emerald-300">${"{ENV_VAR}"}</code>.
                    </div>
                  </div>
                </label>

                <label className="flex items-start gap-2.5 p-3 rounded-xl bg-slate-950/80 border border-slate-800 hover:border-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={linkSkillSourceDirs}
                    onChange={(e) => setLinkSkillSourceDirs(e.target.checked)}
                    className="mt-0.5 accent-emerald-500"
                  />
                  <div>
                    <div className="font-semibold text-slate-200">Link Skill Bundle Folders</div>
                    <div className="text-[11px] text-slate-400">
                      Set <code className="text-emerald-300">source_dir</code> on multi-file skill directories
                      containing scripts or references.
                    </div>
                  </div>
                </label>
              </div>
            </div>
          )}

          {step === 2 && preview && (
            <div className="space-y-4">
              {/* Detected Harness & Plugin Switchers */}
              <div className="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">
                      Source Directory
                    </div>
                    <div className="text-[11px] font-mono text-slate-200 break-all">
                      {preview.diagnostics.source_directory}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    {preview.diagnostics.used_topology_config ? (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-950/90 border border-emerald-600/60 text-emerald-300 text-[10px] font-semibold">
                        <CheckCircle2 className="w-3 h-3" /> Lossless topology_config.json
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-950/80 border border-amber-700/60 text-amber-300 text-[10px] font-semibold">
                        <Sparkles className="w-3 h-3" /> Heuristic Inference
                      </span>
                    )}
                  </div>
                </div>

                {/* Multi-harness switcher */}
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] text-slate-400 font-medium">Harness:</span>
                  {preview.diagnostics.detected_harnesses.map((dh) => {
                    const isActive = dh === preview.diagnostics.selected_harness;
                    return (
                      <button
                        key={dh}
                        type="button"
                        disabled={isScanning}
                        onClick={() => {
                          if (!isActive) {
                            runPreviewScan({ overrideHarness: dh as ImportHarnessOption });
                          }
                        }}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold border transition-colors cursor-pointer ${
                          isActive
                            ? "bg-indigo-600/30 border-indigo-500 text-indigo-200"
                            : "bg-slate-900 border-slate-700 text-slate-400 hover:text-white hover:border-slate-500"
                        }`}
                      >
                        {HARNESS_DISPLAY[dh] || dh}
                      </button>
                    );
                  })}
                </div>

                {/* Antigravity multi-plugin switcher */}
                {preview.diagnostics.selected_harness === "antigravity" &&
                  preview.diagnostics.available_plugins.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-800/80">
                      <span className="text-[11px] text-slate-400 font-medium">Antigravity Plugin:</span>
                      {preview.diagnostics.available_plugins.length > 1 ? (
                        <select
                          value={preview.diagnostics.selected_plugin || ""}
                          disabled={isScanning}
                          onChange={(e) => {
                            const nextPlugin = e.target.value;
                            setSelectedPluginId(nextPlugin);
                            runPreviewScan({
                              overrideHarness: "antigravity",
                              overridePluginId: nextPlugin,
                            });
                          }}
                          className="bg-slate-900 border border-slate-700 rounded-md px-2.5 py-1 text-[11px] text-white focus:outline-none focus:border-indigo-500"
                        >
                          {preview.diagnostics.available_plugins.map((plg) => (
                            <option key={plg.id} value={plg.id}>
                              {plg.name} ({plg.id} v{plg.version})
                              {plg.has_topology_config ? " ★" : ""}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-200 font-mono text-[11px]">
                          {preview.diagnostics.available_plugins[0].id} v
                          {preview.diagnostics.available_plugins[0].version}
                        </span>
                      )}
                    </div>
                  )}
              </div>

              {/* Inferred Pattern & Rationale */}
              <div className="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Layers className="w-4 h-4 text-indigo-400" />
                    <span className="font-semibold text-slate-200">Topology Pattern:</span>
                    <span
                      className={`px-2 py-0.5 rounded-full border text-[11px] font-semibold ${
                        patternMeta?.accentBadge || "bg-slate-800 text-slate-200 border-slate-700"
                      }`}
                    >
                      {patternMeta?.label || preview.blueprint.topology.pattern}
                    </span>
                  </div>
                  <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                    enforcement: {preview.blueprint.topology.enforcement_mode}
                  </span>
                </div>
                {preview.diagnostics.inferred_pattern_reason && (
                  <p className="text-[11px] text-slate-400">{preview.diagnostics.inferred_pattern_reason}</p>
                )}

                {/* Discovered Entities Chips */}
                <div className="flex flex-wrap gap-1.5 pt-1">
                  <span className="px-2 py-0.5 rounded bg-indigo-950/80 border border-indigo-700/60 text-indigo-200 text-[10px] font-semibold">
                    Orchestrator: {preview.blueprint.orchestrator.id}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-cyan-950/80 border border-cyan-700/60 text-cyan-200 text-[10px] font-semibold">
                    Subagents ({preview.blueprint.subagents.length})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-teal-950/80 border border-teal-700/60 text-teal-200 text-[10px] font-semibold">
                    Roles ({preview.blueprint.roles?.length || 0})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-emerald-950/80 border border-emerald-700/60 text-emerald-200 text-[10px] font-semibold">
                    Skills ({preview.blueprint.skills.length})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-sky-950/80 border border-sky-700/60 text-sky-200 text-[10px] font-semibold">
                    Commands ({preview.blueprint.commands?.length || 0})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-amber-950/80 border border-amber-700/60 text-amber-200 text-[10px] font-semibold">
                    Hooks ({preview.blueprint.hooks.length})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-purple-950/80 border border-purple-700/60 text-purple-200 text-[10px] font-semibold">
                    Independent MCPs ({preview.blueprint.mcp_servers.length})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-fuchsia-950/80 border border-fuchsia-700/60 text-fuchsia-200 text-[10px] font-semibold">
                    Embedded MCPs ({embeddedMcpCount})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-300 text-[10px] font-semibold">
                    Edges ({preview.blueprint.topology.edges.length})
                  </span>
                  {shellPolicyAgents.length > 0 && (
                    <span
                      title={shellPolicyAgents
                        .map(
                          (ag) =>
                            `${ag.id}: ${ag.permissions?.allowed_commands?.length || 0} allow, ${ag.permissions?.blocked_commands?.length || 0} block`
                        )
                        .join("\n")}
                      className="px-2 py-0.5 rounded bg-emerald-950/80 border border-emerald-700/60 text-emerald-200 text-[10px] font-semibold"
                    >
                      Shell Rules ({shellPolicyAgents.length})
                    </span>
                  )}
                </div>
              </div>

              {/* Editable Metadata + Conflict Handling */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-300 mb-1">
                    Blueprint Name
                  </label>
                  <input
                    type="text"
                    value={customName}
                    onChange={(e) => {
                      const nextName = e.target.value;
                      setCustomName(nextName);
                      if (!idTouched) {
                        setCustomBlueprintId(slugifyBlueprintId(nextName));
                      }
                    }}
                    className="w-full bg-slate-950 border border-slate-700 focus:border-emerald-500 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-300 mb-1">
                    Blueprint Slug ID
                  </label>
                  <input
                    type="text"
                    value={customBlueprintId}
                    onChange={(e) => {
                      setIdTouched(true);
                      setCustomBlueprintId(e.target.value);
                    }}
                    className="w-full bg-slate-950 border border-slate-700 focus:border-emerald-500 rounded-lg px-3 py-1.5 text-xs text-white font-mono focus:outline-none"
                  />
                </div>
              </div>

              {effectiveConflict && (
                <div className="p-3 rounded-xl bg-amber-950/60 border border-amber-600/60 flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2 text-amber-200">
                    <ShieldAlert className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                    <div className="text-[11px]">
                      <div className="font-semibold">
                        Blueprint <code className="font-mono">{customBlueprintId.trim()}</code> already exists.
                      </div>
                      <div className="text-amber-300/80">
                        Check overwrite to update the existing YAML file, or rename the slug ID above.
                      </div>
                    </div>
                  </div>
                  <label className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-200 whitespace-nowrap cursor-pointer shrink-0">
                    <input
                      type="checkbox"
                      checked={overwrite}
                      onChange={(e) => setOverwrite(e.target.checked)}
                      className="accent-amber-500"
                    />
                    Overwrite
                  </label>
                </div>
              )}

              {/* Collapsible Diagnostics */}
              <div className="space-y-2">
                {preview.diagnostics.warnings.length > 0 && (
                  <div className="rounded-lg border border-amber-800/60 bg-amber-950/30 overflow-hidden">
                    <button
                      type="button"
                      onClick={() => setOpenSections((s) => ({ ...s, warnings: !s.warnings }))}
                      className="w-full px-3 py-2 flex items-center justify-between text-left text-[11px] font-semibold text-amber-300 hover:bg-amber-950/40 cursor-pointer"
                    >
                      <span>Warnings ({preview.diagnostics.warnings.length})</span>
                      {openSections.warnings ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                    </button>
                    {openSections.warnings && (
                      <ul className="px-3 pb-2.5 space-y-1 text-[11px] text-amber-200/90 list-disc list-inside">
                        {preview.diagnostics.warnings.map((w, i) => (
                          <li key={i}>{w}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}

                {preview.diagnostics.redacted_secrets.length > 0 && (
                  <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/25 overflow-hidden">
                    <button
                      type="button"
                      onClick={() => setOpenSections((s) => ({ ...s, secrets: !s.secrets }))}
                      className="w-full px-3 py-2 flex items-center justify-between text-left text-[11px] font-semibold text-emerald-300 hover:bg-emerald-950/40 cursor-pointer"
                    >
                      <span>Redacted Secrets ({preview.diagnostics.redacted_secrets.length})</span>
                      {openSections.secrets ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                    </button>
                    {openSections.secrets && (
                      <div className="px-3 pb-2.5 space-y-1 text-[11px] font-mono text-emerald-200/90">
                        {preview.diagnostics.redacted_secrets.map((sec, idx) => (
                          <div key={idx}>
                            [{sec.mcp_id}.{sec.field}] {sec.key} → {sec.replacement}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {shellPolicyAgents.length > 0 && (
                  <div className="rounded-lg border border-slate-800 bg-slate-950/60 overflow-hidden">
                    <button
                      type="button"
                      onClick={() =>
                        setOpenSections((s) => ({ ...s, shellPolicies: !s.shellPolicies }))
                      }
                      className="w-full px-3 py-2 flex items-center justify-between text-left text-[11px] font-semibold text-slate-200 hover:bg-slate-900 cursor-pointer"
                    >
                      <span>Shell Command Policies ({shellPolicyAgents.length})</span>
                      {openSections.shellPolicies ? (
                        <ChevronDown className="w-3.5 h-3.5" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5" />
                      )}
                    </button>
                    {openSections.shellPolicies && (
                      <div className="px-3 pb-2.5 space-y-2 border-t border-slate-800/80 pt-2">
                        {shellPolicyAgents.map((ag) => {
                          const allowed = ag.permissions?.allowed_commands || [];
                          const blocked = ag.permissions?.blocked_commands || [];
                          return (
                            <div
                              key={ag.id}
                              className="rounded-md bg-slate-900/70 border border-slate-800/80 px-2.5 py-2 space-y-1.5"
                            >
                              <div className="flex items-center justify-between gap-2 text-[11px]">
                                <span className="font-mono font-semibold text-slate-200">
                                  {ag.id}
                                </span>
                                <span className="text-[10px] text-slate-400">
                                  allow_shell={ag.permissions?.allow_shell ? "true" : "false"}
                                </span>
                              </div>
                              {allowed.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1">
                                  <span className="text-[10px] font-semibold text-emerald-300/90 mr-1">
                                    Allowed:
                                  </span>
                                  {allowed.map((cmd, idx) => (
                                    <code
                                      key={`${ag.id}-allow-${idx}`}
                                      className="px-1.5 py-0.5 rounded bg-emerald-950/80 border border-emerald-700/60 text-emerald-200 font-mono text-[10px]"
                                    >
                                      {cmd}
                                    </code>
                                  ))}
                                </div>
                              )}
                              {blocked.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1">
                                  <span className="text-[10px] font-semibold text-rose-300/90 mr-1">
                                    Blocked:
                                  </span>
                                  {blocked.map((cmd, idx) => (
                                    <code
                                      key={`${ag.id}-block-${idx}`}
                                      className="px-1.5 py-0.5 rounded bg-rose-950/80 border border-rose-700/60 text-rose-200 font-mono text-[10px]"
                                    >
                                      {cmd}
                                    </code>
                                  ))}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}

                <div className="rounded-lg border border-slate-800 bg-slate-950/60 overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setOpenSections((s) => ({ ...s, files: !s.files }))}
                    className="w-full px-3 py-2 flex items-center justify-between text-left text-[11px] font-semibold text-slate-300 hover:bg-slate-900 cursor-pointer"
                  >
                    <span>Discovered Files ({preview.diagnostics.discovered_files.length})</span>
                    {openSections.files ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  </button>
                  {openSections.files && (
                    <div className="px-3 pb-2.5 max-h-40 overflow-y-auto font-mono text-[10px] text-slate-400 space-y-0.5">
                      {preview.diagnostics.discovered_files.map((fp) => (
                        <div key={fp}>{fp}</div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-950/60 overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setOpenSections((s) => ({ ...s, yaml: !s.yaml }))}
                    className="w-full px-3 py-2 flex items-center justify-between text-left text-[11px] font-semibold text-slate-300 hover:bg-slate-900 cursor-pointer"
                  >
                    <span>YAML Preview</span>
                    {openSections.yaml ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  </button>
                  {openSections.yaml && (
                    <pre className="px-3 pb-3 max-h-60 overflow-auto font-mono text-[10px] text-slate-300 whitespace-pre">
                      {preview.raw_yaml}
                    </pre>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-slate-800 bg-slate-900/95 flex items-center justify-between gap-2">
          <div>
            {step === 2 && (
              <button
                type="button"
                onClick={() => {
                  setStep(1);
                  setErrorMsg(null);
                }}
                disabled={isScanning || isImporting}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 font-semibold cursor-pointer disabled:opacity-50"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> Back
              </button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold cursor-pointer"
            >
              Cancel
            </button>
            {step === 1 ? (
              <button
                type="button"
                onClick={() => runPreviewScan()}
                disabled={isScanning || !directoryPath.trim()}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold cursor-pointer disabled:opacity-50"
              >
                {isScanning && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Scan Directory
              </button>
            ) : (
              <button
                type="button"
                onClick={handleCommitImport}
                disabled={isImporting || isScanning || (effectiveConflict && !overwrite)}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold cursor-pointer disabled:opacity-50"
              >
                {isImporting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Import &amp; Open on Canvas
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
