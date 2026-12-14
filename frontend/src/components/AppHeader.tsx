import React from "react";
import {
  BarChart3,
  BookOpen,
  Cpu,
  FileCode2,
  GitCompare,
  Layers,
  Loader2,
  Lock,
  Play,
  Settings,
  Unlock,
  Wand2,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { HarnessType, RunRecord } from "../types";

export type ActiveTab =
  | "studio"
  | "tasks"
  | "runner"
  | "evaluation"
  | "compare"
  | "advisor";

export interface AppHeaderProps {
  activeTab: ActiveTab;
  onSelectTab: (tab: ActiveTab) => void;
  runHarness: HarnessType;
  isHarnessLocked: boolean;
  harnessLabels: Record<HarnessType, { name: string; badge: string }>;
  onSelectTargetHarness: (harness: HarnessType) => void;
  onToggleHarnessLock: () => void;
  onOpenAppSettings: () => void;
  onOpenUserGuide: () => void;
  onStartRun: () => void;
  isRunBlocking: boolean;
  isLaunchingRun: boolean;
  runningRun: RunRecord | null;
  canStartRun: boolean;
}

const NAV_TABS: Array<{ id: ActiveTab; label: string; icon: LucideIcon }> = [
  { id: "studio", label: "1. Architecture Studio", icon: Layers },
  { id: "tasks", label: "2. Benchmark Tasks", icon: FileCode2 },
  { id: "runner", label: "3. Execute & Trace", icon: Play },
  { id: "evaluation", label: "4. Evaluation Scorecard", icon: BarChart3 },
  { id: "compare", label: "5. A/B Matrix", icon: GitCompare },
  { id: "advisor", label: "6. AI Advisor (v2 Diff)", icon: Wand2 },
];

/**
 * Two-tier 84px Studio Header with strict anti-wrapping, anti-expansion,
 * and anti-dropout protections across desktop and narrower viewports.
 */
export const AppHeader: React.FC<AppHeaderProps> = ({
  activeTab,
  onSelectTab,
  runHarness,
  isHarnessLocked,
  harnessLabels,
  onSelectTargetHarness,
  onToggleHarnessLock,
  onOpenAppSettings,
  onOpenUserGuide,
  onStartRun,
  isRunBlocking,
  isLaunchingRun,
  runningRun,
  canStartRun,
}) => {
  const lockButtonTitle = isHarnessLocked
    ? `Harness LOCKED to ${harnessLabels[runHarness].name} — click to unlock`
    : "Lock target harness so it cannot change accidentally";

  return (
    <header className="shrink-0 w-full border-b border-slate-800 bg-slate-900/95 select-none">
      {/* Row 1 — Command Bar (44px) */}
      <div className="h-11 px-4 flex items-center justify-between gap-3 border-b border-slate-800/80 min-w-0">
        {/* Left Brand Cluster */}
        <div
          className="flex items-center gap-2.5 min-w-0 shrink-0"
          title="HarnessForge — Design, Deploy & Benchmark Agentic Architectures for Claude Code, Antigravity & OpenCode"
        >
          <div className="h-7 w-7 rounded-lg bg-gradient-to-br from-indigo-500 to-cyan-500 flex items-center justify-center shadow-sm shadow-indigo-500/20 shrink-0">
            <Cpu className="w-4 h-4 text-white" />
          </div>
          <span className="font-bold text-[15px] leading-none tracking-tight text-white whitespace-nowrap shrink-0">
            HarnessForge
          </span>
          <span className="hidden sm:inline-flex items-center text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30 whitespace-nowrap shrink-0 leading-none">
            Multi-Harness Studio
          </span>
        </div>

        {/* Right Action Cluster */}
        <div className="flex items-center gap-2 shrink-0 min-w-0">
          {/* Joined Target Harness + Lock Segmented Pill */}
          <div
            className={`inline-flex items-center h-8 rounded-lg border overflow-hidden shrink-0 transition-colors ${
              isHarnessLocked
                ? "border-amber-500/70 bg-slate-950"
                : "border-indigo-500/60 bg-slate-950 hover:border-indigo-400/80"
            }`}
          >
            <select
              value={runHarness}
              disabled={isHarnessLocked}
              onChange={(e) => onSelectTargetHarness(e.target.value as HarnessType)}
              aria-label="Target Harness"
              title={
                isHarnessLocked
                  ? `Target harness is locked to ${harnessLabels[runHarness].name}. Click the lock button to unlock.`
                  : "Select session target harness"
              }
              className={`h-full bg-transparent pl-2.5 pr-2 text-xs font-semibold whitespace-nowrap focus:outline-none ${
                isHarnessLocked
                  ? "text-amber-300 cursor-not-allowed"
                  : "text-cyan-300 cursor-pointer"
              }`}
            >
              <option value="claude_code" className="bg-slate-950 text-slate-100">
                Claude Code
              </option>
              <option value="antigravity" className="bg-slate-950 text-slate-100">
                Antigravity (AGY)
              </option>
              <option value="opencode" className="bg-slate-950 text-slate-100">
                OpenCode v1
              </option>
              <option value="opencode_v2" className="bg-slate-950 text-slate-100">
                OpenCode v2
              </option>
            </select>
            <button
              type="button"
              onClick={onToggleHarnessLock}
              aria-label={lockButtonTitle}
              title={lockButtonTitle}
              className={`h-full w-8 flex items-center justify-center border-l transition-colors cursor-pointer shrink-0 ${
                isHarnessLocked
                  ? "bg-amber-950/70 border-amber-500/40 text-amber-300 hover:bg-amber-900/60"
                  : "bg-slate-900/70 border-slate-800 text-slate-400 hover:text-white hover:bg-slate-800"
              }`}
            >
              {isHarnessLocked ? (
                <Lock className="w-3.5 h-3.5" />
              ) : (
                <Unlock className="w-3.5 h-3.5" />
              )}
            </button>
          </div>

          <div className="h-4 w-px bg-slate-800 shrink-0" aria-hidden="true" />

          <button
            type="button"
            onClick={onOpenAppSettings}
            aria-label="Application Configuration (Target Harness Lock & Per-Provider Token Pricing)"
            title="Application Configuration (Target Harness Lock & Per-Provider Token Pricing)"
            className="h-8 w-8 inline-flex items-center justify-center rounded-lg bg-slate-950 border border-slate-700/90 hover:border-indigo-500 text-slate-300 hover:text-white transition-colors cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
          >
            <Settings className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={onOpenUserGuide}
            title="Open Interactive User Guide (Shortcut: ?)"
            className="h-8 inline-flex items-center gap-1.5 px-2.5 rounded-lg bg-slate-950 border border-slate-700/90 hover:border-cyan-500/70 text-cyan-300 hover:text-white text-xs font-semibold whitespace-nowrap shrink-0 transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500"
          >
            <BookOpen className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden md:inline">Guide</span>
            <kbd className="inline-flex items-center justify-center px-1.5 h-4 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-mono text-slate-300 leading-none">
              ?
            </kbd>
          </button>

          <button
            type="button"
            onClick={onStartRun}
            disabled={isRunBlocking || !canStartRun}
            title={
              isRunBlocking
                ? `Blocked: run ${runningRun?.id || ""} is currently in progress`
                : "Run pre-flight checks, deploy to sandbox, and evaluate"
            }
            className="h-8 inline-flex items-center gap-1.5 px-3.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 disabled:cursor-not-allowed text-white font-semibold text-xs whitespace-nowrap shrink-0 shadow-sm transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            {isRunBlocking ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <Play className="w-3.5 h-3.5 fill-current shrink-0" />
            )}
            <span>
              {isLaunchingRun
                ? "Running Pre-Flight..."
                : runningRun
                  ? runningRun.status === "evaluating"
                    ? "Evaluating..."
                    : "Evaluation Running..."
                  : "Deploy & Evaluate"}
            </span>
          </button>
        </div>
      </div>

      {/* Row 2 — Pipeline Navigation Strip (40px) */}
      <div className="h-10 px-4 bg-slate-950/70 flex items-center min-w-0">
        <nav
          aria-label="Workspace sections"
          className="h-full flex items-stretch gap-1 overflow-x-auto no-scrollbar min-w-0 flex-1"
        >
          {NAV_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                aria-current={active ? "page" : undefined}
                title={tab.label}
                className={`relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium whitespace-nowrap shrink-0 transition-colors cursor-pointer border-b-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500 ${
                  active
                    ? "border-indigo-500 text-white bg-indigo-500/10"
                    : "border-transparent text-slate-400 hover:text-slate-200 hover:bg-slate-900/60 hover:border-slate-700"
                }`}
              >
                <Icon
                  className={`w-3.5 h-3.5 shrink-0 ${
                    active ? "text-indigo-400" : "text-slate-500"
                  }`}
                />
                <span>{tab.label}</span>
                {tab.id === "runner" && runningRun && (
                  <span
                    className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shrink-0"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </nav>
      </div>
    </header>
  );
};
