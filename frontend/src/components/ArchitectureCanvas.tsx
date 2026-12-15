import React, { useCallback, useEffect, useMemo, useRef } from "react";
import {
  ReactFlow,
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  MiniMap,
  Panel,
  getBezierPath,
  useNodesState,
  useEdgesState,
  MarkerType,
  type Node,
  type Edge,
  type EdgeProps,
  type Connection,
  Handle,
  Position,
} from "@xyflow/react";
import {
  AlertTriangle,
  Bot,
  Cpu,
  Database,
  Globe,
  Layers,
  ShieldAlert,
  Sparkles,
  UserCheck,
  Wrench,
  Lock,
  Terminal,
} from "lucide-react";
import type {
  AgentArchitecture,
  BuiltinCommandSpec,
  EdgeType,
  HarnessModelsConfig,
  HarnessType,
  MCPServerSpec,
  MemoryBackend,
  MemoryFlowTrigger,
  MemoryFlowType,
  MemoryKind,
  MemoryLifetime,
  NativeMemoryScope,
} from "../types";
import { canonicalModelHarness } from "../types";
import {
  DEFAULT_BUILTIN_COMMANDS,
  getAgentAssignedCommands,
  removeAgentFromCommands,
} from "../utils/commandScope";
import { getAgentsConnectedToIndependentMcp } from "../utils/mcpScope";
import {
  createDefaultMemoryFlow,
  defaultResolvedMemoryPath,
  getAgentMemoryBinding,
  getAgentPrivateMemories,
  getAgentsBoundToMemory,
  getMemoryStorageBadgeLabel,
  removeMcpServerFromBlueprint,
  removeMemoryFlow,
  removeSharedMemoryStore,
  setAgentMemoryAccess,
  updateSharedMemoryStore,
  upsertMemoryFlow,
} from "../utils/memoryScope";
import {
  PATTERN_META,
  deriveNodePatternBadge,
  formatPatternCapabilitySummary,
  getEdgeVisualConfig,
} from "../utils/patterns";
import { getEffectiveRoleDescription, getRoleForSubagent } from "../utils/roles";

const FIT_VIEW_OPTIONS = { padding: 0.22 } as const;

export type CanvasNodeKind =
  | "orchestrator"
  | "subagent"
  | "skill"
  | "hook"
  | "mcp"
  | "memory";

export function makeCanvasNodeKey(kind: CanvasNodeKind, id: string): string {
  return `${kind}:${id}`;
}

export function parseCanvasNodeKey(key: string): { kind: CanvasNodeKind | null; id: string } {
  const prefixes: CanvasNodeKind[] = [
    "orchestrator",
    "subagent",
    "skill",
    "hook",
    "mcp",
    "memory",
  ];
  for (const kind of prefixes) {
    const prefix = `${kind}:`;
    if (key.startsWith(prefix)) {
      return { kind, id: key.slice(prefix.length) };
    }
  }
  return { kind: null, id: key };
}

interface AgentMcpBindingItem {
  id: string;
  transport: "stdio" | "sse" | "http" | "missing";
  summary: string;
  cwd?: string | null;
}

interface CustomNodeData extends Record<string, unknown> {
  label: string;
  nodeType: CanvasNodeKind;
  nodeTypeLabelOverride?: string | null;
  patternBadge?: string | null;
  subtitle: string;
  roleId?: string | null;
  roleName?: string | null;
  roleMissing?: boolean;
  model?: string;
  resolvedModel?: string;
  allowWrite?: boolean;
  allowShell?: boolean;
  allowNetwork?: boolean;
  allowedCommands?: string[];
  blockedCommands?: string[];
  toolsCount?: number;
  connectedAgentsCount?: number;
  assignedCommands?: string[];
  mcpBindings?: AgentMcpBindingItem[];
  privateMemoryCount?: number;
  nativeMemoryScope?: NativeMemoryScope | null;
  memoryBackend?: MemoryBackend;
  memoryKind?: MemoryKind;
  memoryLifetime?: MemoryLifetime;
  memoryResolvedPath?: string | null;
  memoryStorageLabel?: string | null;
  memoryHasInlineMcp?: boolean;
  memoryMcpServerId?: string | null;
  memoryMcpWriteScope?: string | null;
  onSelectAgentMcp?: (agentCanvasKey: string, mcpId: string) => void;
  skillBundleBadge?: string | null;
  canvasKey?: string;
  isActive?: boolean;
  isSelected?: boolean;
}

interface PatternEdgeData extends Record<string, unknown> {
  labelText: string;
  edgeType: EdgeType;
  artifactSchema?: string | null;
  badgeText?: string;
  labelColor?: string;
  curveOffset: number;
  stroke: string;
  strokeDasharray?: string;
}

function areMcpBindingsEqual(
  a?: AgentMcpBindingItem[],
  b?: AgentMcpBindingItem[]
): boolean {
  if (a === b) return true;
  const listA = a || [];
  const listB = b || [];
  if (listA.length !== listB.length) return false;
  for (let i = 0; i < listA.length; i++) {
    if (
      listA[i].id !== listB[i].id ||
      listA[i].transport !== listB[i].transport ||
      listA[i].summary !== listB[i].summary ||
      (listA[i].cwd || null) !== (listB[i].cwd || null)
    ) {
      return false;
    }
  }
  return true;
}

function areStringArraysEqual(a?: string[], b?: string[]): boolean {
  if (a === b) return true;
  const listA = a || [];
  const listB = b || [];
  if (listA.length !== listB.length) return false;
  for (let i = 0; i < listA.length; i++) {
    if (listA[i] !== listB[i]) return false;
  }
  return true;
}

function areNodeDataEqual(a: CustomNodeData, b: CustomNodeData): boolean {
  return (
    a.label === b.label &&
    a.nodeType === b.nodeType &&
    (a.nodeTypeLabelOverride || null) === (b.nodeTypeLabelOverride || null) &&
    (a.patternBadge || null) === (b.patternBadge || null) &&
    a.subtitle === b.subtitle &&
    (a.roleId || null) === (b.roleId || null) &&
    (a.roleName || null) === (b.roleName || null) &&
    Boolean(a.roleMissing) === Boolean(b.roleMissing) &&
    a.model === b.model &&
    a.resolvedModel === b.resolvedModel &&
    Boolean(a.allowWrite) === Boolean(b.allowWrite) &&
    Boolean(a.allowShell) === Boolean(b.allowShell) &&
    Boolean(a.allowNetwork) === Boolean(b.allowNetwork) &&
    (a.toolsCount ?? 0) === (b.toolsCount ?? 0) &&
    (a.connectedAgentsCount ?? 0) === (b.connectedAgentsCount ?? 0) &&
    (a.privateMemoryCount ?? 0) === (b.privateMemoryCount ?? 0) &&
    (a.nativeMemoryScope || null) === (b.nativeMemoryScope || null) &&
    a.memoryBackend === b.memoryBackend &&
    a.memoryKind === b.memoryKind &&
    a.memoryLifetime === b.memoryLifetime &&
    (a.memoryResolvedPath || null) === (b.memoryResolvedPath || null) &&
    (a.memoryStorageLabel || null) === (b.memoryStorageLabel || null) &&
    Boolean(a.memoryHasInlineMcp) === Boolean(b.memoryHasInlineMcp) &&
    (a.memoryMcpServerId || null) === (b.memoryMcpServerId || null) &&
    (a.memoryMcpWriteScope || null) === (b.memoryMcpWriteScope || null) &&
    a.canvasKey === b.canvasKey &&
    (a.skillBundleBadge || null) === (b.skillBundleBadge || null) &&
    Boolean(a.isActive) === Boolean(b.isActive) &&
    Boolean(a.isSelected) === Boolean(b.isSelected) &&
    a.onSelectAgentMcp === b.onSelectAgentMcp &&
    areStringArraysEqual(a.assignedCommands, b.assignedCommands) &&
    areStringArraysEqual(a.allowedCommands, b.allowedCommands) &&
    areStringArraysEqual(a.blockedCommands, b.blockedCommands) &&
    areMcpBindingsEqual(a.mcpBindings, b.mcpBindings)
  );
}

function ArchitectureNodeCard({ data }: { data: CustomNodeData }) {
  const badgeStyles: Record<CanvasNodeKind, string> = {
    orchestrator:
      "border-indigo-500/80 bg-gradient-to-br from-indigo-950/95 via-slate-900 to-slate-900 shadow-lg shadow-indigo-500/15",
    subagent:
      "border-cyan-500/70 bg-gradient-to-br from-cyan-950/90 via-slate-900 to-slate-900 shadow-lg shadow-cyan-500/10",
    skill:
      "border-emerald-500/70 bg-gradient-to-br from-emerald-950/85 via-slate-900 to-slate-900",
    hook:
      "border-amber-500/75 bg-gradient-to-br from-amber-950/85 via-slate-900 to-slate-900",
    mcp: "border-purple-500/70 bg-gradient-to-br from-purple-950/85 via-slate-900 to-slate-900",
    memory:
      "border-rose-500/75 bg-gradient-to-br from-rose-950/90 via-slate-900 to-slate-900 shadow-lg shadow-rose-500/10",
  };

  const typeLabel: Record<CanvasNodeKind, string> = {
    orchestrator: "ROOT ORCHESTRATOR",
    subagent: "SUBAGENT",
    skill: "SKILL / COMMAND",
    hook: "GUARDRAIL HOOK",
    mcp: "INDEPENDENT MCP",
    memory: "MEMORY STORE",
  };

  const IconComponent =
    data.nodeType === "orchestrator"
      ? Cpu
      : data.nodeType === "subagent"
      ? Bot
      : data.nodeType === "skill"
      ? Sparkles
      : data.nodeType === "hook"
      ? ShieldAlert
      : data.nodeType === "memory"
      ? Database
      : Wrench;

  const mcpBindings = data.mcpBindings || [];
  const hasMcps = mcpBindings.length > 0;
  const privateMemCount = data.privateMemoryCount ?? 0;
  const allowedCommands = data.allowedCommands || [];
  const blockedCommands = data.blockedCommands || [];

  return (
    <div
      className={`${
        hasMcps ? "min-w-[250px] max-w-[300px]" : "min-w-[235px] max-w-[270px]"
      } rounded-xl border-2 px-3.5 py-3 transition-all ${
        badgeStyles[data.nodeType]
      } ${
        data.isActive
          ? "ring-4 ring-emerald-400/80 scale-105 animate-pulse"
          : data.isSelected
          ? "ring-2 ring-white/90"
          : ""
      }`}
    >
      <Handle
        type="target"
        position={Position.Top}
        className="!h-3 !w-3 !bg-indigo-400 !border-2 !border-slate-950"
      />
      <div className="flex items-center justify-between gap-2 mb-1.5 flex-wrap">
        <span className="inline-flex items-center gap-1.5 text-[10px] font-bold tracking-wider uppercase px-2 py-0.5 rounded-full bg-slate-800/90 text-slate-200 border border-slate-700">
          <IconComponent
            className={`w-3 h-3 ${
              data.nodeType === "memory" ? "text-rose-400" : "text-indigo-400"
            }`}
          />
          {data.nodeTypeLabelOverride || typeLabel[data.nodeType]}
        </span>
        {data.patternBadge && (
          <span className="inline-flex items-center text-[9px] font-bold px-2 py-0.5 rounded-full bg-indigo-950/90 text-indigo-200 border border-indigo-500/60 shrink-0">
            {data.patternBadge}
          </span>
        )}
        {hasMcps && (
          <span className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-purple-950/90 text-purple-200 border border-purple-500/60 shrink-0">
            <Wrench className="w-2.5 h-2.5 text-purple-300" />
            Embedded ×{mcpBindings.length}
          </span>
        )}
        {privateMemCount > 0 && (
          <span className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-rose-950/90 text-rose-200 border border-rose-500/60 shrink-0">
            <Database className="w-2.5 h-2.5 text-rose-300" />
            Private Mem ×{privateMemCount}
          </span>
        )}
      </div>

      {data.nodeType === "memory" && (
        <div className="mb-1.5 flex items-center gap-1 flex-wrap">
          {(data.memoryStorageLabel || data.memoryBackend) && (
            <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-rose-950/90 text-rose-200 border border-rose-500/70">
              {data.memoryStorageLabel || data.memoryBackend}
            </span>
          )}
          {data.memoryKind && (
            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900 text-slate-200 border border-slate-700">
              {data.memoryKind}
            </span>
          )}
          {data.memoryLifetime && (
            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900 text-slate-400 border border-slate-800">
              {data.memoryLifetime}
            </span>
          )}
          {typeof data.connectedAgentsCount === "number" && (
            <span
              className={`text-[9px] font-semibold px-1.5 py-0.5 rounded border ${
                data.connectedAgentsCount >= 2
                  ? "bg-rose-950/80 text-rose-200 border-rose-500/60"
                  : data.connectedAgentsCount === 1
                    ? "bg-cyan-950/80 text-cyan-200 border-cyan-700/60"
                    : "bg-slate-800/90 text-slate-400 border-slate-700"
              }`}
            >
              {data.connectedAgentsCount >= 2
                ? `Shared · ${data.connectedAgentsCount} agents`
                : data.connectedAgentsCount === 1
                  ? "1 agent"
                  : "Unassigned"}
            </span>
          )}
          {data.memoryResolvedPath && (
            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-950 text-rose-200/90 border border-rose-900/50 truncate max-w-full">
              {data.memoryResolvedPath}
            </span>
          )}
          {data.memoryBackend === "mcp" &&
            data.memoryMcpServerId &&
            (!data.memoryHasInlineMcp || data.memoryStorageLabel === "Custom MCP") && (
              <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-purple-950/90 text-purple-200 border border-purple-700/60 truncate max-w-full">
                {data.memoryHasInlineMcp ? `inline: ${data.memoryMcpServerId}` : `mcp: ${data.memoryMcpServerId}`}
              </span>
            )}
          {data.memoryBackend === "mcp" && data.memoryMcpWriteScope && (
            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-emerald-950/80 text-emerald-200 border border-emerald-700/60 truncate max-w-full">
              writes: {data.memoryMcpWriteScope}/
            </span>
          )}
          {data.memoryBackend === "native" && data.nativeMemoryScope && (
            <span className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-950 text-rose-200 border border-rose-800/60">
              scope: {data.nativeMemoryScope}
            </span>
          )}
        </div>
      )}

      {data.nodeType === "mcp" && typeof data.connectedAgentsCount === "number" && (
        <div className="mb-1.5 flex items-center gap-1 flex-wrap">
          <span
            className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
              data.connectedAgentsCount >= 2
                ? "bg-purple-950/90 text-purple-200 border-purple-500/60"
                : data.connectedAgentsCount === 1
                  ? "bg-cyan-950/80 text-cyan-200 border-cyan-700/60"
                  : "bg-slate-800/90 text-slate-400 border-slate-700"
            }`}
          >
            {data.connectedAgentsCount >= 2
              ? `Shared · ${data.connectedAgentsCount} agents`
              : data.connectedAgentsCount === 1
                ? "Connected · 1 agent"
                : "Unassigned"}
          </span>
        </div>
      )}

      {data.model && (
        <div className="mb-1.5 flex items-center gap-1 flex-wrap">
          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-950/90 text-cyan-300 border border-cyan-800/60 truncate max-w-full">
            {data.resolvedModel && data.resolvedModel !== data.model
              ? `${data.model} → ${data.resolvedModel}`
              : data.resolvedModel || data.model}
          </span>
        </div>
      )}

      {data.nodeType === "subagent" && data.roleId && (
        <div className="mb-1.5 flex items-center gap-1 flex-wrap">
          <span
            className={`inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded border truncate max-w-full ${
              data.roleMissing
                ? "bg-amber-950/90 text-amber-200 border-amber-500/70"
                : "bg-teal-950/90 text-teal-200 border-teal-600/70"
            }`}
            title={
              data.roleMissing
                ? `Unresolved role_id '${data.roleId}'`
                : `Linked Role: ${data.roleName || data.roleId} (${data.roleId})`
            }
          >
            {data.roleMissing ? (
              <AlertTriangle className="w-2.5 h-2.5 shrink-0" />
            ) : (
              <UserCheck className="w-2.5 h-2.5 shrink-0" />
            )}
            {data.roleMissing
              ? `Role missing: ${data.roleId}`
              : data.roleName
                ? `${data.roleName} (${data.roleId})`
                : data.roleId}
          </span>
        </div>
      )}

      <div className="font-semibold text-sm text-white truncate">{data.label}</div>
      <div className="text-xs text-slate-300/90 line-clamp-2 mt-0.5 leading-relaxed">
        {data.subtitle}
      </div>

      {data.nodeType === "skill" && data.skillBundleBadge && (
        <div className="mt-2 pt-1.5 border-t border-slate-800/80 flex items-center gap-1 flex-wrap text-[10px]">
          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-950/80 text-emerald-300 border border-emerald-700/60 font-mono">
            {data.skillBundleBadge}
          </span>
        </div>
      )}

      {(data.nodeType === "orchestrator" || data.nodeType === "subagent") && (
        <>
          <div className="flex items-center flex-wrap gap-1.5 mt-2.5 pt-2 border-t border-slate-800/80 text-[10px] text-slate-300">
            <span
              className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded ${
                data.allowWrite
                  ? "bg-emerald-950/80 text-emerald-300 border border-emerald-700/50"
                  : "bg-slate-800 text-slate-400"
              }`}
            >
              <Lock className="w-2.5 h-2.5" />
              {data.allowWrite ? "Write: ON" : "Read-Only"}
            </span>
            <span
              className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded ${
                data.allowShell
                  ? "bg-indigo-950/80 text-indigo-300 border border-indigo-700/50"
                  : "bg-slate-800 text-slate-400"
              }`}
            >
              <Terminal className="w-2.5 h-2.5" />
              {data.allowShell ? "Shell: ON" : "No Shell"}
            </span>
            {allowedCommands.length > 0 && (
              <span
                title={`Allowed shell commands:\n${allowedCommands.join("\n")}`}
                className="inline-flex items-center px-1.5 py-0.5 rounded bg-emerald-950/80 text-emerald-300 border border-emerald-700/50 font-mono"
              >
                {allowedCommands.length} allow
              </span>
            )}
            {blockedCommands.length > 0 && (
              <span
                title={`Blocked shell commands:\n${blockedCommands.join("\n")}`}
                className="inline-flex items-center px-1.5 py-0.5 rounded bg-rose-950/80 text-rose-300 border border-rose-700/50 font-mono"
              >
                {blockedCommands.length} block
              </span>
            )}
            {data.allowNetwork && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-sky-950/80 text-sky-300 border border-sky-700/50">
                <Globe className="w-2.5 h-2.5" />
                Net: ON
              </span>
            )}
            {typeof data.toolsCount === "number" && data.toolsCount > 0 && (
              <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-slate-800/90 text-slate-300 border border-slate-700/80">
                {data.toolsCount} tools
              </span>
            )}
            {data.nativeMemoryScope && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-rose-950/80 text-rose-300 border border-rose-700/50">
                <Database className="w-2.5 h-2.5" />
                Native: {data.nativeMemoryScope}
              </span>
            )}
            {(data.assignedCommands || []).slice(0, 3).map((cmdSlug) => (
              <span
                key={cmdSlug}
                title={`Assigned slash command /${cmdSlug}`}
                className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-950/80 text-amber-300 border border-amber-700/55 font-mono"
              >
                <Sparkles className="w-2.5 h-2.5" />/{cmdSlug}
              </span>
            ))}
            {(data.assignedCommands || []).length > 3 && (
              <span
                title={(data.assignedCommands || []).map((c) => `/${c}`).join(", ")}
                className="inline-flex items-center px-1.5 py-0.5 rounded bg-amber-950/60 text-amber-200 border border-amber-700/50 font-mono"
              >
                +{(data.assignedCommands || []).length - 3} cmds
              </span>
            )}
          </div>

          {hasMcps && (
            <div className="rounded-lg border border-purple-500/45 bg-purple-950/35 px-2 py-1.5 mt-2 space-y-1">
              <div className="text-[9px] font-bold uppercase tracking-wider text-purple-300/90">
                Embedded MCPs (Private)
              </div>
              {mcpBindings.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (data.canvasKey && data.onSelectAgentMcp) {
                      data.onSelectAgentMcp(data.canvasKey, b.id);
                    }
                  }}
                  title={`Click to configure private embedded MCP '${b.id}'`}
                  className="nodrag nopan w-full text-left rounded bg-slate-950/75 hover:bg-purple-950/70 border border-purple-800/50 hover:border-purple-400/70 px-1.5 py-1 transition-colors cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono text-[10px] font-semibold text-purple-200 truncate">
                      {b.id}
                    </span>
                    <span
                      className={`text-[8px] font-bold uppercase px-1 py-0.2 rounded shrink-0 ${
                        b.transport === "missing"
                          ? "bg-amber-950 text-amber-300 border border-amber-600/60"
                          : "bg-purple-900/80 text-purple-200 border border-purple-600/60"
                      }`}
                    >
                      {b.transport === "missing" ? "MISSING" : b.transport.toUpperCase()}
                    </span>
                  </div>
                  <div className="font-mono text-[9px] text-slate-400 truncate mt-0.5">
                    {b.summary}
                    {b.cwd ? ` · cwd: ${b.cwd}` : ""}
                  </div>
                </button>
              ))}
            </div>
          )}
        </>
      )}

      <Handle
        type="source"
        position={Position.Bottom}
        className="!h-3 !w-3 !bg-cyan-400 !border-2 !border-slate-950"
      />
    </div>
  );
}

function ArchitectureFlowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  style,
  markerStart,
  markerEnd,
  data,
}: EdgeProps<Edge<PatternEdgeData>>) {
  const curveOffset = data?.curveOffset ?? 0;
  let edgePath = "";
  let labelX = (sourceX + targetX) / 2;
  let labelY = (sourceY + targetY) / 2;

  if (Math.abs(curveOffset) > 0.5) {
    const dx = targetX - sourceX;
    const dy = targetY - sourceY;
    const len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len;
    const ny = dx / len;
    const cx = labelX + nx * curveOffset;
    const cy = labelY + ny * curveOffset;
    edgePath = `M ${sourceX} ${sourceY} Q ${cx} ${cy} ${targetX} ${targetY}`;
    labelX = 0.25 * sourceX + 0.5 * cx + 0.25 * targetX;
    labelY = 0.25 * sourceY + 0.5 * cy + 0.25 * targetY;
  } else {
    const [bezierPath, bx, by] = getBezierPath({
      sourceX,
      sourceY,
      sourcePosition,
      targetX,
      targetY,
      targetPosition,
    });
    edgePath = bezierPath;
    labelX = bx;
    labelY = by;
  }

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={style}
        markerStart={markerStart}
        markerEnd={markerEnd}
      />
      {(data?.labelText || data?.artifactSchema) && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
              pointerEvents: "all",
            }}
            className="nodrag nopan flex flex-col items-center gap-0.5 max-w-[230px]"
          >
            {data?.artifactSchema && (
              <span className="px-1.5 py-0.5 rounded bg-indigo-950/95 border border-indigo-500/70 text-[9px] font-mono font-semibold text-indigo-200 shadow-sm truncate max-w-full">
                Schema: {data.artifactSchema}
              </span>
            )}
            <div
              style={{ color: data?.labelColor || "#e2e8f0" }}
              className="px-2 py-0.5 rounded-md bg-slate-900/95 border border-slate-700/80 text-[10px] font-semibold shadow-sm flex items-center gap-1 max-w-full"
            >
              {data?.badgeText && (
                <span className="text-[8px] font-bold uppercase px-1 py-0.2 rounded bg-slate-800 border border-slate-600/80 shrink-0">
                  {data.badgeText}
                </span>
              )}
              <span className="truncate">{data?.labelText}</span>
            </div>
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = {
  architectureNode: ArchitectureNodeCard,
};

const edgeTypes = {
  patternEdge: ArchitectureFlowEdge,
};

interface Props {
  blueprint: AgentArchitecture;
  targetHarness: HarnessType;
  harnessModels?: HarnessModelsConfig | null;
  builtinCommands?: BuiltinCommandSpec[];
  activeAgentId?: string | null;
  selectedNodeId: string | null;
  selectedMemoryFlowId?: string | null;
  onSelectNode: (id: string) => void;
  onSelectAgentMcp?: (agentCanvasKey: string, mcpId: string) => void;
  onSelectMemoryFlow?: (flowId: string, sourceMemoryId: string) => void;
  onUpdateBlueprint: (updated: AgentArchitecture) => void;
}

export const ArchitectureCanvas: React.FC<Props> = ({
  blueprint,
  targetHarness,
  harnessModels,
  builtinCommands = DEFAULT_BUILTIN_COMMANDS,
  activeAgentId,
  selectedNodeId,
  selectedMemoryFlowId,
  onSelectNode,
  onSelectAgentMcp,
  onSelectMemoryFlow,
  onUpdateBlueprint,
}) => {
  const latestBlueprintRef = useRef(blueprint);
  useEffect(() => {
    latestBlueprintRef.current = blueprint;
  }, [blueprint]);

  const commitBlueprint = useCallback(
    (updated: AgentArchitecture) => {
      latestBlueprintRef.current = updated;
      onUpdateBlueprint(updated);
    },
    [onUpdateBlueprint]
  );

  const onSelectAgentMcpRef = useRef(onSelectAgentMcp);
  useEffect(() => {
    onSelectAgentMcpRef.current = onSelectAgentMcp;
  }, [onSelectAgentMcp]);

  const onSelectMemoryFlowRef = useRef(onSelectMemoryFlow);
  useEffect(() => {
    onSelectMemoryFlowRef.current = onSelectMemoryFlow;
  }, [onSelectMemoryFlow]);

  const stableOnSelectAgentMcp = useCallback(
    (agentCanvasKey: string, mcpId: string) => {
      onSelectAgentMcpRef.current?.(agentCanvasKey, mcpId);
    },
    []
  );

  const resolveNodeModel = useCallback(
    (tierOrId: string, overrides?: Record<string, string>) => {
      const modelHarness = canonicalModelHarness(targetHarness);
      const overrideVal =
        overrides?.[targetHarness]?.trim() || overrides?.[modelHarness]?.trim();
      if (overrideVal) {
        return overrideVal;
      }
      const tierMap = harnessModels?.tier_map?.[modelHarness] || {};
      return tierMap[tierOrId] || tierOrId;
    },
    [targetHarness, harnessModels]
  );

  const initialNodesAndEdges = useMemo(() => {
    const layout = blueprint.visual_layout?.nodes || {};
    const flowNodes: Node[] = [];

    const agentIds = new Set([
      blueprint.orchestrator.id,
      ...blueprint.subagents.map((s) => s.id),
    ]);
    const skillIds = new Set(blueprint.skills.map((s) => s.id));
    const hookIds = new Set(blueprint.hooks.map((h) => h.id));
    const mcpIds = new Set((blueprint.mcp_servers || []).map((m) => m.id));
    const memoryIds = new Set((blueprint.memory_stores || []).map((m) => m.id));

    const parsedSelected = selectedNodeId ? parseCanvasNodeKey(selectedNodeId) : null;
    const isNodeSelected = (kind: CanvasNodeKind, id: string): boolean => {
      if (!parsedSelected) return false;
      if (parsedSelected.kind) {
        return parsedSelected.kind === kind && parsedSelected.id === id;
      }
      return parsedSelected.id === id;
    };

    const agentPositions = new Map<string, { x: number; y: number }>();

    const getNodePosition = (
      kind: CanvasNodeKind,
      id: string,
      defaultPos: { x: number; y: number }
    ): { x: number; y: number } => {
      const prefixed = layout[makeCanvasNodeKey(kind, id)];
      if (prefixed) return prefixed;
      if (kind === "memory") {
        const collidesWithOther =
          agentIds.has(id) || skillIds.has(id) || hookIds.has(id) || mcpIds.has(id);
        return (!collidesWithOther && layout[id]) || defaultPos;
      }
      if (kind === "mcp" && agentIds.has(id)) {
        const agentPos = agentPositions.get(id);
        if (agentPos) {
          return { x: agentPos.x + 310, y: agentPos.y + 80 };
        }
      }
      return layout[id] || defaultPos;
    };

    const buildEmbeddedMcpBindings = (
      embeddedList: MCPServerSpec[] = []
    ): AgentMcpBindingItem[] =>
      embeddedList.map((srv) => {
        const summary =
          srv.transport === "stdio"
            ? `${srv.command || "npx"} ${(srv.args || []).slice(0, 2).join(" ")}`.trim()
            : srv.url || srv.transport;
        return {
          id: srv.id,
          transport: srv.transport,
          summary,
          cwd: srv.cwd || null,
        };
      });

    // 1. Root Orchestrator
    const orchCanvasKey = makeCanvasNodeKey("orchestrator", blueprint.orchestrator.id);
    const orchPos = getNodePosition("orchestrator", blueprint.orchestrator.id, { x: 380, y: 40 });
    agentPositions.set(blueprint.orchestrator.id, orchPos);
    flowNodes.push({
      id: orchCanvasKey,
      type: "architectureNode",
      position: orchPos,
      data: {
        label: blueprint.orchestrator.name,
        nodeType: "orchestrator",
        nodeTypeLabelOverride:
          blueprint.topology.pattern === "swarm-p2p" ? "ENTRY PEER (P2P)" : null,
        patternBadge: deriveNodePatternBadge(
          blueprint,
          "orchestrator",
          blueprint.orchestrator.id
        ),
        subtitle: blueprint.orchestrator.role,
        model: blueprint.orchestrator.model,
        resolvedModel: resolveNodeModel(
          blueprint.orchestrator.model,
          blueprint.orchestrator.harness_models
        ),
        allowWrite: blueprint.orchestrator.permissions.allow_write,
        allowShell: blueprint.orchestrator.permissions.allow_shell,
        allowNetwork: blueprint.orchestrator.permissions.allow_network,
        allowedCommands: blueprint.orchestrator.permissions.allowed_commands || [],
        blockedCommands: blueprint.orchestrator.permissions.blocked_commands || [],
        toolsCount: (blueprint.orchestrator.tools || []).length,
        assignedCommands: getAgentAssignedCommands(
          blueprint,
          blueprint.orchestrator.id,
          builtinCommands
        ).map((c) => c.id),
        privateMemoryCount: (blueprint.orchestrator.private_memory || []).length,
        nativeMemoryScope: blueprint.orchestrator.native_memory_scope ?? null,
        mcpBindings: buildEmbeddedMcpBindings(
          blueprint.orchestrator.embedded_mcp_servers || []
        ),
        onSelectAgentMcp: stableOnSelectAgentMcp,
        canvasKey: orchCanvasKey,
        isActive: activeAgentId === blueprint.orchestrator.id,
        isSelected: isNodeSelected("orchestrator", blueprint.orchestrator.id),
      },
    });

    // 2. Subagents
    blueprint.subagents.forEach((sa, idx) => {
      const saCanvasKey = makeCanvasNodeKey("subagent", sa.id);
      const pos = getNodePosition("subagent", sa.id, { x: 100 + idx * 290, y: 230 });
      agentPositions.set(sa.id, pos);
      const linkedRole = getRoleForSubagent(blueprint, sa);
      const roleId = sa.role_id?.trim() || null;
      const roleMissing = Boolean(roleId) && !linkedRole;
      flowNodes.push({
        id: saCanvasKey,
        type: "architectureNode",
        position: pos,
        data: {
          label: `${sa.name} (${sa.id})`,
          nodeType: "subagent",
          patternBadge: deriveNodePatternBadge(blueprint, "subagent", sa.id),
          subtitle: getEffectiveRoleDescription(blueprint, sa),
          roleId,
          roleName: linkedRole?.name || null,
          roleMissing,
          model: sa.model,
          resolvedModel: resolveNodeModel(sa.model, sa.harness_models),
          allowWrite: sa.permissions.allow_write,
          allowShell: sa.permissions.allow_shell,
          allowNetwork: sa.permissions.allow_network,
          allowedCommands: sa.permissions.allowed_commands || [],
          blockedCommands: sa.permissions.blocked_commands || [],
          toolsCount: (sa.tools || []).length,
          assignedCommands: getAgentAssignedCommands(
            blueprint,
            sa.id,
            builtinCommands
          ).map((c) => c.id),
          privateMemoryCount: (sa.private_memory || []).length,
          nativeMemoryScope: sa.native_memory_scope ?? null,
          mcpBindings: buildEmbeddedMcpBindings(sa.embedded_mcp_servers || []),
          onSelectAgentMcp: stableOnSelectAgentMcp,
          canvasKey: saCanvasKey,
          isActive: activeAgentId === sa.id,
          isSelected: isNodeSelected("subagent", sa.id),
        },
      });
    });

    // 3. Skills
    blueprint.skills.forEach((sk, idx) => {
      const pos = getNodePosition("skill", sk.id, { x: 140 + idx * 280, y: 430 });
      const bundleFiles = sk.files || [];
      let skillBundleBadge: string | null = null;
      if (bundleFiles.length > 0) {
        let refs = 0;
        let scripts = 0;
        let assets = 0;
        for (const bf of bundleFiles) {
          const top = bf.path.split("/")[0]?.toLowerCase() || "";
          if (top === "references") refs += 1;
          else if (top === "scripts") scripts += 1;
          else if (top === "assets" || top === "resources") assets += 1;
        }
        const parts: string[] = [];
        if (refs > 0) parts.push(`${refs} ref${refs === 1 ? "" : "s"}`);
        if (scripts > 0) parts.push(`${scripts} script${scripts === 1 ? "" : "s"}`);
        if (assets > 0) parts.push(`${assets} asset${assets === 1 ? "" : "s"}`);
        skillBundleBadge =
          parts.length > 0 ? parts.join(" · ") : `${bundleFiles.length} file${bundleFiles.length === 1 ? "" : "s"}`;
        if (sk.source_dir) {
          skillBundleBadge += " · linked";
        }
      } else if (sk.source_dir) {
        skillBundleBadge = "folder-linked";
      }
      flowNodes.push({
        id: makeCanvasNodeKey("skill", sk.id),
        type: "architectureNode",
        position: pos,
        data: {
          label: `${sk.name} (/${sk.id})`,
          nodeType: "skill",
          subtitle: sk.description,
          skillBundleBadge,
          isActive: false,
          isSelected: isNodeSelected("skill", sk.id),
        },
      });
    });

    // 4. Hooks
    blueprint.hooks.forEach((hk, idx) => {
      const pos = getNodePosition("hook", hk.id, { x: 680, y: 40 + idx * 140 });
      flowNodes.push({
        id: makeCanvasNodeKey("hook", hk.id),
        type: "architectureNode",
        position: pos,
        data: {
          label: hk.id,
          nodeType: "hook",
          subtitle: `[${hk.event}] ${hk.matcher} -> ${hk.action.toUpperCase()}`,
          isActive: false,
          isSelected: isNodeSelected("hook", hk.id),
        },
      });
    });

    // 5. Standalone Independent MCP Servers
    (blueprint.mcp_servers || []).forEach((srv, idx) => {
      const pos = getNodePosition("mcp", srv.id, { x: 680, y: 300 + idx * 130 });
      const endpointLabel =
        srv.transport === "stdio"
          ? `${srv.command || "npx"} ${(srv.args || []).slice(0, 2).join(" ")}`.trim()
          : srv.url || srv.transport;
      const connectedAgentsCount = getAgentsConnectedToIndependentMcp(blueprint, srv.id).length;
      flowNodes.push({
        id: makeCanvasNodeKey("mcp", srv.id),
        type: "architectureNode",
        position: pos,
        data: {
          label: srv.id,
          nodeType: "mcp",
          subtitle: srv.description || `[${srv.transport.toUpperCase()}] ${endpointLabel}`,
          connectedAgentsCount,
          isActive: false,
          isSelected: isNodeSelected("mcp", srv.id),
        },
      });
    });

    // 6. Shared Blueprint Memory Stores
    const memStartY =
      300 +
      (blueprint.mcp_servers || []).length * 140 +
      ((blueprint.mcp_servers || []).length > 0 ? 40 : 0);
    (blueprint.memory_stores || []).forEach((mem, idx) => {
      const pos = getNodePosition("memory", mem.id, {
        x: 680,
        y: memStartY + idx * 140,
      });
      const resolvedPath = defaultResolvedMemoryPath(mem, null);
      const storageLabel = getMemoryStorageBadgeLabel(mem);
      const effMcpId = mem.mcp_server?.id ?? mem.mcp_server_id ?? null;
      const connectedAgentsCount = getAgentsBoundToMemory(blueprint, mem.id).length;
      const fallbackSubtitle =
        mem.backend === "mcp"
          ? `${storageLabel}${effMcpId ? ` (${effMcpId})` : ""}${
              mem.mcp_write_scope ? ` · writes: ${mem.mcp_write_scope}/` : ""
            }`
          : mem.backend === "native"
          ? `Native Scope: ${mem.native_scope || "default"}`
          : resolvedPath || "File-backed memory store";
      flowNodes.push({
        id: makeCanvasNodeKey("memory", mem.id),
        type: "architectureNode",
        position: pos,
        data: {
          label: mem.name ? `${mem.name} (${mem.id})` : mem.id,
          nodeType: "memory",
          subtitle: mem.description || fallbackSubtitle,
          memoryBackend: mem.backend,
          memoryKind: mem.kind,
          memoryLifetime: mem.lifetime,
          memoryResolvedPath: resolvedPath,
          memoryStorageLabel: storageLabel,
          memoryHasInlineMcp: Boolean(mem.mcp_server),
          memoryMcpServerId: effMcpId,
          memoryMcpWriteScope: mem.mcp_write_scope ?? null,
          nativeMemoryScope: mem.native_scope ?? null,
          connectedAgentsCount,
          isActive: false,
          isSelected: isNodeSelected("memory", mem.id),
        },
      });
    });

    const agentCanvasKey = (id: string) =>
      id === blueprint.orchestrator.id
        ? makeCanvasNodeKey("orchestrator", id)
        : makeCanvasNodeKey("subagent", id);

    const workflowEdges = blueprint.topology.edges
      .filter((e) => agentIds.has(e.source) && agentIds.has(e.target))
      .sort((a, b) => a.order - b.order);

    const skillBindingEdges = blueprint.topology.edges.filter(
      (e) =>
        (agentIds.has(e.source) && skillIds.has(e.target)) ||
        (skillIds.has(e.source) && agentIds.has(e.target))
    );

    const workflowPairCounts = new Set(workflowEdges.map((e) => `${e.source}->${e.target}`));

    const flowEdges: Edge[] = [
      ...workflowEdges.map((e, idx) => {
        const stepNum = idx + 1;
        const vis = getEdgeVisualConfig(e);
        const hasOpposite = workflowPairCounts.has(`${e.target}->${e.source}`);
        const effectiveType: EdgeType =
          e.edge_type || (e.max_loops > 1 && !e.required ? "loopback" : "handoff");
        const curveOffset =
          vis.defaultCurveOffset !== 0
            ? vis.defaultCurveOffset
            : hasOpposite
            ? e.source < e.target
              ? 28
              : -28
            : 0;
        const labelText = `#${stepNum} ${e.condition}${e.max_loops > 1 ? ` (≤${e.max_loops}x)` : ""}`;

        return {
          id: e.id,
          type: "patternEdge",
          source: agentCanvasKey(e.source),
          target: agentCanvasKey(e.target),
          animated: vis.animated,
          style: {
            stroke: vis.stroke,
            strokeWidth: 2.2,
            ...(vis.strokeDasharray ? { strokeDasharray: vis.strokeDasharray } : {}),
          },
          ...(vis.bidirectional
            ? {
                markerStart: {
                  type: MarkerType.ArrowClosed,
                  color: vis.stroke,
                },
              }
            : {}),
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: vis.stroke,
          },
          data: {
            labelText,
            edgeType: effectiveType,
            artifactSchema: e.artifact_schema || null,
            badgeText: vis.badgeText,
            labelColor: vis.labelColor,
            curveOffset,
            stroke: vis.stroke,
            strokeDasharray: vis.strokeDasharray,
          },
        };
      }),
      ...skillBindingEdges.map((e) => {
        const isReversed = skillIds.has(e.source) && agentIds.has(e.target);
        const agentId = isReversed ? e.target : e.source;
        const skillId = isReversed ? e.source : e.target;
        const cond = (e.condition || "").trim();
        const condLower = cond.toLowerCase();
        const isDefaultCond =
          !cond ||
          condLower === "always" ||
          condLower === `applies /${skillId.toLowerCase()}` ||
          condLower === `applies ${skillId.toLowerCase()}`;
        const label = isDefaultCond
          ? `Uses Skill: /${skillId}`
          : cond.length > 40
            ? `${cond.slice(0, 38)}…`
            : cond;
        return {
          id: e.id,
          source: agentCanvasKey(agentId),
          target: makeCanvasNodeKey("skill", skillId),
          label,
          animated: false,
          style: {
            stroke: "#10b981",
            strokeWidth: 2.0,
            strokeDasharray: "6 4",
          },
          labelStyle: { fill: "#a7f3d0", fontSize: 10, fontWeight: 600 },
          labelBgStyle: { fill: "#0f172a", fillOpacity: 0.9 },
          labelBgPadding: [6, 3] as [number, number],
          labelBgBorderRadius: 6,
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#10b981",
          },
        };
      }),
    ];

    // Automatically render Guardrail Hook -> Target Agent binding edges
    blueprint.hooks.forEach((hk) => {
      const targetAgentId =
        hk.target_agent && hk.target_agent !== "*" && agentIds.has(hk.target_agent)
          ? hk.target_agent
          : blueprint.orchestrator.id;
      const hookKey = makeCanvasNodeKey("hook", hk.id);
      const targetKey = agentCanvasKey(targetAgentId);
      const alreadyHasEdge = flowEdges.some(
        (fe) =>
          (fe.source === hookKey && fe.target === targetKey) ||
          (fe.source === targetKey && fe.target === hookKey)
      );
      if (!alreadyHasEdge && hookIds.has(hk.id)) {
        flowEdges.push({
          id: `hook_bind_${hk.id}_${targetAgentId}`,
          source: hookKey,
          target: targetKey,
          label: `Guards [${hk.event}] (${hk.target_agent === "*" ? "All Agents" : hk.target_agent})`,
          animated: false,
          style: {
            stroke: "#f59e0b",
            strokeWidth: 2,
            strokeDasharray: "4 4",
          },
          labelStyle: { fill: "#fcd34d", fontSize: 10, fontWeight: 600 },
          labelBgStyle: { fill: "#0f172a", fillOpacity: 0.9 },
          labelBgPadding: [5, 2] as [number, number],
          labelBgBorderRadius: 5,
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#f59e0b",
          },
        });
      }
    });

    // Automatically render Agent / Subagent -> Assigned MCP Server binding edges
    const addMcpEdge = (agentId: string, mcpId: string) => {
      if (!mcpIds.has(mcpId)) return;
      const srcKey = agentCanvasKey(agentId);
      const tgtKey = makeCanvasNodeKey("mcp", mcpId);
      const alreadyHas = flowEdges.some(
        (fe) =>
          (fe.source === srcKey && fe.target === tgtKey) ||
          (fe.source === tgtKey && fe.target === srcKey)
      );
      if (!alreadyHas) {
        flowEdges.push({
          id: `mcp_bind_${srcKey}_${tgtKey}`,
          source: srcKey,
          target: tgtKey,
          label: `MCP: ${mcpId}`,
          animated: false,
          style: {
            stroke: "#a855f7",
            strokeWidth: 2,
            strokeDasharray: "5 4",
          },
          labelStyle: { fill: "#d8b4fe", fontSize: 10, fontWeight: 600 },
          labelBgStyle: { fill: "#0f172a", fillOpacity: 0.9 },
          labelBgPadding: [5, 2] as [number, number],
          labelBgBorderRadius: 5,
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#a855f7",
          },
        });
      }
    };
    (blueprint.orchestrator.mcp_servers || []).forEach((mid) =>
      addMcpEdge(blueprint.orchestrator.id, mid)
    );
    blueprint.subagents.forEach((sa) => {
      (sa.mcp_servers || []).forEach((mid) => addMcpEdge(sa.id, mid));
    });

    // Automatically render dashed Rose Agent -> Shared Memory binding edges (never stored in topology.edges)
    const addMemoryEdgesForAgent = (
      agentId: string,
      bindings: typeof blueprint.orchestrator.memory_access,
      privateList: typeof blueprint.orchestrator.private_memory
    ) => {
      const privateIds = new Set((privateList || []).map((pm) => pm.id));
      for (const b of bindings || []) {
        if (privateIds.has(b.memory_id) || !memoryIds.has(b.memory_id)) continue;
        const srcKey = agentCanvasKey(agentId);
        const tgtKey = makeCanvasNodeKey("memory", b.memory_id);
        const edgeId = `mem-edge::${agentId}::${b.memory_id}`;
        if (!flowEdges.some((fe) => fe.id === edgeId)) {
          flowEdges.push({
            id: edgeId,
            source: srcKey,
            target: tgtKey,
            label: b.access === "read" ? "R" : "RW",
            animated: false,
            style: {
              stroke: "#f43f5e",
              strokeWidth: 2,
              strokeDasharray: "5 4",
            },
            labelStyle: { fill: "#fda4af", fontSize: 10, fontWeight: 700 },
            labelBgStyle: { fill: "#0f172a", fillOpacity: 0.92 },
            labelBgPadding: [6, 2] as [number, number],
            labelBgBorderRadius: 6,
            markerEnd: {
              type: MarkerType.ArrowClosed,
              color: "#f43f5e",
            },
          });
        }
      }
    };
    addMemoryEdgesForAgent(
      blueprint.orchestrator.id,
      blueprint.orchestrator.memory_access,
      blueprint.orchestrator.private_memory
    );
    blueprint.subagents.forEach((sa) => {
      addMemoryEdgesForAgent(sa.id, sa.memory_access, sa.private_memory);
    });

    // Automatically render dashed purple Shared Memory -> Independent MCP edges ONLY for legacy stores without inline mcp_server
    for (const mem of blueprint.memory_stores || []) {
      const mcpId = !mem.mcp_server ? mem.mcp_server_id?.trim() || "" : "";
      if (mem.backend === "mcp" && mcpId && mcpIds.has(mcpId)) {
        const edgeId = `mem-mcp-edge::${mem.id}::${mcpId}`;
        if (!flowEdges.some((fe) => fe.id === edgeId)) {
          flowEdges.push({
            id: edgeId,
            source: makeCanvasNodeKey("memory", mem.id),
            target: makeCanvasNodeKey("mcp", mcpId),
            label: mem.mcp_write_scope
              ? `backed by MCP (${mem.mcp_write_scope}/)`
              : "backed by MCP",
            animated: false,
            style: {
              stroke: "#c084fc",
              strokeWidth: 1.8,
              strokeDasharray: "3 3",
            },
            labelStyle: { fill: "#e9d5ff", fontSize: 10, fontWeight: 600 },
            labelBgStyle: { fill: "#0f172a", fillOpacity: 0.92 },
            labelBgPadding: [6, 2] as [number, number],
            labelBgBorderRadius: 6,
            markerEnd: {
              type: MarkerType.ArrowClosed,
              color: "#c084fc",
            },
          });
        }
      }
    }

    // Render configured Memory -> Memory Flows (promotion, summarization, sync, archive)
    const flowTypeLabels: Record<MemoryFlowType, string> = {
      promote: "Promote",
      summarize: "Summarize",
      sync: "Sync",
      archive: "Archive",
    };
    const flowTriggerLabels: Record<MemoryFlowTrigger, string> = {
      on_stop_or_compact: "Stop & Compact",
      on_stop: "On Stop",
      on_compact: "PreCompact",
      on_demand: "On Demand",
    };
    for (const flow of blueprint.memory_flows || []) {
      if (
        !memoryIds.has(flow.source_memory_id) ||
        !memoryIds.has(flow.target_memory_id)
      ) {
        continue;
      }
      const isSelectedFlow = selectedMemoryFlowId === flow.id;
      const strokeColor = flow.require_target_write_on_stop
        ? "#fb7185"
        : "#f59e0b";
      const textColor = flow.require_target_write_on_stop
        ? "#fda4af"
        : "#fde68a";
      const label = `${flowTypeLabels[flow.flow_type] || flow.flow_type} · ${
        flowTriggerLabels[flow.trigger] || flow.trigger
      }${flow.require_target_write_on_stop ? " [Gate]" : ""}`;
      flowEdges.push({
        id: `mem-flow-edge::${flow.id}`,
        source: makeCanvasNodeKey("memory", flow.source_memory_id),
        target: makeCanvasNodeKey("memory", flow.target_memory_id),
        label,
        animated: flow.require_target_write_on_stop || isSelectedFlow,
        style: {
          stroke: strokeColor,
          strokeWidth: isSelectedFlow ? 3.2 : 2.2,
          strokeDasharray: "6 3",
        },
        labelStyle: {
          fill: textColor,
          fontSize: 10,
          fontWeight: isSelectedFlow ? 800 : 700,
        },
        labelBgStyle: {
          fill: isSelectedFlow ? "#3b0764" : "#0f172a",
          fillOpacity: 0.94,
        },
        labelBgPadding: [6, 3] as [number, number],
        labelBgBorderRadius: 6,
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: strokeColor,
        },
      });
    }

    return { flowNodes, flowEdges };
  }, [
    blueprint,
    builtinCommands,
    activeAgentId,
    selectedNodeId,
    selectedMemoryFlowId,
    resolveNodeModel,
    stableOnSelectAgentMcp,
  ]);

  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodesAndEdges.flowNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialNodesAndEdges.flowEdges);

  useEffect(() => {
    setNodes((prevNodes) => {
      const prevById = new Map(prevNodes.map((n) => [n.id, n]));
      return initialNodesAndEdges.flowNodes.map((nextNode) => {
        const prev = prevById.get(nextNode.id);
        if (!prev) return nextNode;
        const unchanged =
          prev.type === nextNode.type &&
          prev.position.x === nextNode.position.x &&
          prev.position.y === nextNode.position.y &&
          areNodeDataEqual(prev.data as CustomNodeData, nextNode.data as CustomNodeData);
        if (unchanged) return prev;
        return {
          ...nextNode,
          ...(prev.measured !== undefined ? { measured: prev.measured } : {}),
          ...(prev.width !== undefined ? { width: prev.width } : {}),
          ...(prev.height !== undefined ? { height: prev.height } : {}),
          ...(prev.selected !== undefined ? { selected: prev.selected } : {}),
        };
      });
    });
    setEdges((prevEdges) => {
      const prevById = new Map(prevEdges.map((e) => [e.id, e]));
      return initialNodesAndEdges.flowEdges.map((nextEdge) => {
        const prev = prevById.get(nextEdge.id);
        if (!prev) return nextEdge;
        const prevData = (prev.data || {}) as Partial<PatternEdgeData>;
        const nextData = (nextEdge.data || {}) as Partial<PatternEdgeData>;
        const unchanged =
          prev.type === nextEdge.type &&
          prev.source === nextEdge.source &&
          prev.target === nextEdge.target &&
          prev.label === nextEdge.label &&
          prev.animated === nextEdge.animated &&
          prev.style?.stroke === nextEdge.style?.stroke &&
          prev.style?.strokeDasharray === nextEdge.style?.strokeDasharray &&
          Boolean(prev.markerStart) === Boolean(nextEdge.markerStart) &&
          prevData.labelText === nextData.labelText &&
          prevData.edgeType === nextData.edgeType &&
          (prevData.artifactSchema || null) === (nextData.artifactSchema || null) &&
          (prevData.curveOffset ?? 0) === (nextData.curveOffset ?? 0);
        if (unchanged) return prev;
        return {
          ...nextEdge,
          ...(prev.selected !== undefined ? { selected: prev.selected } : {}),
        };
      });
    });
  }, [initialNodesAndEdges, setNodes, setEdges]);

  const onNodeDragStop = useCallback(
    (_: unknown, draggedNode: Node) => {
      const currentBp = latestBlueprintRef.current;
      const parsed = parseCanvasNodeKey(draggedNode.id);
      const existingLayout = currentBp.visual_layout?.nodes || {};
      const allRawIds = [
        currentBp.orchestrator.id,
        ...currentBp.subagents.map((s) => s.id),
        ...currentBp.skills.map((sk) => sk.id),
        ...currentBp.hooks.map((h) => h.id),
        ...(currentBp.mcp_servers || []).map((m) => m.id),
        ...(currentBp.memory_stores || []).map((m) => m.id),
      ];
      const hasCollision = allRawIds.filter((x) => x === parsed.id).length > 1;
      const prefixedKey = parsed.kind ? makeCanvasNodeKey(parsed.kind, parsed.id) : parsed.id;
      const layoutKey =
        parsed.kind === "memory"
          ? makeCanvasNodeKey("memory", parsed.id)
          : parsed.kind && (hasCollision || Boolean(existingLayout[prefixedKey]))
          ? prefixedKey
          : parsed.id;

      const nextLayout = {
        ...existingLayout,
        [layoutKey]: {
          x: Math.round(draggedNode.position.x),
          y: Math.round(draggedNode.position.y),
        },
      };
      commitBlueprint({
        ...currentBp,
        visual_layout: { nodes: nextLayout },
      });
    },
    [commitBlueprint]
  );

  const onConnect = useCallback(
    (connection: Connection) => {
      if (!connection.source || !connection.target) return;
      const currentBp = latestBlueprintRef.current;
      const src = parseCanvasNodeKey(connection.source);
      const tgt = parseCanvasNodeKey(connection.target);

      const agentIds = new Set([
        currentBp.orchestrator.id,
        ...currentBp.subagents.map((s) => s.id),
      ]);
      const skillIds = new Set(currentBp.skills.map((s) => s.id));
      const mcpIds = new Set((currentBp.mcp_servers || []).map((m) => m.id));
      const hookIds = new Set(currentBp.hooks.map((h) => h.id));
      const memoryIds = new Set((currentBp.memory_stores || []).map((m) => m.id));

      const isAgentParsed = (p: { kind: CanvasNodeKind | null; id: string }) =>
        p.kind === "orchestrator" ||
        p.kind === "subagent" ||
        (p.kind === null && agentIds.has(p.id));
      const isHookParsed = (p: { kind: CanvasNodeKind | null; id: string }) =>
        p.kind === "hook" || (p.kind === null && hookIds.has(p.id));
      const isMcpParsed = (p: { kind: CanvasNodeKind | null; id: string }) =>
        p.kind === "mcp" || (p.kind === null && mcpIds.has(p.id));
      const isSkillParsed = (p: { kind: CanvasNodeKind | null; id: string }) =>
        p.kind === "skill" || (p.kind === null && skillIds.has(p.id));
      const isMemoryParsed = (p: { kind: CanvasNodeKind | null; id: string }) =>
        p.kind === "memory" || (p.kind === null && memoryIds.has(p.id));

      // 1. Guardrail Hook -> Agent node
      if (isHookParsed(src) && isAgentParsed(tgt)) {
        const updatedHooks = currentBp.hooks.map((h) =>
          h.id === src.id ? { ...h, target_agent: tgt.id } : h
        );
        commitBlueprint({
          ...currentBp,
          hooks: updatedHooks,
        });
        return;
      }

      // 2. Agent/Subagent <-> MCP Server node
      if (
        (isAgentParsed(src) && isMcpParsed(tgt)) ||
        (isMcpParsed(src) && isAgentParsed(tgt))
      ) {
        const mcpId = isMcpParsed(tgt) ? tgt.id : src.id;
        const agentId = isMcpParsed(tgt) ? src.id : tgt.id;
        if (agentId === currentBp.orchestrator.id) {
          const curr = currentBp.orchestrator.mcp_servers || [];
          if (!curr.includes(mcpId)) {
            commitBlueprint({
              ...currentBp,
              orchestrator: { ...currentBp.orchestrator, mcp_servers: [...curr, mcpId] },
            });
          }
          return;
        }
        const targetSa = currentBp.subagents.find((s) => s.id === agentId);
        if (targetSa) {
          const curr = targetSa.mcp_servers || [];
          if (!curr.includes(mcpId)) {
            commitBlueprint({
              ...currentBp,
              subagents: currentBp.subagents.map((s) =>
                s.id === targetSa.id ? { ...s, mcp_servers: [...curr, mcpId] } : s
              ),
            });
          }
          return;
        }
      }

      // 2b. Shared Memory Store <-> Independent MCP Server (never written to topology.edges)
      if (
        (isMemoryParsed(src) && isMcpParsed(tgt)) ||
        (isMcpParsed(src) && isMemoryParsed(tgt))
      ) {
        const memoryParsed = isMemoryParsed(src) ? src : tgt;
        const mcpParsed = isMcpParsed(src) ? src : tgt;
        if (memoryIds.has(memoryParsed.id) && mcpIds.has(mcpParsed.id)) {
          commitBlueprint(
            updateSharedMemoryStore(currentBp, memoryParsed.id, (m) => ({
              ...m,
              backend: "mcp",
              mcp_server_id: mcpParsed.id,
            }))
          );
        }
        return;
      }

      // 2c. Shared Memory Store <-> Shared Memory Store (creates MemoryFlow) or Agent <-> Shared Memory Store
      if (isMemoryParsed(src) || isMemoryParsed(tgt)) {
        if (isMemoryParsed(src) && isMemoryParsed(tgt)) {
          if (
            src.id !== tgt.id &&
            memoryIds.has(src.id) &&
            memoryIds.has(tgt.id)
          ) {
            const existingFlow = (currentBp.memory_flows || []).find(
              (f) => f.source_memory_id === src.id && f.target_memory_id === tgt.id
            );
            if (existingFlow) {
              onSelectMemoryFlowRef.current?.(existingFlow.id, src.id);
              return;
            }
            const nextFlow = createDefaultMemoryFlow(currentBp, src.id, tgt.id);
            commitBlueprint(upsertMemoryFlow(currentBp, nextFlow));
            onSelectMemoryFlowRef.current?.(nextFlow.id, src.id);
          }
          return;
        }
        const memoryParsed = isMemoryParsed(tgt) ? tgt : src;
        const agentParsed = isMemoryParsed(tgt) ? src : tgt;
        if (!isAgentParsed(agentParsed)) return;
        if (!memoryIds.has(memoryParsed.id)) return;
        const agentKind =
          agentParsed.id === currentBp.orchestrator.id ? "orchestrator" : "subagent";
        const isShadowed = getAgentPrivateMemories(
          currentBp,
          agentKind,
          agentParsed.id
        ).some((pm) => pm.id === memoryParsed.id);
        if (isShadowed) return;
        commitBlueprint(
          setAgentMemoryAccess(
            currentBp,
            agentKind,
            agentParsed.id,
            memoryParsed.id,
            "read_write"
          )
        );
        return;
      }

      // 3. Skill <-> Agent binding (always normalize direction to Agent -> Skill, required: false)
      const srcIsSkill = isSkillParsed(src);
      const tgtIsSkill = isSkillParsed(tgt);
      if (srcIsSkill || tgtIsSkill) {
        if (srcIsSkill && tgtIsSkill) return;
        const agentParsed = srcIsSkill ? tgt : src;
        const skillParsed = srcIsSkill ? src : tgt;
        if (!isAgentParsed(agentParsed)) return;
        const agentId = agentParsed.id;
        const skillId = skillParsed.id;

        const alreadyBound = currentBp.topology.edges.some(
          (e) =>
            (e.source === agentId && e.target === skillId) ||
            (e.source === skillId && e.target === agentId)
        );
        if (alreadyBound) return;

        const existingWorkflow = currentBp.topology.edges
          .filter((e) => agentIds.has(e.source) && agentIds.has(e.target))
          .sort((a, b) => a.order - b.order)
          .map((e, i) => ({ ...e, order: i + 1 }));
        const existingSkills = currentBp.topology.edges
          .filter(
            (e) =>
              (agentIds.has(e.source) && skillIds.has(e.target)) ||
              (skillIds.has(e.source) && agentIds.has(e.target))
          )
          .map((e) =>
            skillIds.has(e.source)
              ? { ...e, source: e.target, target: e.source, required: false, max_loops: 1 }
              : { ...e, required: false, max_loops: 1 }
          );

        const newSkillEdge = {
          id: `e_${agentId}_${skillId}_${Date.now().toString().slice(-3)}`,
          source: agentId,
          target: skillId,
          condition: `Applies /${skillId}`,
          order: existingWorkflow.length + existingSkills.length + 1,
          required: false,
          max_loops: 1,
        };
        const reorderedSkills = [...existingSkills, newSkillEdge]
          .sort((a, b) => a.source.localeCompare(b.source) || a.target.localeCompare(b.target))
          .map((e, i) => ({
            ...e,
            order: existingWorkflow.length + i + 1,
          }));
        commitBlueprint({
          ...currentBp,
          topology: {
            ...currentBp.topology,
            edges: [...existingWorkflow, ...reorderedSkills],
          },
        });
        return;
      }

      // 4. Agent -> Agent workflow handoff edge
      if (!isAgentParsed(src) || !isAgentParsed(tgt)) return;
      if (src.id === tgt.id) return;
      const alreadyExists = currentBp.topology.edges.some(
        (e) => e.source === src.id && e.target === tgt.id
      );
      if (alreadyExists) return;

      const existingWorkflow = currentBp.topology.edges
        .filter((e) => agentIds.has(e.source) && agentIds.has(e.target))
        .sort((a, b) => a.order - b.order);
      const existingSkills = currentBp.topology.edges.filter(
        (e) =>
          (agentIds.has(e.source) && skillIds.has(e.target)) ||
          (skillIds.has(e.source) && agentIds.has(e.target))
      );

      const nextOrder = existingWorkflow.length + 1;
      const newEdgeId = `e_${src.id}_${tgt.id}_${Date.now().toString().slice(-3)}`;
      const nextWorkflow = [
        ...existingWorkflow,
        {
          id: newEdgeId,
          source: src.id,
          target: tgt.id,
          condition: `Step ${nextOrder}: Delegate to ${tgt.id}`,
          order: nextOrder,
          required: true,
          max_loops: 1,
        },
      ].map((e, i) => ({ ...e, order: i + 1 }));
      const nextSkills = existingSkills.map((e, i) => ({
        ...e,
        order: nextWorkflow.length + i + 1,
      }));

      commitBlueprint({
        ...currentBp,
        topology: {
          ...currentBp.topology,
          edges: [...nextWorkflow, ...nextSkills],
        },
      });
    },
    [commitBlueprint]
  );

  const onNodesDelete = useCallback(
    (deletedNodes: Node[]) => {
      const currentBp = latestBlueprintRef.current;
      const deletedSubagents = new Set<string>();
      const deletedSkills = new Set<string>();
      const deletedHooks = new Set<string>();
      const deletedMcps = new Set<string>();
      const deletedMemories = new Set<string>();
      const deletedCanvasKeys = new Set<string>();

      for (const node of deletedNodes) {
        const parsed = parseCanvasNodeKey(node.id);
        if (
          parsed.kind === "orchestrator" ||
          (parsed.kind === null && parsed.id === currentBp.orchestrator.id)
        ) {
          continue;
        }
        if (parsed.kind === "subagent") {
          deletedSubagents.add(parsed.id);
          deletedCanvasKeys.add(makeCanvasNodeKey("subagent", parsed.id));
        } else if (parsed.kind === "skill") {
          deletedSkills.add(parsed.id);
          deletedCanvasKeys.add(makeCanvasNodeKey("skill", parsed.id));
        } else if (parsed.kind === "hook") {
          deletedHooks.add(parsed.id);
          deletedCanvasKeys.add(makeCanvasNodeKey("hook", parsed.id));
        } else if (parsed.kind === "mcp") {
          deletedMcps.add(parsed.id);
          deletedCanvasKeys.add(makeCanvasNodeKey("mcp", parsed.id));
        } else if (parsed.kind === "memory") {
          deletedMemories.add(parsed.id);
          deletedCanvasKeys.add(makeCanvasNodeKey("memory", parsed.id));
        } else {
          deletedSubagents.add(parsed.id);
          deletedSkills.add(parsed.id);
          deletedHooks.add(parsed.id);
          deletedMcps.add(parsed.id);
          deletedMemories.add(parsed.id);
          deletedCanvasKeys.add(parsed.id);
        }
      }

      if (
        deletedSubagents.size === 0 &&
        deletedSkills.size === 0 &&
        deletedHooks.size === 0 &&
        deletedMcps.size === 0 &&
        deletedMemories.size === 0
      ) {
        return;
      }

      let workingBp = currentBp;
      deletedMemories.forEach((memId) => {
        workingBp = removeSharedMemoryStore(workingBp, memId);
      });
      deletedMcps.forEach((mcpId) => {
        workingBp = removeMcpServerFromBlueprint(workingBp, mcpId);
      });

      const remainingSubagents = workingBp.subagents.filter(
        (s) => !deletedSubagents.has(s.id)
      );
      const remainingSkills = workingBp.skills.filter((sk) => !deletedSkills.has(sk.id));
      const remainingHooks = workingBp.hooks.filter((h) => !deletedHooks.has(h.id));
      const remainingMcps = workingBp.mcp_servers || [];
      const remainingMemories = workingBp.memory_stores || [];

      const remainingRawIds = new Set<string>([
        workingBp.orchestrator.id,
        ...remainingSubagents.map((s) => s.id),
        ...remainingSkills.map((sk) => sk.id),
        ...remainingHooks.map((h) => h.id),
        ...remainingMcps.map((m) => m.id),
        ...remainingMemories.map((m) => m.id),
      ]);

      const nextLayoutNodes = { ...(workingBp.visual_layout?.nodes || {}) };
      deletedCanvasKeys.forEach((k) => {
        delete nextLayoutNodes[k];
      });
      new Set([
        ...deletedSubagents,
        ...deletedSkills,
        ...deletedHooks,
        ...deletedMcps,
        ...deletedMemories,
      ]).forEach((rawId) => {
        if (!remainingRawIds.has(rawId)) {
          delete nextLayoutNodes[rawId];
        }
      });

      const deletedAgentOrSkill = new Set<string>([
        ...deletedSubagents,
        ...deletedSkills,
      ]);

      commitBlueprint({
        ...workingBp,
        subagents: remainingSubagents,
        skills: remainingSkills,
        hooks: remainingHooks.map((h) =>
          deletedSubagents.has(h.target_agent) ? { ...h, target_agent: "*" } : h
        ),
        commands: removeAgentFromCommands(workingBp.commands, deletedSubagents),
        topology: {
          ...workingBp.topology,
          edges: workingBp.topology.edges.filter(
            (e) =>
              !deletedAgentOrSkill.has(e.source) && !deletedAgentOrSkill.has(e.target)
          ),
        },
        visual_layout: { nodes: nextLayoutNodes },
      });
      onSelectNode(makeCanvasNodeKey("orchestrator", workingBp.orchestrator.id));
    },
    [commitBlueprint, onSelectNode]
  );

  const onEdgeClick = useCallback(
    (_: unknown, edge: Edge) => {
      if (edge.id.startsWith("mem-flow-edge::")) {
        const flowId = edge.id.slice("mem-flow-edge::".length);
        const src = parseCanvasNodeKey(edge.source);
        onSelectMemoryFlowRef.current?.(flowId, src.id);
        return;
      }
      if (!edge.id.startsWith("mem-edge::")) return;
      const currentBp = latestBlueprintRef.current;
      const src = parseCanvasNodeKey(edge.source);
      const tgt = parseCanvasNodeKey(edge.target);
      const agentId = src.kind === "memory" ? tgt.id : src.id;
      const memoryId = src.kind === "memory" ? src.id : tgt.id;
      const agentKind =
        agentId === currentBp.orchestrator.id ? "orchestrator" : "subagent";
      const current = getAgentMemoryBinding(currentBp, agentKind, agentId, memoryId);
      const nextAccess = current?.access === "read" ? "read_write" : "read";
      commitBlueprint(
        setAgentMemoryAccess(currentBp, agentKind, agentId, memoryId, nextAccess)
      );
    },
    [commitBlueprint]
  );

  const onEdgesDelete = useCallback(
    (deletedEdges: Edge[]) => {
      const currentBp = latestBlueprintRef.current;
      const deletedTopologyEdgeIds = new Set<string>();
      const unboundMcpsByAgent = new Map<string, Set<string>>();
      const unboundMemories: Array<{ agentId: string; memoryId: string }> = [];
      const unlinkedMemoryMcps: Array<{ memoryId: string; mcpId: string }> = [];
      const deletedMemoryFlowIds: string[] = [];
      const unboundHookIds = new Set<string>();

      for (const edge of deletedEdges) {
        if (edge.id.startsWith("mem-flow-edge::")) {
          deletedMemoryFlowIds.push(edge.id.slice("mem-flow-edge::".length));
        } else if (edge.id.startsWith("mem-edge::")) {
          const src = parseCanvasNodeKey(edge.source);
          const tgt = parseCanvasNodeKey(edge.target);
          const agentId = src.kind === "memory" ? tgt.id : src.id;
          const memoryId = src.kind === "memory" ? src.id : tgt.id;
          unboundMemories.push({ agentId, memoryId });
        } else if (edge.id.startsWith("mem-mcp-edge::")) {
          const src = parseCanvasNodeKey(edge.source);
          const tgt = parseCanvasNodeKey(edge.target);
          const memoryId = src.kind === "memory" ? src.id : tgt.id;
          const mcpId = src.kind === "mcp" ? src.id : tgt.id;
          unlinkedMemoryMcps.push({ memoryId, mcpId });
        } else if (edge.id.startsWith("mcp_bind_")) {
          const src = parseCanvasNodeKey(edge.source);
          const tgt = parseCanvasNodeKey(edge.target);
          const agentId =
            src.kind === "mcp" ? tgt.id : src.id;
          const mcpId =
            src.kind === "mcp" ? src.id : tgt.id;
          if (!unboundMcpsByAgent.has(agentId)) {
            unboundMcpsByAgent.set(agentId, new Set());
          }
          unboundMcpsByAgent.get(agentId)!.add(mcpId);
        } else if (edge.id.startsWith("hook_bind_")) {
          const src = parseCanvasNodeKey(edge.source);
          unboundHookIds.add(src.id);
        } else {
          deletedTopologyEdgeIds.add(edge.id);
        }
      }

      const remainingEdges = currentBp.topology.edges.filter(
        (e) => !deletedTopologyEdgeIds.has(e.id)
      );
      const topologyChanged = remainingEdges.length !== currentBp.topology.edges.length;
      const orchRemovedMcps = unboundMcpsByAgent.get(currentBp.orchestrator.id);
      const mcpBindingsChanged =
        (currentBp.orchestrator.mcp_servers || []).some((m) =>
          orchRemovedMcps?.has(m)
        ) ||
        currentBp.subagents.some((sa) => {
          const removedSet = unboundMcpsByAgent.get(sa.id);
          return Boolean(
            removedSet && (sa.mcp_servers || []).some((m) => removedSet.has(m))
          );
        });
      const hookBindingsChanged = currentBp.hooks.some(
        (hk) => unboundHookIds.has(hk.id) && hk.target_agent !== "*"
      );

      let nextBp = currentBp;
      let changed = false;

      if (topologyChanged || mcpBindingsChanged || hookBindingsChanged) {
        const agentIds = new Set([
          currentBp.orchestrator.id,
          ...currentBp.subagents.map((s) => s.id),
        ]);
        const skillIds = new Set(currentBp.skills.map((s) => s.id));
        const workflowEdges = remainingEdges
          .filter((e) => agentIds.has(e.source) && agentIds.has(e.target))
          .sort((a, b) => a.order - b.order)
          .map((e, i) => ({ ...e, order: i + 1 }));
        const skillEdges = remainingEdges
          .filter(
            (e) =>
              (agentIds.has(e.source) && skillIds.has(e.target)) ||
              (skillIds.has(e.source) && agentIds.has(e.target))
          )
          .map((e) =>
            skillIds.has(e.source)
              ? { ...e, source: e.target, target: e.source, required: false, max_loops: 1 }
              : e
          )
          .sort((a, b) => a.source.localeCompare(b.source) || a.target.localeCompare(b.target))
          .map((e, i) => ({ ...e, order: workflowEdges.length + i + 1 }));

        nextBp = {
          ...nextBp,
          orchestrator: orchRemovedMcps
            ? {
                ...nextBp.orchestrator,
                mcp_servers: (nextBp.orchestrator.mcp_servers || []).filter(
                  (m) => !orchRemovedMcps.has(m)
                ),
              }
            : nextBp.orchestrator,
          subagents: mcpBindingsChanged
            ? nextBp.subagents.map((sa) => {
                const removedSet = unboundMcpsByAgent.get(sa.id);
                if (!removedSet) return sa;
                return {
                  ...sa,
                  mcp_servers: (sa.mcp_servers || []).filter((m) => !removedSet.has(m)),
                };
              })
            : nextBp.subagents,
          hooks: hookBindingsChanged
            ? nextBp.hooks.map((hk) =>
                unboundHookIds.has(hk.id) ? { ...hk, target_agent: "*" } : hk
              )
            : nextBp.hooks,
          topology: {
            ...nextBp.topology,
            edges: [...workflowEdges, ...skillEdges],
          },
        };
        changed = true;
      }

      for (const { agentId, memoryId } of unboundMemories) {
        const isOrch = agentId === nextBp.orchestrator.id;
        const isSa = !isOrch && nextBp.subagents.some((s) => s.id === agentId);
        if (!isOrch && !isSa) continue;
        const agentKind = isOrch ? "orchestrator" : "subagent";
        if (getAgentMemoryBinding(nextBp, agentKind, agentId, memoryId)) {
          nextBp = setAgentMemoryAccess(nextBp, agentKind, agentId, memoryId, "none");
          changed = true;
        }
      }

      for (const { memoryId, mcpId } of unlinkedMemoryMcps) {
        const store = (nextBp.memory_stores || []).find((m) => m.id === memoryId);
        const mcpExists = (nextBp.mcp_servers || []).some((m) => m.id === mcpId);
        if (store && mcpExists && store.mcp_server_id?.trim() === mcpId) {
          nextBp = updateSharedMemoryStore(nextBp, memoryId, (m) => ({
            ...m,
            mcp_server_id: null,
          }));
          changed = true;
        }
      }

      for (const flowId of deletedMemoryFlowIds) {
        if ((nextBp.memory_flows || []).some((f) => f.id === flowId)) {
          nextBp = removeMemoryFlow(nextBp, flowId);
          changed = true;
        }
      }

      if (changed) {
        commitBlueprint(nextBp);
      }
    },
    [commitBlueprint]
  );

  return (
    <div className="w-full h-full bg-slate-950 relative">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodesDelete={onNodesDelete}
        onEdgesDelete={onEdgesDelete}
        onEdgeClick={onEdgeClick}
        onNodeDragStop={onNodeDragStop}
        onConnect={onConnect}
        onNodeClick={(_, node) => onSelectNode(node.id)}
        fitView
        fitViewOptions={FIT_VIEW_OPTIONS}
      >
        <Panel position="top-left">
          {(() => {
            const pMeta = PATTERN_META[blueprint.topology.pattern];
            const capSummary = formatPatternCapabilitySummary(
              blueprint.topology.pattern,
              blueprint.topology.pattern_config
            );
            return (
              <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-slate-900/90 backdrop-blur-sm border border-slate-700/80 shadow-lg text-[11px]">
                <span
                  className={`inline-flex items-center gap-1 font-bold px-2 py-0.5 rounded-full border ${
                    pMeta?.accentBadge || "bg-slate-800 text-slate-200 border-slate-700"
                  }`}
                >
                  <Layers className="w-3 h-3" />
                  {pMeta?.shortLabel || blueprint.topology.pattern}
                </span>
                <span className="text-slate-300 font-mono text-[10px]">{capSummary}</span>
              </div>
            );
          })()}
        </Panel>
        <Background color="#1e293b" gap={22} size={1.5} />
        <Controls className="!bg-slate-900 !border-slate-700 !rounded-lg" />
        <MiniMap
          nodeColor={(n) =>
            n.data?.nodeType === "orchestrator"
              ? "#6366f1"
              : n.data?.nodeType === "subagent"
              ? "#06b6d4"
              : n.data?.nodeType === "mcp"
              ? "#a855f7"
              : n.data?.nodeType === "memory"
              ? "#f43f5e"
              : n.data?.nodeType === "hook"
              ? "#f59e0b"
              : "#10b981"
          }
          maskColor="rgba(2, 6, 23, 0.75)"
          className="!bg-slate-900 !border !border-slate-800 !rounded-lg"
        />
      </ReactFlow>
    </div>
  );
};
