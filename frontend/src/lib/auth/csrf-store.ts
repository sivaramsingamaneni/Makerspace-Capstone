import { isValidCsrfToken } from "./csrf-token";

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

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

function invalidTokenError(): Error {
  return new Error("CSRF token format is invalid.");
}

export function getCsrfToken(): string | null {
  return isBrowser() ? csrfToken : null;
}

export function setCsrfToken(token: string): void {
  if (!isBrowser()) {
    throw new Error("CSRF tokens can only be stored in a browser.");
  }

  if (!isValidCsrfToken(token)) {
    throw invalidTokenError();
  }

  csrfToken = token;
}

export function clearCsrfToken(): void {
  if (isBrowser()) {
    csrfToken = null;
  }
}
