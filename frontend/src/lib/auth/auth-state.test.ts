import { describe, expect, it } from "vitest";
import {
  classifyAuthFailure,
  getLoginAdmission,
  getLogoutAdmission,
  hasPermissionForState,
  hasRoleForState,
  INITIAL_AUTH_STATE,
} from "./auth-state";
import { ApiError } from "../api/errors";

describe("authentication state helpers", () => {
  it("denies roles and permissions before authentication", () => {
    expect(hasRoleForState(INITIAL_AUTH_STATE, "admin")).toBe(false);
    expect(hasPermissionForState(INITIAL_AUTH_STATE, "inventory.read")).toBe(
      false,
    );
  });

  it("only exposes roles and permissions for an authenticated session", () => {
    const state = {
      status: "authenticated" as const,
      session: {
        user: {
          id: "00000000-0000-0000-0000-000000000000",
          email: "user@example.com",
          full_name: "User",
          is_active: true,
        },
        roles: ["admin"],
        permissions: ["inventory.read"],
        idleExpiresAt: "2026-12-24T12:00:00+00:00",
        absoluteExpiresAt: "2026-12-25T12:00:00+00:00",
        csrfReady: true,
      },
      error: null,
    };

    expect(hasRoleForState(state, "admin")).toBe(true);
    expect(hasRoleForState(state, "student")).toBe(false);
    expect(hasPermissionForState(state, "inventory.read")).toBe(true);
    expect(hasPermissionForState(state, "users.create")).toBe(false);
  });

  it("classifies failures by authentication phase", () => {
    expect(
      classifyAuthFailure(
        "login",
        new ApiError("unauthorized", "safe", { status: 401 }),
      ),
    ).toBe("confirmed-login-rejection");
    expect(
      classifyAuthFailure(
        "login",
        new ApiError("rate-limited", "safe", { status: 429 }),
      ),
    ).toBe("confirmed-login-rejection");
    expect(
      classifyAuthFailure(
        "current-user",
        new ApiError("unauthorized", "safe", { status: 401 }),
      ),
    ).toBe("confirmed-missing-session");
    expect(
      classifyAuthFailure(
        "current-user",
        new ApiError("forbidden", "safe", { status: 403 }),
      ),
    ).toBe("recovery-required");
    expect(
      classifyAuthFailure(
        "current-user",
        new ApiError("not-found", "safe", { status: 404 }),
      ),
    ).toBe("recovery-required");
    expect(
      classifyAuthFailure(
        "identity",
        new ApiError("invalid-response", "safe"),
      ),
    ).toBe("recovery-required");
  });

  it("admits only safe login operations", () => {
    expect(getLoginAdmission(INITIAL_AUTH_STATE, false)).toBe(
      "operation-in-progress",
    );
    expect(getLoginAdmission(INITIAL_AUTH_STATE, true)).toBe(
      "operation-in-progress",
    );
    expect(
      getLoginAdmission(
        {
          status: "authenticating",
          session: null,
          error: null,
        },
        false,
      ),
    ).toBe("operation-in-progress");
    expect(
      getLoginAdmission(
        {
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
        },
        false,
      ),
    ).toBe("already-authenticated");
    expect(
      getLoginAdmission(
        {
          status: "recoverable-error",
          session: null,
          error: new ApiError("network", "safe"),
          partialAuthentication: false,
          csrfReady: false,
          source: "login",
          signOutRequested: false,
        },
        false,
      ),
    ).toBe("recovery-required");
  });

  it("blocks login and permissions during logout", () => {
    const state = {
      status: "logging-out" as const,
      session: null,
      error: null,
    };
    expect(getLoginAdmission(state, false)).toBe("operation-in-progress");
    expect(hasRoleForState(state, "admin")).toBe(false);
    expect(hasPermissionForState(state, "inventory.read")).toBe(false);
  });

  it("blocks login while confirmed or unresolved sign-out intent remains", () => {
    const unauthenticated = {
      status: "unauthenticated" as const,
      session: null,
      error: null,
      checked: true,
    };

    expect(getLoginAdmission(unauthenticated, false, true)).toBe(
      "recovery-required",
    );
  });

  it("admit logout only from an authenticated state", () => {
    expect(getLogoutAdmission(INITIAL_AUTH_STATE, false)).toBe(
      "operation-in-progress",
    );
    expect(
      getLogoutAdmission(
        {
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
            idleExpiresAt: "safe",
            absoluteExpiresAt: "safe",
            csrfReady: true,
          },
          error: null,
        },
        false,
      ),
    ).toBe("allowed");
    expect(
      getLogoutAdmission(
        {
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
            idleExpiresAt: "safe",
            absoluteExpiresAt: "safe",
            csrfReady: true,
          },
          error: null,
        },
        false,
        "unresolved",
      ),
    ).toBe("sign-out-unresolved");
  });
});
