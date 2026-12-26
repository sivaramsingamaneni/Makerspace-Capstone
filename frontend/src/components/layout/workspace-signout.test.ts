import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { LogoutOrchestrationError } from "@/lib/auth/auth-orchestration";
import {
  canNavigateAfterSignOut,
  getSignOutRecoveryPresentation,
  getSignOutNavigationDecision,
  signOutFailureMessage,
} from "./workspace-signout";

describe("workspace sign-out behavior", () => {
  it("navigates only after confirmed logout", () => {
    expect(
      getSignOutNavigationDecision({ classification: "confirmed-logout" }),
    ).toBe("navigate");
    expect(
      canNavigateAfterSignOut(
        { classification: "confirmed-logout" },
        true,
        false,
      ),
    ).toBe(true);
  });

  it("navigates after a confirmed invalid session", () => {
    const error = new LogoutOrchestrationError(
      new ApiError("unauthorized", "safe", { status: 401 }),
      {
        phase: "logout",
        classification: "confirmed-invalid-session",
        dispatchMayHaveStarted: true,
        csrfReady: false,
      },
    );

    expect(getSignOutNavigationDecision(error)).toBe("navigate");
  });

  it("does not navigate for uncertainty, rejection or stale lifecycle", () => {
    const uncertain = new LogoutOrchestrationError(
      new ApiError("network", "safe"),
      {
        phase: "logout",
        classification: "uncertain-outcome",
        dispatchMayHaveStarted: true,
        csrfReady: false,
      },
    );
    const rejected = new LogoutOrchestrationError(
      new ApiError("forbidden", "safe", { status: 403 }),
      {
        phase: "logout",
        classification: "confirmed-pre-mutation-rejection",
        dispatchMayHaveStarted: true,
        csrfReady: false,
      },
    );

    expect(getSignOutNavigationDecision(uncertain)).toBe("stay");
    expect(getSignOutNavigationDecision(rejected)).toBe("stay");
    expect(
      canNavigateAfterSignOut(
        { classification: "confirmed-logout" },
        false,
        false,
      ),
    ).toBe(false);
    expect(
      canNavigateAfterSignOut(
        { classification: "confirmed-logout" },
        true,
        true,
      ),
    ).toBe(false);
  });

  it("uses sanitized failure messages", () => {
    const message = signOutFailureMessage(
      new LogoutOrchestrationError(
        new ApiError("network", "backend secret"),
        {
          phase: "logout",
          classification: "uncertain-outcome",
          dispatchMayHaveStarted: true,
          csrfReady: false,
        },
      ),
    );
    expect(message.heading).toBe("Sign out could not be confirmed");
    expect(message.description).not.toContain("backend secret");
  });

  it("selects read-only status checking before active-session confirmation", () => {
    expect(getSignOutRecoveryPresentation()).toEqual({
      heading: "Sign out could not be confirmed",
      description:
        "We couldn't confirm that your session has ended. Your workspace remains locked while we resolve this.",
      primaryAction: "check-status",
    });
    expect(
      getSignOutRecoveryPresentation(undefined, "identity-mismatch"),
    ).toMatchObject({
      heading: "Session identity changed",
      primaryAction: "check-status",
    });
  });

  it("requires a deliberate continuation only for an active session", () => {
    expect(getSignOutRecoveryPresentation("active-session")).toEqual({
      heading: "Your session is still active",
      description:
        "Your previous sign-out attempt has not ended the current session.",
      primaryAction: "continue-signout",
      secondaryAction: "check-status",
    });
  });

  it("keeps continuation unavailable when the original account is unverified", () => {
    expect(
      getSignOutRecoveryPresentation("active-session-unverified"),
    ).toEqual({
      heading: "Unable to verify original account",
      description:
        "An active session was detected, but we couldn't verify that it belongs to the original account. Sign out remains unresolved.",
      primaryAction: "check-status",
    });
  });
});
