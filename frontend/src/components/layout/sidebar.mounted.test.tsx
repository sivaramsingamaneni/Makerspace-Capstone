// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { clearCsrfToken } from "@/lib/auth/csrf-store";
import { AuthProvider } from "@/providers/auth-provider";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { resetAuthRecoveryContextForTests } from "@/providers/auth-recovery-context";
import { resetSignOutIntentForTests } from "@/providers/auth-signout-intent";
import { currentUserResponseFor, csrfResponse, syntheticUserA } from "@/test/mounted-auth-fixtures";
import { Sidebar } from "./sidebar";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);
vi.mock("next/navigation", () => ({
  usePathname: () => "/",
}));

beforeEach(() => {
  apiMocks.getCurrentUser.mockResolvedValueOnce({
    ...currentUserResponseFor(syntheticUserA),
    permissions: [],
  });
  apiMocks.refreshCsrf.mockResolvedValueOnce(csrfResponse());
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

describe("permission-aware Sidebar", () => {
  it("uses identical filtered navigation for desktop and mobile instances", async () => {
    render(
      <AuthProvider>
        <Sidebar />
        <Sidebar />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByRole("link", { name: "Overview" })).toHaveLength(2);
    });

    expect(screen.getAllByRole("link", { name: "Profile" })).toHaveLength(2);
    expect(screen.queryByRole("link", { name: "Inventory" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Reports" })).toBeNull();
    expect(screen.queryByText("Administration")).toBeNull();
  });
});
