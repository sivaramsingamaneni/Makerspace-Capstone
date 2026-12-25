import {
  LogoutOrchestrationError,
} from "@/lib/auth/auth-orchestration";

export type SignOutNavigationDecision = "navigate" | "stay";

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
