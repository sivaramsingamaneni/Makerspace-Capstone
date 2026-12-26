import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "./client";
import { getCsrfToken, setCsrfToken } from "../auth/csrf-store";

const token = "a".repeat(64);

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function rejectOnAbort(
  signal: AbortSignal | null | undefined,
  reject: (reason: unknown) => void,
): void {
  const abort = () => reject(new DOMException("aborted", "AbortError"));
  if (signal?.aborted) {
    abort();
  } else {
    signal?.addEventListener("abort", abort, { once: true });
  }
}

describe("apiRequest", () => {
  const originalBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL;

  beforeEach(() => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000/api/v1";
    vi.stubGlobal("window", {});
    vi.stubGlobal("fetch", vi.fn());
    setCsrfToken(token);
  });

  afterEach(() => {
    process.env.NEXT_PUBLIC_API_BASE_URL = originalBaseUrl;
    vi.unstubAllGlobals();
  });

  it("validates base URL configuration", async () => {
    for (const value of [
      undefined,
      "localhost:8000/api/v1",
      "ftp://localhost:8000/api/v1",
      "http://user:password@localhost:8000/api/v1",
      "http://localhost:8000/api/v1?secret=value",
      "http://localhost:8000/api/v2",
    ]) {
      process.env.NEXT_PUBLIC_API_BASE_URL = value;
      await expect(apiRequest("/me")).rejects.toMatchObject({
        kind: "configuration",
      });
    }
  });

  it("rejects unsafe endpoint paths and aliases", async () => {
    for (const path of [
      "http://evil.test/me",
      "//evil.test/me",
      "/../me",
      "/%2e%2e/me",
      "/auth%2Flogin",
      "/auth%6cin/login",
      "/api/v1/me",
      "/api%2Fv1/me",
      "/auth\\login",
      "/auth/\u0000login",
    ]) {
      await expect(apiRequest(path)).rejects.toMatchObject({
        kind: "configuration",
      });
    }
  });

  it("encodes query values and preserves false, zero, and arrays", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }));

    await apiRequest("/items", {
      query: {
        active: false,
        offset: 0,
        omitted: undefined,
        empty: null,
        tag: ["a", "b"],
      },
    });

    expect(String(fetchMock.mock.calls[0][0])).toBe(
      "http://localhost:8000/api/v1/items?active=false&offset=0&tag=a&tag=b",
    );
  });

  it("validates runtime methods and rejects GET bodies", async () => {
    await expect(
      apiRequest("/items", { method: "OPTIONS" as never }),
    ).rejects.toMatchObject({
      kind: "configuration",
      message: "Unsupported HTTP method.",
    });

    await expect(
      apiRequest("/items", { method: "GET", body: { value: "x" } }),
    ).rejects.toMatchObject({ kind: "configuration" });
  });

  it("does not retain invalid method or header values in errors", async () => {
    const secret = "synthetic-header-secret";

    await expect(
      apiRequest("/items", { method: secret as never }),
    ).rejects.toMatchObject({
      message: "Unsupported HTTP method.",
    });

    await expect(
      apiRequest("/items", {
        headers: [[ "\u0000", secret ]] as unknown as HeadersInit,
      }),
    ).rejects.toMatchObject({
      kind: "configuration",
      message: "Request headers are invalid.",
    });
  });

  it("serializes JSON and applies browser request policies", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValue(jsonResponse({ created: true }));

    await apiRequest("/items", {
      method: "POST",
      body: { name: "item" },
    });

    const [, init] = fetchMock.mock.calls[0];
    expect(init?.credentials).toBe("include");
    expect(init?.cache).toBe("no-store");
    expect(init?.redirect).toBe("error");
    const headers = new Headers(init?.headers);
    expect(headers.get("Accept")).toBe("application/json");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("X-CSRF-Token")).toBe(token);
    expect(init?.body).toBe(JSON.stringify({ name: "item" }));
  });

  it("handles JSON, empty, and malformed responses", async () => {
    const fetchMock = vi.mocked(fetch);

    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await expect(apiRequest("/json")).resolves.toEqual({ ok: true });

    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(apiRequest("/empty", { method: "DELETE" })).resolves.toBeUndefined();

    fetchMock.mockResolvedValueOnce(
      new Response("not-json", { status: 200 }),
    );
    await expect(apiRequest("/malformed")).rejects.toMatchObject({
      kind: "invalid-response",
      status: 200,
    });
  });

  it("distinguishes network failure, timeout, and caller cancellation", async () => {
    const fetchMock = vi.mocked(fetch);

    fetchMock.mockRejectedValueOnce(new TypeError("synthetic network secret"));
    await expect(apiRequest("/network")).rejects.toMatchObject({
      kind: "network",
      status: undefined,
    });

    fetchMock.mockImplementationOnce(
        (_input, init) =>
        new Promise((_resolve, reject) => {
          rejectOnAbort(init?.signal, reject);
        }),
    );
    await expect(apiRequest("/timeout", { timeoutMs: 1 })).rejects.toMatchObject({
      kind: "timeout",
    });

    const controller = new AbortController();
    fetchMock.mockImplementationOnce(
        (_input, init) =>
        new Promise((_resolve, reject) => {
          rejectOnAbort(init?.signal, reject);
        }),
    );
    const request = apiRequest("/cancelled", {
      signal: controller.signal,
      timeoutMs: 1000,
    });
    controller.abort();
    await expect(request).rejects.toMatchObject({ kind: "cancelled" });
  });

  it("classifies response-body consumption failures as invalid responses", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic body secret")),
    } as Response);

    await expect(apiRequest("/body-failure")).rejects.toMatchObject({
      kind: "invalid-response",
      status: 200,
    });
  });

  it("preserves non-success status when an error body is unreadable", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers({ "Retry-After": "120" }),
      text: () => Promise.reject(new Error("synthetic 403 body failure")),
    } as Response);

    await expect(apiRequest("/logout", { method: "POST" })).rejects.toMatchObject({
      kind: "invalid-response",
      status: 403,
      retryAfterSeconds: 120,
    });
  });

  it("classifies timeout and cancellation during body consumption with status", async () => {
    const fetchMock = vi.mocked(fetch);

    fetchMock.mockImplementationOnce((_input, init) =>
      Promise.resolve({
        ok: true,
        status: 200,
        headers: new Headers(),
          text: () =>
          new Promise((_resolve, reject) => {
            rejectOnAbort(init?.signal, reject);
          }),
      } as Response),
    );
    await expect(apiRequest("/body-timeout", { timeoutMs: 1 })).rejects.toMatchObject({
      kind: "timeout",
      status: 200,
    });

    const controller = new AbortController();
    fetchMock.mockImplementationOnce((_input, init) =>
      Promise.resolve({
        ok: true,
        status: 403,
        headers: new Headers(),
          text: () =>
          new Promise((_resolve, reject) => {
            rejectOnAbort(init?.signal, reject);
          }),
      } as Response),
    );
    const request = apiRequest("/body-cancel", {
      signal: controller.signal,
      timeoutMs: 1000,
    });
    controller.abort();
    await expect(request).rejects.toMatchObject({
      kind: "cancelled",
      status: 403,
    });
  });

  it("does not execute browser API requests server-side", async () => {
    vi.unstubAllGlobals();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiRequest("/server")).rejects.toMatchObject({
      kind: "configuration",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not retry failed requests", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: "Invalid CSRF token." }, 403),
    );

    await expect(
      apiRequest("/logout", { method: "POST" }),
    ).rejects.toMatchObject({ kind: "csrf" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(getCsrfToken()).toBe(token);
  });
});
