// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AuthRequestOptions } from "@/lib/api/auth";
import { clearCsrfToken } from "@/lib/auth/csrf-store";
import { createAbortAwareDeferred, createDeferred } from "@/test/deferred";
import {
  csrfResponse,
  currentUserResponseFor,
  logoutResponse,
  syntheticUserA,
} from "@/test/mounted-auth-fixtures";
import { AuthProvider } from "@/providers/auth-provider";
import { resetAuthRecoveryContextForTests } from "@/providers/auth-recovery-context";
import { resetSignOutIntentForTests } from "@/providers/auth-signout-intent";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { WorkspaceLayout } from "./workspace-layout";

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

function renderWorkspace() {
  return render(
    <AuthProvider>
      <WorkspaceLayout>
        <button type="button">Workspace action</button>
      </WorkspaceLayout>
    </AuthProvider>,
  );
}

async function reachWorkspace() {
  apiMocks.getCurrentUser.mockResolvedValueOnce(
    currentUserResponseFor(syntheticUserA),
  );
  apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
  renderWorkspace();
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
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

describe("mounted WorkspaceLayout sign-out boundaries", () => {
  it("blocks workspace interaction while startup hydration is pending", async () => {
    const currentUser = createDeferred<ReturnType<typeof currentUserResponseFor>>();
    apiMocks.getCurrentUser.mockReturnValueOnce(currentUser.promise);
    renderWorkspace();

    expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("true");
    expect(screen.getByRole("main").hasAttribute("inert")).toBe(true);
    expect(
      screen.getByRole("button", { name: "Open navigation" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();

    currentUser.resolve(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
    await waitFor(() => {
      expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("false");
    });
  });

  it("allows normal workspace interaction before sign-out begins", async () => {
    const user = userEvent.setup();
    const action = vi.fn();
    await reachWorkspace();
    screen.getByRole("button", { name: "Workspace action" }).addEventListener(
      "click",
      action,
    );

    await user.click(screen.getByRole("button", { name: "Workspace action" }));

    expect(action).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("main").hasAttribute("inert")).toBe(false);
  });

  it("marks the workspace and desktop sidebar inert while logout is pending", async () => {
    const user = userEvent.setup();
    let pending!: ReturnType<typeof createAbortAwareDeferred<ReturnType<typeof logoutResponse>>>;
    apiMocks.logout.mockImplementation(({ signal }: AuthRequestOptions) => {
      pending = createAbortAwareDeferred<ReturnType<typeof logoutResponse>>(
        signal as AbortSignal,
      );
      return pending.promise;
    });
    await reachWorkspace();

    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(screen.getByRole("status", { name: "" })).toBeTruthy();
      expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("true");
    });
    expect(screen.getByRole("main").hasAttribute("inert")).toBe(true);
    expect(
      screen
        .getByRole("navigation", { name: "Workspace navigation" })
        .closest("div[inert]"),
    ).not.toBeNull();
    expect(
      (screen.getByRole("button", { name: "Open navigation" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);

    pending.resolve(logoutResponse());
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("keeps recovery controls operable while unresolved workspace content is blocked", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValue(new Error("transport unavailable"));
    await reachWorkspace();
    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
      expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("true");
    });
    expect(screen.getByRole("main").hasAttribute("inert")).toBe(true);
    expect(
      (screen.getByRole("button", {
        name: "Check sign-out status",
      }) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(screen.getByRole("button", { name: "Workspace action" }).closest("[inert]")).not.toBeNull();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("closes an open mobile drawer and prevents reopening while sign-out is unresolved", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockRejectedValue(new Error("transport unavailable"));
    await reachWorkspace();

    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(screen.getByRole("dialog", { name: "Workspace navigation drawer" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Workspace navigation drawer" })).toBeNull();
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(screen.queryByRole("dialog", { name: "Workspace navigation drawer" })).toBeNull();
  });

  it("keeps confirmed sign-out recovery outside the inert workspace", async () => {
    const user = userEvent.setup();
    apiMocks.logout.mockResolvedValue(logoutResponse());
    await reachWorkspace();

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Return to sign in" })).toBeTruthy();
      expect(screen.getByRole("main").hasAttribute("inert")).toBe(true);
    });

    const recovery = screen.getByRole("button", { name: "Return to sign in" });
    expect(recovery.closest("[inert]")).toBeNull();
    await user.click(recovery);
    expect(navigationMocks.replace).toHaveBeenCalledTimes(2);
    expect(apiMocks.logout).toHaveBeenCalledTimes(1);
  });
});
