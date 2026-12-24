const CSRF_TOKEN_PATTERN = /^[A-Za-z0-9_-]{43}$/;

export function isValidCsrfToken(value: unknown): value is string {
  return typeof value === "string" && CSRF_TOKEN_PATTERN.test(value);
}
