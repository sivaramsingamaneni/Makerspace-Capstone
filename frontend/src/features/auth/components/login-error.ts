import { ApiError } from "@/lib/api/errors";
import { AuthFailureError } from "@/lib/auth/auth-state";

export function loginErrorMessage(error: unknown): string {
  if (error instanceof AuthFailureError) {
    if (error.admission === "operation-in-progress") {
      return "Sign-in is already in progress.";
    }

    if (error.admission === "already-authenticated") {
      return "You are already signed in.";
    }

    if (error.admission === "recovery-required") {
      return "Authentication could not be confirmed. Session recovery is not available yet.";
    }

    if (error.classification === "confirmed-missing-session") {
      return "Authentication completed, but the session could not be confirmed.";
    }

    if (error.classification === "confirmed-login-rejection") {
      return confirmedLoginRejectionMessage(error.apiError);
    }

    return "Authentication could not be confirmed. Session recovery is not available yet.";
  }

  if (!(error instanceof ApiError)) {
    return "Authentication could not be completed.";
  }

  return confirmedLoginRejectionMessage(error);
}

function confirmedLoginRejectionMessage(error: ApiError): string {
  if (error.status === 401) {
    return "Invalid email or password.";
  }

  if (error.status === 429 || error.kind === "rate-limited") {
    const retryAfter = error.retryAfterSeconds;
    return retryAfter !== undefined
      ? `Too many login attempts. Please try again in about ${retryAfter} seconds.`
      : "Too many login attempts. Please try again later.";
  }

  if (error.kind === "network") {
    return "Authentication could not be confirmed because the service was unreachable. Session recovery is not available yet.";
  }

  if (error.kind === "timeout") {
    return "Authentication could not be confirmed because the request timed out. Session recovery is not available yet.";
  }

  if (error.kind === "cancelled") {
    return "Authentication was cancelled. Session recovery is not available yet.";
  }

  if (error.kind === "validation") {
    return "The submitted sign-in details were rejected.";
  }

  if (error.kind === "forbidden") {
    return "This sign-in request was not permitted.";
  }

  if (error.kind === "conflict") {
    return "This sign-in request conflicts with the current authentication state.";
  }

  if (error.kind === "invalid-response" || error.kind === "server") {
    return "Authentication could not be confirmed. Session recovery is not available yet.";
  }

  return "Authentication could not be completed.";
}
