import React, { useEffect, useRef } from "react";
import {
  Bot,
  Code2,
  Cpu,
  Database,
  PanelRightClose,
  Sparkles,
  Terminal,
  UserCheck,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export type StudioRightPanelId =
  | "inspector"
  | "roles"
  | "memory"
  | "commands"
  | "models"
  | "yaml"
  | "compiled";

export const STUDIO_RIGHT_DEFAULT_WIDTH = 460;
export const STUDIO_RIGHT_MIN_WIDTH = 360;
export const STUDIO_RIGHT_MAX_WIDTH = 780;

export function clampStudioRightWidth(rawWidth: number): number {
  const viewportCap =
    typeof window !== "undefined" && window.innerWidth > 0
      ? Math.max(
          STUDIO_RIGHT_MIN_WIDTH,
          Math.min(STUDIO_RIGHT_MAX_WIDTH, window.innerWidth - 420)
        )
      : STUDIO_RIGHT_MAX_WIDTH;
  return Math.min(
    viewportCap,
    Math.max(STUDIO_RIGHT_MIN_WIDTH, Math.round(rawWidth))
  );
}

interface RailItemConfig {
  id: StudioRightPanelId;
  shortLabel: string;
  headerTitle: string;
  tooltip: string;
  icon: LucideIcon;
  iconColorClass: string;
  count?: number;
  accent?: boolean;
}

export interface StudioRightRailProps {
  activePanel: StudioRightPanelId;
  collapsed: boolean;
  width: number;
  rolesCount: number;
  memoryCount: number;
  commandsCount: number;
  onSelectPanel: (panel: StudioRightPanelId) => void;
  onToggleCollapse: () => void;
  onWidthChange: (nextWidth: number) => void;
  children: React.ReactNode;
}

export const StudioRightRail: React.FC<StudioRightRailProps> = ({
  activePanel,
  collapsed,
  width,
  rolesCount,
  memoryCount,
  commandsCount,
  onSelectPanel,
  onToggleCollapse,
  onWidthChange,
  children,
}) => {
  const dragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
    };
  }, []);

  const effectiveWidth = clampStudioRightWidth(width);

  const groups: { id: string; items: RailItemConfig[] }[] = [
    {
      id: "inspect",
      items: [
        {
          id: "inspector",
          shortLabel: "Inspect",
          headerTitle: "Node Inspector",
          tooltip: "Node & Edge Inspector",
          icon: Bot,
          iconColorClass: "text-indigo-400",
        },
      ],
    },
    {
      id: "configure",
      items: [
        {
          id: "roles",
          shortLabel: "Roles",
          headerTitle: `Roles (${rolesCount})`,
          tooltip: `Roles (${rolesCount})`,
          icon: UserCheck,
          iconColorClass: "text-teal-400",
          count: rolesCount,
        },
        {
          id: "memory",
          shortLabel: "Memory",
          headerTitle: `Memory Stores (${memoryCount})`,
          tooltip: `Memory Stores (${memoryCount})`,
          icon: Database,
          iconColorClass: "text-rose-400",
          count: memoryCount,
        },
        {
          id: "commands",
          shortLabel: "Cmds",
          headerTitle: `Custom Commands (${commandsCount})`,
          tooltip: `Custom Commands (${commandsCount})`,
          icon: Sparkles,
          iconColorClass: "text-amber-400",
          count: commandsCount,
        },
        {
          id: "models",
          shortLabel: "Models",
          headerTitle: "Harness Models",
          tooltip: "Harness Models",
          icon: Cpu,
          iconColorClass: "text-sky-400",
        },
      ],
    },
    {
      id: "output",
      items: [
        {
          id: "yaml",
          shortLabel: "YAML",
          headerTitle: "Blueprint YAML",
          tooltip: "Blueprint YAML",
          icon: Code2,
          iconColorClass: "text-emerald-400",
        },
        {
          id: "compiled",
          shortLabel: "Compile",
          headerTitle: "Compiled & Deploy",
          tooltip: "Compiled Files & Deploy",
          icon: Terminal,
          iconColorClass: "text-cyan-400",
          accent: true,
        },
      ],
    },
  ];

  const allItems = groups.flatMap((g) => g.items);
  const activeMeta =
    allItems.find((item) => item.id === activePanel) ?? allItems[0];
  const ActiveIcon = activeMeta.icon;

  const handleResizeMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragCleanupRef.current?.();

    const startX = e.clientX;
    const startWidth = effectiveWidth;
    const prevCursor = document.body.style.cursor;
    const prevUserSelect = document.body.style.userSelect;

    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const handleMouseMove = (moveEvent: MouseEvent) => {
      onWidthChange(clampStudioRightWidth(startWidth + (startX - moveEvent.clientX)));
    };

    const cleanup = () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", cleanup);
      window.removeEventListener("blur", cleanup);
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevUserSelect;
      if (dragCleanupRef.current === cleanup) {
        dragCleanupRef.current = null;
      }
    };

    dragCleanupRef.current = cleanup;
    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", cleanup);
    window.addEventListener("blur", cleanup);
  };

  return (
    <aside
      data-testid="studio-right-panel"
      className="border-l border-slate-800 bg-slate-900/70 flex flex-row shrink-0 min-h-0"
    >
      {/* Left-edge drag resize handle + collapsible content pane */}
      {!collapsed && (
        <>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-valuemin={STUDIO_RIGHT_MIN_WIDTH}
            aria-valuemax={STUDIO_RIGHT_MAX_WIDTH}
            aria-valuenow={effectiveWidth}
            title="Drag to resize panel (double-click to reset)"
            onMouseDown={handleResizeMouseDown}
            onDoubleClick={() => onWidthChange(STUDIO_RIGHT_DEFAULT_WIDTH)}
            className="w-1.5 cursor-col-resize hover:bg-indigo-500/50 active:bg-indigo-500 transition-colors shrink-0"
          />

          <div
            style={{ width: `${effectiveWidth}px` }}
            className="flex flex-col min-w-0 min-h-0 overflow-hidden"
          >
            <div className="px-3.5 py-2 border-b border-slate-800 bg-slate-950/60 flex items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2 min-w-0">
                <ActiveIcon
                  className={`w-4 h-4 shrink-0 ${activeMeta.iconColorClass}`}
                />
                <span className="text-xs font-semibold text-slate-100 truncate">
                  {activeMeta.headerTitle}
                </span>
              </div>
              <button
                type="button"
                onClick={onToggleCollapse}
                title="Collapse right panel"
                aria-label="Collapse right panel"
                className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer shrink-0"
              >
                <PanelRightClose className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
              {children}
            </div>
          </div>
        </>
      )}

      {/* Always-visible 60px outer-right vertical icon rail */}
      <nav
        aria-label="Studio right panel navigation"
        className="w-[60px] shrink-0 border-l border-slate-800 bg-slate-950/90 flex flex-col items-center py-2 gap-1 select-none overflow-y-auto"
      >
        {groups.map((group, groupIndex) => (
          <React.Fragment key={group.id}>
            {groupIndex > 0 && (
              <div className="w-8 border-t border-slate-800/80 my-1" />
            )}
            {group.items.map((item) => {
              const Icon = item.icon;
              const isActive = !collapsed && activePanel === item.id;

              const buttonStyleClass = item.accent
                ? isActive
                  ? "bg-cyan-600/30 border border-cyan-400 text-cyan-100 shadow-sm shadow-cyan-500/20"
                  : "text-cyan-300 border border-cyan-800/50 bg-cyan-950/30 hover:bg-cyan-950/60 hover:text-cyan-200"
                : isActive
                  ? "bg-indigo-600/25 border border-indigo-500 text-white shadow-sm shadow-indigo-500/15"
                  : "border border-transparent text-slate-400 hover:text-slate-100 hover:bg-slate-900";

              return (
                <button
                  key={item.id}
                  type="button"
                  title={item.tooltip}
                  aria-label={item.tooltip}
                  aria-pressed={isActive}
                  data-testid={`studio-rail-btn-${item.id}`}
                  onClick={() => {
                    if (!collapsed && activePanel === item.id) {
                      onToggleCollapse();
                    } else {
                      onSelectPanel(item.id);
                    }
                  }}
                  className={`w-[52px] py-1.5 px-1 rounded-lg flex flex-col items-center justify-center gap-0.5 relative transition-all cursor-pointer ${buttonStyleClass}`}
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span className="text-[10px] font-medium leading-tight tracking-tight truncate max-w-full">
                    {item.shortLabel}
                  </span>
                  {item.count !== undefined && item.count > 0 && (
                    <span className="absolute top-0.5 right-0.5 text-[9px] font-mono px-1 rounded-full leading-tight bg-slate-800 text-slate-200">
                      {item.count}
                    </span>
                  )}
                </button>
              );
            })}
          </React.Fragment>
        ))}
      </nav>
    </aside>
  );
};
