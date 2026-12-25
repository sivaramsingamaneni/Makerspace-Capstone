import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { LogoutOrchestrationError } from "@/lib/auth/auth-orchestration";
import {
  canNavigateAfterSignOut,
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
});
