import { afterEach, describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import {
  beginSignOutIntent,
  clearSignOutIntent,
  getSignOutIntent,
  requestSignOutNavigation,
  recordSignOutOutcome,
  resetSignOutIntentForTests,
} from "./auth-signout-intent";

describe("runtime sign-out intent", () => {
  afterEach(() => {
    resetSignOutIntentForTests();
  });

  it("tracks pending, unresolved and confirmed outcomes", () => {
    const intent = beginSignOutIntent();
    expect(getSignOutIntent()).toMatchObject({ id: intent.id, status: "pending" });

    recordSignOutOutcome(intent.id, {
      status: "unresolved",
      classification: "uncertain-outcome",
      error: new ApiError("network", "safe"),
      dispatchMayHaveStarted: true,
    });
    expect(getSignOutIntent()).toMatchObject({
      id: intent.id,
      status: "unresolved",
    });

    recordSignOutOutcome(intent.id, { status: "confirmed" });
    expect(getSignOutIntent()).toMatchObject({
      id: intent.id,
      status: "confirmed",
    });
  });

  it("rejects stale workflow updates and stale cleanup", () => {
    const first = beginSignOutIntent();
    const second = beginSignOutIntent();

    expect(
      recordSignOutOutcome(first.id, {
        status: "confirmed",
      }),
    ).toBe(false);
    expect(clearSignOutIntent(first.id)).toBe(false);
    expect(getSignOutIntent()).toMatchObject({
      id: second.id,
      status: "pending",
    });
    expect(requestSignOutNavigation(second.id)).toBe(false);
  });

  it("clears only the matching confirmed intent", () => {
    const intent = beginSignOutIntent();
    recordSignOutOutcome(intent.id, { status: "confirmed" });

    expect(requestSignOutNavigation(intent.id)).toBe(true);
    expect(requestSignOutNavigation(intent.id)).toBe(false);
    expect(getSignOutIntent()).toMatchObject({
      id: intent.id,
      status: "confirmed",
      navigationRequested: true,
    });
    expect(clearSignOutIntent(intent.id)).toBe(true);
    expect(getSignOutIntent()).toBeUndefined();
  });

  it("preserves expected identity through unresolved outcomes", () => {
    const intent = beginSignOutIntent({
      userId: "user-1",
      email: "user@example.com",
    });

    recordSignOutOutcome(intent.id, {
      status: "unresolved",
      classification: "uncertain-outcome",
      error: new ApiError("network", "safe"),
    });

    expect(getSignOutIntent()).toMatchObject({
      id: intent.id,
      status: "unresolved",
      expectedIdentity: {
        userId: "user-1",
        email: "user@example.com",
      },
    });
  });

  it("rejects conflicting identity updates without changing the intent", () => {
    const intent = beginSignOutIntent({
      userId: "user-1",
      email: "user@example.com",
    });

    expect(
      recordSignOutOutcome(intent.id, {
        status: "unresolved",
        expectedIdentity: { userId: "user-2" },
      }),
    ).toBe(false);
    expect(getSignOutIntent()).toMatchObject({
      status: "pending",
      expectedIdentity: {
        userId: "user-1",
        email: "user@example.com",
      },
    });
  });
});
