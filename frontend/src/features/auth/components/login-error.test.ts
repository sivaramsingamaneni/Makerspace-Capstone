import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { AuthFailureError } from "@/lib/auth/auth-state";
import { loginErrorMessage } from "./login-error";

describe("login error presentation", () => {
  it("maps sanitized authentication errors without exposing internals", () => {
    expect(
      loginErrorMessage(
        new ApiError("unauthorized", "safe", { status: 401 }),
      ),
    ).toBe("Invalid email or password.");
    expect(
      loginErrorMessage(
        new ApiError("rate-limited", "safe", {
          status: 429,
          retryAfterSeconds: 120,
        }),
      ),
    ).toBe(
      "Too many login attempts. Please try again in about 120 seconds.",
    );
    expect(
      loginErrorMessage(new ApiError("network", "synthetic-secret")),
    ).not.toContain("synthetic-secret");
  });

  it("uses recovery messaging for uncertain authentication outcomes", () => {
    expect(
      loginErrorMessage(new ApiError("invalid-response", "safe")),
    ).toContain("Session recovery is not available yet.");
    expect(loginErrorMessage(new Error("raw internal error"))).toBe(
      "Authentication could not be completed.",
    );
  });

  it("uses phase context instead of treating every 401 as invalid credentials", () => {
    expect(
      loginErrorMessage(
        new AuthFailureError(
          new ApiError("unauthorized", "safe", { status: 401 }),
          {
            phase: "current-user",
            classification: "confirmed-missing-session",
          },
        ),
      ),
    ).toBe("Authentication completed, but the session could not be confirmed.");
  });

  it("keeps confirmed validation and Origin errors out of recovery messaging", () => {
    expect(
      loginErrorMessage(
        new AuthFailureError(
          new ApiError("validation", "safe", { status: 422 }),
          {
            phase: "login",
            classification: "confirmed-login-rejection",
          },
        ),
      ),
    ).toBe("The submitted sign-in details were rejected.");
    expect(
      loginErrorMessage(
        new AuthFailureError(
          new ApiError("forbidden", "safe", { status: 403 }),
          {
            phase: "login",
            classification: "confirmed-login-rejection",
          },
        ),
      ),
    ).toBe("This sign-in request was not permitted.");
  });

  it("maps admission outcomes without dispatching recovery language incorrectly", () => {
    expect(
      loginErrorMessage(
        new AuthFailureError(
          new ApiError("conflict", "safe"),
          {
            phase: "admission",
            classification: "admission",
            admission: "operation-in-progress",
          },
        ),
      ),
    ).toBe("Sign-in is already in progress.");
    expect(
      loginErrorMessage(
        new AuthFailureError(
          new ApiError("conflict", "safe"),
          {
            phase: "admission",
            classification: "admission",
            admission: "already-authenticated",
          },
        ),
      ),
    ).toBe("You are already signed in.");
  });
});
