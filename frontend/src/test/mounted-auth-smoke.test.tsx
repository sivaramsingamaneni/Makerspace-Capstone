// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { ApiError } from "@/lib/api/errors";
import {
  clearCsrfToken,
} from "@/lib/auth/csrf-store";
import {
  resetAuthRecoveryContextForTests,
} from "@/providers/auth-recovery-context";
import {
  resetSignOutIntentForTests,
} from "@/providers/auth-signout-intent";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { AuthProvider, useAuth } from "@/providers/auth-provider";
import {
  createAbortAwareDeferred,
  createDeferred,
} from "./deferred";
import { currentUserResponseFor, syntheticUserA } from "./mounted-auth-fixtures";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);

function ClickProbe() {
  const [clicked, setClicked] = useState(false);
  return (
    <button type="button" onClick={() => setClicked(true)}>
      {clicked ? "Clicked" : "Click me"}
    </button>
  );
}

function AuthStateProbe() {
  const { status } = useAuth();
  return <output data-testid="auth-status">{status}</output>;
}

beforeEach(() => {
  const unexpectedCall = () =>
    Promise.reject(new Error("Unexpected authentication API call."));
  apiMocks.login.mockImplementation(unexpectedCall);
  apiMocks.getCurrentUser.mockImplementation(unexpectedCall);
  apiMocks.refreshCsrf.mockImplementation(unexpectedCall);
  apiMocks.logout.mockImplementation(unexpectedCall);
});

afterEach(async () => {
  cleanup();
  await waitForAuthenticationWorkflow(getPendingAuthenticationWorkflow());
  clearCsrfToken();
  resetAuthRecoveryContextForTests();
  resetSignOutIntentForTests();
  vi.clearAllMocks();
});

describe("mounted React authentication infrastructure", () => {
  it("renders a component and updates it from a user click", async () => {
    const user = userEvent.setup();
    render(<ClickProbe />);

    await user.click(screen.getByRole("button", { name: "Click me" }));

    expect(screen.getByRole("button", { name: "Clicked" })).toBeTruthy();
  });

  it("supports keyboard activation through user-event", async () => {
    const user = userEvent.setup();
    render(<ClickProbe />);
    const button = screen.getByRole("button", { name: "Click me" });

    button.focus();
    await user.keyboard("{Enter}");

    expect(screen.getByRole("button", { name: "Clicked" })).toBeTruthy();
  });

  it("cleans the mounted tree before the next test", () => {
    render(<ClickProbe />);
    expect(screen.getByRole("button", { name: "Click me" })).toBeTruthy();

    cleanup();

    expect(screen.queryByRole("button")).toBeNull();
  });

  it("resolves a typed deferred operation deterministically", async () => {
    const deferred = createDeferred<string>();
    deferred.resolve("complete");

    await expect(deferred.promise).resolves.toBe("complete");
    expect(deferred.settled).toBe(true);
  });

  it("rejects an abort-aware deferred operation and cleans its listener", async () => {
    const controller = new AbortController();
    const deferred = createAbortAwareDeferred(controller.signal);

    controller.abort();

    await expect(deferred.promise).rejects.toMatchObject({
      kind: "cancelled",
    });
    expect(deferred.settled).toBe(true);
  });

  it("mounts the real AuthProvider for a confirmed-invalid restoration", async () => {
    apiMocks.getCurrentUser.mockRejectedValue(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status").textContent).toBe(
        "unauthenticated",
      );
    });

    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("keeps fixture identities independent between factory calls", () => {
    const first = currentUserResponseFor(syntheticUserA);
    const second = currentUserResponseFor(syntheticUserA);

    first.user.email = "changed@example.test";

    expect(second.user.email).toBe(syntheticUserA.email);
  });
});
