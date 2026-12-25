import type { AuthRequestOptions } from "../api/auth";
import {
  getCurrentUser,
  login as loginRequest,
  logout as logoutRequest,
  refreshCsrf,
} from "../api/auth";
import {
  apiCancellationError,
  apiInvalidResponseError,
  ApiError,
} from "../api/errors";
import {
  AuthOperationConflictError,
  AuthOperationDisposedError,
  createAuthCoordinator,
} from "./auth-coordinator";
import type { AuthCoordinator, AuthOperation } from "./auth-coordinator";
import {
  clearCsrfTokenForOperation,
  commitCsrfToken,
  getCsrfToken,
  getCsrfTokenSnapshot,
  invalidateCsrfCommit,
  invalidateCsrfTokenIfUnchanged,
} from "./csrf-store";
import type { AuthFailurePhase, AuthSession } from "./auth-state";
import type {
  CsrfTokenResponse,
  LoginRequest,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";

type AuthApi = {
  login: (
    credentials: LoginRequest,
    options?: AuthRequestOptions,
  ) => Promise<LoginResponse>;
  getCurrentUser: (
    options?: AuthRequestOptions,
  ) => Promise<MeResponse>;
  refreshCsrf: (
    options?: AuthRequestOptions,
  ) => Promise<CsrfTokenResponse>;
  logout: (
    options?: AuthRequestOptions,
  ) => Promise<LogoutResponse>;
};

const defaultAuthApi: AuthApi = {
  login: loginRequest,
  getCurrentUser,
  refreshCsrf,
  logout: logoutRequest,
};

export type LoginFailurePhase = AuthFailurePhase;

export class LoginOrchestrationError extends Error {
  readonly apiError: ApiError;
  readonly phase: LoginFailurePhase;
  readonly partialAuthentication: boolean;
  readonly csrfReady: boolean;

  constructor(
    apiError: ApiError,
    options: {
      phase: LoginFailurePhase;
      partialAuthentication: boolean;
      csrfReady: boolean;
    },
  ) {
    super(apiError.message);
    this.name = "LoginOrchestrationError";
    this.apiError = apiError;
    this.phase = options.phase;
    this.partialAuthentication = options.partialAuthentication;
    this.csrfReady = options.csrfReady;
  }
}

export type RestorationFailureClassification =
  | "confirmed-unauthenticated"
  | "recoverable-failure"
  | "partial-authentication"
  | "operation-conflict"
  | "cancelled";

type RestorationFailurePhase = "admission" | "current-user" | "csrf";

export class RestorationOrchestrationError extends Error {
  readonly apiError: ApiError;
  readonly phase: "admission" | "current-user" | "csrf";
  readonly classification: RestorationFailureClassification;
  readonly partialAuthentication: boolean;
  readonly csrfReady: boolean;

  constructor(
    apiError: ApiError,
    options: {
      phase: RestorationFailurePhase;
      classification: RestorationFailureClassification;
      partialAuthentication: boolean;
      csrfReady: boolean;
    },
  ) {
    super(apiError.message);
    this.name = "RestorationOrchestrationError";
    this.apiError = apiError;
    this.phase = options.phase;
    this.classification = options.classification;
    this.partialAuthentication = options.partialAuthentication;
    this.csrfReady = options.csrfReady;
  }
}

export type LogoutFailureClassification =
  | "confirmed-invalid-session"
  | "confirmed-pre-mutation-rejection"
  | "uncertain-outcome"
  | "operation-conflict"
  | "cancelled";

export type LogoutFailurePhase = "admission" | "csrf" | "logout";

export class LogoutOrchestrationError extends Error {
  readonly apiError: ApiError;
  readonly phase: LogoutFailurePhase;
  readonly classification: LogoutFailureClassification;
  readonly dispatchMayHaveStarted: boolean;
  readonly csrfReady: boolean;

  constructor(
    apiError: ApiError,
    options: {
      phase: LogoutFailurePhase;
      classification: LogoutFailureClassification;
      dispatchMayHaveStarted: boolean;
      csrfReady: boolean;
    },
  ) {
    super(apiError.message);
    this.name = "LogoutOrchestrationError";
    this.apiError = apiError;
    this.phase = options.phase;
    this.classification = options.classification;
    this.dispatchMayHaveStarted = options.dispatchMayHaveStarted;
    this.csrfReady = options.csrfReady;
  }
}

export type LoginOrchestrationResult = {
  operationId: number;
  session: AuthSession;
  invalidateCsrf: () => void;
};

export type LogoutOrchestrationResult = {
  operationId: number;
  classification: "confirmed-logout";
  response?: LogoutResponse;
};

export type LoginOrchestrator = {
  activate: () => void;
  isActive: () => boolean;
  login: (
    credentials: LoginRequest,
    options?: AuthRequestOptions,
  ) => Promise<LoginOrchestrationResult>;
  restoreSession: (
    options?: AuthRequestOptions,
  ) => Promise<LoginOrchestrationResult>;
  logout: (
    options?: AuthRequestOptions,
  ) => Promise<LogoutOrchestrationResult>;
  dispose: () => void;
};

function normalizeError(error: unknown): ApiError {
  return error instanceof ApiError ? error : apiInvalidResponseError();
}

function isUncertainLoginFailure(error: ApiError): boolean {
  return (
    error.kind === "network" ||
    error.kind === "timeout" ||
    error.kind === "server" ||
    (error.kind === "invalid-response" &&
      (error.status === undefined ||
        (error.status >= 200 && error.status < 300))) ||
    (error.status !== undefined && error.status >= 500)
  );
}

function isOriginRejection(error: ApiError): boolean {
  return (
    error.status === 403 &&
    error.message === "The request origin is not allowed."
  );
}

function isCsrfRejection(error: ApiError): boolean {
  return error.kind === "csrf" || error.kind === "csrf-missing";
}

function isConfirmedSuccessfulLogout(error: ApiError): boolean {
  return error.status === 200;
}

function logoutFailureClassification(
  error: ApiError,
  dispatchMayHaveStarted: boolean,
): LogoutFailureClassification {
  if (error.kind === "cancelled") return "cancelled";
  if (error.status === 401) return "confirmed-invalid-session";
  if (
    !dispatchMayHaveStarted &&
    (error.kind === "csrf-missing" ||
      isCsrfRejection(error) ||
      isOriginRejection(error))
  ) {
    return "confirmed-pre-mutation-rejection";
  }
  if (isCsrfRejection(error) || isOriginRejection(error)) {
    return "confirmed-pre-mutation-rejection";
  }
  return "uncertain-outcome";
}

function isIdentityConsistent(
  loginUser: LoginResponse["user"],
  currentUser: MeResponse["user"],
): boolean {
  return (
    loginUser.id === currentUser.id &&
    loginUser.email.trim().toLowerCase() ===
      currentUser.email.trim().toLowerCase()
  );
}

function sessionFromMe(response: MeResponse): AuthSession {
  return {
    user: response.user,
    roles: [...response.roles],
    permissions: [...response.permissions],
    idleExpiresAt: response.idle_expires_at,
    absoluteExpiresAt: response.absolute_expires_at,
    csrfReady: getCsrfToken() !== null,
  };
}

export function createLoginOrchestrator(
  api: AuthApi = defaultAuthApi,
  coordinator: AuthCoordinator = createAuthCoordinator(),
): LoginOrchestrator {
  function assertCurrent(
    operation: AuthOperation,
    tokenSnapshot: ReturnType<typeof getCsrfTokenSnapshot>,
  ): void {
    try {
      operation.assertCurrent();
    } catch {
      invalidateCsrfTokenIfUnchanged(operation, tokenSnapshot);
      throw apiCancellationError();
    }
  }

  async function login(
    credentials: LoginRequest,
    options: AuthRequestOptions = {},
  ): Promise<LoginOrchestrationResult> {
    let operation: AuthOperation;

    try {
      operation = coordinator.acquire("login", {
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof AuthOperationDisposedError) {
        throw new LoginOrchestrationError(apiCancellationError(), {
          phase: "login",
          partialAuthentication: false,
          csrfReady: false,
        });
      }

      if (error instanceof AuthOperationConflictError) {
        throw new LoginOrchestrationError(
          new ApiError(
            "conflict",
            "An authentication operation is already in progress.",
          ),
          {
            phase: "login",
            partialAuthentication: false,
            csrfReady: getCsrfToken() !== null,
          },
        );
      }

      throw error;
    }

    const tokenSnapshot = getCsrfTokenSnapshot();
    let loginResponse: LoginResponse | undefined;

    try {
      try {
        loginResponse = await api.login(credentials, {
          ...options,
          signal: operation.signal,
        });
      } catch (error) {
        if (operation.signal.aborted) {
          invalidateCsrfTokenIfUnchanged(
            operation,
            tokenSnapshot,
          );
          throw new LoginOrchestrationError(apiCancellationError(), {
            phase: "login",
            partialAuthentication: false,
            csrfReady: false,
          });
        }

        const apiError = normalizeError(error);
        if (isUncertainLoginFailure(apiError)) {
          clearCsrfTokenForOperation(operation);
        }

        throw new LoginOrchestrationError(apiError, {
          phase: "login",
          partialAuthentication: false,
          csrfReady: getCsrfToken() !== null,
        });
      }

      assertCurrent(operation, tokenSnapshot);

      let currentUser: MeResponse;

      try {
        currentUser = await api.getCurrentUser({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
      } catch (error) {
        const apiError = normalizeError(error);

        try {
          assertCurrent(operation, tokenSnapshot);
        } catch {
          throw new LoginOrchestrationError(apiCancellationError(), {
            phase: "current-user",
            partialAuthentication: true,
            csrfReady: false,
          });
        }

        clearCsrfTokenForOperation(operation);

        throw new LoginOrchestrationError(apiError, {
          phase: "current-user",
          partialAuthentication: true,
          csrfReady: getCsrfToken() !== null,
        });
      }

      assertCurrent(operation, tokenSnapshot);

      if (!isIdentityConsistent(loginResponse.user, currentUser.user)) {
        clearCsrfTokenForOperation(operation);
        throw new LoginOrchestrationError(apiInvalidResponseError(), {
          phase: "identity",
          partialAuthentication: true,
          csrfReady: false,
        });
      }

      let csrfCommit: ReturnType<typeof commitCsrfToken>;
      try {
        csrfCommit = commitCsrfToken(operation, loginResponse.csrf_token);
      } catch {
        invalidateCsrfTokenIfUnchanged(
          operation,
          tokenSnapshot,
        );
        throw new LoginOrchestrationError(apiCancellationError(), {
          phase: "identity",
          partialAuthentication: true,
          csrfReady: false,
        });
      }

      return {
        operationId: operation.id,
        session: sessionFromMe(currentUser),
        invalidateCsrf: () => invalidateCsrfCommit(csrfCommit),
      };
    } finally {
      operation.release();
    }
  }

  async function restoreSession(
    options: AuthRequestOptions = {},
  ): Promise<LoginOrchestrationResult> {
    let operation: AuthOperation;

    try {
      operation = coordinator.acquire("restoration", {
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof AuthOperationDisposedError) {
        throw new RestorationOrchestrationError(apiCancellationError(), {
          phase: "admission",
          classification: "cancelled",
          partialAuthentication: false,
          csrfReady: false,
        });
      }

      if (error instanceof AuthOperationConflictError) {
        throw new RestorationOrchestrationError(
          new ApiError(
            "conflict",
            "An authentication operation is already in progress.",
          ),
          {
            phase: "admission",
            classification: "operation-conflict",
            partialAuthentication: false,
            csrfReady: getCsrfToken() !== null,
          },
        );
      }

      throw error;
    }

    const tokenSnapshot = getCsrfTokenSnapshot();

    try {
      let currentUser: MeResponse;

      try {
        currentUser = await api.getCurrentUser({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        assertCurrent(operation, tokenSnapshot);
      } catch (error) {
        try {
          assertCurrent(operation, tokenSnapshot);
        } catch {
          throw new RestorationOrchestrationError(apiCancellationError(), {
            phase: "current-user",
            classification: "cancelled",
            partialAuthentication: false,
            csrfReady: false,
          });
        }

        const apiError = normalizeError(error);
        clearCsrfTokenForOperation(operation);
        throw new RestorationOrchestrationError(apiError, {
          phase: "current-user",
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "recoverable-failure",
          partialAuthentication: false,
          csrfReady: false,
        });
      }

      let csrfResponse: CsrfTokenResponse;
      try {
        csrfResponse = await api.refreshCsrf({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        assertCurrent(operation, tokenSnapshot);
      } catch (error) {
        try {
          assertCurrent(operation, tokenSnapshot);
        } catch {
          throw new RestorationOrchestrationError(apiCancellationError(), {
            phase: "csrf",
            classification: "cancelled",
            partialAuthentication: true,
            csrfReady: false,
          });
        }

        const apiError = normalizeError(error);
        clearCsrfTokenForOperation(operation);
        throw new RestorationOrchestrationError(apiError, {
          phase: "csrf",
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "partial-authentication",
          partialAuthentication: true,
          csrfReady: false,
        });
      }

      let csrfCommit: ReturnType<typeof commitCsrfToken>;
      try {
        csrfCommit = commitCsrfToken(operation, csrfResponse.csrf_token);
      } catch {
        invalidateCsrfTokenIfUnchanged(operation, tokenSnapshot);
        throw new RestorationOrchestrationError(apiCancellationError(), {
          phase: "csrf",
          classification: "cancelled",
          partialAuthentication: true,
          csrfReady: false,
        });
      }

      return {
        operationId: operation.id,
        session: sessionFromMe(currentUser),
        invalidateCsrf: () => invalidateCsrfCommit(csrfCommit),
      };
    } finally {
      operation.release();
    }
  }

  async function logout(
    options: AuthRequestOptions = {},
  ): Promise<LogoutOrchestrationResult> {
    let operation: AuthOperation;

    try {
      operation = coordinator.acquire("logout", {
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof AuthOperationDisposedError) {
        throw new LogoutOrchestrationError(apiCancellationError(), {
          phase: "admission",
          classification: "cancelled",
          dispatchMayHaveStarted: false,
          csrfReady: false,
        });
      }

      if (error instanceof AuthOperationConflictError) {
        throw new LogoutOrchestrationError(
          new ApiError(
            "conflict",
            "An authentication operation is already in progress.",
          ),
          {
            phase: "admission",
            classification: "operation-conflict",
            dispatchMayHaveStarted: false,
            csrfReady: false,
          },
        );
      }

      throw error;
    }

    const tokenSnapshot = getCsrfTokenSnapshot();
    let refreshAttempted = false;
    let dispatchMayHaveStarted = false;
    let confirmedPreMutationRejection = false;
    let logoutCsrfCommit: ReturnType<typeof commitCsrfToken> | undefined;

    const clearForTerminalOutcome = (): void => {
      if (!operation.isOwned() || operation.isReleased()) return;
      try {
        clearCsrfTokenForOperation(operation);
      } catch {
        if (logoutCsrfCommit) {
          invalidateCsrfCommit(logoutCsrfCommit);
        } else {
          invalidateCsrfTokenIfUnchanged(operation, tokenSnapshot);
        }
      }
    };

    const failure = (
      error: ApiError,
      phase: LogoutFailurePhase,
      started = dispatchMayHaveStarted,
      classificationOverride?: LogoutFailureClassification,
    ): LogoutOrchestrationError => {
      const classification =
        classificationOverride ?? logoutFailureClassification(error, started);
      clearForTerminalOutcome();
      return new LogoutOrchestrationError(error, {
        phase,
        classification,
        dispatchMayHaveStarted: started,
        csrfReady: false,
      });
    };

    const refreshForLogout = async (): Promise<void> => {
      refreshAttempted = true;
      let csrfResponse: CsrfTokenResponse;

      try {
        csrfResponse = await api.refreshCsrf({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
      } catch (error) {
        if (operation.signal.aborted) {
          throw failure(apiCancellationError(), "csrf", dispatchMayHaveStarted);
        }
        const apiError = normalizeError(error);
        throw failure(
          apiError,
          "csrf",
          dispatchMayHaveStarted,
          confirmedPreMutationRejection && apiError.status !== 401
            ? "confirmed-pre-mutation-rejection"
            : undefined,
        );
      }

      try {
        logoutCsrfCommit = commitCsrfToken(operation, csrfResponse.csrf_token);
      } catch {
        throw failure(apiCancellationError(), "csrf", dispatchMayHaveStarted);
      }
    };

    try {
      try {
        operation.assertCurrent();
      } catch {
        throw failure(apiCancellationError(), "admission", false);
      }

      if (getCsrfToken() === null) {
        await refreshForLogout();
      }

      let response: LogoutResponse | undefined;
      try {
        dispatchMayHaveStarted = true;
        response = await api.logout({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
      } catch (error) {
        if (operation.signal.aborted) {
          throw failure(
            apiCancellationError(),
            "logout",
            dispatchMayHaveStarted,
          );
        }

        const apiError = normalizeError(error);
        if (isConfirmedSuccessfulLogout(apiError)) {
          clearForTerminalOutcome();
          return {
            operationId: operation.id,
            classification: "confirmed-logout",
          };
        }

        if (isCsrfRejection(apiError) && !refreshAttempted) {
          confirmedPreMutationRejection = true;
          await refreshForLogout();

          try {
            dispatchMayHaveStarted = true;
            response = await api.logout({
              signal: operation.signal,
              timeoutMs: options.timeoutMs,
            });
          } catch (retryError) {
            if (operation.signal.aborted) {
              throw failure(
                apiCancellationError(),
                "logout",
                dispatchMayHaveStarted,
              );
            }

            const retryApiError = normalizeError(retryError);
            if (isConfirmedSuccessfulLogout(retryApiError)) {
              clearForTerminalOutcome();
              return {
                operationId: operation.id,
                classification: "confirmed-logout",
              };
            }
            throw failure(retryApiError, "logout", dispatchMayHaveStarted);
          }
        } else {
          throw failure(apiError, "logout", dispatchMayHaveStarted);
        }
      }

      operation.assertCurrent();
      clearForTerminalOutcome();
      return {
        operationId: operation.id,
        classification: "confirmed-logout",
        response,
      };
    } catch (error) {
      if (error instanceof LogoutOrchestrationError) throw error;
      if (operation.signal.aborted) {
        throw failure(apiCancellationError(), "logout", dispatchMayHaveStarted);
      }
      throw error;
    } finally {
      operation.release();
    }
  }

  return {
    activate: () => coordinator.activate(),
    isActive: () => coordinator.isActive(),
    login,
    restoreSession,
    logout,
    dispose: () => coordinator.dispose(),
  };
}
