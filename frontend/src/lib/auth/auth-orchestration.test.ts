import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createLoginOrchestrator,
  LoginOrchestrationError,
  LogoutOrchestrationError,
  RestorationOrchestrationError,
} from "./auth-orchestration";
import { clearCsrfToken, getCsrfToken, setCsrfToken } from "./csrf-store";
import { ApiError } from "../api/errors";
import type {
  LoginRequest,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";
import type { AuthRequestOptions } from "../api/auth";

const token = "a".repeat(64);
const expiry = "2026-12-24T12:00:00+00:00";
const loginUser = {
  id: "00000000-0000-0000-0000-000000000000",
  email: "user@example.com",
  full_name: "User",
  is_active: true,
};
const meUser = { ...loginUser };

function loginResponse(): LoginResponse {
  return {
    user: loginUser,
    csrf_token: token,
    idle_expires_at: expiry,
    absolute_expires_at: expiry,
  };
}

function meResponse(): MeResponse {
  return {
    user: meUser,
    roles: ["admin"],
    permissions: ["inventory.read"],
    idle_expires_at: expiry,
    absolute_expires_at: expiry,
  };
}

function apiStubs() {
  return {
    login: vi.fn(
      async (
        credentials: LoginRequest,
        options?: AuthRequestOptions,
      ): Promise<LoginResponse> => {
        void credentials;
        void options;
        return loginResponse();
      },
    ),
    getCurrentUser: vi.fn(
      async (options?: AuthRequestOptions): Promise<MeResponse> => {
        void options;
        return meResponse();
      },
    ),
    refreshCsrf: vi.fn(async (options?: AuthRequestOptions) => {
      void options;
      return { csrf_token: token };
    }),
    logout: vi.fn(
      async (options?: AuthRequestOptions): Promise<LogoutResponse> => {
        void options;
        return { detail: "Logged out." };
      },
    ),
  };
}

describe("login orchestration", () => {
  beforeEach(() => {
    vi.stubGlobal("window", {});
    clearCsrfToken();
  });

  afterEach(() => {
    clearCsrfToken();
    vi.unstubAllGlobals();
  });

  it("completes login only after /me and maps authoritative session data", async () => {
    const api = apiStubs();
    const orchestrator = createLoginOrchestrator(api);

    const result = await orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    expect(api.login).toHaveBeenCalledTimes(1);
    expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(result.session.user).toEqual(meUser);
    expect(result.session.roles).toEqual(["admin"]);
    expect(result.session.permissions).toEqual(["inventory.read"]);
    expect(result.session.csrfReady).toBe(true);
    expect(result.expectedIdentity).toEqual({
      userId: loginUser.id,
      email: loginUser.email,
    });
    orchestrator.dispose();
  });

  it("provides revision-safe cleanup for stale login publication", async () => {
    const api = apiStubs();
    const orchestrator = createLoginOrchestrator(api);
    const result = await orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    result.invalidateCsrf();
    expect(getCsrfToken()).toBeNull();

    setCsrfToken("b".repeat(64));
    result.invalidateCsrf();
    expect(getCsrfToken()).toBe("b".repeat(64));
  });

  it("does not resolve before /me completes", async () => {
    const api = apiStubs();
    let resolveMe: (value: MeResponse) => void = () => undefined;
    api.getCurrentUser.mockImplementation(
      () =>
        new Promise<MeResponse>((resolve) => {
          resolveMe = resolve;
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    let settled = false;

    const request = orchestrator
      .login({ email: loginUser.email, password: "synthetic-password" })
      .finally(() => {
        settled = true;
      });

    await Promise.resolve();
    expect(settled).toBe(false);
    resolveMe(meResponse());
    await expect(request).resolves.toMatchObject({
      session: { roles: ["admin"] },
    });
  });

  it("rejects an identity mismatch without exposing details", async () => {
    const api = apiStubs();
    api.getCurrentUser.mockResolvedValue({
      ...meResponse(),
      user: { ...meUser, id: "11111111-1111-1111-1111-111111111111" },
    });
    const orchestrator = createLoginOrchestrator(api);

    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({
      apiError: { kind: "invalid-response" },
      phase: "identity",
      partialAuthentication: true,
    });
    expect(getCsrfToken()).toBeNull();
  });

  it("passes invalid credentials and rate limits through unchanged", async () => {
    for (const error of [
      new ApiError("unauthorized", "Invalid email or password.", {
        status: 401,
      }),
      new ApiError("rate-limited", "Too many attempts.", {
        status: 429,
        retryAfterSeconds: 120,
      }),
      new ApiError("invalid-response", "The API returned an unexpected response.", {
        status: 200,
      }),
    ]) {
      const api = apiStubs();
      api.login.mockRejectedValue(error);
      const orchestrator = createLoginOrchestrator(api);

      await expect(
        orchestrator.login({
          email: loginUser.email,
          password: "synthetic-password",
        }),
      ).rejects.toMatchObject({ apiError: error });
    }
  });

  it("retains only normalized expected identity metadata after partial login", async () => {
    const api = apiStubs();
    api.getCurrentUser.mockRejectedValue(
      new ApiError("network", "The API could not be reached."),
    );
    const orchestrator = createLoginOrchestrator(api);

    await expect(
      orchestrator.login({
        email: " User@Example.com ",
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({
      expectedIdentity: {
        userId: loginUser.id,
        email: loginUser.email,
      },
    });

    const rejectedApi = apiStubs();
    rejectedApi.login.mockRejectedValue(
      new ApiError("network", "The API could not be reached."),
    );
    const rejected = createLoginOrchestrator(rejectedApi);
    await expect(
      rejected.login({
        email: " Unknown@Example.com ",
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({
      expectedIdentity: {
        email: "unknown@example.com",
      },
    });
  });

  it("clears a pre-existing token on uncertain login failure but preserves it on rejection", async () => {
    const tokenBeforeAttempt = "b".repeat(64);
    setCsrfToken(tokenBeforeAttempt);
    const uncertainApi = apiStubs();
    uncertainApi.login.mockRejectedValue(
      new ApiError("network", "The API could not be reached."),
    );
    const uncertain = createLoginOrchestrator(uncertainApi);

    await expect(
      uncertain.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({ apiError: { kind: "network" } });
    expect(getCsrfToken()).toBeNull();

    setCsrfToken(tokenBeforeAttempt);
    const rejectedApi = apiStubs();
    rejectedApi.login.mockRejectedValue(
      new ApiError("unauthorized", "Invalid email or password.", {
        status: 401,
      }),
    );
    const rejected = createLoginOrchestrator(rejectedApi);

    await expect(
      rejected.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({ apiError: { status: 401 } });
    expect(getCsrfToken()).toBe(tokenBeforeAttempt);
  });

  it("ignores a result that becomes stale during provider cleanup", async () => {
    const api = apiStubs();
    let resolveLogin: (value: LoginResponse) => void = () => undefined;
    api.login.mockImplementation(
      () =>
        new Promise<LoginResponse>((resolve) => {
          resolveLogin = resolve;
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    const request = orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    orchestrator.dispose();
    resolveLogin(loginResponse());

    await expect(request).rejects.toMatchObject({ kind: "cancelled" });
    expect(api.getCurrentUser).not.toHaveBeenCalled();
  });

  it("does not trust CSRF when /me is uncertain before login commits it", async () => {
    for (const error of [
      new ApiError("network", "The API could not be reached."),
      new ApiError("timeout", "The API request timed out."),
      new ApiError("server", "The server could not complete the request.", {
        status: 503,
      }),
    ]) {
      clearCsrfToken();
      const api = apiStubs();
      api.getCurrentUser.mockRejectedValue(error);
      const orchestrator = createLoginOrchestrator(api);

      await expect(
        orchestrator.login({
          email: loginUser.email,
          password: "synthetic-password",
        }),
      ).rejects.toMatchObject({
        apiError: error,
        phase: "current-user",
        partialAuthentication: true,
        csrfReady: false,
      });
      expect(getCsrfToken()).toBeNull();
    }
  });

  it("clears CSRF when /me confirms the session is unauthenticated", async () => {
    const api = apiStubs();
    api.getCurrentUser.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    const orchestrator = createLoginOrchestrator(api);

    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({
      phase: "current-user",
      partialAuthentication: true,
      csrfReady: false,
    });
    expect(getCsrfToken()).toBeNull();
  });

  it("rejects duplicate submissions synchronously and dispatches one login", async () => {
    const api = apiStubs();
    let resolveMe: (value: MeResponse) => void = () => undefined;
    api.getCurrentUser.mockImplementation(
      () =>
        new Promise<MeResponse>((resolve) => {
          resolveMe = resolve;
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    const first = orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });
    const second = orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    await expect(second).rejects.toBeInstanceOf(LoginOrchestrationError);
    expect(api.login).toHaveBeenCalledTimes(1);
    resolveMe(meResponse());
    await first;
  });

  it("releases the lock after success and failure", async () => {
    const api = apiStubs();
    const orchestrator = createLoginOrchestrator(api);

    await orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });
    await orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    api.login.mockRejectedValueOnce(
      new ApiError("network", "The API could not be reached."),
    );
    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toBeInstanceOf(LoginOrchestrationError);

    api.login.mockResolvedValueOnce(loginResponse());
    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).resolves.toMatchObject({ session: { user: meUser } });
  });

  it("propagates cancellation and aborts the active operation on dispose", async () => {
    const api = apiStubs();
    api.login.mockImplementation(
      (_credentials, options) =>
        new Promise<LoginResponse>((_resolve, reject) => {
          options?.signal?.addEventListener("abort", () => {
            reject(
              new ApiError("cancelled", "The request was cancelled."),
            );
          });
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    const request = orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    orchestrator.dispose();
    await expect(request).rejects.toMatchObject({
      apiError: { kind: "cancelled" },
    });
  });

  it("shares the operation lock across disposed and newly mounted providers", async () => {
    const firstApi = apiStubs();
    let resolveLogin: (value: LoginResponse) => void = () => undefined;
    firstApi.login.mockImplementation(
      () =>
        new Promise<LoginResponse>((resolve) => {
          resolveLogin = resolve;
        }),
    );
    const first = createLoginOrchestrator(firstApi);
    const secondApi = apiStubs();
    const second = createLoginOrchestrator(secondApi);

    const firstRequest = first.login({
      email: loginUser.email,
      password: "synthetic-password",
    });
    first.dispose();

    await expect(
      second.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toMatchObject({
      apiError: { kind: "conflict" },
    });
    expect(secondApi.login).not.toHaveBeenCalled();

    resolveLogin(loginResponse());
    await expect(firstRequest).rejects.toMatchObject({
      kind: "cancelled",
    });

    await expect(
      second.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).resolves.toMatchObject({ session: { roles: ["admin"] } });
  });

  it("supports setup-cleanup-setup replay on the same orchestrator", async () => {
    const api = apiStubs();
    const orchestrator = createLoginOrchestrator(api);

    orchestrator.activate();
    orchestrator.dispose();
    orchestrator.activate();

    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).resolves.toMatchObject({
      session: { permissions: ["inventory.read"] },
    });
  });

  it("rejects a late successful login response after explicit cancellation", async () => {
    const api = apiStubs();
    let resolveLogin: (value: LoginResponse) => void = () => undefined;
    api.login.mockImplementation(
      () =>
        new Promise<LoginResponse>((resolve) => {
          resolveLogin = resolve;
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    const controller = new AbortController();
    const request = orchestrator.login(
      {
        email: loginUser.email,
        password: "synthetic-password",
      },
      { signal: controller.signal },
    );

    controller.abort();
    resolveLogin(loginResponse());

    await expect(request).rejects.toMatchObject({ kind: "cancelled" });
    expect(api.getCurrentUser).not.toHaveBeenCalled();
    expect(getCsrfToken()).toBeNull();
  });

  it("rejects a late /me success after disposal without publishing auth", async () => {
    const api = apiStubs();
    let resolveMe: (value: MeResponse) => void = () => undefined;
    api.getCurrentUser.mockImplementation(
      () =>
        new Promise<MeResponse>((resolve) => {
          resolveMe = resolve;
        }),
    );
    const orchestrator = createLoginOrchestrator(api);
    const request = orchestrator.login({
      email: loginUser.email,
      password: "synthetic-password",
    });

    await Promise.resolve();
    orchestrator.dispose();
    resolveMe(meResponse());

    await expect(request).rejects.toMatchObject({
      kind: "cancelled",
    });
    expect(getCsrfToken()).toBeNull();
  });

  it("does not retry authentication mutations", async () => {
    const api = apiStubs();
    api.login.mockRejectedValue(
      new ApiError("network", "The API could not be reached."),
    );
    const orchestrator = createLoginOrchestrator(api);

    await expect(
      orchestrator.login({
        email: loginUser.email,
        password: "synthetic-password",
      }),
    ).rejects.toBeInstanceOf(LoginOrchestrationError);
    expect(api.login).toHaveBeenCalledTimes(1);
    expect(api.getCurrentUser).not.toHaveBeenCalled();
  });

  describe("session restoration", () => {
    it("retrieves /me before /csrf and maps the verified session", async () => {
      const api = apiStubs();
      const order: string[] = [];
      api.getCurrentUser.mockImplementation(async () => {
        order.push("me");
        return meResponse();
      });
      api.refreshCsrf.mockImplementation(async () => {
        order.push("csrf");
        return { csrf_token: token };
      });
      const orchestrator = createLoginOrchestrator(api);

      const result = await orchestrator.restoreSession();

      expect(order).toEqual(["me", "csrf"]);
      expect(api.login).not.toHaveBeenCalled();
      expect(result.session).toMatchObject({
        user: meUser,
        roles: ["admin"],
        permissions: ["inventory.read"],
        idleExpiresAt: expiry,
        absoluteExpiresAt: expiry,
        csrfReady: true,
      });
      expect(getCsrfToken()).toBe(token);
    });

    it("does not establish CSRF state when /me is not authenticated", async () => {
      const api = apiStubs();
      api.getCurrentUser.mockRejectedValue(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.restoreSession()).rejects.toMatchObject({
        classification: "confirmed-unauthenticated",
        phase: "current-user",
      });
      expect(api.refreshCsrf).not.toHaveBeenCalled();
      expect(getCsrfToken()).toBeNull();
    });

    it.each([
      new ApiError("network", "The API could not be reached."),
      new ApiError("timeout", "The API request timed out."),
      new ApiError("server", "The server could not complete the request.", {
        status: 503,
      }),
      new ApiError("invalid-response", "The API returned an unexpected response."),
      new ApiError("forbidden", "The request is not permitted.", {
        status: 403,
      }),
    ])("classifies /me uncertainty as recoverable: %s", async (error) => {
      const api = apiStubs();
      api.getCurrentUser.mockRejectedValue(error);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.restoreSession()).rejects.toMatchObject({
        classification: "recoverable-failure",
        partialAuthentication: false,
        csrfReady: false,
      });
      expect(api.refreshCsrf).not.toHaveBeenCalled();
    });

    it.each([
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
      new ApiError("forbidden", "The request is not permitted.", {
        status: 403,
      }),
      new ApiError("network", "The API could not be reached."),
      new ApiError("timeout", "The API request timed out."),
      new ApiError("invalid-response", "The API returned an unexpected response."),
    ])("classifies /csrf failure without publishing a session: %s", async (error) => {
      const api = apiStubs();
      api.refreshCsrf.mockRejectedValue(error);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.restoreSession()).rejects.toMatchObject({
        phase: "csrf",
        partialAuthentication: true,
        csrfReady: false,
        classification:
          error.status === 401
            ? "confirmed-unauthenticated"
            : "partial-authentication",
      });
      expect(getCsrfToken()).toBeNull();
    });

    it("rejects duplicate restoration and login/restoration conflicts", async () => {
      const api = apiStubs();
      let resolveMe: (value: MeResponse) => void = () => undefined;
      api.getCurrentUser.mockImplementation(
        () =>
          new Promise<MeResponse>((resolve) => {
            resolveMe = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const first = orchestrator.restoreSession();

      await expect(orchestrator.restoreSession()).rejects.toBeInstanceOf(
        RestorationOrchestrationError,
      );
      await expect(
        orchestrator.login({
          email: loginUser.email,
          password: "synthetic-password",
        }),
      ).rejects.toMatchObject({ apiError: { kind: "conflict" } });

      resolveMe(meResponse());
      await first;
    });

    it("forwards the coordinator signal and cancels during /me", async () => {
      const api = apiStubs();
      let resolveMe: (value: MeResponse) => void = () => undefined;
      api.getCurrentUser.mockImplementation(
        () =>
          new Promise<MeResponse>((resolve) => {
            resolveMe = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const controller = new AbortController();
      const request = orchestrator.restoreSession({
        signal: controller.signal,
      });

      expect(api.getCurrentUser).toHaveBeenCalledWith(
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
      controller.abort();
      resolveMe(meResponse());

      await expect(request).rejects.toMatchObject({
        classification: "cancelled",
      });
      expect(api.refreshCsrf).not.toHaveBeenCalled();
      expect(getCsrfToken()).toBeNull();
    });

    it("rejects a late /csrf response after disposal without committing it", async () => {
      const api = apiStubs();
      let resolveCsrf: (value: { csrf_token: string }) => void = () => undefined;
      api.refreshCsrf.mockImplementation(
        () =>
          new Promise<{ csrf_token: string }>((resolve) => {
            resolveCsrf = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const request = orchestrator.restoreSession();

      await Promise.resolve();
      orchestrator.dispose();
      resolveCsrf({ csrf_token: "b".repeat(64) });

      await expect(request).rejects.toMatchObject({
        classification: "cancelled",
      });
      expect(getCsrfToken()).toBeNull();
    });

    it("releases the shared restoration lock after failure", async () => {
      const api = apiStubs();
      api.getCurrentUser.mockRejectedValueOnce(
        new ApiError("network", "The API could not be reached."),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.restoreSession()).rejects.toBeInstanceOf(
        RestorationOrchestrationError,
      );
      await expect(orchestrator.restoreSession()).resolves.toMatchObject({
        session: { csrfReady: true },
      });
    });

    it("provides revision-safe cleanup for stale provider publication", async () => {
      const api = apiStubs();
      const orchestrator = createLoginOrchestrator(api);
      const result = await orchestrator.restoreSession();

      result.invalidateCsrf();
      expect(getCsrfToken()).toBeNull();

      const newer = "b".repeat(64);
      setCsrfToken(newer);
      result.invalidateCsrf();
      expect(getCsrfToken()).toBe(newer);
    });
  });

  describe("logout", () => {
    it("confirms a valid logout and clears the memory-only CSRF token", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).resolves.toMatchObject({
        classification: "confirmed-logout",
        response: { detail: "Logged out." },
      });

      expect(api.logout).toHaveBeenCalledTimes(1);
      expect(getCsrfToken()).toBeNull();
    });

    it.each([
      new ApiError("invalid-response", "The API returned an unexpected response.", {
        status: 200,
      }),
      new ApiError("timeout", "The API request timed out.", { status: 200 }),
    ])("treats reliable HTTP 200 as confirmed logout: %s", async (error) => {
      const api = apiStubs();
      api.logout.mockRejectedValue(error);
      setCsrfToken(token);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).resolves.toMatchObject({
        classification: "confirmed-logout",
      });
      expect(getCsrfToken()).toBeNull();
    });

    it.each([
      new ApiError("unauthorized", "Authentication is required.", { status: 401 }),
      new ApiError("invalid-response", "The API returned an unexpected response.", {
        status: 401,
      }),
    ])("classifies HTTP 401 as an invalid session: %s", async (error) => {
      const api = apiStubs();
      api.logout.mockRejectedValue(error);
      setCsrfToken(token);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toMatchObject({
        classification: "confirmed-invalid-session",
        apiError: { status: 401 },
        csrfReady: false,
      });
      expect(getCsrfToken()).toBeNull();
    });

    it("refreshes missing CSRF once and retries logout", async () => {
      const api = apiStubs();
      clearCsrfToken();
      const replacement = "b".repeat(64);
      api.refreshCsrf.mockResolvedValue({ csrf_token: replacement });
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).resolves.toMatchObject({
        classification: "confirmed-logout",
      });
      expect(api.refreshCsrf).toHaveBeenCalledTimes(1);
      expect(api.logout).toHaveBeenCalledTimes(1);
      expect(getCsrfToken()).toBeNull();
    });

    it("refreshes after one confirmed CSRF rejection and does not refresh again", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      api.logout
        .mockRejectedValueOnce(
          new ApiError("csrf", "The CSRF token is invalid or expired.", {
            status: 403,
          }),
        )
        .mockRejectedValueOnce(
          new ApiError("csrf", "The CSRF token is invalid or expired.", {
            status: 403,
          }),
        );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toMatchObject({
        classification: "confirmed-pre-mutation-rejection",
      });
      expect(api.refreshCsrf).toHaveBeenCalledTimes(1);
      expect(api.logout).toHaveBeenCalledTimes(2);
      expect(getCsrfToken()).toBeNull();
    });

    it("does not retry Origin or generic forbidden responses", async () => {
      for (const error of [
        new ApiError("forbidden", "The request origin is not allowed.", {
          status: 403,
        }),
        new ApiError("forbidden", "The request is not permitted.", {
          status: 403,
        }),
      ]) {
        const api = apiStubs();
        setCsrfToken(token);
        api.logout.mockRejectedValue(error);
        const orchestrator = createLoginOrchestrator(api);

        await expect(orchestrator.logout()).rejects.toMatchObject({
          classification:
            error.message === "The request origin is not allowed."
              ? "confirmed-pre-mutation-rejection"
              : "uncertain-outcome",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).toHaveBeenCalledTimes(1);
      }
    });

    it("classifies network, timeout and server failures as uncertain", async () => {
      for (const error of [
        new ApiError("network", "The API could not be reached."),
        new ApiError("timeout", "The API request timed out."),
        new ApiError("server", "The server could not complete the request.", {
          status: 503,
        }),
      ]) {
        const api = apiStubs();
        setCsrfToken(token);
        api.logout.mockRejectedValue(error);
        const orchestrator = createLoginOrchestrator(api);

        await expect(orchestrator.logout()).rejects.toMatchObject({
          classification: "uncertain-outcome",
        });
        expect(getCsrfToken()).toBeNull();
      }
    });

    it("classifies a refresh 401 as an invalid session", async () => {
      const api = apiStubs();
      clearCsrfToken();
      api.refreshCsrf.mockRejectedValue(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toMatchObject({
        phase: "csrf",
        classification: "confirmed-invalid-session",
      });
      expect(api.logout).not.toHaveBeenCalled();
    });

    it.each([
      new ApiError("network", "The API could not be reached."),
      new ApiError("invalid-response", "The API returned an unexpected response.", {
        status: 200,
      }),
    ])("does not claim success when CSRF refresh fails: %s", async (error) => {
      const api = apiStubs();
      clearCsrfToken();
      api.refreshCsrf.mockRejectedValue(error);
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toMatchObject({
        phase: "csrf",
        classification: "uncertain-outcome",
      });
      expect(api.logout).not.toHaveBeenCalled();
      expect(getCsrfToken()).toBeNull();
    });

    it("preserves the confirmed pre-mutation rejection when its refresh fails", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      api.logout.mockRejectedValue(
        new ApiError("csrf", "The CSRF token is invalid or expired.", {
          status: 403,
        }),
      );
      api.refreshCsrf.mockRejectedValue(
        new ApiError("network", "The API could not be reached."),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toMatchObject({
        phase: "csrf",
        classification: "confirmed-pre-mutation-rejection",
        apiError: { kind: "network" },
      });
      expect(api.logout).toHaveBeenCalledTimes(1);
    });

    it("cancels an active logout without retaining a usable CSRF token", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      let resolveLogout: (value: LogoutResponse) => void = () => undefined;
      api.logout.mockImplementation(
        () =>
          new Promise<LogoutResponse>((resolve) => {
            resolveLogout = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const controller = new AbortController();
      const request = orchestrator.logout({ signal: controller.signal });

      await Promise.resolve();
      controller.abort();
      resolveLogout({ detail: "Logged out." });

      await expect(request).rejects.toMatchObject({
        classification: "cancelled",
        dispatchMayHaveStarted: true,
      });
      expect(getCsrfToken()).toBeNull();
    });

    it("clears a replacement CSRF token when cancellation follows refresh", async () => {
      const api = apiStubs();
      clearCsrfToken();
      const replacement = "b".repeat(64);
      api.refreshCsrf.mockResolvedValue({ csrf_token: replacement });
      let resolveLogout: (value: LogoutResponse) => void = () => undefined;
      api.logout.mockImplementation(
        () =>
          new Promise<LogoutResponse>((resolve) => {
            resolveLogout = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const controller = new AbortController();
      const request = orchestrator.logout({ signal: controller.signal });

      await Promise.resolve();
      await Promise.resolve();
      expect(getCsrfToken()).toBe(replacement);
      controller.abort();
      resolveLogout({ detail: "Logged out." });

      await expect(request).rejects.toMatchObject({
        classification: "cancelled",
      });
      expect(getCsrfToken()).toBeNull();
    });

    it("rejects duplicate and cross-kind operations without dispatching logout", async () => {
      const api = apiStubs();
      let resolveMe: (value: MeResponse) => void = () => undefined;
      api.getCurrentUser.mockImplementation(
        () =>
          new Promise<MeResponse>((resolve) => {
            resolveMe = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const restoration = orchestrator.restoreSession();

      await expect(orchestrator.logout()).rejects.toMatchObject({
        classification: "operation-conflict",
      });
      expect(api.logout).not.toHaveBeenCalled();

      resolveMe(meResponse());
      await restoration;
    });

    it("releases the logout lock after failure", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      api.logout.mockRejectedValueOnce(
        new ApiError("network", "The API could not be reached."),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.logout()).rejects.toBeInstanceOf(
        LogoutOrchestrationError,
      );
      api.logout.mockResolvedValueOnce({ detail: "Logged out." });
      await expect(orchestrator.logout()).resolves.toMatchObject({
        classification: "confirmed-logout",
      });
    });

    it("does not publish a late logout result after disposal", async () => {
      const api = apiStubs();
      setCsrfToken(token);
      let resolveLogout: (value: LogoutResponse) => void = () => undefined;
      api.logout.mockImplementation(
        () =>
          new Promise<LogoutResponse>((resolve) => {
            resolveLogout = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const request = orchestrator.logout();

      await Promise.resolve();
      orchestrator.dispose();
      resolveLogout({ detail: "Logged out." });

      await expect(request).rejects.toMatchObject({
        classification: "cancelled",
      });
      expect(getCsrfToken()).toBeNull();
    });
  });

  describe("session recovery", () => {
    it("recovers an authenticated session only after /me and CSRF succeed", async () => {
      const api = apiStubs();
      clearCsrfToken();
      const orchestrator = createLoginOrchestrator(api);

      const result = await orchestrator.recoverAuthentication();

      expect(result.action).toBe("authenticate");
      expect(result.session).toMatchObject({
        user: meUser,
        roles: ["admin"],
        permissions: ["inventory.read"],
        csrfReady: true,
      });
      expect(api.login).not.toHaveBeenCalled();
      expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
      expect(api.refreshCsrf).toHaveBeenCalledTimes(1);
      expect(getCsrfToken()).toBe(token);
    });

    it("classifies recovery HTTP 401 as confirmed unauthenticated", async () => {
      const api = apiStubs();
      api.getCurrentUser.mockRejectedValue(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      );
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.recoverAuthentication()).rejects.toMatchObject({
        classification: "confirmed-unauthenticated",
        phase: "current-user",
      });
      expect(api.refreshCsrf).not.toHaveBeenCalled();
    });

    it("preserves known expected identity constraints", async () => {
      const api = apiStubs();
      const orchestrator = createLoginOrchestrator(api);

      await expect(
        orchestrator.recoverAuthentication({
          expectedIdentity: { email: "other@example.com" },
        }),
      ).rejects.toMatchObject({
        classification: "identity-mismatch",
        phase: "identity",
      });
      expect(api.refreshCsrf).not.toHaveBeenCalled();

      await expect(
        orchestrator.recoverAuthentication({
          expectedIdentity: { email: loginUser.email },
        }),
      ).resolves.toMatchObject({ action: "authenticate" });
    });

    it("supports recovery without inventing unavailable identity metadata", async () => {
      const api = apiStubs();
      const orchestrator = createLoginOrchestrator(api);

      await expect(orchestrator.recoverAuthentication()).resolves.toMatchObject({
        session: { user: meUser },
      });
      expect(api.login).not.toHaveBeenCalled();
    });

    it("excludes duplicate recovery and releases after completion", async () => {
      const api = apiStubs();
      let resolveMe: (value: MeResponse) => void = () => undefined;
      api.getCurrentUser.mockImplementation(
        () =>
          new Promise<MeResponse>((resolve) => {
            resolveMe = resolve;
          }),
      );
      const orchestrator = createLoginOrchestrator(api);
      const first = orchestrator.recoverAuthentication();

      await Promise.resolve();
      expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
      expect(orchestrator.isActive()).toBe(true);
      const second = orchestrator.recoverAuthentication();
      await Promise.resolve();
      expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
      await expect(second).rejects.toMatchObject({
        classification: "operation-conflict",
      });
      resolveMe(meResponse());
      await first;
      api.getCurrentUser.mockResolvedValue(meResponse());
      await expect(orchestrator.recoverAuthentication()).resolves.toMatchObject({
        action: "authenticate",
      });
    });

    describe("sign-out reconciliation", () => {
      it("returns only sign-out status for an active session", async () => {
        const api = apiStubs();
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.reconcileSignOut({
            expectedIdentity: { userId: loginUser.id, email: loginUser.email },
          }),
        ).resolves.toEqual({
          action: "reconcile-signout",
          operationId: expect.any(Number),
          status: "active-session",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();
      });

      it("does not authorize continuation when the original identity is unavailable", async () => {
        const api = apiStubs();
        const orchestrator = createLoginOrchestrator(api);

        await expect(orchestrator.reconcileSignOut()).resolves.toMatchObject({
          status: "active-session-unverified",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();

        await expect(orchestrator.continueSignOut()).rejects.toMatchObject({
          classification: "identity-unavailable",
          phase: "admission",
        });
        expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();
      });

      it("confirms invalid sign-out sessions from HTTP 401", async () => {
        const api = apiStubs();
        api.getCurrentUser.mockRejectedValue(
          new ApiError("unauthorized", "Authentication is required.", {
            status: 401,
          }),
        );
        const orchestrator = createLoginOrchestrator(api);

        await expect(orchestrator.reconcileSignOut()).resolves.toMatchObject({
          action: "reconcile-signout",
          status: "confirmed-invalid-session",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();
      });

      it("keeps identity mismatch and uncertainty non-authenticated", async () => {
        const api = apiStubs();
        api.getCurrentUser.mockRejectedValue(
          new ApiError("network", "The API could not be reached."),
        );
        const orchestrator = createLoginOrchestrator(api);

        await expect(orchestrator.reconcileSignOut()).rejects.toMatchObject({
          classification: "recoverable-failure",
        });
        expect(api.logout).not.toHaveBeenCalled();
      });
    });

    describe("explicit sign-out continuation", () => {
      it("does not mutate an already-invalid session", async () => {
        const api = apiStubs();
        api.getCurrentUser.mockRejectedValue(
          new ApiError("unauthorized", "Authentication is required.", {
            status: 401,
          }),
        );
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.continueSignOut({
            expectedIdentity: { userId: loginUser.id, email: loginUser.email },
          }),
        ).resolves.toMatchObject({
          action: "continue-signout",
          status: "confirmed-invalid-session",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();
      });

      it("refreshes CSRF and logs out an explicitly authorized active session", async () => {
        const api = apiStubs();
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.continueSignOut({
            expectedIdentity: { userId: loginUser.id, email: loginUser.email },
          }),
        ).resolves.toMatchObject({
          action: "continue-signout",
          status: "confirmed-signout",
        });
        expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
        expect(api.refreshCsrf).toHaveBeenCalledTimes(1);
        expect(api.logout).toHaveBeenCalledTimes(1);
        expect(getCsrfToken()).toBeNull();
      });

      it("preserves identity mismatch without dispatching logout", async () => {
        const api = apiStubs();
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.continueSignOut({
            expectedIdentity: { userId: "11111111-1111-1111-1111-111111111111" },
          }),
        ).rejects.toMatchObject({
          classification: "identity-mismatch",
        });
        expect(api.refreshCsrf).not.toHaveBeenCalled();
        expect(api.logout).not.toHaveBeenCalled();
      });

      it("uses bounded CSRF retry without nested coordinator acquisition", async () => {
        const api = apiStubs();
        api.logout.mockRejectedValueOnce(
          new ApiError("csrf", "The CSRF token is invalid or expired.", {
            status: 403,
          }),
        );
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.continueSignOut({
            expectedIdentity: { userId: loginUser.id, email: loginUser.email },
          }),
        ).resolves.toMatchObject({
          status: "confirmed-signout",
        });
        expect(api.refreshCsrf).toHaveBeenCalledTimes(2);
        expect(api.logout).toHaveBeenCalledTimes(2);
      });

      it("preserves uncertain mutation outcomes", async () => {
        const api = apiStubs();
        api.logout.mockRejectedValue(
          new ApiError("network", "The API could not be reached."),
        );
        const orchestrator = createLoginOrchestrator(api);

        await expect(
          orchestrator.continueSignOut({
            expectedIdentity: { userId: loginUser.id, email: loginUser.email },
          }),
        ).rejects.toMatchObject({
          action: "continue-signout",
          classification: "uncertain-outcome",
          dispatchMayHaveStarted: true,
        });
      });
    });
  });
});
