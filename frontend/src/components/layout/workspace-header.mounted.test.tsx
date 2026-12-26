// @vitest-environment jsdom

import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AuthRequestOptions } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { clearCsrfToken, getCsrfToken } from "@/lib/auth/csrf-store";
import { createAbortAwareDeferred } from "@/test/deferred";
import {
  csrfResponse,
  currentUserResponseFor,
  logoutResponse,
  syntheticUserA,
  syntheticUserB,
} from "@/test/mounted-auth-fixtures";
import { AuthProvider, useAuth } from "@/providers/auth-provider";
import { PrototypeStateProvider } from "./prototype-state";
import {
  beginSignOutIntent,
  getSignOutIntent,
  recordSignOutOutcome,
  resetSignOutIntentForTests,
} from "@/providers/auth-signout-intent";
import { resetAuthRecoveryContextForTests } from "@/providers/auth-recovery-context";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { WorkspaceHeader } from "./workspace-header";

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
  const { status, user, roles, permissions } = useAuth();
  return (
    <output data-testid="auth-probe">
      {JSON.stringify({
        status,
        userId: user?.id ?? "",
        roles,
        permissions,
      })}
    </output>
  );
}

function renderHeader() {
  return render(
    <AuthProvider>
      <PrototypeStateProvider>
        <AuthProbe />
        <WorkspaceHeader
          menuButtonRef={createRef<HTMLButtonElement>()}
          onMenu={vi.fn()}
        />
      </PrototypeStateProvider>
    </AuthProvider>,
  );
}

async function reachAuthenticatedHeader() {
  apiMocks.getCurrentUser.mockResolvedValueOnce(
    currentUserResponseFor(syntheticUserA),
  );
  apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
  renderHeader();
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });
}

function probeStatus(): {
  status: string;
  userId: string;
  roles: string[];
  permissions: string[];
} {
  return JSON.parse(screen.getByTestId("auth-probe").textContent ?? "{}");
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
  window.sessionStorage.removeItem("makerspace.auth.signout.v1");
  resetAuthRecoveryContextForTests();
  resetSignOutIntentForTests();
  apiMocks.login.mockReset();
  apiMocks.getCurrentUser.mockReset();
  apiMocks.refreshCsrf.mockReset();
  apiMocks.logout.mockReset();
  navigationMocks.replace.mockReset();
});

describe("mounted WorkspaceHeader sign-out recovery", () => {
  it("completes normal logout once and requests /login", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockResolvedValue(logoutResponse());
    await reachAuthenticatedHeader();

    expect(screen.getByText("Synthetic User A")).toBeTruthy();
    expect(screen.getByText("SA")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(apiMocks.logout).toHaveBeenCalledTimes(1);
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(probeStatus()).toMatchObject({
      status: "unauthenticated",
      userId: "",
      roles: [],
      permissions: [],
    });
    expect(getCsrfToken()).toBeNull();
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
  });

  it("treats a logout 401 as a confirmed invalid session", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValue(
      new ApiError("unauthorized", "Backend logout detail.", { status: 401 }),
    );
    await reachAuthenticatedHeader();

    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(probeStatus().status).toBe("unauthenticated");
    expect(screen.queryByRole("button", { name: "Check sign-out status" })).toBeNull();
  });

  it("blocks duplicate logout activation while the mutation is pending", async () => {
    const user = userEvent.setup();
    let pending!: ReturnType<typeof createAbortAwareDeferred<ReturnType<typeof logoutResponse>>>;
    apiMocks.logout.mockImplementation(({ signal }: AuthRequestOptions) => {
      pending = createAbortAwareDeferred<ReturnType<typeof logoutResponse>>(
        signal as AbortSignal,
      );
      return pending.promise;
    });
    await reachAuthenticatedHeader();

    const signOut = screen.getByRole("button", { name: "Sign out" });
    await user.click(signOut);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Signing out" })).toBeTruthy();
    });
    await user.keyboard("{Enter}");

    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect((screen.getByRole("button", { name: "Signing out" }) as HTMLButtonElement).disabled).toBe(true);
    expect(probeStatus()).toMatchObject({ status: "logging-out", userId: "" });

    pending.resolve(logoutResponse());
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("shows unresolved sign-out recovery without restoring authenticated access", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValue(
      new ApiError("network", "Raw transport failure."),
    );
    await reachAuthenticatedHeader();

    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    expect(screen.getByText("Sign out could not be confirmed")).toBeTruthy();
    expect(probeStatus()).toMatchObject({
      status: "recoverable-error",
      userId: "",
      roles: [],
      permissions: [],
    });
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Continue sign out" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Return to sign in" })).toBeNull();
    expect(
      (screen.getByRole("button", {
        name: "Sign out unresolved",
      }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(screen.queryByText("Raw transport failure")).toBeNull();
  });

  it("reconciles an invalid session read-only and navigates without mutation", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValue(new ApiError("network", "Transport failure."));
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });

    apiMocks.getCurrentUser.mockRejectedValueOnce(
      new ApiError("unauthorized", "Session is gone.", { status: 401 }),
    );
    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    expect(probeStatus().status).toBe("unauthenticated");
  });

  it("offers continuation only after matching read-only reconciliation", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValueOnce(new ApiError("network", "Transport failure."));
    apiMocks.getCurrentUser
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf
      .mockResolvedValueOnce(csrfResponse())
      .mockResolvedValueOnce(csrfResponse());
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Continue sign out" })).toBeTruthy();
    });
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    expect(probeStatus()).toMatchObject({
      status: "recoverable-error",
      userId: "",
      roles: [],
      permissions: [],
    });
    expect(screen.queryByRole("button", { name: "Return to sign in" })).toBeNull();

    apiMocks.logout.mockResolvedValueOnce(logoutResponse());
    await user.click(screen.getByRole("button", { name: "Continue sign out" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(3);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(2);
    expect(apiMocks.logout).toHaveBeenCalledTimes(2);
  });

  it("does not navigate when explicit continuation fails", async () => {
    const user = userEvent.setup();
    apiMocks.logout
      .mockRejectedValueOnce(new ApiError("network", "Initial transport failure."))
      .mockRejectedValueOnce(new ApiError("network", "Continuation failed."));
    apiMocks.getCurrentUser
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf
      .mockResolvedValueOnce(csrfResponse())
      .mockResolvedValueOnce(csrfResponse());
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Continue sign out" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Continue sign out" }));

    await waitFor(() => {
      expect(screen.getByText("Sign out could not be completed. Please try again.")).toBeTruthy();
    });
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(apiMocks.logout).toHaveBeenCalledTimes(2);
  });

  it("navigates when continuation confirms the session is already invalid", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValueOnce(new ApiError("network", "Initial transport failure."));
    apiMocks.getCurrentUser
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Session is gone.", { status: 401 }),
      );
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Continue sign out" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Continue sign out" }));

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
  });

  it("rejects a mismatched reconciliation without CSRF refresh or adoption", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValueOnce(new ApiError("network", "Transport failure."));
    apiMocks.getCurrentUser
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserB));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));

    await waitFor(() => {
      expect(screen.getByText("Session identity changed")).toBeTruthy();
    });
    expect(screen.queryByRole("button", { name: "Continue sign out" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Return to sign in" })).toBeNull();
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(apiMocks.refreshCsrf).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain(syntheticUserB.id);
  });

  it("keeps failed status checks retryable with sanitized feedback", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValueOnce(new ApiError("network", "Transport failure."));
    apiMocks.getCurrentUser
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA))
      .mockRejectedValueOnce(new ApiError("server", "Private server detail."))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await reachAuthenticatedHeader();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });

    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));
    await waitFor(() => {
      expect(screen.getByText("Sign-out status could not be checked. Please try again.")).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    expect(document.body.textContent).not.toContain("Private server detail");
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("protects seeded missing and email-only identity from continuation", async () => {
    for (const expectedIdentity of [undefined, { email: syntheticUserA.email }]) {
      resetSignOutIntentForTests();
      beginSignOutIntent(expectedIdentity);
      recordSignOutOutcome(
        getSignOutIntent()!.id,
        {
          status: "unresolved",
          error: new ApiError("network", "Unresolved sign out."),
        },
      );
      renderHeader();
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
      });
      expect(screen.queryByRole("button", { name: "Continue sign out" })).toBeNull();
      expect(probeStatus().userId).toBe("");
      cleanup();
      await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
      resetSignOutIntentForTests();
    }
  });
});
