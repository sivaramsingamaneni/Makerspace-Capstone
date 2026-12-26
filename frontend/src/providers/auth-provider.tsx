"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {
  AuthRequestOptions,
} from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import {
  createLoginOrchestrator,
  LoginOrchestrationError,
  LogoutOrchestrationError,
  RecoveryOrchestrationError,
  RestorationOrchestrationError,
} from "@/lib/auth/auth-orchestration";
import {
  AuthFailureError,
  classifyAuthFailure,
  getLoginAdmission,
  getLogoutAdmission,
  getRecoveryAdmission,
  hasSufficientOriginalIdentity,
  hasPermissionForState,
  hasRoleForState,
  INITIAL_AUTH_STATE,
} from "@/lib/auth/auth-state";
import type {
  AuthRecoveryAction,
  AuthRecoverySource,
  AuthSession,
  AuthState,
} from "@/lib/auth/auth-state";
import type { LoginRequest } from "@/types/auth";
import {
  getPendingAuthenticationWorkflow,
  trackAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "./auth-workflow-handoff";
import {
  beginSignOutIntent,
  clearSignOutIntent,
  getSignOutIntent,
  recordSignOutOutcome,
} from "./auth-signout-intent";
import {
  createPendingSignOutIntent,
  removeInvalidPersistedSignOutIntent,
  removePersistedSignOutIntent,
  readPersistedSignOutIntent,
  updatePersistedSignOutIntent,
} from "./auth-signout-persistence";
import type { ReadMarkerResult } from "./auth-signout-persistence";
import {
  beginAuthRecoveryContext,
  clearAuthRecoveryContext,
  decideAuthRecoveryInitialization,
  getAuthRecoveryContext,
  updateAuthRecoveryContext,
} from "./auth-recovery-context";
import type {
  ContinueSignOutResult,
  LogoutOrchestrationResult,
  SignOutStatusResult,
} from "@/lib/auth/auth-orchestration";

type AuthContextValue = {
  state: AuthState;
  status: AuthState["status"];
  session: AuthSession | null;
  user: AuthSession["user"] | null;
  roles: string[];
  permissions: string[];
  isLoading: boolean;
  hasRole: (role: string) => boolean;
  hasPermission: (permission: string) => boolean;
  login: (
    credentials: LoginRequest,
    options?: AuthRequestOptions,
  ) => Promise<AuthSession>;
  logout: (
    options?: AuthRequestOptions,
  ) => Promise<LogoutOrchestrationResult>;
  recoverAuthentication: (
    options?: AuthRequestOptions,
  ) => Promise<AuthSession>;
  reconcileSignOut: (
    options?: AuthRequestOptions,
  ) => Promise<SignOutStatusResult>;
  continueSignOut: (
    options?: AuthRequestOptions,
  ) => Promise<ContinueSignOutResult | SignOutStatusResult>;
  retrySignOutRecovery: () => Promise<void>;
  cleanupConfirmedSignOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function errorFromUnknown(error: unknown): ApiError {
  if (error instanceof LoginOrchestrationError) return error.apiError;
  if (error instanceof LogoutOrchestrationError) return error.apiError;
  if (error instanceof RecoveryOrchestrationError) return error.apiError;
  if (error instanceof RestorationOrchestrationError) return error.apiError;
  if (error instanceof ApiError) return error;
  return new ApiError(
    "invalid-response",
    "Authentication could not be completed.",
  );
}

function recoveryFailureMessage(admission: string): string {
  if (admission === "sign-out-required") {
    return "Sign out must be resolved before session recovery.";
  }
  if (admission === "incompatible-state") {
    return "Session recovery is not available in the current authentication state.";
  }
  return "An authentication operation is already in progress.";
}

function recoveryAdmissionError(
  action: AuthRecoveryAction,
  admission: string,
): RecoveryOrchestrationError {
  return new RecoveryOrchestrationError(
    new ApiError("conflict", recoveryFailureMessage(admission)),
    {
      action,
      phase: "admission",
      classification:
        admission === "operation-in-progress"
          ? "operation-conflict"
          : "recoverable-failure",
      partialAuthentication: false,
      csrfReady: false,
      dispatchMayHaveStarted: false,
    },
  );
}

function signOutFailureClassification(
  error: RecoveryOrchestrationError,
):
  | "confirmed-invalid-session"
  | "confirmed-pre-mutation-rejection"
  | "uncertain-outcome"
  | "operation-conflict"
  | "cancelled" {
  switch (error.classification) {
    case "confirmed-invalid-session":
    case "confirmed-pre-mutation-rejection":
    case "uncertain-outcome":
    case "operation-conflict":
    case "cancelled":
      return error.classification;
    default:
      return "uncertain-outcome";
  }
}

function errorFromRecoveryContext(
  context: ReturnType<typeof getAuthRecoveryContext>,
): ApiError {
  return new ApiError(
    context?.errorKind ?? "unknown",
    "Authentication could not be confirmed.",
    context?.errorStatus === undefined
      ? {}
      : { status: context.errorStatus },
  );
}

function signOutHydrationError(result: ReadMarkerResult): ApiError {
  switch (result.kind) {
    case "invalid":
      return new ApiError(
        "invalid-response",
        "Sign-out recovery data could not be verified.",
      );
    case "storage-unavailable":
      return new ApiError(
        "network",
        "Sign-out recovery storage is unavailable.",
      );
    case "storage-failure":
      return new ApiError(
        "network",
        "Sign-out recovery storage could not be read.",
      );
    default:
      return new ApiError("unknown", "Sign-out recovery requires verification.");
  }
}

function commitSignOutRecoveryState(
  commitState: (state: AuthState) => void,
  intent: ReturnType<typeof getSignOutIntent>,
): void {
  commitState({
    status: "recoverable-error",
    session: null,
    error:
      intent?.error ??
      new ApiError("unknown", "Sign out could not be confirmed."),
    partialAuthentication: false,
    csrfReady: false,
    source: "logout",
    signOutRequested: true,
    expectedIdentity: intent?.expectedIdentity,
    reconciliationStatus: intent?.reconciliationStatus,
    recoveryClassification: intent?.recoveryClassification,
    dispatchMayHaveStarted: intent?.dispatchMayHaveStarted,
  });
}

export function AuthProvider({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const [state, setState] = useState<AuthState>(INITIAL_AUTH_STATE);
  const stateRef = useRef<AuthState>(INITIAL_AUTH_STATE);
  const mountedRef = useRef(false);
  const lifecycleGenerationRef = useRef(0);
  const operationGenerationRef = useRef(0);
  const [orchestrator] = useState(() => createLoginOrchestrator());

  function commitState(nextState: AuthState): void {
    stateRef.current = nextState;
    setState(nextState);
  }

  useEffect(() => {
    const lifecycleGeneration = ++lifecycleGenerationRef.current;
    mountedRef.current = true;
    orchestrator.activate();
    const previousWorkflow = getPendingAuthenticationWorkflow();

    const restoration = (async () => {
      await waitForAuthenticationWorkflow(previousWorkflow);

      if (
        !mountedRef.current ||
        lifecycleGeneration !== lifecycleGenerationRef.current
      ) {
        return;
      }

      const runtimeSignOutIntent = getSignOutIntent();
      const persistedSignOut = readPersistedSignOutIntent();
      const signOutIntent =
        runtimeSignOutIntent ??
        (persistedSignOut.kind === "present"
          ? (() => {
              const hydrated = beginSignOutIntent({
                userId: persistedSignOut.marker.userId,
              }, persistedSignOut.marker.intentId);
              recordSignOutOutcome(hydrated.id, {
                status: "unresolved",
                persistenceCreatedAt: persistedSignOut.marker.createdAt,
                persistedStatus: persistedSignOut.marker.status,
                persistenceStale: persistedSignOut.age.kind === "stale",
                error: new ApiError(
                  "unknown",
                  "Sign-out requires session verification.",
                ),
                dispatchMayHaveStarted: true,
              });
              return getSignOutIntent();
            })()
          : persistedSignOut.kind !== "absent"
            ? (() => {
                const hydrated = beginSignOutIntent();
                recordSignOutOutcome(hydrated.id, {
                  status: "unresolved",
                persistenceRequired: true,
                persistenceHydrationFailure: persistedSignOut.kind,
                ...(persistedSignOut.kind === "invalid"
                  ? { persistenceReceipt: persistedSignOut.receipt }
                  : {}),
                error: signOutHydrationError(persistedSignOut),
                  dispatchMayHaveStarted: false,
                });
                return getSignOutIntent();
              })()
            : undefined);

      if (
        runtimeSignOutIntent &&
        persistedSignOut.kind === "present" &&
        runtimeSignOutIntent.persistenceIntentId &&
        runtimeSignOutIntent.persistenceIntentId !==
          persistedSignOut.marker.intentId
      ) {
        recordSignOutOutcome(runtimeSignOutIntent.id, {
          persistenceSyncFailure: true,
          persistenceHydrationFailure: "ownership-conflict",
        });
      }
      if (signOutIntent?.status === "pending") {
        commitState({
          status: "logging-out",
          session: null,
          error: null,
        });
        return;
      }
      if (runtimeSignOutIntent?.status === "confirmed") {
        commitState({
          status: "unauthenticated",
          session: null,
          error: null,
          checked: true,
        });
        return;
      }
      if (signOutIntent?.status === "unresolved") {
        commitSignOutRecoveryState(commitState, signOutIntent);
        return;
      }

      if (persistedSignOut.kind !== "absent") {
        return;
      }

      const recoveryContext = getAuthRecoveryContext();
      if (
        decideAuthRecoveryInitialization(false, recoveryContext) ===
        "authentication-recovery"
      ) {
        commitState({
          status: "recoverable-error",
          session: null,
          error: errorFromRecoveryContext(recoveryContext),
          partialAuthentication: recoveryContext?.partialAuthentication ?? false,
          csrfReady: false,
          source: recoveryContext?.source ?? "login",
          signOutRequested: false,
          expectedIdentity: recoveryContext?.expectedIdentity,
          recoveryClassification: recoveryContext?.recoveryClassification,
        });
        return;
      }

      const restorationContext = beginAuthRecoveryContext("restoration");
      try {
        const result = await orchestrator.restoreSession();

        if (
          !mountedRef.current ||
          lifecycleGeneration !== lifecycleGenerationRef.current
        ) {
          result.invalidateCsrf();
          return;
        }

        clearAuthRecoveryContext(restorationContext.id);
        commitState({
          status: "authenticated",
          session: result.session,
          error: null,
        });
      } catch (error) {
        const normalizedError = errorFromUnknown(error);
        const restorationError =
          error instanceof RestorationOrchestrationError ? error : undefined;

        if (
          restorationError?.classification === "confirmed-unauthenticated"
        ) {
          clearAuthRecoveryContext(restorationContext.id);
        } else {
          updateAuthRecoveryContext(restorationContext.id, {
            status: "unresolved",
            partialAuthentication:
              restorationError?.partialAuthentication ?? false,
            errorKind: normalizedError.kind,
            errorStatus: normalizedError.status,
          });
        }

        if (
          !mountedRef.current ||
          lifecycleGeneration !== lifecycleGenerationRef.current
        ) {
          return;
        }

        if (
          restorationError?.classification === "confirmed-unauthenticated"
        ) {
          commitState({
            status: "unauthenticated",
            session: null,
            error: null,
            checked: true,
          });
          return;
        }

        commitState({
          status: "recoverable-error",
          session: null,
          error: normalizedError,
            partialAuthentication:
              restorationError?.partialAuthentication ?? false,
            csrfReady: restorationError?.csrfReady ?? false,
            source: "restoration",
            signOutRequested: false,
          });
      }
    })();

    trackAuthenticationWorkflow(restoration);

    return () => {
      mountedRef.current = false;
      lifecycleGenerationRef.current = lifecycleGeneration + 1;
      orchestrator.dispose();
    };
  }, [orchestrator]);

  const login = useCallback(
    (
      credentials: LoginRequest,
      options: AuthRequestOptions = {},
    ): Promise<AuthSession> => {
      const admission = getLoginAdmission(
        stateRef.current,
        orchestrator.isActive(),
        getSignOutIntent()?.status !== undefined,
      );

      if (admission !== "allowed") {
        const messages = {
          "operation-in-progress":
            "An authentication operation is already in progress.",
          "already-authenticated":
            "The current session is already authenticated.",
          "recovery-required":
            "Authentication recovery is required before another login attempt.",
        } as const;
        const error = new ApiError("conflict", messages[admission]);
        throw new AuthFailureError(error, {
          phase: "admission",
          classification: "admission",
          admission,
        });
      }

      const recoveryContext = beginAuthRecoveryContext("login", {
        email: credentials.email,
      });
      const loginWorkflow = (async () => {
        const operationGeneration = ++operationGenerationRef.current;
        commitState({
          status: "authenticating",
          session: null,
          error: null,
        });

        try {
          const result = await orchestrator.login(credentials, options);

          if (
            !mountedRef.current ||
            operationGeneration !== operationGenerationRef.current
          ) {
            result.invalidateCsrf();
            throw new ApiError("cancelled", "The request was cancelled.");
          }

          if (
            !updateAuthRecoveryContext(recoveryContext.id, {
              status: "unresolved",
              expectedIdentity: result.expectedIdentity,
            })
          ) {
            result.invalidateCsrf();
            throw new ApiError(
              "cancelled",
              "The authentication workflow is no longer current.",
            );
          }
          clearAuthRecoveryContext(recoveryContext.id);
          commitState({
            status: "authenticated",
            session: result.session,
            error: null,
          });
          return result.session;
        } catch (error) {
          const normalizedError = errorFromUnknown(error);
          const orchestrationError =
            error instanceof LoginOrchestrationError ? error : undefined;
          const phase = orchestrationError?.phase ?? "login";
          const classification = classifyAuthFailure(phase, normalizedError);

          if (
            classification === "confirmed-login-rejection" ||
            classification === "confirmed-missing-session"
          ) {
            clearAuthRecoveryContext(recoveryContext.id);
          } else {
            updateAuthRecoveryContext(recoveryContext.id, {
              status: "unresolved",
              expectedIdentity: orchestrationError?.expectedIdentity,
              partialAuthentication:
                orchestrationError?.partialAuthentication ?? false,
              errorKind: normalizedError.kind,
              errorStatus: normalizedError.status,
            });
          }

          if (
            mountedRef.current &&
            operationGeneration === operationGenerationRef.current
          ) {
            if (classification === "recovery-required") {
              commitState({
                status: "recoverable-error",
                session: null,
                error: normalizedError,
                partialAuthentication:
                  orchestrationError?.partialAuthentication ?? false,
                csrfReady: orchestrationError?.csrfReady ?? false,
                  source: "login",
                  signOutRequested: false,
                  expectedIdentity: orchestrationError?.expectedIdentity,
                  recoveryClassification: orchestrationError?.classification,
                });
            } else {
              commitState({
                status: "unauthenticated",
                session: null,
                error: normalizedError,
                checked: classification === "confirmed-missing-session",
              });
            }
          }

          throw new AuthFailureError(normalizedError, {
            phase,
            classification,
          });
        }
      })();

      trackAuthenticationWorkflow(loginWorkflow);
      return loginWorkflow;
    },
    [orchestrator],
  );

  const logout = useCallback(
    (options: AuthRequestOptions = {}): Promise<LogoutOrchestrationResult> => {
      const currentIntent = getSignOutIntent();
      const admission = getLogoutAdmission(
        stateRef.current,
        orchestrator.isActive(),
        currentIntent?.status,
      );

      if (admission !== "allowed") {
        throw new LogoutOrchestrationError(
          new ApiError(
            "conflict",
            admission === "sign-out-unresolved"
              ? "Sign out remains unresolved."
              : "Sign out is not available in the current authentication state.",
          ),
          {
            phase: "admission",
            classification: "operation-conflict",
            dispatchMayHaveStarted: false,
            csrfReady: false,
          },
        );
      }

      const expectedIdentity =
        stateRef.current.status === "authenticated"
          ? {
              userId: stateRef.current.session.user.id,
              email: stateRef.current.session.user.email.trim().toLowerCase(),
          }
          : undefined;
      const persistence = createPendingSignOutIntent(
        expectedIdentity?.userId ?? "",
      );
      if (persistence.kind !== "created") {
        throw new LogoutOrchestrationError(
          new ApiError(
            "conflict",
            "Sign out could not be started safely. Please try again.",
          ),
          {
            phase: "admission",
            classification: "operation-conflict",
            dispatchMayHaveStarted: false,
            csrfReady: false,
          },
        );
      }
      const intent = beginSignOutIntent(
        expectedIdentity,
        persistence.marker.intentId,
      );
      const operationGeneration = ++operationGenerationRef.current;
      commitState({
        status: "logging-out",
        session: null,
        error: null,
      });

      const logoutWorkflow = (async () => {
        const syncPersistence = (
          status: "unresolved" | "confirmed",
        ): void => {
          if (!intent.persistenceIntentId) return;
          const result = updatePersistedSignOutIntent(
            intent.persistenceIntentId,
            status,
          );
          if (result.kind !== "updated") {
            recordSignOutOutcome(intent.id, {
              persistenceSyncFailure: true,
            });
          }
        };

        try {
          const result = await orchestrator.logout(options);
          syncPersistence("confirmed");
          recordSignOutOutcome(intent.id, { status: "confirmed" });

          const isCurrentLifecycle =
            mountedRef.current &&
            operationGeneration === operationGenerationRef.current;
          if (isCurrentLifecycle) {
            commitState({
              status: "unauthenticated",
              session: null,
              error: null,
              checked: true,
            });
          }
          return result;
        } catch (error) {
          const normalizedError = errorFromUnknown(error);
          const logoutError =
            error instanceof LogoutOrchestrationError ? error : undefined;
          if (logoutError?.classification === "confirmed-invalid-session") {
            syncPersistence("confirmed");
            recordSignOutOutcome(intent.id, { status: "confirmed" });
            const isCurrentLifecycle =
              mountedRef.current &&
              operationGeneration === operationGenerationRef.current;
            if (isCurrentLifecycle) {
              commitState({
                status: "unauthenticated",
                session: null,
                error: null,
                checked: true,
              });
            }
            throw error;
          }

          syncPersistence("unresolved");
          recordSignOutOutcome(intent.id, {
            status: "unresolved",
            classification:
              logoutError?.classification ?? "uncertain-outcome",
            error: normalizedError,
            dispatchMayHaveStarted:
              logoutError?.dispatchMayHaveStarted ?? true,
          });

          if (
            mountedRef.current &&
            operationGeneration === operationGenerationRef.current
          ) {
            commitState({
              status: "recoverable-error",
              session: null,
              error: normalizedError,
              partialAuthentication: false,
              csrfReady: false,
              source: "logout",
              signOutRequested: true,
            });
          }
          throw error;
        }
      })();

      trackAuthenticationWorkflow(logoutWorkflow);
      return logoutWorkflow;
    },
    [orchestrator],
  );

  const recoverAuthentication = useCallback(
    (options: AuthRequestOptions = {}): Promise<AuthSession> => {
      const currentState = stateRef.current;
      const admission = getRecoveryAdmission(
        currentState,
        orchestrator.isActive(),
        getSignOutIntent()?.status,
        "authenticate",
      );

      if (admission !== "allowed" || currentState.status !== "recoverable-error") {
        throw recoveryAdmissionError("authenticate", admission);
      }

      const source: AuthRecoverySource = currentState.source;
      const expectedIdentity = currentState.expectedIdentity;
      const recoveryContext = getAuthRecoveryContext();
      const recoveryContextId =
        recoveryContext?.source === source ? recoveryContext.id : undefined;
      const lifecycleGeneration = lifecycleGenerationRef.current;
      const operationGeneration = ++operationGenerationRef.current;
      commitState({
        status: "recovering",
        session: null,
        error: currentState.error,
        recovery: {
          source,
          action: "authenticate",
          partialAuthentication: currentState.partialAuthentication,
          expectedIdentity,
        },
      });

      const workflow = (async () => {
        try {
          const result = await orchestrator.recoverAuthentication({
            ...options,
            expectedIdentity,
          });

          if (
            !mountedRef.current ||
            lifecycleGeneration !== lifecycleGenerationRef.current ||
            operationGeneration !== operationGenerationRef.current
          ) {
            result.invalidateCsrf();
            throw new ApiError("cancelled", "The request was cancelled.");
          }

          if (
            recoveryContextId !== undefined &&
            !clearAuthRecoveryContext(recoveryContextId)
          ) {
            result.invalidateCsrf();
            throw new ApiError(
              "cancelled",
              "The authentication recovery is no longer current.",
            );
          }
          commitState({
            status: "authenticated",
            session: result.session,
            error: null,
          });
          return result.session;
        } catch (error) {
          if (
            !mountedRef.current ||
            lifecycleGeneration !== lifecycleGenerationRef.current ||
            operationGeneration !== operationGenerationRef.current
          ) {
            throw error;
          }

          const normalizedError = errorFromUnknown(error);
          const recoveryError =
            error instanceof RecoveryOrchestrationError ? error : undefined;

          if (
            recoveryError?.classification === "confirmed-unauthenticated"
          ) {
            if (recoveryContextId !== undefined) {
              clearAuthRecoveryContext(recoveryContextId);
            }
            commitState({
              status: "unauthenticated",
              session: null,
              error: null,
              checked: true,
            });
          } else {
            if (recoveryContextId !== undefined) {
              updateAuthRecoveryContext(recoveryContextId, {
                status: "unresolved",
                expectedIdentity,
                partialAuthentication:
                  recoveryError?.partialAuthentication ?? false,
                errorKind: normalizedError.kind,
                errorStatus: normalizedError.status,
                recoveryClassification:
                  recoveryError?.classification === "identity-mismatch"
                    ? "identity-mismatch"
                    : undefined,
              });
            }
            commitState({
              status: "recoverable-error",
              session: null,
              error: normalizedError,
              partialAuthentication:
                recoveryError?.partialAuthentication ?? false,
              csrfReady: false,
              source,
              signOutRequested: false,
              expectedIdentity,
              recoveryClassification:
                recoveryError?.classification === "identity-mismatch"
                  ? "identity-mismatch"
                  : undefined,
            });
          }
          throw error;
        }
      })();

      trackAuthenticationWorkflow(workflow);
      return workflow;
    },
    [orchestrator],
  );

  const reconcileSignOut = useCallback(
    (options: AuthRequestOptions = {}): Promise<SignOutStatusResult> => {
      const currentState = stateRef.current;
      const intent = getSignOutIntent();
      const admission = getRecoveryAdmission(
        currentState,
        orchestrator.isActive(),
        intent?.status,
        "reconcile-signout",
      );

      if (admission !== "allowed" || !intent || intent.status !== "unresolved") {
        throw recoveryAdmissionError("reconcile-signout", admission);
      }

      const intentId = intent.id;
      const persistenceIntentId = intent.persistenceIntentId;
      const expectedIdentity = intent.expectedIdentity;
      const lifecycleGeneration = lifecycleGenerationRef.current;
      const operationGeneration = ++operationGenerationRef.current;
      commitState({
        status: "recovering",
        session: null,
        error: currentState.error,
        recovery: {
          source: "logout",
          action: "reconcile-signout",
          partialAuthentication: false,
          signOutIntentStatus: "unresolved",
          expectedIdentity,
        },
      });

      const workflow = (async () => {
        try {
          const result = await orchestrator.reconcileSignOut({
            ...options,
            expectedIdentity,
          });

          if (getSignOutIntent()?.id !== intentId) {
            throw new ApiError("cancelled", "The request was cancelled.");
          }

          if (result.status === "confirmed-invalid-session") {
            if (persistenceIntentId && intent.persistedStatus !== "confirmed") {
              const persistence = updatePersistedSignOutIntent(
                persistenceIntentId,
                "confirmed",
              );
              if (persistence.kind !== "updated") {
                recordSignOutOutcome(intentId, {
                  persistenceSyncFailure: true,
                });
              }
            }
            recordSignOutOutcome(intentId, {
              status: "confirmed",
              reconciliationStatus: undefined,
            });
            if (
              mountedRef.current &&
              lifecycleGeneration === lifecycleGenerationRef.current &&
              operationGeneration === operationGenerationRef.current
            ) {
              commitState({
                status: "unauthenticated",
                session: null,
                error: null,
                checked: true,
              });
            }
          } else if (
            mountedRef.current &&
            lifecycleGeneration === lifecycleGenerationRef.current &&
            operationGeneration === operationGenerationRef.current
          ) {
            if (persistenceIntentId) {
              const persistence = updatePersistedSignOutIntent(
                persistenceIntentId,
                "unresolved",
              );
              if (persistence.kind !== "updated") {
                recordSignOutOutcome(intentId, {
                  persistenceSyncFailure: true,
                });
              }
            }
            const activeSessionError = new ApiError(
              "conflict",
              result.status === "active-session-unverified"
                ? "An active session was detected, but the original account could not be verified."
                : "Sign out remains unresolved while the session is active.",
            );
            recordSignOutOutcome(intentId, {
              status: "unresolved",
              reconciliationStatus: result.status,
              recoveryClassification:
                result.status === "active-session-unverified"
                  ? "identity-unavailable"
                  : undefined,
              dispatchMayHaveStarted: false,
              error: activeSessionError,
            });
            commitState({
              status: "recoverable-error",
              session: null,
              error: activeSessionError,
              partialAuthentication: false,
              csrfReady: false,
              source: "logout",
              signOutRequested: true,
              expectedIdentity,
              reconciliationStatus: result.status,
              recoveryClassification:
                result.status === "active-session-unverified"
                  ? "identity-unavailable"
                  : undefined,
              dispatchMayHaveStarted: false,
            });
          }
          return result;
        } catch (error) {
          if (
            !mountedRef.current ||
            lifecycleGeneration !== lifecycleGenerationRef.current ||
            operationGeneration !== operationGenerationRef.current
          ) {
            throw error;
          }

          const normalizedError = errorFromUnknown(error);
          const recoveryError =
            error instanceof RecoveryOrchestrationError ? error : undefined;
          if (getSignOutIntent()?.id !== intentId) throw error;
          if (persistenceIntentId && intent.persistedStatus !== "confirmed") {
            const persistence = updatePersistedSignOutIntent(
              persistenceIntentId,
              "unresolved",
            );
            if (persistence.kind !== "updated") {
              recordSignOutOutcome(intentId, {
                persistenceSyncFailure: true,
              });
            }
          }
          recordSignOutOutcome(intentId, {
            status: "unresolved",
            error: normalizedError,
            classification: recoveryError
              ? signOutFailureClassification(recoveryError)
              : "uncertain-outcome",
            dispatchMayHaveStarted: false,
            reconciliationStatus: undefined,
            recoveryClassification:
              recoveryError?.classification === "identity-mismatch"
                ? "identity-mismatch"
                : recoveryError?.classification === "identity-unavailable"
                  ? "identity-unavailable"
                  : undefined,
          });
          commitState({
            status: "recoverable-error",
            session: null,
            error: normalizedError,
            partialAuthentication: false,
            csrfReady: false,
            source: "logout",
            signOutRequested: true,
            expectedIdentity,
            reconciliationStatus: undefined,
            recoveryClassification:
              recoveryError?.classification === "identity-mismatch"
                ? "identity-mismatch"
                : recoveryError?.classification === "identity-unavailable"
                  ? "identity-unavailable"
                  : undefined,
            dispatchMayHaveStarted:
              recoveryError?.dispatchMayHaveStarted ?? false,
          });
          throw error;
        }
      })();

      trackAuthenticationWorkflow(workflow);
      return workflow;
    },
    [orchestrator],
  );

  const continueSignOut = useCallback(
    (
      options: AuthRequestOptions = {},
    ): Promise<ContinueSignOutResult | SignOutStatusResult> => {
      const currentState = stateRef.current;
      const intent = getSignOutIntent();
      const admission = getRecoveryAdmission(
        currentState,
        orchestrator.isActive(),
        intent?.status,
        "continue-signout",
      );

      if (admission !== "allowed" || !intent || intent.status !== "unresolved") {
        throw recoveryAdmissionError("continue-signout", admission);
      }

      const intentId = intent.id;
      const persistenceIntentId = intent.persistenceIntentId;
      const expectedIdentity = intent.expectedIdentity;
      if (
        !hasSufficientOriginalIdentity(expectedIdentity) ||
        (intent.persistenceRequired && !persistenceIntentId)
      ) {
        throw recoveryAdmissionError("continue-signout", "incompatible-state");
      }
      recordSignOutOutcome(intentId, {
        status: "unresolved",
        reconciliationStatus: undefined,
        recoveryClassification: undefined,
      });
      const lifecycleGeneration = lifecycleGenerationRef.current;
      const operationGeneration = ++operationGenerationRef.current;
      commitState({
        status: "recovering",
        session: null,
        error: currentState.error,
        recovery: {
          source: "logout",
          action: "continue-signout",
          partialAuthentication: false,
          signOutIntentStatus: "unresolved",
          expectedIdentity,
        },
      });

      const workflow = (async () => {
        try {
          if (persistenceIntentId) {
            const persisted = readPersistedSignOutIntent();
            if (
              persisted.kind !== "present" ||
              persisted.marker.intentId !== persistenceIntentId
            ) {
              throw recoveryAdmissionError(
                "continue-signout",
                "incompatible-state",
              );
            }
          }
          const result = await orchestrator.continueSignOut({
            ...options,
            expectedIdentity,
          });

          if (getSignOutIntent()?.id !== intentId) {
            throw new ApiError("cancelled", "The request was cancelled.");
          }

          if (
            result.status === "confirmed-signout" ||
            result.status === "confirmed-invalid-session"
          ) {
            if (persistenceIntentId) {
              const persistence = updatePersistedSignOutIntent(
                persistenceIntentId,
                "confirmed",
              );
              if (persistence.kind !== "updated") {
                recordSignOutOutcome(intentId, {
                  persistenceSyncFailure: true,
                });
              }
            }
            recordSignOutOutcome(intentId, {
              status: "confirmed",
            });
            if (
              mountedRef.current &&
              lifecycleGeneration === lifecycleGenerationRef.current &&
              operationGeneration === operationGenerationRef.current
            ) {
              commitState({
                status: "unauthenticated",
                session: null,
                error: null,
                checked: true,
              });
            }
          }
          return result;
        } catch (error) {
          if (
            !mountedRef.current ||
            lifecycleGeneration !== lifecycleGenerationRef.current ||
            operationGeneration !== operationGenerationRef.current
          ) {
            throw error;
          }

          const normalizedError = errorFromUnknown(error);
          const recoveryError =
            error instanceof RecoveryOrchestrationError ? error : undefined;
          if (getSignOutIntent()?.id !== intentId) throw error;
          if (persistenceIntentId) {
            const persistence = updatePersistedSignOutIntent(
              persistenceIntentId,
              "unresolved",
            );
            if (persistence.kind !== "updated") {
              recordSignOutOutcome(intentId, {
                persistenceSyncFailure: true,
              });
            }
          }
          recordSignOutOutcome(intentId, {
            status: "unresolved",
            error: normalizedError,
            classification: recoveryError
              ? signOutFailureClassification(recoveryError)
              : "uncertain-outcome",
            dispatchMayHaveStarted:
              recoveryError?.dispatchMayHaveStarted ?? false,
            reconciliationStatus: undefined,
            recoveryClassification:
              recoveryError?.classification === "identity-mismatch"
                ? "identity-mismatch"
                : recoveryError?.classification === "identity-unavailable"
                  ? "identity-unavailable"
                  : undefined,
          });
          commitState({
            status: "recoverable-error",
            session: null,
            error: normalizedError,
            partialAuthentication: recoveryError?.partialAuthentication ?? false,
            csrfReady: recoveryError?.csrfReady ?? false,
            source: "logout",
            signOutRequested: true,
            expectedIdentity,
            reconciliationStatus: undefined,
            recoveryClassification:
              recoveryError?.classification === "identity-mismatch"
                ? "identity-mismatch"
                : recoveryError?.classification === "identity-unavailable"
                  ? "identity-unavailable"
                  : undefined,
            dispatchMayHaveStarted:
              recoveryError?.dispatchMayHaveStarted ?? false,
          });
          throw error;
        }
      })();

      trackAuthenticationWorkflow(workflow);
      return workflow;
    },
    [orchestrator],
  );

  const retrySignOutRecovery = useCallback(async (): Promise<void> => {
    const intent = getSignOutIntent();
    if (
      !intent ||
      intent.status !== "unresolved" ||
      stateRef.current.status !== "recoverable-error" ||
      stateRef.current.source !== "logout"
    ) {
      throw new ApiError(
        "conflict",
        "Sign-out recovery is not available in the current state.",
      );
    }

    const persisted = readPersistedSignOutIntent();
    if (persisted.kind === "present") {
      if (
        intent.persistenceIntentId &&
        intent.persistenceIntentId !== persisted.marker.intentId
      ) {
        recordSignOutOutcome(intent.id, {
          persistenceSyncFailure: true,
          persistenceHydrationFailure: "ownership-conflict",
          cleanupFailure: "ownership-mismatch",
        });
      } else {
        recordSignOutOutcome(intent.id, {
          persistenceIntentId: persisted.marker.intentId,
          persistenceCreatedAt: persisted.marker.createdAt,
          persistedStatus: persisted.marker.status,
          persistenceStale: persisted.age.kind === "stale",
          persistenceRequired: false,
          persistenceHydrationFailure: undefined,
          cleanupFailure: undefined,
          expectedIdentity:
            intent.expectedIdentity ?? { userId: persisted.marker.userId },
          error: new ApiError(
            "unknown",
            "Sign-out requires session verification.",
          ),
        });
      }
    } else {
      recordSignOutOutcome(intent.id, {
        persistenceRequired: true,
        persistenceHydrationFailure:
          persisted.kind === "invalid"
            ? "invalid"
            : persisted.kind === "storage-unavailable"
              ? "storage-unavailable"
              : persisted.kind === "storage-failure"
                ? "storage-failure"
                : "ownership-conflict",
        ...(persisted.kind === "invalid"
          ? { persistenceReceipt: persisted.receipt }
          : {}),
        error: signOutHydrationError(persisted),
      });
    }

    const refreshedIntent = getSignOutIntent();
    if (refreshedIntent) {
      commitSignOutRecoveryState(commitState, refreshedIntent);
    }
  }, []);

  const cleanupConfirmedSignOut = useCallback(async (): Promise<void> => {
    const intent = getSignOutIntent();
    if (!intent || intent.status !== "confirmed") {
      throw new ApiError(
        "conflict",
        "Confirmed sign-out cleanup is not available.",
      );
    }

    let result:
      | ReturnType<typeof removePersistedSignOutIntent>
      | ReturnType<typeof removeInvalidPersistedSignOutIntent>;
    if (intent.persistenceIntentId) {
      result = removePersistedSignOutIntent(intent.persistenceIntentId);
    } else if (intent.persistenceReceipt) {
      result = removeInvalidPersistedSignOutIntent(intent.persistenceReceipt);
    } else if (intent.persistenceRequired) {
      result = { kind: "storage-unavailable" };
    } else {
      result = { kind: "absent" };
    }

    if (result.kind === "removed" || result.kind === "absent") {
      clearSignOutIntent(intent.id);
      return;
    }

    const failure =
      result.kind === "ownership-mismatch"
        ? "ownership-mismatch"
        : result.kind === "invalid"
          ? "invalid"
          : result.kind === "storage-unavailable"
            ? "storage-unavailable"
            : "storage-failure";
    recordSignOutOutcome(intent.id, {
      cleanupFailure: failure,
    });
    throw new ApiError(
      "network",
      "Sign-out completed, but cleanup could not be finished. Please retry.",
    );
  }, []);

  const contextValue = useMemo<AuthContextValue>(() => {
    const session = state.status === "authenticated" ? state.session : null;

    return {
      state,
      status: state.status,
      session,
      user: session?.user ?? null,
      roles: session?.roles ?? [],
      permissions: session?.permissions ?? [],
      isLoading:
        state.status === "initializing" ||
        state.status === "authenticating" ||
        state.status === "logging-out" ||
        state.status === "recovering",
      hasRole: (role: string) => hasRoleForState(state, role),
      hasPermission: (permission: string) =>
        hasPermissionForState(state, permission),
      login,
      logout,
      recoverAuthentication,
      reconcileSignOut,
      continueSignOut,
      retrySignOutRecovery,
      cleanupConfirmedSignOut,
    };
  }, [
    continueSignOut,
    retrySignOutRecovery,
    cleanupConfirmedSignOut,
    login,
    logout,
    recoverAuthentication,
    reconcileSignOut,
    state,
  ]);

  return (
    <AuthContext.Provider value={contextValue}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider");
  }

  return context;
}
