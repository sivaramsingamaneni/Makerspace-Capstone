"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Bell, ChevronDown, LogOut, Menu } from "lucide-react";
import { useAuth } from "@/providers/auth-provider";
import { getDisplayName, getInitials } from "@/lib/auth/identity";
import { getNavigationItemForPath } from "./navigation-config";
import { usePrototypeState } from "./prototype-state";
import {
  canNavigateAfterSignOut,
  getSignOutRecoveryPresentation,
  signOutFailureMessage,
} from "./workspace-signout";
import {
  getSignOutIntent,
  requestConfirmedSignOutNavigationRetry,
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
  const {
    cleanupConfirmedSignOut,
    continueSignOut,
    logout,
    reconcileSignOut,
    retrySignOutRecovery,
    state,
    status,
    user,
  } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const currentItem = getNavigationItemForPath(pathname);
  const isOverview = pathname === "/";
  const displayName = getDisplayName(user?.full_name);
  const initials = getInitials(user?.full_name);
  const mountedRef = useRef(true);
  const navigationStartedRef = useRef(false);
  const feedbackRef = useRef<HTMLElement | null>(null);
  const setFeedbackRef = (element: HTMLElement | null): void => {
    feedbackRef.current = element;
  };
  const [logoutError, setLogoutError] = useState<unknown>();
  const [signOutRecoveryPending, setSignOutRecoveryPending] = useState(false);
  const [signOutRecoveryError, setSignOutRecoveryError] = useState<string>();
  const logoutUnresolved =
    state.status === "recoverable-error" &&
    state.source === "logout" &&
    state.signOutRequested;
  const confirmedSignOutPending =
    getSignOutIntent()?.status === "confirmed";
  const signOutIntent = getSignOutIntent();
  const signOutRecoveryActive =
    state.status === "recovering" && state.recovery.source === "logout";
  const signOutRecoveryPresentation = logoutUnresolved
    ? getSignOutRecoveryPresentation(
        state.reconciliationStatus,
        state.recoveryClassification,
        signOutIntent?.persistenceHydrationFailure,
        signOutIntent?.cleanupFailure,
        signOutIntent?.persistenceStale,
      )
    : undefined;
  const signOutBlocked =
    status === "initializing" ||
    status === "logging-out" ||
    logoutUnresolved ||
    signOutRecoveryActive ||
    confirmedSignOutPending;
  const canSignOut =
    status === "authenticated" ||
    status === "logging-out" ||
    logoutUnresolved ||
    signOutRecoveryActive;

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
    if (status === "logging-out" || logoutUnresolved || signOutRecoveryActive) {
      feedbackRef.current?.focus();
    }
  }, [logoutUnresolved, signOutRecoveryActive, status]);

  function navigateAfterConfirmedSignOut(outcome: unknown): void {
    if (
      !canNavigateAfterSignOut(
        outcome,
        mountedRef.current,
        navigationStartedRef.current,
      )
    ) {
      return;
    }

    const confirmedIntent = getSignOutIntent();
    if (
      confirmedIntent?.status === "confirmed" &&
      requestSignOutNavigation(confirmedIntent.id)
    ) {
      navigationStartedRef.current = true;
      router.replace("/login");
    }
  }

  function handleReturnToSignIn(): void {
    if (!mountedRef.current) return;

    const confirmedIntent = getSignOutIntent();
    if (
      confirmedIntent?.status === "confirmed" &&
      requestConfirmedSignOutNavigationRetry(confirmedIntent.id)
    ) {
      router.replace("/login");
    }
  }

  async function handleRetryStorageRecovery(): Promise<void> {
    if (!mountedRef.current || signOutRecoveryPending) return;
    setSignOutRecoveryError(undefined);
    setSignOutRecoveryPending(true);
    try {
      await retrySignOutRecovery();
    } catch {
      if (mountedRef.current) {
        setSignOutRecoveryError(
          "Sign-out recovery storage could not be verified. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setSignOutRecoveryPending(false);
    }
  }

  async function handleRetryCleanup(): Promise<void> {
    if (!mountedRef.current || signOutRecoveryPending) return;
    setSignOutRecoveryError(undefined);
    setSignOutRecoveryPending(true);
    try {
      await cleanupConfirmedSignOut();
      router.replace("/login");
    } catch {
      if (mountedRef.current) {
        setSignOutRecoveryError(
          "Sign-out completed, but cleanup could not be finished. Please retry.",
        );
      }
    } finally {
      if (mountedRef.current) setSignOutRecoveryPending(false);
    }
  }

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
      navigateAfterConfirmedSignOut(result);
    } catch (error) {
      if (!mountedRef.current) return;
      setLogoutError(error);
      navigateAfterConfirmedSignOut(error);
    }
  }

  async function handleCheckSignOutStatus(): Promise<void> {
    if (
      !mountedRef.current ||
      signOutRecoveryPending ||
      !logoutUnresolved ||
      signOutRecoveryActive
    ) {
      return;
    }

    setSignOutRecoveryError(undefined);
    setSignOutRecoveryPending(true);
    try {
      const result = await reconcileSignOut();
      navigateAfterConfirmedSignOut(result);
    } catch {
      if (mountedRef.current) {
        setSignOutRecoveryError(
          "Sign-out status could not be checked. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setSignOutRecoveryPending(false);
    }
  }

  async function handleContinueSignOut(): Promise<void> {
    if (
      !mountedRef.current ||
      signOutRecoveryPending ||
      !logoutUnresolved ||
      state.reconciliationStatus !== "active-session" ||
      signOutRecoveryActive
    ) {
      return;
    }

    setSignOutRecoveryError(undefined);
    setSignOutRecoveryPending(true);
    try {
      const result = await continueSignOut();
      navigateAfterConfirmedSignOut(result);
    } catch {
      if (mountedRef.current) {
        setSignOutRecoveryError(
          "Sign out could not be completed. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setSignOutRecoveryPending(false);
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
          {confirmedSignOutPending ? (
            <div
              ref={setFeedbackRef}
              role="alert"
              tabIndex={-1}
              className="max-w-[250px] text-right text-xs leading-4 text-danger"
            >
                <span className="block font-medium">
                  {signOutIntent?.cleanupFailure
                    ? "Sign-out completed."
                    : "You&apos;re signed out."}
                </span>
                <span className="block">
                  {signOutIntent?.cleanupFailure
                    ? "Cleanup still needs to be completed."
                    : "Your session has ended. Return to the sign-in page to continue."}
                </span>
            </div>
          ) : signOutMessage || signOutRecoveryPresentation ? (
            <div
              ref={setFeedbackRef}
              role="alert"
              tabIndex={-1}
              className="sr-only max-w-[250px] text-right text-xs leading-4 text-danger sm:not-sr-only sm:block"
            >
              <span className="block font-medium">
                {signOutRecoveryPresentation?.heading ?? signOutFeedback?.heading}
              </span>
              <span className="block">
                {signOutRecoveryError ??
                  signOutRecoveryPresentation?.description ??
                  signOutFeedback?.description}
              </span>
            </div>
          ) : null}
          {confirmedSignOutPending ? (
            <button
              type="button"
              onClick={
                signOutIntent?.cleanupFailure
                  ? () => void handleRetryCleanup()
                  : handleReturnToSignIn
              }
              className="inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2"
            >
              {signOutIntent?.cleanupFailure
                ? signOutRecoveryPending
                  ? "Retrying…"
                  : "Retry cleanup"
                : "Return to sign in"}
            </button>
          ) : null}
          {signOutRecoveryPresentation ? (
            <div className="flex items-center gap-2">
              {signOutRecoveryPresentation.primaryAction ===
              "continue-signout" ? (
                <button
                  type="button"
                  onClick={() => void handleContinueSignOut()}
                  disabled={signOutRecoveryPending || signOutRecoveryActive}
                  className="inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {signOutRecoveryPending ? "Continuing…" : "Continue sign out"}
                </button>
              ) : signOutRecoveryPresentation.primaryAction ===
                "retry-storage" ? (
                <button
                  type="button"
                  onClick={() => void handleRetryStorageRecovery()}
                  disabled={signOutRecoveryPending || signOutRecoveryActive}
                  className="inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {signOutRecoveryPending
                    ? "Retrying…"
                    : "Retry storage recovery"}
                </button>
              ) : signOutRecoveryPresentation.primaryAction ===
                "retry-cleanup" ? (
                <button
                  type="button"
                  onClick={() => void handleRetryCleanup()}
                  disabled={signOutRecoveryPending || signOutRecoveryActive}
                  className="inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {signOutRecoveryPending ? "Retrying…" : "Retry cleanup"}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => void handleCheckSignOutStatus()}
                  disabled={signOutRecoveryPending || signOutRecoveryActive}
                  className="inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {signOutRecoveryPending
                    ? "Checking…"
                    : "Check sign-out status"}
                </button>
              )}
              {signOutRecoveryPresentation.secondaryAction ===
              "check-status" ? (
                <button
                  type="button"
                  onClick={() => void handleCheckSignOutStatus()}
                  disabled={signOutRecoveryPending || signOutRecoveryActive}
                  className="inline-flex h-10 items-center rounded-md border border-control-border bg-white px-3 text-xs font-medium text-foreground transition-colors hover:bg-canvas focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  Check sign-out status
                </button>
              ) : null}
            </div>
          ) : null}
          {status === "logging-out" || signOutRecoveryActive ? (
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
                disabled={
                  status === "logging-out" ||
                  logoutUnresolved ||
                  signOutRecoveryActive
                }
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
                {status === "logging-out" ||
                signOutRecoveryActive ||
                confirmedSignOutPending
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
              aria-label={`Open profile for ${displayName}`}
              title={user?.email ?? "Open user profile"}
              className="flex h-10 items-center gap-2 rounded-md px-1.5 text-left hover:bg-white/60"
            >
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
                {initials}
              </span>
              <span className="hidden text-xs font-medium text-foreground sm:block">
                {displayName}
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
