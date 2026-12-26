import type { AuthUser } from "@/types/auth";
import { ApiError } from "../api/errors";

export type AuthIdentityConstraint = {
  userId?: string;
  email?: string;
};

export function hasSufficientOriginalIdentity(
  identity: AuthIdentityConstraint | undefined,
): boolean {
  return Boolean(identity?.userId?.trim());
}

export type AuthRecoverySource = "restoration" | "login" | "logout";
export type AuthRecoveryAction =
  | "authenticate"
  | "reconcile-signout"
  | "continue-signout";

export type AuthStatus =
  | "initializing"
  | "unauthenticated"
  | "authenticating"
  | "logging-out"
  | "recovering"
  | "authenticated"
  | "recoverable-error";

export type AuthSession = {
  user: AuthUser;
  roles: string[];
  permissions: string[];
  idleExpiresAt: string;
  absoluteExpiresAt: string;
  csrfReady: boolean;
};

export type AuthState =
  | {
      status: "initializing";
      session: null;
      error: null;
    }
  | {
      status: "unauthenticated";
      session: null;
      error: ApiError | null;
      checked: boolean;
    }
  | {
      status: "authenticating";
      session: null;
      error: null;
    }
  | {
      status: "logging-out";
      session: null;
      error: null;
    }
  | {
      status: "authenticated";
      session: AuthSession;
      error: null;
    }
  | {
      status: "recoverable-error";
      session: null;
      error: ApiError;
      partialAuthentication: boolean;
      csrfReady: boolean;
      source: AuthRecoverySource;
      signOutRequested: boolean;
      expectedIdentity?: AuthIdentityConstraint;
      reconciliationStatus?: "active-session" | "active-session-unverified";
      recoveryClassification?: "identity-mismatch" | "identity-unavailable";
      dispatchMayHaveStarted?: boolean;
    }
  | {
      status: "recovering";
      session: null;
      error: ApiError | null;
      recovery: {
        source: AuthRecoverySource;
        action: AuthRecoveryAction;
        partialAuthentication: boolean;
        signOutIntentStatus?: "pending" | "confirmed" | "unresolved";
        expectedIdentity?: AuthIdentityConstraint;
      };
    };

export type AuthFailurePhase = "login" | "current-user" | "identity";

export type AuthFailureClassification =
  | "confirmed-login-rejection"
  | "confirmed-missing-session"
  | "recovery-required";

export type LoginAdmission =
  | "allowed"
  | "operation-in-progress"
  | "already-authenticated"
  | "recovery-required";

export type LogoutAdmission =
  | "allowed"
  | "operation-in-progress"
  | "not-authenticated"
  | "sign-out-unresolved";

export class AuthFailureError extends Error {
  readonly apiError: ApiError;
  readonly phase: AuthFailurePhase | "admission";
  readonly classification: AuthFailureClassification | "admission";
  readonly admission?: LoginAdmission;

  constructor(
    apiError: ApiError,
    options: {
      phase: AuthFailurePhase | "admission";
      classification: AuthFailureClassification | "admission";
      admission?: LoginAdmission;
    },
  ) {
    super(apiError.message);
    this.name = "AuthFailureError";
    this.apiError = apiError;
    this.phase = options.phase;
    this.classification = options.classification;
    this.admission = options.admission;
  }
}

export const INITIAL_AUTH_STATE: AuthState = {
  status: "initializing",
  session: null,
  error: null,
};

export function classifyAuthFailure(
  phase: AuthFailurePhase,
  error: Pick<ApiError, "kind" | "status">,
): AuthFailureClassification {
  if (phase === "current-user" && error.status === 401) {
    return "confirmed-missing-session";
  }

  if (
    phase === "login" &&
    (error.status === 401 ||
      error.status === 403 ||
      error.status === 422 ||
      error.status === 429)
  ) {
    return "confirmed-login-rejection";
  }

  return "recovery-required";
}

export function getLoginAdmission(
  state: AuthState,
  operationActive: boolean,
  signOutIntentActive = false,
): LoginAdmission {
  if (
    operationActive ||
    state.status === "initializing" ||
    state.status === "authenticating" ||
    state.status === "logging-out" ||
    state.status === "recovering"
  ) {
    return "operation-in-progress";
  }

  if (signOutIntentActive) return "recovery-required";

  if (state.status === "authenticated") {
    return "already-authenticated";
  }

  if (state.status === "recoverable-error") {
    return "recovery-required";
  }

  return "allowed";
}

export function getLogoutAdmission(
  state: AuthState,
  operationActive: boolean,
  signOutIntentStatus?: "pending" | "confirmed" | "unresolved",
): LogoutAdmission {
  if (
    operationActive ||
    state.status === "initializing" ||
    state.status === "authenticating" ||
    state.status === "logging-out" ||
    state.status === "recovering" ||
    signOutIntentStatus === "pending"
  ) {
    return "operation-in-progress";
  }

  if (signOutIntentStatus === "unresolved") return "sign-out-unresolved";
  if (state.status !== "authenticated") return "not-authenticated";
  return "allowed";
}

export type RecoveryAdmission =
  | "allowed"
  | "operation-in-progress"
  | "sign-out-required"
  | "incompatible-state";

export function getRecoveryAdmission(
  state: AuthState,
  operationActive: boolean,
  signOutIntentStatus: "pending" | "confirmed" | "unresolved" | undefined,
  action: AuthRecoveryAction,
): RecoveryAdmission {
  if (
    operationActive ||
    state.status === "initializing" ||
    state.status === "authenticating" ||
    state.status === "logging-out" ||
    state.status === "recovering"
  ) {
    return "operation-in-progress";
  }

  if (action === "authenticate") {
    if (signOutIntentStatus !== undefined) return "sign-out-required";
    if (
      state.status === "recoverable-error" &&
      (state.source === "restoration" || state.source === "login")
    ) {
      return "allowed";
    }
    return "incompatible-state";
  }

  if (
    signOutIntentStatus !== "unresolved" ||
    state.status !== "recoverable-error" ||
    state.source !== "logout" ||
    !state.signOutRequested
  ) {
    return "sign-out-required";
  }

  if (
    action === "continue-signout" &&
    (state.reconciliationStatus !== "active-session" ||
      !hasSufficientOriginalIdentity(state.expectedIdentity))
  ) {
    return "incompatible-state";
  }

  return "allowed";
}

export function hasRoleForState(state: AuthState, role: string): boolean {
  return (
    state.status === "authenticated" &&
    state.session.roles.includes(role)
  );
}

export function hasPermissionForState(
  state: AuthState,
  permission: string,
): boolean {
  return (
    state.status === "authenticated" &&
    state.session.permissions.includes(permission)
  );
}
