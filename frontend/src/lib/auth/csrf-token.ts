const CSRF_TOKEN_PATTERN = /^[0-9a-f]{64}$/;

export function isValidCsrfToken(value: unknown): value is string {
  return typeof value === "string" && CSRF_TOKEN_PATTERN.test(value);
}
