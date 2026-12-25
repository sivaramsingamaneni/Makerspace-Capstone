import type { ApiError } from "@/lib/api/errors";
import type { LogoutFailureClassification } from "@/lib/auth/auth-orchestration";

export type SignOutIntentStatus = "pending" | "confirmed" | "unresolved";

export type SignOutIntent = {
  id: number;
  status: SignOutIntentStatus;
  classification?: LogoutFailureClassification;
  error?: ApiError;
  dispatchMayHaveStarted?: boolean;
  navigationRequested?: boolean;
};

let nextIntentId = 0;
let currentIntent: SignOutIntent | undefined;

export function beginSignOutIntent(): SignOutIntent {
  const intent: SignOutIntent = {
    id: ++nextIntentId,
    status: "pending",
  };
  currentIntent = intent;
  return intent;
}

export function getSignOutIntent(): SignOutIntent | undefined {
  return currentIntent;
}

export function recordSignOutOutcome(
  intentId: number,
  outcome: Omit<SignOutIntent, "id">,
): boolean {
  if (currentIntent?.id !== intentId) return false;
  currentIntent = { id: intentId, ...outcome };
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

export function resetSignOutIntentForTests(): void {
  currentIntent = undefined;
}
