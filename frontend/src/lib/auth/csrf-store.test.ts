import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearCsrfToken,
  getCsrfToken,
  setCsrfToken,
} from "./csrf-store";

const validToken = "A".repeat(43);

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

    const replacement = "B".repeat(43);
    setCsrfToken(replacement);
    expect(getCsrfToken()).toBe(replacement);

    clearCsrfToken();
    expect(getCsrfToken()).toBeNull();
  });

  it("rejects malformed token values without exposing them", () => {
    for (const value of [
      "",
      " ",
      "A".repeat(42),
      "A".repeat(44),
      `${"A".repeat(42)} `,
      `${"A".repeat(42)}!`,
      `${"A".repeat(42)}\n`,
    ]) {
      expect(() => setCsrfToken(value)).toThrow("format is invalid");
    }
  });

  it("prevents server-side token storage", () => {
    vi.unstubAllGlobals();
    expect(getCsrfToken()).toBeNull();
    expect(() => setCsrfToken(validToken)).toThrow("browser");
  });
});
