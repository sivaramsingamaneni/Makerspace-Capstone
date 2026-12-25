import { ApiError } from "@/lib/api/errors";
import type { AuthState } from "@/lib/auth/auth-state";

export type AuthPresentation =
  | "initializing"
  | "login"
  | "logging-out"
  | "authenticated"
  | "recoverable-error";

export type RestorationMessage = {
  heading: string;
  description: string;
};

export function getAuthPresentation(state: AuthState): AuthPresentation {
  if (state.status === "initializing") return "initializing";
  if (state.status === "logging-out") return "logging-out";
  if (state.status === "authenticated") return "authenticated";
  if (state.status === "recoverable-error") return "recoverable-error";
  return "login";
}

export function restorationMessage(
  error: ApiError,
  partialAuthentication: boolean,
  source: "restoration" | "login" | "logout" = "restoration",
): RestorationMessage {
  if (source === "logout") {
    return {
      heading: "Sign out could not be confirmed",
      description:
        "We could not confirm that your session ended. Access remains blocked until sign out is resolved.",
    };
  }

  if (source === "login") {
    return {
      heading: "Authentication could not be confirmed",
      description:
        "Authentication could not be confirmed. Session recovery is not available yet.",
    };
  }

  if (partialAuthentication) {
    return {
      heading: "Session verification incomplete",
      description:
        "We couldn't complete the security verification required to access your workspace.",
    };
  }

  if (error.kind === "network" || error.kind === "timeout") {
    return {
      heading: "Unable to verify your session",
      description:
        "We couldn't connect to your workspace securely. Check your connection and reload the page.",
    };
  }

  if (error.kind === "server" || (error.status !== undefined && error.status >= 500)) {
    return {
      heading: "Unable to verify your session",
      description:
        "The workspace service is temporarily unavailable. Check your connection and reload the page.",
    };
  }

  return {
    heading: "Unable to verify your session",
    description:
      "We couldn't verify your workspace session. Check your connection and reload the page.",
  };
}
