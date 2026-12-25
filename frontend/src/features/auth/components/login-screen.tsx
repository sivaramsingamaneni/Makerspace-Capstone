"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { LoginRequest } from "@/types/auth";
import { useAuth } from "@/providers/auth-provider";
import {
  clearSignOutIntent,
  getSignOutIntent,
} from "@/providers/auth-signout-intent";
import { LoginForm } from "./login-form";
import { loginErrorMessage } from "./login-error";
import {
  getAuthPresentation,
  recoveryActionMessage,
  restorationMessage,
} from "./auth-presentation";
import { getSignOutRecoveryPresentation } from "@/components/layout/workspace-signout";

function AuthStatePanel({
  heading,
  description,
  loading = false,
  action,
  secondaryAction,
}: {
  heading: string;
  description: string;
  loading?: boolean;
  action?: {
    label: string;
    onClick: () => void;
    disabled?: boolean;
  };
  secondaryAction?: {
    label: string;
    onClick: () => void;
    disabled?: boolean;
  };
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-busy={loading || action?.disabled || undefined}
      className="space-y-4 rounded-md border border-border bg-white px-4 py-5 text-center"
    >
      {loading ? (
        <span
          className="mx-auto block h-6 w-6 animate-spin rounded-full border-2 border-accent-soft border-t-accent motion-reduce:animate-none"
          aria-hidden="true"
        />
      ) : null}
      <div className="space-y-2">
        <h1
          id="login-heading"
          className="text-[20px] font-semibold leading-6 tracking-[-0.02em] text-foreground"
        >
          {heading}
        </h1>
        <p className="text-sm leading-5 text-muted-strong">{description}</p>
      </div>
      {action ? (
        <button
          type="button"
          onClick={action.onClick}
          disabled={action.disabled}
          className="inline-flex h-11 w-full items-center justify-center rounded-md bg-accent px-4 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {action.label}
        </button>
      ) : null}
      {secondaryAction ? (
        <button
          type="button"
          onClick={secondaryAction.onClick}
          disabled={secondaryAction.disabled}
          className="inline-flex h-10 w-full items-center justify-center rounded-md border border-control-border bg-white px-4 text-sm font-medium text-foreground transition-colors hover:bg-canvas focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {secondaryAction.label}
        </button>
      ) : null}
    </div>
  );
}

function LoginHeading() {
  return (
    <div className="mb-8">
      <h1
        id="login-heading"
        className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground"
      >
        Welcome back.
      </h1>
      <p className="mt-2 text-sm text-muted-strong">
        Sign in to continue to your workspace.
      </p>
    </div>
  );
}

export function LoginScreen() {
  const router = useRouter();
  const {
    continueSignOut,
    login,
    recoverAuthentication,
    reconcileSignOut,
    state,
    status,
  } = useAuth();
  const mountedRef = useRef(true);
  const navigationStartedRef = useRef(false);
  const [formError, setFormError] = useState<string>();
  const [recoveryActionPending, setRecoveryActionPending] = useState(false);
  const [recoveryActionError, setRecoveryActionError] = useState<string>();

  useEffect(() => {
    mountedRef.current = true;

    const confirmedIntent = getSignOutIntent();
    if (confirmedIntent?.status === "confirmed") {
      clearSignOutIntent(confirmedIntent.id);
    }

    if (status === "authenticated" && !navigationStartedRef.current) {
      navigationStartedRef.current = true;
      router.replace("/");
    }

    return () => {
      mountedRef.current = false;
    };
  }, [router, status]);

  function navigateToWorkspace() {
    if (!mountedRef.current || navigationStartedRef.current) return;

    navigationStartedRef.current = true;
    router.replace("/");
  }

  async function handleSubmit(credentials: LoginRequest): Promise<void> {
    if (!mountedRef.current) return;

    setFormError(undefined);

    try {
      await login(credentials);

      navigateToWorkspace();
    } catch (error) {
      if (mountedRef.current) {
        setFormError(loginErrorMessage(error));
      }
    }
  }

  async function handleRecovery(): Promise<void> {
    if (
      !mountedRef.current ||
      recoveryActionPending ||
      state.status !== "recoverable-error" ||
      state.source === "logout"
    ) {
      return;
    }

    setRecoveryActionError(undefined);
    setRecoveryActionPending(true);
    try {
      await recoverAuthentication();
    } catch {
      if (mountedRef.current) {
        setRecoveryActionError(
          "Session recovery could not be started. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setRecoveryActionPending(false);
    }
  }

  async function handleCheckSignOutStatus(): Promise<void> {
    if (
      !mountedRef.current ||
      recoveryActionPending ||
      state.status !== "recoverable-error" ||
      state.source !== "logout"
    ) {
      return;
    }

    setRecoveryActionError(undefined);
    setRecoveryActionPending(true);
    try {
      await reconcileSignOut();
    } catch {
      if (mountedRef.current) {
        setRecoveryActionError(
          "Sign-out status could not be checked. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setRecoveryActionPending(false);
    }
  }

  async function handleContinueSignOut(): Promise<void> {
    if (
      !mountedRef.current ||
      recoveryActionPending ||
      state.status !== "recoverable-error" ||
      state.source !== "logout" ||
      state.reconciliationStatus !== "active-session"
    ) {
      return;
    }

    setRecoveryActionError(undefined);
    setRecoveryActionPending(true);
    try {
      await continueSignOut();
    } catch {
      if (mountedRef.current) {
        setRecoveryActionError(
          "Sign out could not be completed. Please try again.",
        );
      }
    } finally {
      if (mountedRef.current) setRecoveryActionPending(false);
    }
  }

  const presentation = getAuthPresentation(state);

  if (presentation === "initializing") {
    return (
      <AuthStatePanel
        heading="Checking your session"
        description="Please wait while we securely connect to your workspace."
        loading
      />
    );
  }

  if (presentation === "logging-out") {
    return (
      <AuthStatePanel
        heading="Signing out"
        description="Please wait while we securely end your workspace session."
        loading
      />
    );
  }

  if (presentation === "recovering") {
    const signOutRecovery =
      state.status === "recovering" && state.recovery.source === "logout"
        ? state.recovery.action
        : undefined;
    return (
      <AuthStatePanel
        heading={
          signOutRecovery === "reconcile-signout"
            ? "Checking sign-out status…"
            : signOutRecovery === "continue-signout"
              ? "Continuing sign out…"
              : "Recovering your session"
        }
        description={
          signOutRecovery
            ? "Please wait while we securely resolve your sign-out request."
            : "Please wait while we securely verify your workspace session."
        }
        loading
      />
    );
  }

  if (presentation === "authenticated") {
    return (
      <AuthStatePanel
        heading="Opening your workspace"
        description="Your session is verified. Redirecting you now."
        loading
      />
    );
  }

  if (state.status === "recoverable-error") {
    const message = restorationMessage(
      state.error,
      state.partialAuthentication,
      state.source,
      state.recoveryClassification,
    );
    const signOutRecovery =
      state.source === "logout"
        ? getSignOutRecoveryPresentation(
            state.reconciliationStatus,
            state.recoveryClassification,
          )
        : undefined;
    const recoveryAction =
      state.source === "logout"
        ? signOutRecovery?.primaryAction === "continue-signout"
          ? {
              label: "Continue sign out",
            }
          : {
              label: "Check sign-out status",
            }
        : recoveryActionMessage(state.source);
    const recoveryActionHandler =
      state.source === "logout"
        ? signOutRecovery?.primaryAction === "continue-signout"
          ? handleContinueSignOut
          : handleCheckSignOutStatus
        : handleRecovery;
    return (
      <AuthStatePanel
        heading={signOutRecovery?.heading ?? message.heading}
        description={
          recoveryActionError ??
          signOutRecovery?.description ??
          message.description
        }
        action={
          recoveryAction
            ? {
                label: recoveryAction.label,
                onClick: recoveryActionHandler,
                disabled:
                  recoveryActionPending || status === "recovering",
              }
            : undefined
        }
        secondaryAction={
          signOutRecovery?.secondaryAction === "check-status"
            ? {
                label: "Check sign-out status",
                onClick: handleCheckSignOutStatus,
                disabled:
                  recoveryActionPending || status === "recovering",
              }
            : undefined
        }
      />
    );
  }

  return (
    <>
      <LoginHeading />
      <LoginForm
        onSubmit={handleSubmit}
        isLoading={status === "authenticating"}
        formError={formError}
      />
    </>
  );
}
