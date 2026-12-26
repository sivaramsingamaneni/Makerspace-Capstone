import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearCsrfTokenForOperation,
  clearCsrfToken,
  commitCsrfToken,
  getCsrfToken,
  getCsrfTokenSnapshot,
  invalidateCsrfCommit,
  invalidateCsrfTokenIfUnchanged,
  setCsrfToken,
} from "./csrf-store";
import { createAuthCoordinator } from "./auth-coordinator";

const validToken = "a".repeat(64);

describe("csrf-store", () => {
  beforeEach(() => {
    vi.stubGlobal("window", {});
    clearCsrfToken();
  });

  afterEach(() => {
    clearCsrfToken();
    vi.unstubAllGlobals();
  });

  it("starts empty, stores, replaces, and clears tokens", () => {
    expect(getCsrfToken()).toBeNull();
    setCsrfToken(validToken);
    expect(getCsrfToken()).toBe(validToken);

    const replacement = "b".repeat(64);
    setCsrfToken(replacement);
    expect(getCsrfToken()).toBe(replacement);

    clearCsrfToken();
    expect(getCsrfToken()).toBeNull();
  });

  it("rejects malformed token values without exposing them", () => {
    for (const value of [
      "",
      " ",
      "a".repeat(63),
      "a".repeat(65),
      `${"a".repeat(63)} `,
      `${"a".repeat(63)}!`,
      `${"a".repeat(63)}\n`,
      "A".repeat(43),
      `${"a".repeat(63)}g`,
    ]) {
      expect(() => setCsrfToken(value)).toThrow("format is invalid");
    }
  });

  it("prevents server-side token storage", () => {
    vi.unstubAllGlobals();
    expect(getCsrfToken()).toBeNull();
    expect(() => setCsrfToken(validToken)).toThrow("browser");
  });

  it("commits and clears a token for the current operation", () => {
    const coordinator = createAuthCoordinator();
    const operation = coordinator.acquire("login");

    commitCsrfToken(operation, validToken);
    expect(getCsrfToken()).toBe(validToken);

    clearCsrfTokenForOperation(operation);
    expect(getCsrfToken()).toBeNull();
    operation.release();
  });

  it("rejects stale, released, disposed, aborted, and foreign mutations", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("login");
    commitCsrfToken(first, validToken);

    firstCoordinator.dispose();
    first.release();

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("restoration");
    const replacement = "b".repeat(64);
    commitCsrfToken(second, replacement);

    expect(() => commitCsrfToken(first, "c".repeat(64))).toThrow();
    expect(() => clearCsrfTokenForOperation(first)).toThrow();
    expect(getCsrfToken()).toBe(replacement);

    const controller = new AbortController();
    second.release();
    const thirdCoordinator = createAuthCoordinator();
    const third = thirdCoordinator.acquire("recovery", {
      signal: controller.signal,
    });
    controller.abort();

    expect(() => commitCsrfToken(third, validToken)).toThrow();
    expect(getCsrfToken()).toBe(replacement);

    third.release();
    secondCoordinator.dispose();
    thirdCoordinator.dispose();
  });

  it("does not let an old cancellation clear a newer token", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("login");
    const original = "a".repeat(64);
    commitCsrfToken(first, original);
    const firstSnapshot = getCsrfTokenSnapshot();

    firstCoordinator.dispose();
    first.release();

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("restoration");
    const newer = "b".repeat(64);
    commitCsrfToken(second, newer);

    invalidateCsrfTokenIfUnchanged(first, firstSnapshot);
    expect(getCsrfToken()).toBe(newer);

    second.release();
    secondCoordinator.dispose();
  });

  it("invalidates an unchanged token before releasing its owned operation", () => {
    const coordinator = createAuthCoordinator();
    const operation = coordinator.acquire("login");
    const original = "a".repeat(64);
    commitCsrfToken(operation, original);
    const snapshot = getCsrfTokenSnapshot();

    coordinator.dispose();
    invalidateCsrfTokenIfUnchanged(operation, snapshot);

    expect(getCsrfToken()).toBeNull();
    operation.release();
  });

  it("rejects cleanup from a released or foreign operation", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("login");
    setCsrfToken(validToken);
    const snapshot = getCsrfTokenSnapshot();
    first.release();

    expect(() =>
      invalidateCsrfTokenIfUnchanged(first, snapshot),
    ).not.toThrow();
    expect(getCsrfToken()).toBe(validToken);

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("restoration");
    const secondSnapshot = getCsrfTokenSnapshot();
    expect(() =>
      invalidateCsrfTokenIfUnchanged(first, secondSnapshot),
    ).not.toThrow();
    expect(getCsrfToken()).toBe(validToken);

    second.release();
    secondCoordinator.dispose();
    firstCoordinator.dispose();
  });

  it("invalidates an exact commit without clearing a newer revision", () => {
    const coordinator = createAuthCoordinator();
    const operation = coordinator.acquire("restoration");
    const receipt = commitCsrfToken(operation, validToken);
    operation.release();

    invalidateCsrfCommit(receipt);
    expect(getCsrfToken()).toBeNull();

    const nextCoordinator = createAuthCoordinator();
    const next = nextCoordinator.acquire("restoration");
    const newerReceipt = commitCsrfToken(next, "b".repeat(64));
    invalidateCsrfCommit(receipt);
    expect(getCsrfToken()).toBe("b".repeat(64));

    invalidateCsrfCommit(newerReceipt);
    next.release();
    nextCoordinator.dispose();
    coordinator.dispose();
  });

  it("defers stale receipt cleanup until an active operation settles", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("restoration");
    const receipt = commitCsrfToken(first, validToken);
    first.release();

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("recovery");
    invalidateCsrfCommit(receipt);
    expect(getCsrfToken()).toBe(validToken);

    second.release();
    expect(getCsrfToken()).toBeNull();
    secondCoordinator.dispose();
    firstCoordinator.dispose();
  });

  it("lets a replacement commit win over deferred stale cleanup", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("restoration");
    const receipt = commitCsrfToken(first, validToken);
    first.release();

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("recovery");
    invalidateCsrfCommit(receipt);
    const replacement = "b".repeat(64);
    commitCsrfToken(second, replacement);
    second.release();

    expect(getCsrfToken()).toBe(replacement);
    secondCoordinator.dispose();
    firstCoordinator.dispose();
  });

  it("distinguishes identical token values across revisions", () => {
    const firstCoordinator = createAuthCoordinator();
    const first = firstCoordinator.acquire("restoration");
    const receipt = commitCsrfToken(first, validToken);
    first.release();

    const secondCoordinator = createAuthCoordinator();
    const second = secondCoordinator.acquire("recovery");
    invalidateCsrfCommit(receipt);
    commitCsrfToken(second, validToken);
    second.release();

    expect(getCsrfToken()).toBe(validToken);
    secondCoordinator.dispose();
    firstCoordinator.dispose();
  });
});
