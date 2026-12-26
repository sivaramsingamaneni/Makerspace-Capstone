import {
  LogoutOrchestrationError,
} from "@/lib/auth/auth-orchestration";

export type SignOutNavigationDecision = "navigate" | "stay";

export type SignOutRecoveryPresentation = {
  heading: string;
  description: string;
  primaryAction:
    | "check-status"
    | "continue-signout"
    | "retry-storage"
    | "retry-cleanup";
  secondaryAction?: "check-status";
};

export function getSignOutRecoveryPresentation(
  reconciliationStatus?: "active-session" | "active-session-unverified",
  recoveryClassification?: "identity-mismatch" | "identity-unavailable",
  persistenceHydrationFailure?: string,
  cleanupFailure?: string,
  stale = false,
): SignOutRecoveryPresentation {
  if (cleanupFailure) {
    return {
      heading: "Sign out completed",
      description:
        "Your session has ended, but sign-out cleanup could not be completed.",
      primaryAction: "retry-cleanup",
    };
  }

  if (persistenceHydrationFailure) {
    return {
      heading: stale
        ? "Sign-out recovery is still required"
        : "Sign-out recovery needs attention",
      description: stale
        ? "This sign-out request is older than expected. Verify the current session before continuing."
        : "We could not safely verify sign-out recovery data. Retry storage recovery before continuing.",
      primaryAction: "retry-storage",
    };
  }

  if (recoveryClassification === "identity-mismatch") {
    return {
      heading: "Session identity changed",
      description:
        "The current session does not match the original account. Sign out remains unresolved.",
      primaryAction: "check-status",
    };
  }

  if (
    reconciliationStatus === "active-session-unverified" ||
    recoveryClassification === "identity-unavailable"
  ) {
    return {
      heading: "Unable to verify original account",
      description:
        "An active session was detected, but we couldn't verify that it belongs to the original account. Sign out remains unresolved.",
      primaryAction: "check-status",
    };
  }

  if (reconciliationStatus === "active-session") {
    return {
      heading: "Your session is still active",
      description:
        "Your previous sign-out attempt has not ended the current session.",
      primaryAction: "continue-signout",
      secondaryAction: "check-status",
    };
  }

  return {
    heading: "Sign out could not be confirmed",
    description:
      "We couldn't confirm that your session has ended. Your workspace remains locked while we resolve this.",
    primaryAction: "check-status",
  };
}

export function getSignOutNavigationDecision(
  outcome: unknown,
): SignOutNavigationDecision {
  if (
    typeof outcome === "object" &&
    outcome !== null &&
    "classification" in outcome &&
    outcome.classification === "confirmed-logout"
  ) {
    return "navigate";
  }

  if (
    typeof outcome === "object" &&
    outcome !== null &&
    "status" in outcome &&
    (outcome.status === "confirmed-invalid-session" ||
      outcome.status === "confirmed-signout")
  ) {
    return "navigate";
  }

  if (
    outcome instanceof LogoutOrchestrationError &&
    outcome.classification === "confirmed-invalid-session"
  ) {
    return "navigate";
  }

  return "stay";
}

export function canNavigateAfterSignOut(
  outcome: unknown,
  mounted: boolean,
  navigationStarted: boolean,
): boolean {
  return (
    mounted &&
    !navigationStarted &&
    getSignOutNavigationDecision(outcome) === "navigate"
  );
}

export function signOutFailureMessage(error: unknown): {
  heading: string;
  description: string;
} {
  if (
    error instanceof LogoutOrchestrationError &&
    error.phase === "admission" &&
    !error.dispatchMayHaveStarted
  ) {
    return {
      heading: "Sign out could not start",
      description:
        "Sign out was not started safely. Your current session remains active. Please try again.",
    };
  }

  if (
    error instanceof LogoutOrchestrationError &&
    error.classification === "confirmed-pre-mutation-rejection"
  ) {
    return {
      heading: "Sign out was rejected",
      description:
        "The service rejected sign out before the session could be ended. Access remains blocked until sign out is resolved.",
    };
  }

  return {
    heading: "Sign out could not be confirmed",
    description:
      "We could not confirm that your session ended. Access remains blocked until sign out is resolved.",
  };
}
