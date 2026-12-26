import { ApiError } from "@/lib/api/errors";
import type { AuthState } from "@/lib/auth/auth-state";

export type AuthPresentation =
  | "initializing"
  | "login"
  | "logging-out"
  | "recovering"
  | "authenticated"
  | "recoverable-error";

export type RestorationMessage = {
  heading: string;
  description: string;
};

export type RecoveryActionMessage = {
  label: string;
  description: string;
};

export function getAuthPresentation(state: AuthState): AuthPresentation {
  if (state.status === "initializing") return "initializing";
  if (state.status === "logging-out") return "logging-out";
  if (state.status === "recovering") return "recovering";
  if (state.status === "authenticated") return "authenticated";
  if (state.status === "recoverable-error") return "recoverable-error";
  return "login";
}

export function restorationMessage(
  error: ApiError,
  partialAuthentication: boolean,
  source: "restoration" | "login" | "logout" = "restoration",
  recoveryClassification?: "identity-mismatch" | "identity-unavailable",
): RestorationMessage {
  if (source === "logout") {
    return {
      heading: "Sign out could not be confirmed",
      description:
        "We could not confirm that your session ended. Access remains blocked until sign out is resolved.",
    };
  }

  if (source === "login") {
    if (recoveryClassification === "identity-mismatch") {
      return {
        heading: "Session identity changed",
        description:
          "The current session does not match the account you attempted to sign in with.",
      };
    }
    if (recoveryClassification === "identity-unavailable") {
      return {
        heading: "Unable to verify original account",
        description:
          "An active session was detected, but we couldn't verify that it belongs to the original account. Sign out remains unresolved.",
      };
    }
    return {
      heading: "Sign-in needs verification",
      description:
        "Your sign-in may have completed. Check your session before trying to sign in again.",
    };
  }

  if (partialAuthentication) {
    return {
      heading: "Unable to check your session",
      description:
        "We couldn't verify your session. Check your connection and try again.",
    };
  }

  if (error.kind === "network" || error.kind === "timeout") {
    return {
      heading: "Unable to verify your session",
      description:
        "We couldn't verify your session. Check your connection and try again.",
    };
  }

  if (error.kind === "server" || (error.status !== undefined && error.status >= 500)) {
    return {
      heading: "Unable to verify your session",
      description:
        "The workspace service is temporarily unavailable. Check your connection and try again.",
    };
  }

  return {
    heading: "Unable to verify your session",
    description:
      "We couldn't verify your session. Check your connection and try again.",
  };
}

export function recoveryActionMessage(
  source: "restoration" | "login",
): RecoveryActionMessage {
  return source === "login"
    ? {
        label: "Check session status",
        description:
          "Check your current session without submitting your credentials again.",
      }
    : {
        label: "Check session again",
        description:
          "Check your current session without reloading the page.",
      };
}
