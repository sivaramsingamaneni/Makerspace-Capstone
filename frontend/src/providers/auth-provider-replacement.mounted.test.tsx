// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api/errors";
import {
  clearCsrfToken,
  getCsrfToken,
  getCsrfTokenRevision,
} from "@/lib/auth/csrf-store";
import { createDeferred } from "@/test/deferred";
import {
  csrfResponse,
  currentUserResponseFor,
  loginResponseFor,
  logoutResponse,
  syntheticUserA,
  syntheticUserB,
} from "@/test/mounted-auth-fixtures";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "./auth-workflow-handoff";
import { resetAuthRecoveryContextForTests } from "./auth-recovery-context";
import {
  beginSignOutIntent,
  getSignOutIntent,
  recordSignOutOutcome,
  resetSignOutIntentForTests,
} from "./auth-signout-intent";
import { AuthProvider, useAuth } from "./auth-provider";
import { WorkspaceHeader } from "@/components/layout/workspace-header";
import { PrototypeStateProvider } from "@/components/layout/prototype-state";
import { LoginScreen } from "@/features/auth/components/login-screen";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

const navigationMocks = vi.hoisted(() => ({
  replace: vi.fn(),
  pathname: "/",
}));

vi.mock("@/lib/api/auth", () => apiMocks);
vi.mock("next/navigation", () => ({
  useRouter: () => navigationMocks,
  usePathname: () => navigationMocks.pathname,
}));

function unexpectedCall(): Promise<never> {
  return Promise.reject(new Error("Unexpected authentication API call."));
}

function AuthProbe() {
  const {
    continueSignOut,
    login,
    logout,
    recoverAuthentication,
    reconcileSignOut,
    state,
    status,
    user,
  } = useAuth();

  return (
    <div>
      <output data-testid="auth-state">
        {JSON.stringify({
          status,
          userId: user?.id ?? "",
          source: "source" in state ? state.source : "",
          expectedUserId:
            "expectedIdentity" in state
              ? state.expectedIdentity?.userId ?? ""
              : "",
          expectedEmail:
            "expectedIdentity" in state
              ? state.expectedIdentity?.email ?? ""
              : "",
          reconciliationStatus:
            "reconciliationStatus" in state
              ? state.reconciliationStatus ?? ""
              : "",
        })}
      </output>
      <button
        type="button"
        onClick={() =>
          void login({
            email: `  ${syntheticUserA.email.toUpperCase()}  `,
            password: "synthetic-password",
          }).catch(() => undefined)
        }
      >
        Probe login
      </button>
      <button
        type="button"
        onClick={() => void recoverAuthentication().catch(() => undefined)}
      >
        Probe recover
      </button>
      <button
        type="button"
        onClick={() => void logout().catch(() => undefined)}
      >
        Probe logout
      </button>
      <button
        type="button"
        onClick={() => void reconcileSignOut().catch(() => undefined)}
      >
        Probe reconcile
      </button>
      <button
        type="button"
        onClick={() => void continueSignOut().catch(() => undefined)}
      >
        Probe continue sign out
      </button>
    </div>
  );
}

function stateSnapshot() {
  return JSON.parse(screen.getByTestId("auth-state").textContent ?? "{}") as {
    status: string;
    userId: string;
    source: string;
    expectedUserId: string;
    expectedEmail: string;
    reconciliationStatus: string;
  };
}

function renderProvider(key: string | number = "provider") {
  return render(
    <AuthProvider key={key}>
      <AuthProbe />
    </AuthProvider>,
  );
}

function renderDestination(key: string | number, route: "workspace" | "login") {
  return render(
    <AuthProvider key={key}>
      {route === "workspace" ? (
        <PrototypeStateProvider>
          <WorkspaceHeader
            menuButtonRef={{ current: null }}
            onMenu={vi.fn()}
          />
        </PrototypeStateProvider>
      ) : (
        <LoginScreen />
      )}
    </AuthProvider>,
  );
}

async function reachAuthenticatedProvider() {
  apiMocks.getCurrentUser.mockResolvedValueOnce(
    currentUserResponseFor(syntheticUserA),
  );
  apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
  const view = renderProvider();
  await waitFor(() => {
    expect(stateSnapshot().status).toBe("authenticated");
  });
  return view;
}

beforeEach(() => {
  apiMocks.login.mockImplementation(unexpectedCall);
  apiMocks.getCurrentUser.mockImplementation(unexpectedCall);
  apiMocks.refreshCsrf.mockImplementation(unexpectedCall);
  apiMocks.logout.mockImplementation(unexpectedCall);
  navigationMocks.replace.mockReset();
  navigationMocks.pathname = "/";
});

afterEach(async () => {
  cleanup();
  await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
  clearCsrfToken();
  resetAuthRecoveryContextForTests();
  resetSignOutIntentForTests();
  apiMocks.login.mockReset();
  apiMocks.getCurrentUser.mockReset();
  apiMocks.refreshCsrf.mockReset();
  apiMocks.logout.mockReset();
  navigationMocks.replace.mockReset();
});

describe("mounted AuthProvider replacement and navigation lifecycle", () => {
  it("cancels a pending login across provider replacement without resubmission", async () => {
    const user = userEvent.setup();
    const pendingLogin = createDeferred<ReturnType<typeof loginResponseFor>>();
    apiMocks.login.mockReturnValueOnce(pendingLogin.promise);
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      );
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });

    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("authenticating");
    });
    const firstLogin = apiMocks.login.mock.invocationCallOrder[0];

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    expect(stateSnapshot().status).toBe("initializing");
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(apiMocks.login.mock.invocationCallOrder[0]).toBe(firstLogin);

    pendingLogin.resolve(loginResponseFor(syntheticUserA));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(stateSnapshot().userId).toBe("");
    expect(stateSnapshot().expectedEmail).toBe(syntheticUserA.email);
  });

  it("preserves the strongest identity and explicit recovery after partial login failure", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockResolvedValueOnce(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });

    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot()).toMatchObject({
      source: "login",
      expectedUserId: syntheticUserA.id,
      expectedEmail: syntheticUserA.email,
    });

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot()).toMatchObject({
      source: "login",
      expectedUserId: syntheticUserA.id,
      expectedEmail: syntheticUserA.email,
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);

    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await user.click(screen.getByRole("button", { name: "Probe recover" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("authenticated");
    });
    expect(stateSnapshot().userId).toBe(syntheticUserA.id);
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
  });

  it("rejects replacement recovery for a different backend identity without CSRF", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockResolvedValueOnce(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });
    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserB));
    await user.click(screen.getByRole("button", { name: "Probe recover" }));

    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot().userId).toBe("");
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("does not publish a stale recovery result after provider replacement", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockResolvedValueOnce(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });
    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    const staleRecovery = createDeferred<ReturnType<typeof currentUserResponseFor>>();
    apiMocks.getCurrentUser.mockReturnValueOnce(staleRecovery.promise);
    await user.click(screen.getByRole("button", { name: "Probe recover" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recovering");
    });

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    expect(stateSnapshot().status).toBe("initializing");
    staleRecovery.resolve(currentUserResponseFor(syntheticUserA));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot().userId).toBe("");
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
  });

  it("cancels recovery during pending CSRF refresh across replacement", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockResolvedValueOnce(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });

    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    const pendingCsrf = createDeferred<ReturnType<typeof csrfResponse>>();
    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockReturnValueOnce(pendingCsrf.promise);
    await user.click(screen.getByRole("button", { name: "Probe recover" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recovering");
      expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    });

    const revisionBeforeReplacement = getCsrfTokenRevision();
    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    expect(stateSnapshot().status).toBe("initializing");

    pendingCsrf.resolve(csrfResponse());
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot()).toMatchObject({
      userId: "",
      expectedUserId: syntheticUserA.id,
      expectedEmail: syntheticUserA.email,
    });
    expect(getCsrfToken()).toBeNull();
    expect(getCsrfTokenRevision()).toBeGreaterThan(revisionBeforeReplacement);
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("does not let a non-cooperative CSRF completion clear a newer token", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockResolvedValueOnce(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "No active session.", { status: 401 }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });
    await user.click(screen.getByRole("button", { name: "Probe login" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    const pendingCsrf = createDeferred<ReturnType<typeof csrfResponse>>();
    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockReturnValueOnce(pendingCsrf.promise);
    await user.click(screen.getByRole("button", { name: "Probe recover" }));
    await waitFor(() => {
      expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    });

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    pendingCsrf.resolve(csrfResponse());
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await user.click(screen.getByRole("button", { name: "Probe recover" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("authenticated");
    });
    expect(getCsrfToken()).not.toBeNull();
    const revisionAfterReplacementRecovery = getCsrfTokenRevision();

    expect(getCsrfToken()).not.toBeNull();
    expect(getCsrfTokenRevision()).toBe(revisionAfterReplacementRecovery);
  });

  it("preserves unresolved sign-out across provider replacement without restoration", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValueOnce(new ApiError("network", "Transport failure."));
    const view = await reachAuthenticatedProvider();
    await user.click(screen.getByRole("button", { name: "Probe logout" }));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(getSignOutIntent()?.status).toBe("unresolved");

    view.rerender(
      <AuthProvider key="replacement">
        <AuthProbe />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(stateSnapshot()).toMatchObject({
      source: "logout",
      expectedUserId: syntheticUserA.id,
    });
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(stateSnapshot().userId).toBe("");
  });

  it("keeps a confirmed sign-out terminal across provider replacement", async () => {
    const intent = beginSignOutIntent({
      userId: syntheticUserA.id,
      email: syntheticUserA.email,
    });
    recordSignOutOutcome(intent.id, { status: "confirmed" });

    renderProvider("replacement");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("unauthenticated");
    });
    expect(apiMocks.getCurrentUser).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(getSignOutIntent()?.status).toBe("confirmed");
  });

  it("keeps sign-out reconciliation read-only across replacement", async () => {
    const intent = beginSignOutIntent({ userId: syntheticUserA.id });
    recordSignOutOutcome(intent.id, {
      status: "unresolved",
      error: new ApiError("network", "Unresolved sign out."),
    });
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    await screen.getByRole("button", { name: "Probe reconcile" }).click();
    await waitFor(() => {
      expect(stateSnapshot().reconciliationStatus).toBe("active-session");
    });

    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(stateSnapshot().reconciliationStatus).toBe("active-session");
    });
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(stateSnapshot().userId).toBe("");
  });

  it("treats a pending logout response after replacement as cancellation, not confirmation", async () => {
    const pendingLogout = createDeferred<ReturnType<typeof logoutResponse>>();
    apiMocks.logout.mockReturnValueOnce(pendingLogout.promise);
    const view = await reachAuthenticatedProvider();
    await screen.getByRole("button", { name: "Probe logout" }).click();
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("logging-out");
      expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    });

    view.rerender(
      <AuthProvider key="replacement">
        <AuthProbe />
      </AuthProvider>,
    );
    pendingLogout.resolve(logoutResponse());
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(getSignOutIntent()).toMatchObject({
      status: "unresolved",
      expectedIdentity: {
        userId: syntheticUserA.id,
        email: syntheticUserA.email,
      },
    });
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(stateSnapshot().userId).toBe("");
  });

  it("does not accept a late invalid-session logout response after replacement", async () => {
    const pendingLogout = createDeferred<ReturnType<typeof logoutResponse>>();
    apiMocks.logout.mockReturnValueOnce(pendingLogout.promise);
    const view = await reachAuthenticatedProvider();
    await screen.getByRole("button", { name: "Probe logout" }).click();
    await waitFor(() => {
      expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    });

    view.rerender(
      <AuthProvider key="replacement">
        <AuthProbe />
      </AuthProvider>,
    );
    pendingLogout.reject(
      new ApiError("unauthorized", "Session is already gone.", { status: 401 }),
    );
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(getSignOutIntent()?.status).toBe("unresolved");
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
  });

  it("does not authorize a pending explicit continuation after replacement", async () => {
    const intent = beginSignOutIntent({
      userId: syntheticUserA.id,
      email: syntheticUserA.email,
    });
    recordSignOutOutcome(intent.id, {
      status: "unresolved",
      error: new ApiError("network", "Unresolved sign out."),
    });
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    await screen.getByRole("button", { name: "Probe reconcile" }).click();
    await waitFor(() => {
      expect(stateSnapshot().reconciliationStatus).toBe("active-session");
    });

    const pendingIdentity = createDeferred<
      ReturnType<typeof currentUserResponseFor>
    >();
    apiMocks.getCurrentUser.mockReturnValueOnce(pendingIdentity.promise);
    await screen.getByRole("button", { name: "Probe continue sign out" }).click();
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recovering");
      expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    });
    view.rerender(
      <AuthProvider key="B">
        <AuthProbe />
      </AuthProvider>,
    );
    pendingIdentity.resolve(currentUserResponseFor(syntheticUserA));
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(getSignOutIntent()?.status).toBe("unresolved");
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(stateSnapshot().userId).toBe("");
  });

  it("does not duplicate a pending continuation logout after replacement", async () => {
    const intent = beginSignOutIntent({
      userId: syntheticUserA.id,
      email: syntheticUserA.email,
    });
    recordSignOutOutcome(intent.id, {
      status: "unresolved",
      error: new ApiError("network", "Unresolved sign out."),
    });
    const view = renderProvider("A");
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });

    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    await screen.getByRole("button", { name: "Probe reconcile" }).click();
    await waitFor(() => {
      expect(stateSnapshot().reconciliationStatus).toBe("active-session");
    });

    const pendingLogout = createDeferred<ReturnType<typeof logoutResponse>>();
    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    apiMocks.logout.mockReturnValueOnce(pendingLogout.promise);
    await screen.getByRole("button", { name: "Probe continue sign out" }).click();
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recovering");
      expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    });

    view.rerender(
      <AuthProvider key="replacement">
        <AuthProbe />
      </AuthProvider>,
    );
    pendingLogout.resolve(logoutResponse());
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("recoverable-error");
    });
    expect(getSignOutIntent()?.status).toBe("unresolved");
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(stateSnapshot().userId).toBe("");
  });

  it("consumes confirmed intent at the mounted login destination", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    apiMocks.logout.mockResolvedValueOnce(logoutResponse());
    const view = renderDestination("route", "workspace");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(getSignOutIntent()?.status).toBe("confirmed");

    view.rerender(
      <AuthProvider key="route">
        <LoginScreen />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(screen.getByLabelText("Email address")).toBeTruthy();
    });
    expect(getSignOutIntent()).toBeUndefined();
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
  });

  it("claims initial navigation when a replacement header mounts after confirmation", async () => {
    const intent = beginSignOutIntent({
      userId: syntheticUserA.id,
      email: syntheticUserA.email,
    });
    recordSignOutOutcome(intent.id, { status: "confirmed" });

    renderDestination("replacement", "workspace");
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(getSignOutIntent()).toMatchObject({
      status: "confirmed",
      navigationRequested: true,
    });
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("keeps an obsolete header completion unresolved for the current header", async () => {
    const pendingLogout = createDeferred<ReturnType<typeof logoutResponse>>();
    apiMocks.logout.mockReturnValueOnce(pendingLogout.promise);
    const view = await reachAuthenticatedProvider();
    await screen.getByRole("button", { name: "Probe logout" }).click();
    await waitFor(() => {
      expect(stateSnapshot().status).toBe("logging-out");
    });

    view.rerender(
      <AuthProvider key="replacement">
        <PrototypeStateProvider>
          <WorkspaceHeader
            menuButtonRef={{ current: null }}
            onMenu={vi.fn()}
          />
        </PrototypeStateProvider>
      </AuthProvider>,
    );
    pendingLogout.resolve(logoutResponse());
    await waitFor(() => {
      expect(getSignOutIntent()?.status).toBe("unresolved");
      expect(
        screen.getByRole("button", { name: "Check sign-out status" }),
      ).toBeTruthy();
    });
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
  });

  it("allows deliberate navigation recovery without replacing the mounted lifecycle", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    apiMocks.logout.mockResolvedValueOnce(logoutResponse());
    renderDestination("route", "workspace");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
      expect(screen.getByRole("button", { name: "Return to sign in" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Return to sign in" }));
    expect(navigationMocks.replace).toHaveBeenCalledTimes(2);
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
  });

  it("reproduces R-003 as a stranded claimed intent after interrupted navigation", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    apiMocks.logout.mockResolvedValueOnce(logoutResponse());
    const view = renderDestination("route", "workspace");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(getSignOutIntent()).toMatchObject({
      status: "confirmed",
      navigationRequested: true,
    });

    view.rerender(
      <AuthProvider key="replacement">
        <PrototypeStateProvider>
          <WorkspaceHeader
            menuButtonRef={{ current: null }}
            onMenu={vi.fn()}
          />
        </PrototypeStateProvider>
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Open navigation" })).toBeTruthy();
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(getSignOutIntent()).toMatchObject({
      status: "confirmed",
      navigationRequested: true,
    });
    expect(
      screen.getByRole("button", { name: "Return to sign in" }),
    ).toBeTruthy();
    await user.click(
      screen.getByRole("button", { name: "Return to sign in" }),
    );
    expect(navigationMocks.replace).toHaveBeenCalledTimes(2);
  });
});
