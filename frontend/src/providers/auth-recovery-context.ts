import type { ApiErrorKind } from "@/lib/api/errors";
import type {
  AuthIdentityConstraint,
  AuthRecoverySource,
} from "@/lib/auth/auth-state";

export type AuthRecoveryContextStatus = "pending" | "unresolved";

export type AuthRecoveryContext = {
  id: number;
  source: Extract<AuthRecoverySource, "restoration" | "login">;
  status: AuthRecoveryContextStatus;
  identityAvailability: "known" | "unavailable";
  expectedIdentity?: AuthIdentityConstraint;
  partialAuthentication: boolean;
  errorKind?: ApiErrorKind;
  errorStatus?: number;
  recoveryClassification?: "identity-mismatch";
};

export type AuthRecoveryInitializationDecision =
  | "sign-out"
  | "authentication-recovery"
  | "restore-session";

let nextContextId = 0;
let currentContext: AuthRecoveryContext | undefined;

function normalizeIdentity(
  expectedIdentity: AuthIdentityConstraint | undefined,
): AuthIdentityConstraint | undefined {
  if (!expectedIdentity) return undefined;
  return {
    ...(expectedIdentity.userId
      ? { userId: expectedIdentity.userId.trim() }
      : {}),
    ...(expectedIdentity.email
      ? { email: expectedIdentity.email.trim().toLowerCase() }
      : {}),
  };
}

export function beginAuthRecoveryContext(
  source: Extract<AuthRecoverySource, "restoration" | "login">,
  expectedIdentity?: AuthIdentityConstraint,
): AuthRecoveryContext {
  const normalizedIdentity = normalizeIdentity(expectedIdentity);
  const context: AuthRecoveryContext = {
    id: ++nextContextId,
    source,
    status: "pending",
    identityAvailability: normalizedIdentity ? "known" : "unavailable",
    expectedIdentity: normalizedIdentity,
    partialAuthentication: false,
  };
  currentContext = context;
  return context;
}

export function getAuthRecoveryContext(): AuthRecoveryContext | undefined {
  return currentContext;
}

export function updateAuthRecoveryContext(
  contextId: number,
  update: Partial<Omit<AuthRecoveryContext, "id">>,
): boolean {
  if (currentContext?.id !== contextId) return false;

  const nextIdentity = normalizeIdentity(update.expectedIdentity);
  if (nextIdentity) {
    const currentIdentity = currentContext.expectedIdentity;
    if (
      (currentIdentity?.userId &&
        nextIdentity.userId &&
        currentIdentity.userId !== nextIdentity.userId) ||
      (currentIdentity?.email &&
        nextIdentity.email &&
        currentIdentity.email !== nextIdentity.email)
    ) {
      return false;
    }
  }

  const mergedIdentity = currentContext.expectedIdentity
    ? {
        ...currentContext.expectedIdentity,
        ...nextIdentity,
      }
    : nextIdentity;

  currentContext = {
    ...currentContext,
    ...update,
    ...(mergedIdentity
      ? {
          expectedIdentity: mergedIdentity,
          identityAvailability: "known" as const,
        }
      : {
          expectedIdentity: currentContext.expectedIdentity,
          identityAvailability: currentContext.identityAvailability,
        }),
    id: contextId,
  };
  return true;
}

export function clearAuthRecoveryContext(contextId: number): boolean {
  if (currentContext?.id !== contextId) return false;
  currentContext = undefined;
  return true;
}

export function decideAuthRecoveryInitialization(
  signOutIntentActive: boolean,
  context: AuthRecoveryContext | undefined = currentContext,
): AuthRecoveryInitializationDecision {
  if (signOutIntentActive) return "sign-out";
  if (context?.status === "pending" || context?.status === "unresolved") {
    return "authentication-recovery";
  }
  return "restore-session";
}

export function resetAuthRecoveryContextForTests(): void {
  currentContext = undefined;
  nextContextId = 0;
}
