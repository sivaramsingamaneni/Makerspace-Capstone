import { isValidCsrfToken } from "./csrf-token";
import { onAuthOperationSettled } from "./auth-coordinator";
import type { AuthOperation } from "./auth-coordinator";

/**
 * Browser-tab-local CSRF token storage.
 *
 * The token exists only in this module's memory while the current page is
 * loaded. Each browser tab has an independent module instance, and a page
 * reload clears the token. The server is the only source of valid tokens.
 *
 * This module is safe to import during Next.js server rendering: server-side
 * calls never store or return a token.
 */

let csrfToken: string | null = null;
let csrfTokenRevision = 0;
const csrfSnapshotBrand = Symbol("csrf-token-snapshot");
const csrfCommitBrand = Symbol("csrf-token-commit");

export type CsrfTokenSnapshot = {
  token: string | null;
  revision: number;
  readonly [csrfSnapshotBrand]: true;
};

export type CsrfCommitReceipt = {
  readonly [csrfCommitBrand]: true;
  readonly revision: number;
};

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

function invalidTokenError(): Error {
  return new Error("CSRF token format is invalid.");
}

export function getCsrfToken(): string | null {
  return isBrowser() ? csrfToken : null;
}

export function getCsrfTokenRevision(): number {
  return csrfTokenRevision;
}

export function getCsrfTokenSnapshot(): CsrfTokenSnapshot {
  return {
    token: getCsrfToken(),
    revision: csrfTokenRevision,
    [csrfSnapshotBrand]: true,
  };
}

export function setCsrfToken(token: string): void {
  if (!isBrowser()) {
    throw new Error("CSRF tokens can only be stored in a browser.");
  }

  if (!isValidCsrfToken(token)) {
    throw invalidTokenError();
  }

  csrfToken = token;
  csrfTokenRevision += 1;
}

export function clearCsrfToken(): void {
  if (isBrowser()) {
    csrfToken = null;
    csrfTokenRevision += 1;
  }
}

export function commitCsrfToken(
  operation: AuthOperation,
  token: string,
): CsrfCommitReceipt {
  operation.assertCurrent();
  setCsrfToken(token);
  return {
    [csrfCommitBrand]: true,
    revision: csrfTokenRevision,
  };
}

export function clearCsrfTokenForOperation(operation: AuthOperation): void {
  operation.assertCurrent();
  clearCsrfToken();
}

/**
 * Invalidate one completed CSRF commit after its operation has released.
 * The opaque receipt and revision check prevent this cleanup from affecting
 * a newer commit.
 */
export function invalidateCsrfCommit(receipt: CsrfCommitReceipt): void {
  if (!isBrowser()) return;
  if (receipt[csrfCommitBrand] !== true) return;

  const invalidateIfUnchanged = () => {
    if (csrfTokenRevision !== receipt.revision) return;

    csrfToken = null;
    csrfTokenRevision += 1;
  };

  onAuthOperationSettled(invalidateIfUnchanged);
}

/**
 * Clear a token only when it is byte-for-byte unchanged from the operation's
 * start snapshot. This protects against a newer operation replacing it while
 * an older request is settling.
 */
export function invalidateCsrfTokenIfUnchanged(
  operation: AuthOperation,
  snapshot: CsrfTokenSnapshot,
): void {
  if (!isBrowser()) return;
  if (snapshot[csrfSnapshotBrand] !== true) return;
  if (operation.isReleased() || !operation.isOwned()) return;

  if (
    getCsrfToken() !== snapshot.token ||
    csrfTokenRevision !== snapshot.revision
  ) {
    return;
  }

  if (!Number.isSafeInteger(operation.id) || operation.id < 1) return;

  csrfToken = null;
  csrfTokenRevision += 1;
}
