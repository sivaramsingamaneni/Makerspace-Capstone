import type { ApiError } from "@/lib/api/errors";
import type {
  ExpectedAuthIdentity,
  LogoutFailureClassification,
} from "@/lib/auth/auth-orchestration";
import type { InvalidMarkerReceipt } from "./auth-signout-persistence";

export type SignOutIntentStatus = "pending" | "confirmed" | "unresolved";

export type SignOutIntent = {
  id: number;
  persistenceIntentId?: string;
  persistenceCreatedAt?: number;
  persistenceRequired?: boolean;
  persistedStatus?: SignOutIntentStatus;
  persistenceStale?: boolean;
  persistenceHydrationFailure?:
    | "invalid"
    | "storage-unavailable"
    | "storage-failure"
    | "ownership-conflict";
  persistenceReceipt?: InvalidMarkerReceipt;
  cleanupFailure?:
    | "storage-unavailable"
    | "storage-failure"
    | "ownership-mismatch"
    | "invalid";
  status: SignOutIntentStatus;
  classification?: LogoutFailureClassification;
  error?: ApiError;
  dispatchMayHaveStarted?: boolean;
  navigationRequested?: boolean;
  persistenceSyncFailure?: boolean;
  expectedIdentity?: ExpectedAuthIdentity;
  reconciliationStatus?: "active-session" | "active-session-unverified";
  recoveryClassification?: "identity-mismatch" | "identity-unavailable";
};

let nextIntentId = 0;
let currentIntent: SignOutIntent | undefined;

function normalizeIdentity(
  identity: ExpectedAuthIdentity | undefined,
): ExpectedAuthIdentity | undefined {
  if (!identity) return undefined;
  return {
    ...(identity.userId ? { userId: identity.userId.trim() } : {}),
    ...(identity.email
      ? { email: identity.email.trim().toLowerCase() }
      : {}),
  };
}

export function beginSignOutIntent(
  expectedIdentity?: ExpectedAuthIdentity,
  persistenceIntentId?: string,
): SignOutIntent {
  const normalizedIdentity = normalizeIdentity(expectedIdentity);
  const intent: SignOutIntent = {
    id: ++nextIntentId,
    status: "pending",
    expectedIdentity: normalizedIdentity,
    ...(persistenceIntentId ? { persistenceIntentId } : {}),
  };
  currentIntent = intent;
  return intent;
}

export function getSignOutIntent(): SignOutIntent | undefined {
  return currentIntent;
}

export function recordSignOutOutcome(
  intentId: number,
  outcome: Partial<Omit<SignOutIntent, "id">>,
): boolean {
  if (currentIntent?.id !== intentId) return false;
  const nextIdentity = normalizeIdentity(outcome.expectedIdentity);
  const currentIdentity = currentIntent.expectedIdentity;
  if (
    (currentIdentity?.userId &&
      nextIdentity?.userId &&
      currentIdentity.userId !== nextIdentity.userId) ||
    (currentIdentity?.email &&
      nextIdentity?.email &&
      currentIdentity.email !== nextIdentity.email)
  ) {
    return false;
  }
  const mergedIdentity =
    currentIdentity || nextIdentity
      ? { ...currentIdentity, ...nextIdentity }
      : undefined;
  currentIntent = {
    ...currentIntent,
    ...outcome,
    expectedIdentity: mergedIdentity,
    id: intentId,
  };
  return true;
}

export function clearSignOutIntent(intentId: number): boolean {
  if (currentIntent?.id !== intentId) return false;
  currentIntent = undefined;
  return true;
}

export function requestSignOutNavigation(intentId: number): boolean {
  if (
    currentIntent?.id !== intentId ||
    currentIntent.status !== "confirmed" ||
    currentIntent.navigationRequested
  ) {
    return false;
  }

  currentIntent = {
    ...currentIntent,
    navigationRequested: true,
  };
  return true;
}

export function requestConfirmedSignOutNavigationRetry(intentId: number): boolean {
  return (
    currentIntent?.id === intentId &&
    currentIntent.status === "confirmed"
  );
}

export function resetSignOutIntentForTests(): void {
  currentIntent = undefined;
}
