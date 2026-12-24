import { X } from "lucide-react";
import type { RefObject } from "react";
import {
  navigationGroups,
  settingsNavigationItem,
} from "./navigation-config";

export function Sidebar({
  onClose,
  closeButtonRef,
}: {
  onClose?: () => void;
  closeButtonRef?: RefObject<HTMLButtonElement | null>;
}) {
  return (
    <aside className="studio-glass flex h-full w-[240px] shrink-0 flex-col border-r px-4 py-5">
      <nav
        aria-label="Workspace navigation"
        className="flex min-h-0 flex-1 flex-col"
      >
        <div className="mb-9 flex items-start justify-between px-2">
          <div>
            <div className="flex items-center gap-2">
              <span
                className="flex h-7 w-7 items-center justify-center rounded-md bg-accent text-[11px] font-semibold text-accent-foreground"
                aria-hidden="true"
              >
                M
              </span>
              <p className="text-[15px] font-semibold tracking-[-0.02em] text-foreground">
                Makerspace
              </p>
            </div>
            <p className="ml-9 mt-0.5 text-[11px] font-medium tracking-[0.08em] text-muted-strong">
              STUDIO
            </p>
          </div>
          {onClose ? (
            <button
              ref={closeButtonRef}
              type="button"
              onClick={onClose}
              aria-label="Close navigation"
              className="inline-flex h-10 w-10 items-center justify-center rounded-md text-muted-strong transition-colors hover:bg-white/60 hover:text-foreground lg:hidden"
            >
              <X size={18} strokeWidth={1.75} aria-hidden="true" />
            </button>
          ) : null}
        </div>

        <div className="space-y-7 overflow-y-auto">
          {navigationGroups.map((group) => (
            <div key={group.label}>
              <p className="mb-2 px-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-strong">
                {group.label}
              </p>
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.label}
                      type="button"
                      onClick={item.available ? onClose : undefined}
                      aria-current={item.active ? "page" : undefined}
                      aria-disabled={!item.available}
                      title={
                        item.available
                          ? "Current workspace view"
                          : "Available in a later product phase"
                      }
                      className={`flex min-h-10 w-full items-center gap-3 rounded-md border px-2.5 text-left text-[13px] font-medium transition-colors ${
                        item.active
                          ? "border-accent/20 bg-selected text-accent"
                          : "border-transparent text-muted-strong hover:bg-white/60 hover:text-foreground"
                      } ${!item.available ? "cursor-default" : ""}`}
                    >
                      <Icon size={18} strokeWidth={1.75} aria-hidden="true" />
                      <span>{item.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        <div className="mt-auto border-t border-border/80 pt-4">
          <button
            type="button"
            aria-disabled={!settingsNavigationItem.available}
            title="Available in a later product phase"
            className="flex min-h-10 w-full cursor-default items-center gap-3 rounded-md border border-transparent px-2.5 text-left text-[13px] font-medium text-muted-strong hover:bg-white/60"
          >
            <settingsNavigationItem.icon
              size={18}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>{settingsNavigationItem.label}</span>
          </button>
          <div className="mt-5 px-2">
            <p className="text-xs font-medium text-foreground">Workshop view</p>
            <p className="mt-1 text-[11px] leading-4 text-muted-strong">
              Prototype navigation
              <br />
              Unavailable modules are marked
            </p>
          </div>
        </div>
      </nav>
    </aside>
  );
}
