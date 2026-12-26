"use client";

import { useEffect, useRef, useState } from "react";
import { Sidebar } from "./sidebar";
import { PrototypeStateProvider, usePrototypeState } from "./prototype-state";
import { WorkspaceHeader } from "./workspace-header";
import { useAuth } from "@/providers/auth-provider";
import { getSignOutIntent } from "@/providers/auth-signout-intent";

function WorkspaceFrame({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const wasDrawerOpen = useRef(false);
  const { opaque } = usePrototypeState();
  const { state, status } = useAuth();
  const signOutBlocked =
    status === "initializing" ||
    status === "logging-out" ||
    (state.status === "recovering" &&
      state.recovery.source === "logout") ||
    getSignOutIntent()?.status === "confirmed" ||
    (state.status === "recoverable-error" &&
      state.source === "logout" &&
      state.signOutRequested);

  useEffect(() => {
    if (!drawerOpen && wasDrawerOpen.current) {
      menuButtonRef.current?.focus();
    }
    wasDrawerOpen.current = drawerOpen;
    if (!drawerOpen) return;

    closeButtonRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawerOpen(false);
      if (event.key !== "Tab") return;

      const drawer = document.querySelector<HTMLElement>(
        '[role="dialog"][aria-label="Workspace navigation drawer"]',
      );
      const focusable = drawer
        ? Array.from(
            drawer.querySelectorAll<HTMLElement>(
              'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
            ),
          )
        : [];

      if (!focusable.length) return;

      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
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
         <div className="hidden lg:block" inert={signOutBlocked || undefined}>
          <Sidebar />
        </div>

         {drawerOpen && !signOutBlocked ? (
           <div
             className="fixed inset-0 z-40 lg:hidden"
             role="presentation"
             inert={signOutBlocked || undefined}
           >
            <button
              type="button"
              onClick={() => setDrawerOpen(false)}
              aria-label="Close navigation"
              className="absolute inset-0 cursor-default bg-foreground/20"
            />
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Workspace navigation drawer"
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
          <WorkspaceHeader
            menuButtonRef={menuButtonRef}
            onMenu={() => {
              if (!signOutBlocked) setDrawerOpen(true);
            }}
          />
          <main
            aria-busy={signOutBlocked}
            inert={signOutBlocked || undefined}
            className="relative mx-auto w-full max-w-[1440px] px-4 py-8 sm:px-6 lg:px-8"
          >
            {children}
            {signOutBlocked ? (
              <div
                aria-hidden="true"
                className="absolute inset-0 z-10 flex items-start justify-center bg-surface/70 pt-8 backdrop-blur-[1px]"
              >
                <p className="rounded-md border border-border bg-white px-4 py-3 text-sm font-medium text-foreground shadow-sm">
                  {status === "logging-out"
                    ? "Signing out…"
                    : status === "initializing"
                      ? "Checking sign-out state…"
                    : "Sign out could not be confirmed."}
                </p>
              </div>
            ) : null}
          </main>
        </div>
      </div>
    </div>
  );
}

export function WorkspaceLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <PrototypeStateProvider>
      <WorkspaceFrame>{children}</WorkspaceFrame>
    </PrototypeStateProvider>
  );
}
