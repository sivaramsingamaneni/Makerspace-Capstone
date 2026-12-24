import { Bell, ChevronDown, Menu } from "lucide-react";
import { usePrototypeState } from "./prototype-state";

export function WorkspaceHeader({
  menuButtonRef,
  onMenu,
}: {
  menuButtonRef: React.RefObject<HTMLButtonElement | null>;
  onMenu: () => void;
}) {
  const { demoMode } = usePrototypeState();

  return (
    <header className="studio-glass sticky top-0 z-20 flex h-14 items-center border-b px-4 sm:px-6 lg:px-8">
      <div className="mx-auto flex w-full max-w-[1440px] items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <button
            ref={menuButtonRef}
            type="button"
            onClick={onMenu}
            aria-label="Open navigation"
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-muted-strong transition-colors hover:bg-white/60 hover:text-foreground lg:hidden"
          >
            <Menu size={20} strokeWidth={1.75} aria-hidden="true" />
          </button>
          <div className="flex min-w-0 items-center gap-2 text-[13px]">
            <span className="hidden text-muted-strong sm:inline">Workspace</span>
            <span className="hidden text-muted-strong sm:inline" aria-hidden="true">
              /
            </span>
            <span className="truncate font-semibold text-foreground">
              Overview
            </span>
            {demoMode ? (
              <span className="ml-1 hidden rounded-md border border-accent/20 bg-selected px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-accent md:inline">
                Demo data
              </span>
            ) : null}
          </div>
        </div>
        <div className="flex items-center gap-2 sm:gap-3">
          <button
            type="button"
            aria-label="Notifications (not connected)"
            aria-disabled="true"
            title="Notifications are not connected"
            className="inline-flex h-10 w-10 cursor-default items-center justify-center rounded-md text-muted-strong hover:bg-white/60"
          >
            <Bell size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="Open prototype profile menu"
            aria-disabled="true"
            title="Profile menu is not connected"
            className="flex h-10 items-center gap-2 rounded-md px-1.5 text-left hover:bg-white/60"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
              MS
            </span>
            <span className="hidden text-xs font-medium text-foreground sm:block">
              Studio preview
            </span>
            <ChevronDown
              size={15}
              strokeWidth={1.75}
              className="hidden text-muted-strong sm:block"
              aria-hidden="true"
            />
          </button>
        </div>
      </div>
    </header>
  );
}
