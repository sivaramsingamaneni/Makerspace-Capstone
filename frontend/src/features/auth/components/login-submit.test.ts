import { describe, expect, it } from "vitest";
import { createSubmissionGuard } from "./login-submit";

describe("login submission guard", () => {
  it("blocks synchronous duplicate submissions and releases after completion", () => {
    const guard = createSubmissionGuard();

    expect(guard.tryAcquire()).toBe(true);
    expect(guard.tryAcquire()).toBe(false);

    guard.release();

    expect(guard.tryAcquire()).toBe(true);
  });
});
