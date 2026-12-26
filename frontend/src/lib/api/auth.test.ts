import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getCurrentUser, login, logout, refreshCsrf } from "./auth";
import { clearCsrfToken, getCsrfToken, setCsrfToken } from "../auth/csrf-store";

const token = "a".repeat(64);
const expiry = "2026-12-24T12:00:00+00:00";
const user = {
  id: "00000000-0000-0000-0000-000000000000",
  email: "user@example.com",
  full_name: "User",
  student_or_staff_id: null,
  department: null,
  is_active: true,
  last_login_at: null,
};

function response(body: unknown, status = 200): Response {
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

describe("authentication API functions", () => {
  const originalBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL;

  beforeEach(() => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000/api/v1";
    vi.stubGlobal("window", {});
    vi.stubGlobal("fetch", vi.fn());
    clearCsrfToken();
  });

  afterEach(() => {
    process.env.NEXT_PUBLIC_API_BASE_URL = originalBaseUrl;
    clearCsrfToken();
    vi.unstubAllGlobals();
  });

  it("logs in and returns only validated CSRF data", async () => {
    vi.mocked(fetch).mockResolvedValue(response({
      user,
      csrf_token: token,
      idle_expires_at: expiry,
      absolute_expires_at: expiry,
    }));

    await login({ email: user.email, password: "synthetic-password" });

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    expect(String(input)).toBe("http://localhost:8000/api/v1/auth/login");
    expect(init?.method).toBe("POST");
    expect(init?.headers).not.toHaveProperty("X-CSRF-Token");
    expect(init?.body).toContain("synthetic-password");
    expect(getCsrfToken()).toBeNull();
  });

  it("does not store malformed login responses", async () => {
    vi.mocked(fetch).mockResolvedValue(response({
      user,
      csrf_token: "invalid",
      idle_expires_at: expiry,
      absolute_expires_at: expiry,
    }));

    await expect(login({
      email: user.email,
      password: "synthetic-password",
    })).rejects.toMatchObject({ kind: "invalid-response" });
    expect(getCsrfToken()).toBeNull();
  });

  it("retrieves the current user without refreshing CSRF", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(response({
      user,
      roles: ["admin"],
      permissions: ["inventory:read"],
      idle_expires_at: expiry,
      absolute_expires_at: expiry,
    }));

    const result = await getCurrentUser();
    expect(result.roles).toEqual(["admin"]);
    expect(getCsrfToken()).toBe(token);
  });

  it("returns validated CSRF data without mutating memory", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValueOnce(
      response({ csrf_token: "b".repeat(64) }),
    );
    await refreshCsrf();
    expect(getCsrfToken()).toBe(token);

    vi.mocked(fetch).mockResolvedValueOnce(
      response({ csrf_token: "invalid" }),
    );
    await expect(refreshCsrf()).rejects.toMatchObject({
      kind: "invalid-response",
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("accepts stable repeated CSRF retrieval without rotating the token", async () => {
    const stableToken = "0123456789abcdef".repeat(4);
    vi.mocked(fetch)
      .mockResolvedValueOnce(response({ csrf_token: stableToken }))
      .mockResolvedValueOnce(response({ csrf_token: stableToken }));

    const first = await refreshCsrf();
    const second = await refreshCsrf();

    expect(first.csrf_token).toBe(stableToken);
    expect(second.csrf_token).toBe(stableToken);
    expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2);
    expect(getCsrfToken()).toBeNull();
  });

  it("preserves CSRF on uncertain refresh outcomes for the coordinator", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockRejectedValue(new Error("synthetic network failure"));

    await expect(refreshCsrf()).rejects.toMatchObject({ kind: "network" });
    expect(getCsrfToken()).toBe(token);
  });

  it("returns successful or malformed logout responses without mutating CSRF", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(response({ detail: "Logged out." }));
    await logout();
    expect(getCsrfToken()).toBe(token);

    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(response({ malformed: true }));
    await expect(logout()).rejects.toMatchObject({
      kind: "invalid-response",
      status: 200,
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF for logout 401, 403, and network failures", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(
      response({ detail: "Authentication required." }, 401),
    );
    await expect(logout()).rejects.toMatchObject({ status: 401 });
    expect(getCsrfToken()).toBe(token);

    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(
      response({ detail: "Insufficient permissions." }, 403),
    );
    await expect(logout()).rejects.toMatchObject({ kind: "forbidden" });
    expect(getCsrfToken()).toBe(token);

    vi.mocked(fetch).mockRejectedValue(new Error("synthetic network failure"));
    await expect(logout()).rejects.toMatchObject({ kind: "network" });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF when a confirmed logout response body cannot be consumed", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic body failure")),
    } as Response);

    await expect(logout()).rejects.toMatchObject({
      kind: "invalid-response",
      status: 200,
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF for unreadable logout 403 and 401", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic 403 body failure")),
    } as Response);
    await expect(logout()).rejects.toMatchObject({
      kind: "invalid-response",
      status: 403,
    });
    expect(getCsrfToken()).toBe(token);

    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 401,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic 401 body failure")),
    } as Response);
    await expect(logout()).rejects.toMatchObject({
      kind: "invalid-response",
      status: 401,
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF for unreadable pre-mutation 403 login and refresh responses", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic login 403 failure")),
    } as Response);
    await expect(login({
      email: user.email,
      password: "synthetic-password",
    })).rejects.toMatchObject({
      kind: "invalid-response",
      status: 403,
    });
    expect(getCsrfToken()).toBe(token);

    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers(),
      text: () => Promise.reject(new Error("synthetic refresh 403 failure")),
    } as Response);
    await expect(refreshCsrf()).rejects.toMatchObject({
      kind: "invalid-response",
      status: 403,
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("leaves CSRF ownership decisions to orchestration after post-header failures", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockImplementation((_input, init) =>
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
    await expect(logout({ timeoutMs: 1 })).rejects.toMatchObject({
      kind: "timeout",
      status: 200,
    });
    expect(getCsrfToken()).toBe(token);

    setCsrfToken(token);
    vi.mocked(fetch).mockImplementation((_input, init) =>
      Promise.resolve({
        ok: false,
        status: 403,
        headers: new Headers(),
        text: () =>
          new Promise((_resolve, reject) => {
            rejectOnAbort(init?.signal, reject);
          }),
      } as Response),
    );
    const controller = new AbortController();
    const request = logout({
      signal: controller.signal,
      timeoutMs: 1000,
    });
    controller.abort();
    await expect(request).rejects.toMatchObject({
      kind: "cancelled",
      status: 403,
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF for logout timeout or network failure before headers", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockImplementation(
        (_input, init) =>
        new Promise((_resolve, reject) => {
          rejectOnAbort(init?.signal, reject);
        }),
    );

    await expect(logout({ timeoutMs: 1 })).rejects.toMatchObject({
      kind: "timeout",
    });
    expect(getCsrfToken()).toBe(token);

    vi.mocked(fetch).mockRejectedValue(new Error("synthetic network failure"));
    await expect(logout()).rejects.toMatchObject({ kind: "network" });
    expect(getCsrfToken()).toBe(token);
  });

  it("preserves CSRF when refresh times out or receives a confirmed 403", async () => {
    setCsrfToken(token);
    vi.mocked(fetch).mockImplementation(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          rejectOnAbort(init?.signal, reject);
        }),
    );

    await expect(refreshCsrf({ timeoutMs: 1 })).rejects.toMatchObject({
      kind: "timeout",
    });
    expect(getCsrfToken()).toBe(token);

    setCsrfToken(token);
    vi.mocked(fetch).mockResolvedValue(
      response({ detail: "Origin not allowed." }, 403),
    );
    await expect(refreshCsrf()).rejects.toMatchObject({
      kind: "forbidden",
    });
    expect(getCsrfToken()).toBe(token);
  });

  it("does not retry authentication requests", async () => {
    vi.mocked(fetch).mockResolvedValue(
      response({ detail: "Invalid email or password." }, 401),
    );

    await expect(login({
      email: user.email,
      password: "synthetic-password",
    })).rejects.toMatchObject({ status: 401 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
