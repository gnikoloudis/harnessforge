import React, { useId, useState } from "react";
import { Plus, ShieldAlert, ShieldBan, Terminal, X } from "lucide-react";

export interface ShellCommandsPolicyEditorProps {
  allowedCommands: string[];
  blockedCommands: string[];
  allowShell: boolean;
  onChange: (next: {
    allowed_commands: string[];
    blocked_commands: string[];
  }) => void;
  accent?: "indigo" | "cyan" | "teal";
  compact?: boolean;
}

type AccentKey = NonNullable<ShellCommandsPolicyEditorProps["accent"]>;

interface AccentStyle {
  allowedIcon: string;
  allowedBadge: string;
  inputFocus: string;
  addBtn: string;
}

const ACCENT_STYLES: Record<AccentKey, AccentStyle> = {
  indigo: {
    allowedIcon: "text-indigo-400",
    allowedBadge: "bg-indigo-950/70 border-indigo-700/60 text-indigo-200",
    inputFocus: "focus:border-indigo-500",
    addBtn:
      "bg-indigo-950/80 hover:bg-indigo-900/90 border-indigo-700/70 text-indigo-200",
  },
  cyan: {
    allowedIcon: "text-cyan-400",
    allowedBadge: "bg-cyan-950/70 border-cyan-700/60 text-cyan-200",
    inputFocus: "focus:border-cyan-500",
    addBtn:
      "bg-cyan-950/80 hover:bg-cyan-900/90 border-cyan-700/70 text-cyan-200",
  },
  teal: {
    allowedIcon: "text-teal-400",
    allowedBadge: "bg-teal-950/70 border-teal-700/60 text-teal-200",
    inputFocus: "focus:border-teal-500",
    addBtn:
      "bg-teal-950/80 hover:bg-teal-900/90 border-teal-700/70 text-teal-200",
  },
};

/**
 * Append new command entries split strictly on newlines (`\r?\n`) so literal
 * Windows backslashes, spaces, and CLI flags are preserved verbatim.
 */
export function addEntries(existing: string[], raw: string): string[] {
  const seen = new Set(existing);
  const next = [...existing];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    next.push(trimmed);
  }
  return next;
}

interface CommandPolicySectionProps {
  label: string;
  countBadge: string;
  badgeClassName: string;
  caption: string;
  icon: React.ReactNode;
  commands: string[];
  pillClassName: string;
  removeBtnClassName: string;
  removeAriaPrefix: string;
  placeholder: string;
  inputValue: string;
  onInputChange: (value: string) => void;
  onCommitRaw: (raw: string) => void;
  onRemoveAt: (index: number) => void;
  inputFocusClassName: string;
  addBtnClassName: string;
  compact: boolean;
}

const CommandPolicySection: React.FC<CommandPolicySectionProps> = ({
  label,
  countBadge,
  badgeClassName,
  caption,
  icon,
  commands,
  pillClassName,
  removeBtnClassName,
  removeAriaPrefix,
  placeholder,
  inputValue,
  onInputChange,
  onCommitRaw,
  onRemoveAt,
  inputFocusClassName,
  addBtnClassName,
  compact,
}) => {
  const inputId = useId();

  const handleAdd = () => {
    onCommitRaw(inputValue);
    onInputChange("");
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      handleAdd();
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    const pasted = e.clipboardData.getData("text");
    if (pasted.includes("\n")) {
      e.preventDefault();
      onCommitRaw(pasted);
      onInputChange("");
    }
  };

  const seenCounts = new Map<string, number>();

  return (
    <div className={compact ? "space-y-1" : "space-y-1.5"}>
      <div className="flex items-center justify-between gap-2">
        <label
          htmlFor={inputId}
          className="inline-flex items-center gap-1.5 text-[10px] font-semibold text-slate-200 cursor-pointer"
        >
          {icon}
          <span>{label}</span>
        </label>
        <span
          className={`px-1.5 py-0.5 rounded border font-mono text-[9px] leading-none ${badgeClassName}`}
        >
          {countBadge}
        </span>
      </div>

      <p className="text-[10px] text-slate-400 leading-snug">{caption}</p>

      {commands.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {commands.map((cmd, idx) => {
            const count = seenCounts.get(cmd) ?? 0;
            seenCounts.set(cmd, count + 1);
            const itemKey = count === 0 ? cmd : `${cmd}::dup${count}`;
            return (
              <span
                key={itemKey}
                className={`inline-flex items-center gap-1 max-w-full rounded border px-1.5 py-0.5 font-mono text-[10px] ${pillClassName}`}
              >
                <span className="break-all">{cmd}</span>
                <button
                  type="button"
                  onClick={() => onRemoveAt(idx)}
                  aria-label={`${removeAriaPrefix} ${cmd}`}
                  className={`rounded p-0.5 shrink-0 cursor-pointer transition-colors ${removeBtnClassName}`}
                >
                  <X className="w-2.5 h-2.5" />
                </button>
              </span>
            );
          })}
        </div>
      )}

      <div className="flex items-center gap-1.5">
        <input
          id={inputId}
          type="text"
          value={inputValue}
          onChange={(e) => onInputChange(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          placeholder={placeholder}
          className={`flex-1 min-w-0 bg-slate-950 border border-slate-800 rounded px-2 ${
            compact ? "py-1" : "py-1.5"
          } font-mono text-[10px] text-slate-200 placeholder:text-slate-500 focus:outline-none ${inputFocusClassName}`}
        />
        <button
          type="button"
          onClick={handleAdd}
          className={`inline-flex items-center gap-1 shrink-0 rounded border px-2 ${
            compact ? "py-1" : "py-1.5"
          } text-[10px] font-semibold cursor-pointer transition-colors ${addBtnClassName}`}
        >
          <Plus className="w-3 h-3" />
          <span>Add</span>
        </button>
      </div>
    </div>
  );
};

/**
 * Reusable editor for `allowed_commands` and `blocked_commands` shared across
 * the Orchestrator Inspector, Subagent Inspector, Role Editor, and Create
 * Subagent modal. Keeps lists editable and non-destructive when `allowShell` is `false`.
 */
export const ShellCommandsPolicyEditor: React.FC<
  ShellCommandsPolicyEditorProps
> = ({
  allowedCommands,
  blockedCommands,
  allowShell,
  onChange,
  accent = "cyan",
  compact = false,
}) => {
  const [allowedInput, setAllowedInput] = useState<string>("");
  const [blockedInput, setBlockedInput] = useState<string>("");

  const safeAllowed = Array.isArray(allowedCommands) ? allowedCommands : [];
  const safeBlocked = Array.isArray(blockedCommands) ? blockedCommands : [];
  const styles = ACCENT_STYLES[accent];

  const handleCommitAllowed = (raw: string) => {
    const nextAllowed = addEntries(safeAllowed, raw);
    if (nextAllowed.length !== safeAllowed.length) {
      onChange({
        allowed_commands: nextAllowed,
        blocked_commands: safeBlocked,
      });
    }
  };

  const handleCommitBlocked = (raw: string) => {
    const nextBlocked = addEntries(safeBlocked, raw);
    if (nextBlocked.length !== safeBlocked.length) {
      onChange({
        allowed_commands: safeAllowed,
        blocked_commands: nextBlocked,
      });
    }
  };

  const handleRemoveAllowedAt = (index: number) => {
    onChange({
      allowed_commands: safeAllowed.filter((_, idx) => idx !== index),
      blocked_commands: safeBlocked,
    });
  };

  const handleRemoveBlockedAt = (index: number) => {
    onChange({
      allowed_commands: safeAllowed,
      blocked_commands: safeBlocked.filter((_, idx) => idx !== index),
    });
  };

  return (
    <div
      className={`rounded-lg bg-slate-950/70 border border-slate-800 ${
        compact ? "p-2 space-y-2" : "p-2.5 space-y-2.5"
      }`}
    >
      {!allowShell && (
        <div className="flex items-start gap-1.5 rounded border border-amber-800/50 bg-amber-950/25 px-2 py-1.5 text-[10px] text-amber-200/80">
          <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-0.5 text-amber-400/80" />
          <span>
            Shell execution is currently disabled; rules below apply if Allow
            Shell is enabled.
          </span>
        </div>
      )}

      <div
        className={`${compact ? "space-y-2" : "space-y-2.5"} ${
          allowShell ? "" : "opacity-75"
        }`}
      >
        <CommandPolicySection
          label="Allowed Shell Commands"
          countBadge={
            safeAllowed.length === 0 ? "(any)" : `(${safeAllowed.length})`
          }
          badgeClassName={
            safeAllowed.length === 0
              ? "bg-slate-900 border-slate-700 text-slate-400"
              : styles.allowedBadge
          }
          caption="Empty = any shell command allowed (except blocked). Non-empty = only commands starting with these prefixes are allowed."
          icon={<Terminal className={`w-3.5 h-3.5 ${styles.allowedIcon}`} />}
          commands={safeAllowed}
          pillClassName="bg-emerald-950/75 border-emerald-700/60 text-emerald-200"
          removeBtnClassName="text-emerald-300/75 hover:text-emerald-100 hover:bg-emerald-900/60"
          removeAriaPrefix="Remove allowed command"
          placeholder={"e.g. pytest or backend\\.venv\\Scripts\\python.exe -m pytest"}
          inputValue={allowedInput}
          onInputChange={setAllowedInput}
          onCommitRaw={handleCommitAllowed}
          onRemoveAt={handleRemoveAllowedAt}
          inputFocusClassName={styles.inputFocus}
          addBtnClassName={styles.addBtn}
          compact={compact}
        />

        <div className="border-t border-slate-800/80" />

        <CommandPolicySection
          label="Blocked Shell Commands"
          countBadge={`(${safeBlocked.length})`}
          badgeClassName={
            safeBlocked.length === 0
              ? "bg-slate-900 border-slate-700 text-slate-400"
              : "bg-rose-950/70 border-rose-700/60 text-rose-200"
          }
          caption="Shell commands containing any of these substrings are blocked (e.g. rm -rf /)."
          icon={<ShieldBan className="w-3.5 h-3.5 text-rose-400" />}
          commands={safeBlocked}
          pillClassName="bg-rose-950/75 border-rose-700/60 text-rose-200"
          removeBtnClassName="text-rose-300/75 hover:text-rose-100 hover:bg-rose-900/60"
          removeAriaPrefix="Remove blocked command"
          placeholder="e.g. rm -rf / or git push --force"
          inputValue={blockedInput}
          onInputChange={setBlockedInput}
          onCommitRaw={handleCommitBlocked}
          onRemoveAt={handleRemoveBlockedAt}
          inputFocusClassName="focus:border-rose-500"
          addBtnClassName="bg-rose-950/80 hover:bg-rose-900/90 border-rose-700/70 text-rose-200"
          compact={compact}
        />
      </div>
    </div>
  );
};
