// @vitest-environment jsdom

import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api/errors";
import { clearCsrfToken } from "@/lib/auth/csrf-store";
import {
  beginSignOutIntent,
  recordSignOutOutcome,
  resetSignOutIntentForTests,
} from "@/providers/auth-signout-intent";
import { resetAuthRecoveryContextForTests } from "@/providers/auth-recovery-context";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { AuthProvider, useAuth } from "@/providers/auth-provider";
import {
  csrfResponse,
  currentUserResponseFor,
  logoutResponse,
  syntheticUserA,
} from "@/test/mounted-auth-fixtures";
import { createDeferred } from "@/test/deferred";
import { WorkspaceRouteGuard } from "./workspace-route-guard";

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

function WorkspaceProbe() {
  const { logout } = useAuth();
  return (
    <>
      <div data-testid="workspace-content">Protected workspace content</div>
      <button
        type="button"
        onClick={() => void logout().catch(() => undefined)}
      >
        Probe logout
      </button>
    </>
  );
}

function renderGuard(strict = false) {
  const tree = (
    <AuthProvider>
      <WorkspaceRouteGuard>
        <WorkspaceProbe />
      </WorkspaceRouteGuard>
    </AuthProvider>
  );
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}

async function reachAuthenticatedGuard(
  pathname = "/",
  permissions = ["inventory.read"],
) {
  navigationMocks.pathname = pathname;
  apiMocks.getCurrentUser.mockResolvedValueOnce(
    {
      ...currentUserResponseFor(syntheticUserA),
      permissions,
    },
  );
  apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
  renderGuard();
  await waitFor(() => {
    expect(screen.getByTestId("workspace-content")).toBeTruthy();
  });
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

describe("mounted WorkspaceRouteGuard", () => {
  it("does not render workspace content while restoration is initializing", async () => {
    const currentUser = createDeferred<ReturnType<typeof currentUserResponseFor>>();
    apiMocks.getCurrentUser.mockReturnValueOnce(currentUser.promise);
    renderGuard();

    expect(screen.queryByTestId("workspace-content")).toBeNull();
    expect(screen.getByRole("heading", { name: "Checking your session" })).toBeTruthy();

    currentUser.resolve(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await waitFor(() => {
      expect(screen.getByTestId("workspace-content")).toBeTruthy();
    });
  });

  it("redirects an unauthenticated direct workspace visit without rendering children", async () => {
    apiMocks.getCurrentUser.mockRejectedValueOnce(
      new ApiError("unauthorized", "Authentication required.", { status: 401 }),
    );
    renderGuard();

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("workspace-content")).toBeNull();
  });

  it("renders workspace content only after authenticated restoration succeeds", async () => {
    await reachAuthenticatedGuard();
    expect(screen.getByText("Protected workspace content")).toBeTruthy();
  });

  it("denies a restricted direct route without mounting its page children", async () => {
    navigationMocks.pathname = "/reports";
    apiMocks.getCurrentUser.mockResolvedValueOnce({
      ...currentUserResponseFor(syntheticUserA),
      permissions: [],
    });
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    renderGuard();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Access denied" })).toBeTruthy();
    });

    expect(screen.queryByTestId("workspace-content")).toBeNull();
    expect(
      screen.getByRole("link", { name: "Return to overview" }).getAttribute("href"),
    ).toBe("/");
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("allows Knowledge with either read permission and denies management-only access", async () => {
    await reachAuthenticatedGuard("/knowledge", ["documents.read"]);
    expect(screen.getByTestId("workspace-content")).toBeTruthy();
    cleanup();
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());

    navigationMocks.pathname = "/knowledge";
    apiMocks.getCurrentUser.mockResolvedValueOnce({
      ...currentUserResponseFor(syntheticUserA),
      permissions: ["reports.read"],
    });
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    renderGuard();
    await waitFor(() => {
      expect(screen.getByTestId("workspace-content")).toBeTruthy();
    });
    cleanup();
    await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());

    navigationMocks.pathname = "/knowledge";
    apiMocks.getCurrentUser.mockResolvedValueOnce({
      ...currentUserResponseFor(syntheticUserA),
      permissions: ["documents.manage"],
    });
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    renderGuard();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Access denied" })).toBeTruthy();
    });
  });

  it("keeps personal routes available without their global read permissions", async () => {
    for (const pathname of [
      "/requests",
      "/allocations",
      "/bookings",
      "/projects",
      "/damage-reports",
      "/notifications",
      "/profile",
    ]) {
      navigationMocks.pathname = pathname;
      apiMocks.getCurrentUser.mockResolvedValueOnce({
        ...currentUserResponseFor(syntheticUserA),
        permissions: [],
      });
      apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
      renderGuard();
      await waitFor(() => {
        expect(screen.getByTestId("workspace-content")).toBeTruthy();
      });
      cleanup();
      await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
    }
  });

  it("unmounts workspace content during logout and preserves confirmed navigation", async () => {
    const pendingLogout = createDeferred<ReturnType<typeof logoutResponse>>();
    apiMocks.logout.mockReturnValueOnce(pendingLogout.promise);
    await reachAuthenticatedGuard();

    await userEvent.setup().click(screen.getByRole("button", { name: "Probe logout" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Signing out" })).toBeTruthy();
    });
    expect(screen.queryByTestId("workspace-content")).toBeNull();

    pendingLogout.resolve(logoutResponse());
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
  });

  it("redirects unresolved sign-out recovery without exposing workspace content", async () => {
    apiMocks.logout.mockRejectedValueOnce(
      new ApiError("network", "Synthetic transport failure."),
    );
    await reachAuthenticatedGuard();

    await userEvent.setup().click(screen.getByRole("button", { name: "Probe logout" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    expect(screen.queryByTestId("workspace-content")).toBeNull();
  });

  it("deduplicates confirmed navigation under StrictMode and supports explicit retry", async () => {
    const intent = beginSignOutIntent({
      userId: syntheticUserA.id,
      email: syntheticUserA.email,
    });
    recordSignOutOutcome(intent.id, { status: "confirmed" });

    renderGuard(true);
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
    const initialNavigationCount = navigationMocks.replace.mock.calls.length;
    expect(initialNavigationCount).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "Return to sign in" }),
    ).toBeTruthy();

    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Return to sign in" }));
    expect(navigationMocks.replace).toHaveBeenCalledTimes(
      initialNavigationCount + 1,
    );
  });
});
