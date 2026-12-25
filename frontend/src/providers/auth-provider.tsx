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
  RestorationOrchestrationError,
} from "@/lib/auth/auth-orchestration";
import {
  AuthFailureError,
  classifyAuthFailure,
  getLoginAdmission,
  hasPermissionForState,
  hasRoleForState,
  INITIAL_AUTH_STATE,
} from "@/lib/auth/auth-state";
import type { AuthSession, AuthState } from "@/lib/auth/auth-state";
import type { LoginRequest } from "@/types/auth";
import {
  getPendingAuthenticationWorkflow,
  trackAuthenticationWorkflow,
  waitForAuthenticationWorkflow,
} from "./auth-workflow-handoff";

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
};

const AuthContext = createContext<AuthContextValue | null>(null);

function errorFromUnknown(error: unknown): ApiError {
  if (error instanceof LoginOrchestrationError) return error.apiError;
  if (error instanceof RestorationOrchestrationError) return error.apiError;
  if (error instanceof ApiError) return error;
  return new ApiError(
    "invalid-response",
    "Authentication could not be completed.",
  );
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

      try {
        const result = await orchestrator.restoreSession();

        if (
          !mountedRef.current ||
          lifecycleGeneration !== lifecycleGenerationRef.current
        ) {
          result.invalidateCsrf();
          return;
        }

        commitState({
          status: "authenticated",
          session: result.session,
          error: null,
        });
      } catch (error) {
        if (
          !mountedRef.current ||
          lifecycleGeneration !== lifecycleGenerationRef.current
        ) {
          return;
        }

        const normalizedError = errorFromUnknown(error);
        const restorationError =
          error instanceof RestorationOrchestrationError ? error : undefined;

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
        state.status === "initializing" || state.status === "authenticating",
      hasRole: (role: string) => hasRoleForState(state, role),
      hasPermission: (permission: string) =>
        hasPermissionForState(state, permission),
      login,
    };
  }, [login, state]);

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
