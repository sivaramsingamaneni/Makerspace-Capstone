import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { INITIAL_AUTH_STATE, type AuthState } from "@/lib/auth/auth-state";
import {
  getAuthPresentation,
  recoveryActionMessage,
  restorationMessage,
} from "./auth-presentation";

function recoverable(
  error: ApiError,
  partialAuthentication = false,
): AuthState {
  return {
    status: "recoverable-error",
    session: null,
    error,
    partialAuthentication,
    csrfReady: false,
    source: "restoration",
    signOutRequested: false,
  };
}

describe("authentication presentation selection", () => {
  it("keeps initialization separate from the login form", () => {
    expect(getAuthPresentation(INITIAL_AUTH_STATE)).toBe("initializing");
  });

  it("keeps active logout separate from the login form", () => {
    expect(
      getAuthPresentation({
        status: "logging-out",
        session: null,
        error: null,
      }),
    ).toBe("logging-out");
  });

  it("keeps active recovery separate from the login form", () => {
    expect(
      getAuthPresentation({
        status: "recovering",
        session: null,
        error: null,
        recovery: {
          source: "restoration",
          action: "authenticate",
          partialAuthentication: false,
        },
      }),
    ).toBe("recovering");
  });

  it("selects login only after confirmed unauthenticated state", () => {
    expect(
      getAuthPresentation({
        status: "unauthenticated",
        session: null,
        error: null,
        checked: true,
      }),
    ).toBe("login");
  });

  it("selects authenticated and recovery presentations", () => {
    expect(
      getAuthPresentation({
        status: "authenticated",
        session: {
          user: {
            id: "00000000-0000-0000-0000-000000000000",
            email: "user@example.com",
            full_name: "User",
            is_active: true,
          },
          roles: [],
          permissions: [],
          idleExpiresAt: "2026-12-24T12:00:00+00:00",
          absoluteExpiresAt: "2026-12-25T12:00:00+00:00",
          csrfReady: true,
        },
        error: null,
      }),
    ).toBe("authenticated");
    expect(
      getAuthPresentation(
        recoverable(new ApiError("forbidden", "safe", { status: 403 })),
      ),
    ).toBe("recoverable-error");
  });

  it("maps connection, service and partial-verification guidance safely", () => {
    expect(
      restorationMessage(new ApiError("network", "secret"), false).description,
    ).toContain("Check your connection and try again");
    expect(
      restorationMessage(
        new ApiError("server", "secret", { status: 503 }),
        false,
      ).description,
    ).toContain("temporarily unavailable");
    expect(
      restorationMessage(
        new ApiError("forbidden", "secret", { status: 403 }),
        true,
      ),
    ).toEqual({
      heading: "Unable to check your session",
      description:
        "We couldn't verify your session. Check your connection and try again.",
    });
    expect(
      restorationMessage(new ApiError("network", "secret"), false, "login"),
    ).toEqual({
      heading: "Sign-in needs verification",
      description:
        "Your sign-in may have completed. Check your session before trying to sign in again.",
    });
    expect(
      restorationMessage(
        new ApiError("invalid-response", "secret"),
        true,
        "login",
        "identity-mismatch",
      ),
    ).toEqual({
      heading: "Session identity changed",
      description:
        "The current session does not match the account you attempted to sign in with.",
    });
    expect(recoveryActionMessage("restoration").label).toBe(
      "Check session again",
    );
    expect(recoveryActionMessage("login").label).toBe("Check session status");
    expect(
      restorationMessage(new ApiError("invalid-response", "backend-secret"), false)
        .description,
    ).not.toContain("backend-secret");
    expect(
      restorationMessage(
        new ApiError("network", "secret"),
        false,
        "logout",
      ).heading,
    ).toBe("Sign out could not be confirmed");
  });
});
