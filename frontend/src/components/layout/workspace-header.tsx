"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Bell, ChevronDown, LogOut, Menu } from "lucide-react";
import { useAuth } from "@/providers/auth-provider";
import { getNavigationItemForPath } from "./navigation-config";
import { usePrototypeState } from "./prototype-state";
import {
  canNavigateAfterSignOut,
  signOutFailureMessage,
} from "./workspace-signout";
import {
  getSignOutIntent,
  requestSignOutNavigation,
} from "@/providers/auth-signout-intent";

export function WorkspaceHeader({
  menuButtonRef,
  onMenu,
}: {
  menuButtonRef: React.RefObject<HTMLButtonElement | null>;
  onMenu: () => void;
}) {
  const { demoMode } = usePrototypeState();
  const { logout, state, status } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const currentItem = getNavigationItemForPath(pathname);
  const isOverview = pathname === "/";
  const mountedRef = useRef(true);
  const navigationStartedRef = useRef(false);
  const feedbackRef = useRef<HTMLElement | null>(null);
  const setFeedbackRef = (element: HTMLElement | null): void => {
    feedbackRef.current = element;
  };
  const [logoutError, setLogoutError] = useState<unknown>();
  const logoutUnresolved =
    state.status === "recoverable-error" &&
    state.source === "logout" &&
    state.signOutRequested;
  const confirmedSignOutPending =
    getSignOutIntent()?.status === "confirmed";
  const signOutBlocked =
    status === "logging-out" || logoutUnresolved || confirmedSignOutPending;
  const canSignOut =
    status === "authenticated" ||
    status === "logging-out" ||
    logoutUnresolved;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    const confirmedIntent = getSignOutIntent();
    if (
      confirmedIntent?.status === "confirmed" &&
      mountedRef.current &&
      !navigationStartedRef.current &&
      requestSignOutNavigation(confirmedIntent.id)
    ) {
      navigationStartedRef.current = true;
      router.replace("/login");
    }
  }, [router]);

  useEffect(() => {
    if (status === "logging-out" || logoutUnresolved) {
      feedbackRef.current?.focus();
    }
  }, [logoutUnresolved, status]);

  async function handleSignOut(): Promise<void> {
    if (
      !mountedRef.current ||
      status !== "authenticated" ||
      logoutUnresolved
    ) {
      return;
    }

    setLogoutError(undefined);
    try {
      const result = await logout();
      const confirmedIntent = getSignOutIntent();
      if (
        canNavigateAfterSignOut(
          result,
          mountedRef.current,
          navigationStartedRef.current,
        ) &&
        confirmedIntent?.status === "confirmed" &&
        requestSignOutNavigation(confirmedIntent.id)
      ) {
        navigationStartedRef.current = true;
        router.replace("/login");
      }
    } catch (error) {
      if (!mountedRef.current) return;
      setLogoutError(error);
      const confirmedIntent = getSignOutIntent();
      if (
        canNavigateAfterSignOut(
          error,
          mountedRef.current,
          navigationStartedRef.current,
        ) &&
        confirmedIntent?.status === "confirmed" &&
        requestSignOutNavigation(confirmedIntent.id)
      ) {
        navigationStartedRef.current = true;
        router.replace("/login");
      }
    }
  }

  const signOutMessage = logoutError ?? (logoutUnresolved ? state.error : undefined);
  const signOutFeedback = signOutMessage
    ? signOutFailureMessage(signOutMessage)
    : undefined;

  return (
    <header className="studio-glass sticky top-0 z-20 flex h-14 items-center border-b px-4 sm:px-6 lg:px-8">
      <div className="mx-auto flex w-full max-w-[1440px] items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <button
            ref={menuButtonRef}
            type="button"
            onClick={onMenu}
            disabled={signOutBlocked}
            aria-label="Open navigation"
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-muted-strong transition-colors hover:bg-white/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 lg:hidden"
          >
            <Menu size={20} strokeWidth={1.75} aria-hidden="true" />
          </button>
          <div className="flex min-w-0 items-center gap-2 text-[13px]">
            <span className="hidden text-muted-strong sm:inline">
              {currentItem?.group ?? "Workspace"}
            </span>
            <span className="hidden text-muted-strong sm:inline" aria-hidden="true">
              /
            </span>
            <span className="truncate font-semibold text-foreground">
              {currentItem?.pageTitle ?? "Workspace"}
            </span>
            {demoMode && isOverview ? (
              <span className="ml-1 hidden rounded-md border border-accent/20 bg-selected px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-accent md:inline">
                Demo data
              </span>
            ) : null}
          </div>
        </div>
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          {signOutMessage ? (
            <div
              ref={setFeedbackRef}
              role="alert"
              tabIndex={-1}
              className="sr-only max-w-[250px] text-right text-xs leading-4 text-danger sm:not-sr-only sm:block"
            >
              <span className="block font-medium">{signOutFeedback?.heading}</span>
              <span className="block">{signOutFeedback?.description}</span>
            </div>
          ) : null}
          {status === "logging-out" || confirmedSignOutPending ? (
            <span
              ref={setFeedbackRef}
              role="status"
              aria-live="polite"
              tabIndex={-1}
              className="sr-only text-xs text-muted-strong sm:not-sr-only sm:inline"
            >
                Signing out…
            </span>
          ) : null}
          {canSignOut ? (
            <button
              type="button"
              onClick={() => void handleSignOut()}
              disabled={status === "logging-out" || logoutUnresolved}
              aria-label={
                status === "logging-out"
                  ? "Signing out"
                  : logoutUnresolved
                    ? "Sign out unresolved"
                    : "Sign out"
              }
              title={logoutUnresolved ? "Sign out unresolved" : "Sign out"}
              className="inline-flex h-10 items-center gap-1.5 rounded-md px-2 text-xs font-medium text-muted-strong transition-colors hover:bg-white/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <LogOut size={17} strokeWidth={1.75} aria-hidden="true" />
              <span className="hidden sm:inline">
                {status === "logging-out" || confirmedSignOutPending
                  ? "Signing out…"
                  : "Sign out"}
              </span>
            </button>
          ) : null}
          <div inert={signOutBlocked || undefined} className="flex items-center gap-2 sm:gap-3">
            <Link
              href="/notifications"
              aria-label="Open notifications"
              title="Open notifications"
              className="inline-flex h-10 w-10 items-center justify-center rounded-md text-muted-strong hover:bg-white/60"
            >
              <Bell size={18} strokeWidth={1.75} aria-hidden="true" />
            </Link>
            <Link
              href="/profile"
              aria-label="Open user profile"
              title="Open user profile"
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
            </Link>
          </div>
        </div>
      </div>
    </header>
  );
}
