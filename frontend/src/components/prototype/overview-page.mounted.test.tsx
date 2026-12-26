// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { clearCsrfToken } from "@/lib/auth/csrf-store";
import { AuthProvider } from "@/providers/auth-provider";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { resetAuthRecoveryContextForTests } from "@/providers/auth-recovery-context";
import { resetSignOutIntentForTests } from "@/providers/auth-signout-intent";
import { currentUserResponseFor, csrfResponse, syntheticUserA } from "@/test/mounted-auth-fixtures";
import { PrototypeStateProvider } from "../layout/prototype-state";
import { OverviewPage } from "./overview-page";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);

function renderOverview() {
  return render(
    <AuthProvider>
      <PrototypeStateProvider>
        <OverviewPage />
      </PrototypeStateProvider>
    </AuthProvider>,
  );
}

beforeEach(() => {
  apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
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

describe("authenticated OverviewPage", () => {
  it("greets the authenticated user and defaults to honest non-demo data", async () => {
    renderOverview();

    await waitFor(() => {
      expect(screen.getByText("Good morning, Synthetic User A")).toBeTruthy();
    });

    expect(screen.getByText("Demo data")).toBeTruthy();
    expect(screen.getByText("Off")).toBeTruthy();
    expect(screen.getByText("No inventory data connected")).toBeTruthy();
    expect(screen.queryByText("PLA filament")).toBeNull();
    expect(screen.queryByText("Fictional demo")).toBeNull();
  });

  it("keeps demonstration data explicitly labelled when selected", async () => {
    const user = userEvent.setup();
    renderOverview();

    await waitFor(() => {
      expect(screen.getByRole("switch", { name: "Show fictional demo data" })).toBeTruthy();
    });

    await user.click(screen.getByRole("switch", { name: "Show fictional demo data" }));

    expect(screen.getByRole("switch", { name: "Hide fictional demo data" })).toBeTruthy();
    expect(screen.getByText("Fictional demo")).toBeTruthy();
    expect(screen.getAllByText("PLA filament").length).toBeGreaterThan(0);
  });
});
