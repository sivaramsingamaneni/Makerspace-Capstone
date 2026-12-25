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
import type {
  AuthFailurePhase,
  AuthIdentityConstraint,
  AuthSession,
} from "./auth-state";
import { hasSufficientOriginalIdentity } from "./auth-state";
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
  readonly expectedIdentity?: ExpectedAuthIdentity;
  readonly classification?: "identity-mismatch";

  constructor(
    apiError: ApiError,
    options: {
      phase: LoginFailurePhase;
      partialAuthentication: boolean;
      csrfReady: boolean;
      expectedIdentity?: ExpectedAuthIdentity;
      classification?: "identity-mismatch";
    },
  ) {
    super(apiError.message);
    this.name = "LoginOrchestrationError";
    this.apiError = apiError;
    this.phase = options.phase;
    this.partialAuthentication = options.partialAuthentication;
    this.csrfReady = options.csrfReady;
    this.expectedIdentity = options.expectedIdentity;
    this.classification = options.classification;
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

export type ExpectedAuthIdentity = AuthIdentityConstraint;

export type RecoveryAction =
  | "authenticate"
  | "reconcile-signout"
  | "continue-signout";

export type RecoveryFailureClassification =
  | "confirmed-unauthenticated"
  | "confirmed-invalid-session"
  | "active-session"
  | "active-session-unverified"
  | "recoverable-failure"
  | "identity-mismatch"
  | "identity-unavailable"
  | "partial-authentication"
  | "confirmed-pre-mutation-rejection"
  | "uncertain-outcome"
  | "operation-conflict"
  | "cancelled";

export type RecoveryFailurePhase =
  | "admission"
  | "current-user"
  | "identity"
  | "csrf"
  | "logout";

export class RecoveryOrchestrationError extends Error {
  readonly apiError: ApiError;
  readonly action: RecoveryAction;
  readonly phase: RecoveryFailurePhase;
  readonly classification: RecoveryFailureClassification;
  readonly partialAuthentication: boolean;
  readonly csrfReady: boolean;
  readonly dispatchMayHaveStarted: boolean;

  constructor(
    apiError: ApiError,
    options: {
      action: RecoveryAction;
      phase: RecoveryFailurePhase;
      classification: RecoveryFailureClassification;
      partialAuthentication: boolean;
      csrfReady: boolean;
      dispatchMayHaveStarted: boolean;
    },
  ) {
    super(apiError.message);
    this.name = "RecoveryOrchestrationError";
    this.apiError = apiError;
    this.action = options.action;
    this.phase = options.phase;
    this.classification = options.classification;
    this.partialAuthentication = options.partialAuthentication;
    this.csrfReady = options.csrfReady;
    this.dispatchMayHaveStarted = options.dispatchMayHaveStarted;
  }
}

export type LoginOrchestrationResult = {
  operationId: number;
  session: AuthSession;
  expectedIdentity: ExpectedAuthIdentity;
  invalidateCsrf: () => void;
};

export type LogoutOrchestrationResult = {
  operationId: number;
  classification: "confirmed-logout";
  response?: LogoutResponse;
};

export type RecoveryAuthenticatedResult = {
  action: "authenticate";
  operationId: number;
  session: AuthSession;
  invalidateCsrf: () => void;
};

export type SignOutStatusResult =
  | {
      action: "reconcile-signout";
      operationId: number;
      status: "confirmed-invalid-session";
    }
  | {
      action: "reconcile-signout";
      operationId: number;
      status: "active-session";
    }
  | {
      action: "reconcile-signout";
      operationId: number;
      status: "active-session-unverified";
    };

export type ContinueSignOutResult = {
  action: "continue-signout";
  operationId: number;
  status: "confirmed-signout" | "confirmed-invalid-session";
  response?: LogoutResponse;
};

export type RecoveryRequestOptions = AuthRequestOptions & {
  expectedIdentity?: ExpectedAuthIdentity;
};

export type RecoveryOrchestrator = {
  recoverAuthentication: (
    options?: RecoveryRequestOptions,
  ) => Promise<RecoveryAuthenticatedResult>;
  reconcileSignOut: (
    options?: RecoveryRequestOptions,
  ) => Promise<SignOutStatusResult>;
  continueSignOut: (
    options?: RecoveryRequestOptions,
  ) => Promise<ContinueSignOutResult | SignOutStatusResult>;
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
  recoverAuthentication: RecoveryOrchestrator["recoverAuthentication"];
  reconcileSignOut: RecoveryOrchestrator["reconcileSignOut"];
  continueSignOut: RecoveryOrchestrator["continueSignOut"];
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

function expectedIdentityFromLoginRequest(
  credentials: LoginRequest,
): ExpectedAuthIdentity {
  return { email: credentials.email.trim().toLowerCase() };
}

function expectedIdentityFromLoginResponse(
  response: LoginResponse,
): ExpectedAuthIdentity {
  return {
    userId: response.user.id,
    email: response.user.email.trim().toLowerCase(),
  };
}

function identityMatches(
  expected: ExpectedAuthIdentity | undefined,
  actual: MeResponse["user"],
): boolean {
  if (!expected) return true;
  if (expected.userId !== undefined && expected.userId !== actual.id) {
    return false;
  }
  if (
    expected.email !== undefined &&
    expected.email !== actual.email.trim().toLowerCase()
  ) {
    return false;
  }
  return true;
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
    let expectedIdentity = expectedIdentityFromLoginRequest(credentials);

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
          expectedIdentity,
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
            expectedIdentity,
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
        expectedIdentity = expectedIdentityFromLoginResponse(loginResponse);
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
            expectedIdentity,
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
          expectedIdentity,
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
            expectedIdentity,
          });
        }

        clearCsrfTokenForOperation(operation);

        throw new LoginOrchestrationError(apiError, {
          phase: "current-user",
          partialAuthentication: true,
          csrfReady: getCsrfToken() !== null,
          expectedIdentity,
        });
      }

      assertCurrent(operation, tokenSnapshot);

      if (!isIdentityConsistent(loginResponse.user, currentUser.user)) {
        clearCsrfTokenForOperation(operation);
        throw new LoginOrchestrationError(apiInvalidResponseError(), {
          phase: "identity",
          partialAuthentication: true,
          csrfReady: false,
          expectedIdentity,
          classification: "identity-mismatch",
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
          expectedIdentity,
        });
      }

      return {
        operationId: operation.id,
        session: sessionFromMe(currentUser),
        expectedIdentity,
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
        expectedIdentity: {
          userId: currentUser.user.id,
          email: currentUser.user.email.trim().toLowerCase(),
        },
        invalidateCsrf: () => invalidateCsrfCommit(csrfCommit),
      };
    } finally {
      operation.release();
    }
  }

  async function logout(
    options: AuthRequestOptions = {},
    providedOperation?: AuthOperation,
  ): Promise<LogoutOrchestrationResult> {
    let operation: AuthOperation = providedOperation as AuthOperation;

    if (!providedOperation) {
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
      if (!providedOperation) operation.release();
    }
  }

  function acquireRecovery(
    action: RecoveryAction,
    options: RecoveryRequestOptions,
  ): AuthOperation {
    try {
      return coordinator.acquire("recovery", {
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof AuthOperationDisposedError) {
        throw new RecoveryOrchestrationError(apiCancellationError(), {
          action,
          phase: "admission",
          classification: "cancelled",
          partialAuthentication: false,
          csrfReady: false,
          dispatchMayHaveStarted: false,
        });
      }
      if (error instanceof AuthOperationConflictError) {
        throw new RecoveryOrchestrationError(
          new ApiError(
            "conflict",
            "An authentication operation is already in progress.",
          ),
          {
            action,
            phase: "admission",
            classification: "operation-conflict",
            partialAuthentication: false,
            csrfReady: getCsrfToken() !== null,
            dispatchMayHaveStarted: false,
          },
        );
      }
      throw error;
    }
  }

  function recoveryError(
    operation: AuthOperation,
    snapshot: ReturnType<typeof getCsrfTokenSnapshot>,
    options: {
      action: RecoveryAction;
      phase: RecoveryFailurePhase;
      error: ApiError;
      classification: RecoveryFailureClassification;
      partialAuthentication: boolean;
      dispatchMayHaveStarted: boolean;
      clearToken?: boolean;
    },
  ): RecoveryOrchestrationError {
    if (options.clearToken !== false && operation.isOwned() && !operation.isReleased()) {
      try {
        clearCsrfTokenForOperation(operation);
      } catch {
        invalidateCsrfTokenIfUnchanged(operation, snapshot);
      }
    }
    return new RecoveryOrchestrationError(options.error, {
      action: options.action,
      phase: options.phase,
      classification: options.classification,
      partialAuthentication: options.partialAuthentication,
      csrfReady: false,
      dispatchMayHaveStarted: options.dispatchMayHaveStarted,
    });
  }

  function recoveryCancellation(
    operation: AuthOperation,
    snapshot: ReturnType<typeof getCsrfTokenSnapshot>,
    action: RecoveryAction,
    phase: RecoveryFailurePhase,
    partialAuthentication: boolean,
    dispatchMayHaveStarted: boolean,
  ): RecoveryOrchestrationError {
    return recoveryError(operation, snapshot, {
      action,
      phase,
      error: apiCancellationError(),
      classification: "cancelled",
      partialAuthentication,
      dispatchMayHaveStarted,
    });
  }

  async function recoverAuthentication(
    options: RecoveryRequestOptions = {},
  ): Promise<RecoveryAuthenticatedResult> {
    const action: RecoveryAction = "authenticate";
    const operation = acquireRecovery(action, options);
    const snapshot = getCsrfTokenSnapshot();

    try {
      let currentUser: MeResponse;
      try {
        currentUser = await api.getCurrentUser({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
      } catch (error) {
        if (operation.signal.aborted) {
          throw recoveryCancellation(
            operation,
            snapshot,
            action,
            "current-user",
            false,
            false,
          );
        }
        const apiError = normalizeError(error);
        throw recoveryError(operation, snapshot, {
          action,
          phase: "current-user",
          error: apiError,
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "recoverable-failure",
          partialAuthentication: false,
          dispatchMayHaveStarted: false,
        });
      }

      if (!identityMatches(options.expectedIdentity, currentUser.user)) {
        throw recoveryError(operation, snapshot, {
          action,
          phase: "identity",
          error: apiInvalidResponseError(),
          classification: "identity-mismatch",
          partialAuthentication: true,
          dispatchMayHaveStarted: false,
        });
      }

      let csrfResponse: CsrfTokenResponse;
      try {
        csrfResponse = await api.refreshCsrf({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
      } catch (error) {
        if (operation.signal.aborted) {
          throw recoveryCancellation(
            operation,
            snapshot,
            action,
            "csrf",
            true,
            false,
          );
        }
        const apiError = normalizeError(error);
        throw recoveryError(operation, snapshot, {
          action,
          phase: "csrf",
          error: apiError,
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "partial-authentication",
          partialAuthentication: true,
          dispatchMayHaveStarted: false,
        });
      }

      let csrfCommit: ReturnType<typeof commitCsrfToken>;
      try {
        csrfCommit = commitCsrfToken(operation, csrfResponse.csrf_token);
      } catch {
        throw recoveryCancellation(
          operation,
          snapshot,
          action,
          "csrf",
          true,
          false,
        );
      }

      return {
        action,
        operationId: operation.id,
        session: sessionFromMe(currentUser),
        invalidateCsrf: () => invalidateCsrfCommit(csrfCommit),
      };
    } finally {
      operation.release();
    }
  }

  async function reconcileSignOut(
    options: RecoveryRequestOptions = {},
  ): Promise<SignOutStatusResult> {
    const action: RecoveryAction = "reconcile-signout";
    const operation = acquireRecovery(action, options);
    const snapshot = getCsrfTokenSnapshot();

    try {
      try {
        const currentUser = await api.getCurrentUser({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
        if (!identityMatches(options.expectedIdentity, currentUser.user)) {
          throw recoveryError(operation, snapshot, {
            action,
            phase: "identity",
            error: apiInvalidResponseError(),
            classification: "identity-mismatch",
            partialAuthentication: false,
            dispatchMayHaveStarted: false,
            clearToken: false,
          });
        }
        return {
          action,
          operationId: operation.id,
          status: hasSufficientOriginalIdentity(options.expectedIdentity)
            ? "active-session"
            : "active-session-unverified",
        };
      } catch (error) {
        if (error instanceof RecoveryOrchestrationError) throw error;
        if (operation.signal.aborted) {
          throw recoveryCancellation(
            operation,
            snapshot,
            action,
            "current-user",
            false,
            false,
          );
        }
        const apiError = normalizeError(error);
        if (apiError.status === 401) {
          return {
            action,
            operationId: operation.id,
            status: "confirmed-invalid-session",
          };
        }
        throw recoveryError(operation, snapshot, {
          action,
          phase: "current-user",
          error: apiError,
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "recoverable-failure",
          partialAuthentication: false,
          dispatchMayHaveStarted: false,
          clearToken: false,
        });
      }
    } finally {
      operation.release();
    }
  }

  async function continueSignOut(
    options: RecoveryRequestOptions = {},
  ): Promise<ContinueSignOutResult | SignOutStatusResult> {
    const action: RecoveryAction = "continue-signout";
    const operation = acquireRecovery(action, options);
    const snapshot = getCsrfTokenSnapshot();

    try {
      if (!hasSufficientOriginalIdentity(options.expectedIdentity)) {
        throw recoveryError(operation, snapshot, {
          action,
          phase: "admission",
          error: new ApiError(
            "conflict",
            "The original sign-out account could not be verified.",
          ),
          classification: "identity-unavailable",
          partialAuthentication: false,
          dispatchMayHaveStarted: false,
          clearToken: false,
        });
      }

      let currentUser: MeResponse;
      try {
        currentUser = await api.getCurrentUser({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
      } catch (error) {
        if (operation.signal.aborted) {
          throw recoveryCancellation(
            operation,
            snapshot,
            action,
            "current-user",
            false,
            false,
          );
        }
        const apiError = normalizeError(error);
        if (apiError.status === 401) {
          return {
            action,
            operationId: operation.id,
            status: "confirmed-invalid-session",
          };
        }
        throw recoveryError(operation, snapshot, {
          action,
          phase: "current-user",
          error: apiError,
          classification: "recoverable-failure",
          partialAuthentication: false,
          dispatchMayHaveStarted: false,
        });
      }

      if (!identityMatches(options.expectedIdentity, currentUser.user)) {
        throw recoveryError(operation, snapshot, {
          action,
          phase: "identity",
          error: apiInvalidResponseError(),
          classification: "identity-mismatch",
          partialAuthentication: true,
          dispatchMayHaveStarted: false,
        });
      }

      try {
        const csrfResponse = await api.refreshCsrf({
          signal: operation.signal,
          timeoutMs: options.timeoutMs,
        });
        operation.assertCurrent();
        commitCsrfToken(operation, csrfResponse.csrf_token);
      } catch (error) {
        if (operation.signal.aborted) {
          throw recoveryCancellation(
            operation,
            snapshot,
            action,
            "csrf",
            true,
            false,
          );
        }
        const apiError = normalizeError(error);
        throw recoveryError(operation, snapshot, {
          action,
          phase: "csrf",
          error: apiError,
          classification:
            apiError.status === 401
              ? "confirmed-unauthenticated"
              : "partial-authentication",
          partialAuthentication: true,
          dispatchMayHaveStarted: false,
        });
      }

      try {
        const result = await logout(options, operation);
        return {
          action,
          operationId: operation.id,
          status: "confirmed-signout",
          response: result.response,
        };
      } catch (error) {
        if (error instanceof LogoutOrchestrationError) {
          throw new RecoveryOrchestrationError(error.apiError, {
            action,
            phase: "logout",
            classification: error.classification,
            partialAuthentication: true,
            csrfReady: error.csrfReady,
            dispatchMayHaveStarted: error.dispatchMayHaveStarted,
          });
        }
        throw error;
      }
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
    recoverAuthentication,
    reconcileSignOut,
    continueSignOut,
    dispose: () => coordinator.dispose(),
  };
}
