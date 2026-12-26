"use client";

import { useEffect, useRef } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@/providers/auth-provider";
import {
  getSignOutIntent,
  requestConfirmedSignOutNavigationRetry,
  requestSignOutNavigation,
} from "@/providers/auth-signout-intent";
import { AccessDenied } from "./access-denied";
import { WorkspaceLayout } from "@/components/layout/workspace-layout";
import {
  getWorkspaceRoutePolicy,
  isKnownWorkspaceRoute,
  isPermissionRequirementSatisfied,
} from "@/lib/auth/permission-policy";

function AuthBoundaryScreen({
  heading,
  description,
  action,
}: {
  heading: string;
  description: string;
  action?: {
    label: string;
    onClick: () => void;
  };
}) {
  return (
    <main
      className="flex min-h-screen items-center justify-center bg-canvas px-4 py-8 text-foreground sm:px-6"
      aria-busy={!action}
    >
      <section
        aria-labelledby="workspace-auth-boundary-heading"
        className="studio-glass w-full max-w-[420px] rounded-[12px] border px-6 py-7 shadow-[0_8px_24px_rgba(27,41,57,0.06)] sm:px-8 sm:py-8"
      >
        <h1
          id="workspace-auth-boundary-heading"
          className="text-lg font-semibold tracking-[-0.02em]"
        >
          {heading}
        </h1>
        <p className="mt-2 text-sm leading-6 text-muted-strong">{description}</p>
        {action ? (
          <button
            type="button"
            onClick={action.onClick}
            className="mt-6 inline-flex h-10 items-center rounded-md bg-accent px-3 text-xs font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2"
          >
            {action.label}
          </button>
        ) : (
          <p className="mt-6 text-xs font-medium text-muted-strong" role="status">
            Please wait…
          </p>
        )}
      </section>
    </main>
  );
}

export function WorkspaceRouteGuard({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const router = useRouter();
  const pathname = usePathname();
  const { permissions, state, status } = useAuth();
  const redirectStartedRef = useRef(false);
  const confirmedNavigationStartedRef = useRef(false);

  const signOutIntent = getSignOutIntent();
  const confirmedSignOut = signOutIntent?.status === "confirmed";
  const logoutRecovery =
    state.status === "recoverable-error" && state.source === "logout";
  const shouldReturnToLogin =
    !confirmedSignOut &&
    (status === "unauthenticated" || state.status === "recoverable-error");
  const routePolicy = getWorkspaceRoutePolicy(pathname);
  const knownWorkspaceRoute = isKnownWorkspaceRoute(pathname);
  const routeAuthorized =
    routePolicy !== undefined &&
    isPermissionRequirementSatisfied(
      routePolicy.requirement,
      permissions,
      status === "authenticated",
    );

  useEffect(() => {
    if (
      confirmedSignOut &&
      signOutIntent &&
      !confirmedNavigationStartedRef.current &&
      requestSignOutNavigation(signOutIntent.id)
    ) {
      confirmedNavigationStartedRef.current = true;
      router.replace("/login");
      return;
    }

    if (shouldReturnToLogin && !redirectStartedRef.current) {
      redirectStartedRef.current = true;
      router.replace("/login");
    }
  }, [
    confirmedSignOut,
    router,
    shouldReturnToLogin,
    signOutIntent,
  ]);

  if (status === "authenticated" && !signOutIntent) {
    return (
      <WorkspaceLayout>
        {!knownWorkspaceRoute || routeAuthorized ? children : <AccessDenied />}
      </WorkspaceLayout>
    );
  }

  if (confirmedSignOut && signOutIntent) {
    return (
      <AuthBoundaryScreen
        heading="You’re signed out"
        description="Your session has ended. Return to the sign-in page to complete sign-out recovery."
        action={
          requestConfirmedSignOutNavigationRetry(signOutIntent.id)
            ? {
                label: "Return to sign in",
                onClick: () => router.replace("/login"),
              }
            : undefined
        }
      />
    );
  }

  if (status === "initializing") {
    return (
      <AuthBoundaryScreen
        heading="Checking your session"
        description="Please wait while we securely connect to your workspace."
      />
    );
  }

  if (status === "authenticating") {
    return (
      <AuthBoundaryScreen
        heading="Signing you in"
        description="Please wait while your workspace session is verified."
      />
    );
  }

  if (status === "logging-out") {
    return (
      <AuthBoundaryScreen
        heading="Signing out"
        description="Please wait while we securely end your workspace session."
      />
    );
  }

  if (status === "recovering") {
    return (
      <AuthBoundaryScreen
        heading={
          state.status === "recovering" && state.recovery.source === "logout"
            ? "Resolving sign-out"
            : "Recovering your session"
        }
        description="Please wait while authentication recovery completes."
      />
    );
  }

  if (logoutRecovery) {
    return (
      <AuthBoundaryScreen
        heading="Sign-out recovery required"
        description="Opening the secure sign-in recovery page so you can explicitly verify or continue sign out."
      />
    );
  }

  return (
    <AuthBoundaryScreen
      heading="Sign-in required"
      description="Redirecting you to the sign-in page before opening the workspace."
    />
  );
}
