"use client";

import {
  Bell,
  BookOpen,
  CalendarDays,
  ChevronDown,
  ClipboardCheck,
  ClipboardList,
  FolderKanban,
  Hammer,
  LayoutDashboard,
  Menu,
  Package,
  Settings2,
  ShieldCheck,
  Users,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { LucideIcon } from "lucide-react";
import { ComponentPreview } from "./component-preview";
import { OverviewDashboard } from "./overview-dashboard";

type NavigationItem = {
  label: string;
  icon: LucideIcon;
  active?: boolean;
};

const navigationGroups: { label: string; items: NavigationItem[] }[] = [
  {
    label: "Workspace",
    items: [{ label: "Overview", icon: LayoutDashboard, active: true }],
  },
  {
    label: "Operations",
    items: [
      { label: "Inventory", icon: Package },
      { label: "Projects", icon: FolderKanban },
      { label: "Requests", icon: ClipboardList },
      { label: "Allocations & returns", icon: ClipboardCheck },
      { label: "Bookings", icon: CalendarDays },
    ],
  },
  {
    label: "Stewardship",
    items: [
      { label: "Maintenance", icon: Hammer },
      { label: "Damage reports", icon: ShieldCheck },
      { label: "People & access", icon: Users },
      { label: "Audit log", icon: BookOpen },
    ],
  },
];

function Navigation({
  onNavigate,
  onClose,
  closeButtonRef,
}: {
  onNavigate?: () => void;
  onClose?: () => void;
  closeButtonRef?: React.RefObject<HTMLButtonElement | null>;
}) {
  return (
    <nav aria-label="Prototype navigation" className="flex min-h-0 flex-1 flex-col">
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
                    onClick={item.active ? onNavigate : undefined}
                    aria-current={item.active ? "page" : undefined}
                    aria-disabled={!item.active}
                    title={
                      item.active
                        ? "Current prototype view"
                        : "Available in a later product phase"
                    }
                    className={`flex min-h-10 w-full items-center gap-3 rounded-md border px-2.5 text-left text-[13px] font-medium transition-colors ${
                      item.active
                        ? "border-accent/20 bg-selected text-accent"
                        : "border-transparent text-muted-strong hover:bg-white/60 hover:text-foreground"
                    } ${!item.active ? "cursor-default" : ""}`}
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
          aria-disabled="true"
          title="Available in a later product phase"
          className="flex min-h-10 w-full cursor-default items-center gap-3 rounded-md border border-transparent px-2.5 text-left text-[13px] font-medium text-muted-strong hover:bg-white/60"
        >
          <Settings2 size={18} strokeWidth={1.75} aria-hidden="true" />
          <span>Settings</span>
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
  );
}

function Sidebar({
  onClose,
  closeButtonRef,
}: {
  onClose?: () => void;
  closeButtonRef?: React.RefObject<HTMLButtonElement | null>;
}) {
  return (
    <aside className="studio-glass flex h-full w-[240px] shrink-0 flex-col border-r px-4 py-5">
      <Navigation
        onNavigate={onClose}
        onClose={onClose}
        closeButtonRef={closeButtonRef}
      />
    </aside>
  );
}

function TopHeader({
  onMenu,
  menuButtonRef,
  demoMode,
}: {
  onMenu: () => void;
  menuButtonRef: React.RefObject<HTMLButtonElement | null>;
  demoMode: boolean;
}) {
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

export function AppShell() {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [opaque, setOpaque] = useState(false);
  const [demoMode, setDemoMode] = useState(true);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const wasDrawerOpen = useRef(false);

  useEffect(() => {
    if (!drawerOpen && wasDrawerOpen.current) {
      menuButtonRef.current?.focus();
    }
    wasDrawerOpen.current = drawerOpen;
    if (!drawerOpen) return;

    closeButtonRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDrawerOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = "";
    };
  }, [drawerOpen]);

  return (
    <div
      data-transparency={opaque ? "opaque" : undefined}
      className="min-h-screen bg-canvas p-2 sm:p-3"
    >
      <div className="flex min-h-[calc(100vh-16px)] overflow-hidden rounded-[16px] border border-border bg-navigation sm:min-h-[calc(100vh-24px)]">
        <div className="hidden lg:block">
          <Sidebar />
        </div>

        {drawerOpen ? (
          <div className="fixed inset-0 z-40 lg:hidden" role="presentation">
            <button
              type="button"
              onClick={() => setDrawerOpen(false)}
              aria-label="Close navigation"
              className="absolute inset-0 cursor-default bg-foreground/20"
            />
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Prototype navigation drawer"
              className="relative h-full w-[min(86vw,300px)]"
            >
              <Sidebar
                onClose={() => setDrawerOpen(false)}
                closeButtonRef={closeButtonRef}
              />
            </div>
          </div>
        ) : null}

        <div className="min-w-0 flex-1 bg-surface lg:my-1 lg:mr-1 lg:overflow-hidden lg:rounded-[14px]">
          <TopHeader
            menuButtonRef={menuButtonRef}
            demoMode={demoMode}
            onMenu={() => setDrawerOpen(true)}
          />
          <main className="mx-auto w-full max-w-[1440px] px-4 py-8 sm:px-6 lg:px-8">
            <div className="mb-8 flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
              <div>
                <p className="mb-2 text-xs font-medium tracking-[0.04em] text-muted-strong">
                  Workshop overview
                </p>
                <h1 className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground">
                  Good morning, Studio
                </h1>
                <p className="mt-1.5 max-w-xl text-sm text-muted-strong">
                  A focused view of resources, requests, projects, and bookings.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <label className="flex items-center gap-2 text-xs text-muted-strong">
                  <span>Data view</span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={demoMode}
                    onClick={() => setDemoMode((value) => !value)}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
                      demoMode
                        ? "border-accent bg-accent"
                        : "border-control-border bg-surface"
                    }`}
                  >
                    <span className="sr-only">
                      {demoMode
                        ? "Show empty state"
                        : "Show populated demo state"}
                    </span>
                    <span
                      className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                        demoMode ? "translate-x-6" : "translate-x-1"
                      }`}
                      aria-hidden="true"
                    />
                  </button>
                  <span className="font-medium text-foreground">
                    {demoMode ? "Demo" : "Empty"}
                  </span>
                </label>
                <span className="h-4 border-l border-border" aria-hidden="true" />
                <label className="flex items-center gap-2 text-xs text-muted-strong">
                  <span>Surface</span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={opaque}
                    onClick={() => setOpaque((value) => !value)}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
                      opaque
                        ? "border-accent bg-accent"
                        : "border-control-border bg-surface"
                    }`}
                  >
                    <span className="sr-only">
                      {opaque ? "Use frosted surfaces" : "Use opaque surfaces"}
                    </span>
                    <span
                      className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                        opaque ? "translate-x-6" : "translate-x-1"
                      }`}
                      aria-hidden="true"
                    />
                  </button>
                  <span className="font-medium text-foreground">
                    {opaque ? "Opaque" : "Frosted"}
                  </span>
                </label>
              </div>
            </div>
            <OverviewDashboard demoMode={demoMode} />
            <ComponentPreview />
          </main>
        </div>
      </div>
    </div>
  );
}
