import { describe, expect, it } from "vitest";
import {
  getPendingAuthenticationWorkflow,
  trackAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "./auth-workflow-handoff";

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason?: unknown) => void = () => undefined;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

describe("authentication workflow handoff", () => {
  it("waits for both login and restoration workflow settlement", async () => {
    const first = deferred<void>();
    trackAuthenticationWorkflow(first.promise);

    let waited = false;
    const waiting = waitForAuthenticationWorkflow(
      getPendingAuthenticationWorkflow(),
    ).then(() => {
      waited = true;
    });

    await Promise.resolve();
    expect(waited).toBe(false);
    first.resolve();
    await waiting;
    expect(waited).toBe(true);
  });

  it("consumes rejected workflows without rejecting the next lifecycle", async () => {
    const failed = deferred<void>();
    trackAuthenticationWorkflow(failed.promise);
    const waiting = waitForAuthenticationWorkflow(
      getPendingAuthenticationWorkflow(),
    );

    failed.reject(new Error("synthetic failure"));
    await expect(waiting).resolves.toBeUndefined();
  });

  it("does not let an older settlement clear a newer workflow", async () => {
    const first = deferred<void>();
    const second = deferred<void>();
    trackAuthenticationWorkflow(first.promise);
    const firstPending = getPendingAuthenticationWorkflow();
    trackAuthenticationWorkflow(second.promise);

    first.resolve();
    await Promise.resolve();
    expect(getPendingAuthenticationWorkflow()).toBeDefined();
    expect(getPendingAuthenticationWorkflow()).not.toBe(firstPending);

    second.resolve();
    await waitForAuthenticationWorkflow(
      getPendingAuthenticationWorkflow(),
    );
    await Promise.resolve();
    expect(getPendingAuthenticationWorkflow()).toBeUndefined();
  });
});
