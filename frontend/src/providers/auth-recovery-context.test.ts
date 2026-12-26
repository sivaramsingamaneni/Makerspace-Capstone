import { afterEach, describe, expect, it } from "vitest";
import {
  beginAuthRecoveryContext,
  clearAuthRecoveryContext,
  decideAuthRecoveryInitialization,
  getAuthRecoveryContext,
  resetAuthRecoveryContextForTests,
  updateAuthRecoveryContext,
} from "./auth-recovery-context";

describe("runtime authentication recovery context", () => {
  afterEach(() => {
    resetAuthRecoveryContextForTests();
  });

  it("creates a normalized identity constraint before login dispatch", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(context).toMatchObject({
      id: 1,
      source: "login",
      status: "pending",
      identityAvailability: "known",
      expectedIdentity: { email: "user@example.com" },
    });
    expect(getAuthRecoveryContext()).toEqual(context);
  });

  it("represents unavailable identity without inventing metadata", () => {
    expect(beginAuthRecoveryContext("restoration")).toMatchObject({
      source: "restoration",
      identityAvailability: "unavailable",
    });
    expect(getAuthRecoveryContext()?.expectedIdentity).toBeUndefined();
  });

  it("strengthens and preserves a matching context", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        status: "unresolved",
        expectedIdentity: {
          userId: "user-1",
          email: "user@example.com",
        },
        partialAuthentication: true,
        errorKind: "network",
      }),
    ).toBe(true);
    expect(getAuthRecoveryContext()).toMatchObject({
      id: context.id,
      status: "unresolved",
      expectedIdentity: {
        userId: "user-1",
        email: "user@example.com",
      },
      identityAvailability: "known",
      partialAuthentication: true,
    });
  });

  it("rejects a mismatched identity update without weakening the constraint", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: {
          userId: "different-user",
          email: "different@example.com",
        },
      }),
    ).toBe(false);
    expect(getAuthRecoveryContext()).toMatchObject({
      expectedIdentity: { email: "user@example.com" },
    });
  });

  it("preserves a known user ID after an email-only update", () => {
    const context = beginAuthRecoveryContext("login", {
      userId: "user-1",
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: { email: "user@example.com" },
        identityAvailability: "unavailable",
      }),
    ).toBe(true);
    expect(getAuthRecoveryContext()?.expectedIdentity).toEqual({
      userId: "user-1",
      email: "user@example.com",
    });
    expect(getAuthRecoveryContext()?.identityAvailability).toBe("known");
  });

  it("strengthens an email-only context with a matching backend user ID", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: { userId: "user-1" },
      }),
    ).toBe(true);
    expect(getAuthRecoveryContext()?.expectedIdentity).toEqual({
      userId: "user-1",
      email: "user@example.com",
    });
  });

  it("rejects a conflicting email without partially changing identity", () => {
    const context = beginAuthRecoveryContext("login", {
      userId: "user-1",
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: { email: "other@example.com" },
      }),
    ).toBe(false);
    expect(getAuthRecoveryContext()?.expectedIdentity).toEqual({
      userId: "user-1",
      email: "user@example.com",
    });
  });

  it("rejects conflicting user IDs without partial mutation", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: {
          userId: "user-1",
          email: "user@example.com",
        },
      }),
    ).toBe(true);
    expect(
      updateAuthRecoveryContext(context.id, {
        expectedIdentity: { userId: "user-2" },
        status: "unresolved",
      }),
    ).toBe(false);
    expect(getAuthRecoveryContext()).toMatchObject({
      status: "pending",
      expectedIdentity: {
        userId: "user-1",
        email: "user@example.com",
      },
    });
  });

  it("rejects stale updates and cleanup after a newer context replaces it", () => {
    const first = beginAuthRecoveryContext("login", {
      email: "first@example.com",
    });
    const second = beginAuthRecoveryContext("login", {
      email: "second@example.com",
    });

    expect(
      updateAuthRecoveryContext(first.id, { status: "unresolved" }),
    ).toBe(false);
    expect(clearAuthRecoveryContext(first.id)).toBe(false);
    expect(getAuthRecoveryContext()).toMatchObject({
      id: second.id,
      expectedIdentity: { email: "second@example.com" },
    });
  });

  it("gives sign-out precedence over authentication recovery", () => {
    const context = beginAuthRecoveryContext("login", {
      email: "user@example.com",
    });

    expect(decideAuthRecoveryInitialization(true, context)).toBe("sign-out");
    expect(decideAuthRecoveryInitialization(false, context)).toBe(
      "authentication-recovery",
    );
    clearAuthRecoveryContext(context.id);
    expect(decideAuthRecoveryInitialization(false)).toBe("restore-session");
  });
});
