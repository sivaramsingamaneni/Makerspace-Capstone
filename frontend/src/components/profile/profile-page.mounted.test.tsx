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
import { csrfResponse, currentUserResponseFor, syntheticUserA } from "@/test/mounted-auth-fixtures";
import { ProfilePage } from "./profile-page";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);

beforeEach(() => {
  apiMocks.getCurrentUser.mockResolvedValueOnce({
    ...currentUserResponseFor(syntheticUserA),
    user: {
      ...syntheticUserA,
      department: "Digital Fabrication",
      student_or_staff_id: "STAFF-042",
    },
    roles: ["member", "project-lead"],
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

describe("authenticated ProfilePage", () => {
  it("renders read-only authenticated profile information and multiple roles", async () => {
    render(
      <AuthProvider>
        <ProfilePage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Your profile" })).toBeTruthy();
    });

    expect(screen.getAllByText("Synthetic User A").length).toBeGreaterThan(0);
    expect(screen.getAllByText("synthetic.a@example.test").length).toBeGreaterThan(0);
    expect(screen.getByText("Digital Fabrication")).toBeTruthy();
    expect(screen.getByText("STAFF-042")).toBeTruthy();
    expect(screen.getByText("member, project-lead")).toBeTruthy();
    expect(screen.getByText("Profile editing will be available in a future workspace update.")).toBeTruthy();
    expect(screen.queryByText(/csrf|password/i)).toBeNull();
  });

  it("uses graceful values for missing optional fields", async () => {
    apiMocks.getCurrentUser.mockReset();
    apiMocks.getCurrentUser.mockResolvedValueOnce({
      ...currentUserResponseFor(syntheticUserA),
      user: {
        ...syntheticUserA,
        department: null,
        student_or_staff_id: null,
      },
      roles: [],
    });

    render(
      <AuthProvider>
        <ProfilePage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Your profile" })).toBeTruthy();
    });
    expect(screen.getAllByText("Not provided").length).toBe(2);
    expect(screen.getByText("No roles assigned")).toBeTruthy();
  });
});
