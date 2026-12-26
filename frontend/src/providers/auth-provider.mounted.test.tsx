// @vitest-environment jsdom

import { StrictMode, useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { AuthRequestOptions } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { clearCsrfToken, getCsrfToken } from "@/lib/auth/csrf-store";
import {
  resetAuthRecoveryContextForTests,
} from "./auth-recovery-context";
import { resetSignOutIntentForTests } from "./auth-signout-intent";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "./auth-workflow-handoff";
import { AuthProvider, useAuth } from "./auth-provider";
import {
  createAbortAwareDeferred,
  createDeferred,
  type Deferred,
} from "@/test/deferred";
import {
  csrfResponse,
  currentUserResponseFor,
  syntheticUserA,
} from "@/test/mounted-auth-fixtures";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);

type AuthValue = ReturnType<typeof useAuth>;

function AuthProbe({
  onReady,
}: {
  onReady: (value: AuthValue) => void;
}) {
  const auth = useAuth();

  useEffect(() => {
    onReady(auth);
  }, [auth, onReady]);

  return (
    <output data-testid="auth-probe">
      <span data-testid="status">{auth.status}</span>
      <span data-testid="loading">{String(auth.isLoading)}</span>
      <span data-testid="user-id">{auth.user?.id ?? ""}</span>
      <span data-testid="roles">{auth.roles.join(",")}</span>
      <span data-testid="permissions">{auth.permissions.join(",")}</span>
      <span data-testid="csrf-ready">
        {String(auth.session?.csrfReady ?? false)}
      </span>
      <span data-testid="inventory-access">
        {String(auth.hasPermission("inventory.read"))}
      </span>
    </output>
  );
}

function readProbe(name: string): string {
  return screen.getByTestId(name).textContent ?? "";
}

function unexpectedCall(): Promise<never> {
  return Promise.reject(new Error("Unexpected authentication API call."));
}

function renderProvider(
  onReady: (value: AuthValue) => void,
  strict = false,
) {
  const tree = (
    <AuthProvider>
      <AuthProbe onReady={onReady} />
    </AuthProvider>
  );

  return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}

beforeEach(() => {
  apiMocks.login.mockImplementation(unexpectedCall);
  apiMocks.getCurrentUser.mockImplementation(unexpectedCall);
  apiMocks.refreshCsrf.mockImplementation(unexpectedCall);
  apiMocks.logout.mockImplementation(unexpectedCall);
});

afterEach(async () => {
  cleanup();
  await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
  clearCsrfToken();
  window.sessionStorage.removeItem("makerspace.auth.signout.v1");
  resetAuthRecoveryContextForTests();
  resetSignOutIntentForTests();
  apiMocks.login.mockReset();
  apiMocks.getCurrentUser.mockReset();
  apiMocks.refreshCsrf.mockReset();
  apiMocks.logout.mockReset();
});

describe("mounted AuthProvider lifecycle", () => {
  it("restores an authenticated session only after /me and CSRF succeed", async () => {
    const currentUser = createDeferred<ReturnType<typeof currentUserResponseFor>>();
    apiMocks.getCurrentUser.mockReturnValue(currentUser.promise);
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    expect(readProbe("status")).toBe("initializing");
    expect(readProbe("user-id")).toBe("");
    expect(readProbe("permissions")).toBe("");

    currentUser.resolve(currentUserResponseFor(syntheticUserA));

    await waitFor(() => {
      expect(readProbe("status")).toBe("authenticated");
    });

    expect(readProbe("user-id")).toBe(syntheticUserA.id);
    expect(readProbe("roles")).toBe("synthetic-member");
    expect(readProbe("permissions")).toBe("inventory.read");
    expect(readProbe("csrf-ready")).toBe("true");
    expect(readProbe("inventory-access")).toBe("true");
    await waitFor(() => {
      expect(auth.user?.email).toBe(syntheticUserA.email);
    });
    expect(apiMocks.getCurrentUser.mock.invocationCallOrder[0]).toBeLessThan(
      apiMocks.refreshCsrf.mock.invocationCallOrder[0],
    );
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("does not expose authenticated data after a confirmed invalid session", async () => {
    apiMocks.getCurrentUser.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("unauthenticated");
    });

    expect(readProbe("user-id")).toBe("");
    expect(readProbe("roles")).toBe("");
    expect(readProbe("permissions")).toBe("");
    expect(readProbe("inventory-access")).toBe("false");
    expect(auth.session).toBeNull();
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("keeps a recoverable restoration failure unauthenticated", async () => {
    apiMocks.getCurrentUser.mockRejectedValue(
      new ApiError("network", "Synthetic network failure."),
    );
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });

    expect(readProbe("user-id")).toBe("");
    expect(readProbe("permissions")).toBe("");
    expect(readProbe("inventory-access")).toBe("false");
    expect(auth.state.status).toBe("recoverable-error");
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();

    await expect(
      Promise.resolve().then(() =>
        auth.login({
          email: syntheticUserA.email,
          password: "synthetic-password",
        }),
      ),
    ).rejects.toMatchObject({ apiError: { kind: "conflict" } });
    expect(apiMocks.login).not.toHaveBeenCalled();
  });

  it("retains partial restoration metadata without publishing a session", async () => {
    apiMocks.getCurrentUser.mockResolvedValue(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockRejectedValue(
      new ApiError("network", "Synthetic CSRF failure."),
    );
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });

    if (auth.state.status !== "recoverable-error") {
      throw new Error("Expected recoverable restoration state.");
    }
    expect(auth.state.partialAuthentication).toBe(true);
    expect(auth.state.csrfReady).toBe(false);
    expect(readProbe("user-id")).toBe("");
    expect(readProbe("permissions")).toBe("");
    expect(readProbe("inventory-access")).toBe("false");
    expect(getCsrfToken()).toBeNull();
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
  });

  it("treats an HTTP 401 during CSRF restoration as unauthenticated", async () => {
    apiMocks.getCurrentUser.mockResolvedValue(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("unauthenticated");
    });

    expect(auth.session).toBeNull();
    expect(readProbe("permissions")).toBe("");
    expect(readProbe("inventory-access")).toBe("false");
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("recovers explicitly after a restoration failure", async () => {
    const recoveryUser = createDeferred<
      ReturnType<typeof currentUserResponseFor>
    >();
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Initial failure."))
      .mockReturnValueOnce(recoveryUser.promise);
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });

    const recovery = auth.recoverAuthentication();
    await waitFor(() => {
      expect(readProbe("status")).toBe("recovering");
    });
    expect(readProbe("user-id")).toBe("");
    expect(readProbe("permissions")).toBe("");

    recoveryUser.resolve(currentUserResponseFor(syntheticUserA));
    await recovery;

    await waitFor(() => {
      expect(readProbe("status")).toBe("authenticated");
    });
    expect(readProbe("user-id")).toBe(syntheticUserA.id);
    expect(readProbe("inventory-access")).toBe("true");
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("turns recovery HTTP 401 into unauthenticated state", async () => {
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Initial failure."))
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      );
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });

    await expect(auth.recoverAuthentication()).rejects.toBeInstanceOf(Error);

    await waitFor(() => {
      expect(readProbe("status")).toBe("unauthenticated");
    });
    expect(readProbe("permissions")).toBe("");
    expect(readProbe("inventory-access")).toBe("false");
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("keeps repeated recoverable failures available for a later explicit retry", async () => {
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Initial failure."))
      .mockRejectedValueOnce(new ApiError("timeout", "Recovery timeout."))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });
    await expect(auth.recoverAuthentication()).rejects.toBeInstanceOf(Error);

    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();

    await auth.recoverAuthentication();

    await waitFor(() => {
      expect(readProbe("status")).toBe("authenticated");
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(3);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
  });

  it("blocks competing actions while restoration is pending", async () => {
    let currentUser!: Deferred<ReturnType<typeof currentUserResponseFor>>;
    apiMocks.getCurrentUser.mockImplementation(({ signal }: AuthRequestOptions) => {
      currentUser = createAbortAwareDeferred<
        ReturnType<typeof currentUserResponseFor>
      >(signal as AbortSignal);
      return currentUser.promise;
    });
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });
    await waitFor(() => {
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    });

    await expect(
      Promise.resolve().then(() =>
        auth.login({
          email: syntheticUserA.email,
          password: "synthetic-password",
        }),
      ),
    ).rejects.toMatchObject({ apiError: { kind: "conflict" } });
    await expect(
      Promise.resolve().then(() => auth.recoverAuthentication()),
    ).rejects.toMatchObject({ apiError: { kind: "conflict" } });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.login).not.toHaveBeenCalled();

    currentUser.resolve(currentUserResponseFor(syntheticUserA));
  });

  it("prevents duplicate recovery operations and admits a later recovery", async () => {
    const recoveryUser = createDeferred<
      ReturnType<typeof currentUserResponseFor>
    >();
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Initial failure."))
      .mockReturnValueOnce(recoveryUser.promise)
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    let auth!: AuthValue;

    renderProvider((value) => {
      auth = value;
    });
    await waitFor(() => {
      expect(readProbe("status")).toBe("recoverable-error");
    });

    const firstRecovery = auth.recoverAuthentication();
    await waitFor(() => {
      expect(readProbe("status")).toBe("recovering");
    });
    await expect(
      Promise.resolve().then(() => auth.recoverAuthentication()),
    ).rejects.toMatchObject({ apiError: { kind: "conflict" } });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);

    recoveryUser.resolve(currentUserResponseFor(syntheticUserA));
    await firstRecovery;
    await waitFor(() => {
      expect(readProbe("status")).toBe("authenticated");
    });
  });

  it("cancels restoration during unmount and releases ownership", async () => {
    let currentUser!: Deferred<ReturnType<typeof currentUserResponseFor>>;
    apiMocks.getCurrentUser.mockImplementation(({ signal }: AuthRequestOptions) => {
      currentUser = createAbortAwareDeferred(signal as AbortSignal);
      return currentUser.promise;
    });

    const first = renderProvider(() => undefined);
    await waitFor(() => {
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    });

    first.unmount();
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());

    expect(currentUser.settled).toBe(true);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();

    resetAuthRecoveryContextForTests();
    apiMocks.getCurrentUser.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    renderProvider(() => undefined);
    await waitFor(() => {
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    });
  });

  it("cancels a pending CSRF refresh without publishing authentication", async () => {
    let csrf!: Deferred<ReturnType<typeof csrfResponse>>;
    apiMocks.getCurrentUser.mockResolvedValue(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockImplementation(({ signal }: AuthRequestOptions) => {
      csrf = createAbortAwareDeferred<ReturnType<typeof csrfResponse>>(
        signal as AbortSignal,
      );
      return csrf.promise;
    });

    const view = renderProvider(() => undefined);
    await waitFor(() => {
      expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    });

    view.unmount();
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());

    expect(csrf.settled).toBe(true);
    expect(screen.queryByTestId("status")).toBeNull();
    expect(getCsrfToken()).toBeNull();
  });

  it("ignores a non-cooperative stale restoration completion", async () => {
    const stale = createDeferred<
      ReturnType<typeof currentUserResponseFor>
    >();
    apiMocks.getCurrentUser.mockReturnValue(stale.promise);

    const first = renderProvider(() => undefined);
    await waitFor(() => {
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    });

    first.unmount();
    expect(stale.settled).toBe(false);
    stale.resolve(currentUserResponseFor(syntheticUserA));
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());

    expect(getCsrfToken()).toBeNull();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();

    resetAuthRecoveryContextForTests();
    apiMocks.getCurrentUser.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    renderProvider(() => undefined);
    await waitFor(() => {
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    });
  });

  it("keeps StrictMode restoration lifecycle safe", async () => {
    const requests: Array<Deferred<ReturnType<typeof currentUserResponseFor>>> =
      [];
    apiMocks.getCurrentUser.mockImplementation(({ signal }: AuthRequestOptions) => {
      const request = createAbortAwareDeferred<
        ReturnType<typeof currentUserResponseFor>
      >(signal as AbortSignal);
      requests.push(request);
      return request.promise;
    });
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());

    renderProvider(() => undefined, true);
    await waitFor(() => {
      expect(requests.length).toBeGreaterThan(0);
    });

    const activeRequest = requests[requests.length - 1];
    activeRequest.resolve(currentUserResponseFor(syntheticUserA));

    await waitFor(() => {
      expect(readProbe("status")).toBe("authenticated");
    });
    expect(readProbe("user-id")).toBe(syntheticUserA.id);
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
  });
});
