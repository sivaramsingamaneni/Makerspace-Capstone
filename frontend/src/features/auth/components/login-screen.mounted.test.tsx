// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api/errors";
import { clearCsrfToken } from "@/lib/auth/csrf-store";
import {
  resetAuthRecoveryContextForTests,
} from "@/providers/auth-recovery-context";
import {
  beginSignOutIntent,
  getSignOutIntent,
  recordSignOutOutcome,
  resetSignOutIntentForTests,
} from "@/providers/auth-signout-intent";
import {
  getPendingAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "@/providers/auth-workflow-handoff";
import { SIGN_OUT_STORAGE_KEY } from "@/providers/auth-signout-persistence";
import { AuthProvider } from "@/providers/auth-provider";
import { createAbortAwareDeferred } from "@/test/deferred";
import {
  currentUserResponseFor,
  csrfResponse,
  loginResponseFor,
  syntheticUserA,
  syntheticUserB,
} from "@/test/mounted-auth-fixtures";
import type { AuthRequestOptions } from "@/lib/api/auth";
import type { LoginResponse } from "@/types/auth";
import { LoginForm } from "./login-form";
import { LoginScreen } from "./login-screen";

const apiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  getCurrentUser: vi.fn(),
  refreshCsrf: vi.fn(),
  logout: vi.fn(),
}));

const navigationMocks = vi.hoisted(() => ({
  replace: vi.fn(),
}));

vi.mock("@/lib/api/auth", () => apiMocks);
vi.mock("next/navigation", () => ({
  useRouter: () => navigationMocks,
}));

function unexpectedCall(): Promise<never> {
  return Promise.reject(new Error("Unexpected authentication API call."));
}

function renderLoginScreen() {
  return render(
    <AuthProvider>
      <LoginScreen />
    </AuthProvider>,
  );
}

async function enterValidCredentials(
  user: ReturnType<typeof userEvent.setup>,
  email = syntheticUserA.email,
  password = "synthetic-password",
) {
  await user.type(screen.getByLabelText("Email address"), email);
  await user.type(screen.getByLabelText("Password"), password);
}

async function reachUnauthenticatedLogin(setInitialResponse = true) {
  if (setInitialResponse) {
    apiMocks.getCurrentUser.mockRejectedValueOnce(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
  }
  renderLoginScreen();
  await waitFor(() => {
    expect(screen.getByLabelText("Email address")).toBeTruthy();
  });
}

beforeEach(() => {
  apiMocks.login.mockImplementation(unexpectedCall);
  apiMocks.getCurrentUser.mockImplementation(unexpectedCall);
  apiMocks.refreshCsrf.mockImplementation(unexpectedCall);
  apiMocks.logout.mockImplementation(unexpectedCall);
  navigationMocks.replace.mockReset();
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

describe("mounted LoginScreen and LoginForm", () => {
  it("shows session checking and hides the form during pending restoration", async () => {
    let currentUser!: ReturnType<typeof createAbortAwareDeferred>;
    apiMocks.getCurrentUser.mockImplementation(({ signal }: AuthRequestOptions) => {
      currentUser = createAbortAwareDeferred(signal as AbortSignal);
      return currentUser.promise;
    });

    renderLoginScreen();

    expect(screen.getByText("Checking your session")).toBeTruthy();
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(apiMocks.login).not.toHaveBeenCalled();

  });

  it("shows the accessible login form after confirmed unauthenticated restoration", async () => {
    await reachUnauthenticatedLogin();

    expect(screen.getByLabelText("Email address")).toBeTruthy();
    expect(screen.getByLabelText("Password")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByLabelText("Password").getAttribute("type")).toBe(
      "password",
    );
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("redirects one time when restoration finds an authenticated session", async () => {
    apiMocks.getCurrentUser.mockResolvedValue(
      currentUserResponseFor(syntheticUserA),
    );
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());

    renderLoginScreen();

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(screen.getByText("Opening your workspace")).toBeTruthy();
    expect(apiMocks.login).not.toHaveBeenCalled();
  });

  it("validates missing credentials without calling the login API", async () => {
    const user = userEvent.setup();
    await reachUnauthenticatedLogin();

    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(screen.getAllByRole("alert")).toHaveLength(2);
    expect(screen.getByText("Enter your email address.")).toBeTruthy();
    expect(screen.getByText("Enter your password.")).toBeTruthy();
    expect(screen.getByLabelText("Email address").getAttribute("aria-invalid")).toBe(
      "true",
    );
    expect(screen.getByLabelText("Password").getAttribute("aria-invalid")).toBe(
      "true",
    );
    expect(apiMocks.login).not.toHaveBeenCalled();
  });

  it("toggles password visibility without submitting the form", async () => {
    const user = userEvent.setup();
    await reachUnauthenticatedLogin();
    await enterValidCredentials(user);

    const password = screen.getByLabelText("Password");
    expect(password.getAttribute("type")).toBe("password");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(password.getAttribute("type")).toBe("text");
    expect(apiMocks.login).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password.getAttribute("type")).toBe("password");
    expect(apiMocks.login).not.toHaveBeenCalled();
  });

  it("clears the password after a completed LoginForm submission", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(async () => undefined);

    render(<LoginForm onSubmit={onSubmit} />);
    await enterValidCredentials(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
    expect(
      (screen.getByLabelText("Password") as HTMLInputElement).value,
    ).toBe("");
  });

  it("submits normalized credentials and navigates after authoritative verification", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      )
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.login.mockResolvedValue(loginResponseFor(syntheticUserA));
    await reachUnauthenticatedLogin(false);

    await enterValidCredentials(
      user,
      `  ${syntheticUserA.email}  `,
      "synthetic-password",
    );
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(apiMocks.login).toHaveBeenCalledWith(
      {
        email: syntheticUserA.email,
        password: "synthetic-password",
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(
      apiMocks.login.mock.invocationCallOrder[0],
    ).toBeLessThan(apiMocks.getCurrentUser.mock.invocationCallOrder[1]);
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(navigationMocks.replace).toHaveBeenCalledTimes(1);
  });

  it("shows sanitized invalid-credentials feedback and keeps the form usable", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockRejectedValue(
      new ApiError("unauthorized", "Backend secret", { status: 401 }),
    );
    await reachUnauthenticatedLogin();
    await enterValidCredentials(user);

    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByText("Invalid email or password.")).toBeTruthy();
    });
    expect(
      (screen.getByLabelText("Email address") as HTMLInputElement).value,
    ).toBe(syntheticUserA.email);
    expect(
      (screen.getByLabelText("Password") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (screen.getByRole("button", { name: "Sign in" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
    expect(screen.getByText("Invalid email or password.").textContent).not.toContain(
      "Backend secret",
    );
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("shows sanitized rate-limit feedback without retrying", async () => {
    const user = userEvent.setup();
    apiMocks.login.mockRejectedValue(
      new ApiError("rate-limited", "Backend detail", {
        status: 429,
        retryAfterSeconds: 30,
      }),
    );
    await reachUnauthenticatedLogin();
    await enterValidCredentials(user);

    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(
        screen.getByText(
          "Too many login attempts. Please try again in about 30 seconds.",
        ),
      ).toBeTruthy();
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
  });

  it("prevents duplicate submissions while login is pending", async () => {
    const user = userEvent.setup();
    let loginRequest!: ReturnType<typeof createAbortAwareDeferred<LoginResponse>>;
    apiMocks.login.mockImplementation(
      (_credentials: unknown, { signal }: AuthRequestOptions) => {
      loginRequest = createAbortAwareDeferred<LoginResponse>(
        signal as AbortSignal,
      );
      return loginRequest.promise;
      },
    );
    await reachUnauthenticatedLogin();
    apiMocks.getCurrentUser.mockResolvedValueOnce(
      currentUserResponseFor(syntheticUserA),
    );
    await enterValidCredentials(user);

    const submit = screen.getByRole("button", { name: "Sign in" });
    await user.click(submit);
    await waitFor(() => {
      expect(
        (screen.getByRole("button", { name: "Signing in…" }) as HTMLButtonElement)
          .disabled,
      ).toBe(true);
    });
    await user.keyboard("{Enter}");

    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(
      (screen.getByLabelText("Email address") as HTMLInputElement).disabled,
    ).toBe(true);
    expect(
      (screen.getByLabelText("Password") as HTMLInputElement).disabled,
    ).toBe(true);

    loginRequest.resolve(loginResponseFor(syntheticUserA));
    apiMocks.getCurrentUser.mockResolvedValue(currentUserResponseFor(syntheticUserA));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
  });

  it("shows restoration recovery and completes only after explicit recovery", async () => {
    let recoveryUser!: ReturnType<
      typeof createAbortAwareDeferred<
        ReturnType<typeof currentUserResponseFor>
      >
    >;
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Network unavailable."))
      .mockImplementationOnce(({ signal }: AuthRequestOptions) => {
        recoveryUser = createAbortAwareDeferred<
          ReturnType<typeof currentUserResponseFor>
        >(signal as AbortSignal);
        return recoveryUser.promise;
      });
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    const user = userEvent.setup();

    renderLoginScreen();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session again" })).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(navigationMocks.replace).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Check session again" }));
    await waitFor(() => {
      expect(screen.getByText("Recovering your session")).toBeTruthy();
    });
    recoveryUser.resolve(currentUserResponseFor(syntheticUserA));

    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
    expect(apiMocks.login).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("returns to the login form after recovery confirms an invalid session", async () => {
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Network unavailable."))
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      );
    const user = userEvent.setup();

    renderLoginScreen();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session again" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check session again" }));

    await waitFor(() => {
      expect(screen.getByLabelText("Email address")).toBeTruthy();
    });
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("keeps recovery available after a repeated recoverable failure", async () => {
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(new ApiError("network", "Initial failure."))
      .mockRejectedValueOnce(new ApiError("server", "Temporary failure."))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    const user = userEvent.setup();

    renderLoginScreen();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session again" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check session again" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session again" })).toBeTruthy();
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(2);

    await user.click(screen.getByRole("button", { name: "Check session again" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
    expect(apiMocks.getCurrentUser).toHaveBeenCalledTimes(3);
  });

  it("offers session verification instead of resubmitting uncertain login credentials", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      )
      .mockRejectedValueOnce(new ApiError("network", "Verification failed."))
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    apiMocks.login.mockResolvedValue(loginResponseFor(syntheticUserA));
    apiMocks.refreshCsrf.mockResolvedValue(csrfResponse());
    await reachUnauthenticatedLogin(false);
    await enterValidCredentials(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session status" })).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(apiMocks.login).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Check session status" }));
    await waitFor(() => {
      expect(navigationMocks.replace).toHaveBeenCalledWith("/");
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(apiMocks.logout).not.toHaveBeenCalled();
  });

  it("rejects uncertain login recovery when the current identity mismatches", async () => {
    const user = userEvent.setup();
    apiMocks.getCurrentUser
      .mockRejectedValueOnce(
        new ApiError("unauthorized", "Authentication is required.", {
          status: 401,
        }),
      )
      .mockResolvedValueOnce(currentUserResponseFor(syntheticUserB));
    apiMocks.login.mockResolvedValue(loginResponseFor(syntheticUserA));
    await reachUnauthenticatedLogin(false);
    await enterValidCredentials(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByText("Session identity changed")).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain(syntheticUserA.id);
    expect(document.body.textContent).not.toContain(syntheticUserB.id);
    expect(document.body.textContent).not.toContain(syntheticUserA.email);
  });

  it("recovers a transport-failed login without automatic credential resubmission", async () => {
    const user = userEvent.setup();
    apiMocks.login
      .mockRejectedValueOnce(new ApiError("network", "Transport failure."))
      .mockRejectedValueOnce(new ApiError("network", "Transport failure."));
    apiMocks.getCurrentUser.mockRejectedValueOnce(
      new ApiError("unauthorized", "Authentication is required.", {
        status: 401,
      }),
    );
    await reachUnauthenticatedLogin(false);
    await enterValidCredentials(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check session status" })).toBeTruthy();
    });
    expect(apiMocks.login).toHaveBeenCalledTimes(1);
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("Email address")).toBeNull();
  });

  it("renders unresolved sign-out recovery instead of a resubmittable login form", async () => {
    beginSignOutIntent({ userId: syntheticUserA.id, email: syntheticUserA.email });
    recordSignOutOutcome(getSignOutIntent()!.id, {
      status: "unresolved",
      error: new ApiError("network", "Private transport detail."),
    });
    renderLoginScreen();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();
    expect(screen.getByText("Sign out could not be confirmed")).toBeTruthy();
    expect(screen.queryByText("Private transport detail")).toBeNull();
  });

  it("shows Continue sign out only after matching read-only reconciliation", async () => {
    const user = userEvent.setup();
    beginSignOutIntent({ userId: syntheticUserA.id });
    recordSignOutOutcome(getSignOutIntent()!.id, {
      status: "unresolved",
      error: new ApiError("network", "Unresolved sign out."),
    });
    apiMocks.getCurrentUser.mockResolvedValueOnce(currentUserResponseFor(syntheticUserA));
    renderLoginScreen();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Continue sign out" })).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
  });

  it("returns to the login form when sign-out reconciliation confirms no session", async () => {
    const user = userEvent.setup();
    beginSignOutIntent({ userId: syntheticUserA.id });
    recordSignOutOutcome(getSignOutIntent()!.id, {
      status: "unresolved",
      error: new ApiError("network", "Unresolved sign out."),
    });
    apiMocks.getCurrentUser.mockRejectedValueOnce(
      new ApiError("unauthorized", "Session is gone.", { status: 401 }),
    );
    renderLoginScreen();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Check sign-out status" })).toBeTruthy();
    });
    await user.click(screen.getByRole("button", { name: "Check sign-out status" }));

    await waitFor(() => {
      expect(screen.getByLabelText("Email address")).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
  });

  it("retries terminal marker cleanup without repeating backend mutations", async () => {
    const intent = beginSignOutIntent(
      { userId: syntheticUserA.id },
      "intent-cleanup-000001",
    );
    recordSignOutOutcome(intent.id, { status: "confirmed" });
    const originalStorage = window.sessionStorage;
    originalStorage.setItem(
      SIGN_OUT_STORAGE_KEY,
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-cleanup-000001",
        status: "confirmed",
        createdAt: Date.now(),
        userId: syntheticUserA.id,
      }),
    );
    const storageGetter = vi
      .spyOn(window, "sessionStorage", "get")
      .mockReturnValue({
        getItem: (key: string) => originalStorage.getItem(key),
        setItem: (key: string, value: string) =>
          originalStorage.setItem(key, value),
        removeItem: () => {
          throw new Error("synthetic cleanup failure");
        },
      } as unknown as Storage);

    const user = userEvent.setup();
    renderLoginScreen();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Retry cleanup" })).toBeTruthy();
    });
    expect(screen.queryByLabelText("Email address")).toBeNull();

    storageGetter.mockRestore();
    await user.click(screen.getByRole("button", { name: "Retry cleanup" }));
    await waitFor(() => {
      expect(screen.getByLabelText("Email address")).toBeTruthy();
    });
    expect(apiMocks.logout).not.toHaveBeenCalled();
    expect(apiMocks.refreshCsrf).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(SIGN_OUT_STORAGE_KEY)).toBeNull();
  });
});
