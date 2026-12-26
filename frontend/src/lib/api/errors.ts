export type ApiErrorKind =
  | "configuration"
  | "unauthorized"
  | "forbidden"
  | "csrf"
  | "csrf-missing"
  | "not-found"
  | "conflict"
  | "validation"
  | "rate-limited"
  | "server"
  | "network"
  | "cancelled"
  | "timeout"
  | "invalid-response"
  | "unknown";

export type ValidationIssue = {
  location: string[];
  message: string;
  type?: string;
};

export type ApiErrorOptions = {
  status?: number;
  details?: ReadonlyArray<ValidationIssue>;
  retryAfterSeconds?: number;
};

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status?: number;
  readonly details?: ReadonlyArray<ValidationIssue>;
  readonly retryAfterSeconds?: number;

  constructor(
    kind: ApiErrorKind,
    message: string,
    options: ApiErrorOptions = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = options.status;
    this.details = options.details;
    this.retryAfterSeconds = options.retryAfterSeconds;
  }
}

type FastApiValidationDetail = {
  loc?: unknown;
  msg?: unknown;
  type?: unknown;
};

type FastApiErrorBody = {
  detail?: unknown;
};

const SAFE_LOCATION_ROOTS = new Set(["body", "query", "path", "header", "cookie"]);
const SAFE_FIELD_NAMES = new Set([
  "email",
  "password",
  "full_name",
  "student_or_staff_id",
  "department",
]);

const VALIDATION_CODE_MESSAGES: Readonly<Record<string, string>> = {
  bool_parsing: "Invalid value type.",
  datetime_from_date_parsing: "Invalid value type.",
  greater_than: "This value is too small.",
  greater_than_equal: "This value is too small.",
  int_parsing: "Invalid value type.",
  less_than: "This value is too large.",
  less_than_equal: "This value is too large.",
  missing: "This field is required.",
  string_pattern_mismatch: "Invalid value format.",
  string_too_long: "This value is too long.",
  string_too_short: "This value is too short.",
  string_type: "Invalid value type.",
  "value_error.email": "Please enter a valid email address.",
  uuid_parsing: "Invalid value format.",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function safeValidationType(value: unknown): string | undefined {
  return typeof value === "string" &&
    Object.hasOwn(VALIDATION_CODE_MESSAGES, value)
    ? value
    : undefined;
}

function safeValidationLocation(value: unknown): string[] {
  if (!Array.isArray(value) || value.length === 0) return [];
  const [root, ...parts] = value;
  if (typeof root !== "string" || !SAFE_LOCATION_ROOTS.has(root)) return [];

  const safeParts: string[] = [];
  for (const part of parts) {
    if (
      typeof part === "number" &&
      Number.isInteger(part) &&
      part >= 0 &&
      part <= 9999
    ) {
      safeParts.push(String(part));
      continue;
    }
    if (typeof part === "string" && SAFE_FIELD_NAMES.has(part)) {
      safeParts.push(part);
      continue;
    }
    return [];
  }

  return [root, ...safeParts];
}

function validationMessage(type: string | undefined): string {
  return (type && VALIDATION_CODE_MESSAGES[type]) ?? "Request validation failed.";
}

function parseValidationIssues(detail: unknown): ValidationIssue[] | undefined {
  if (!Array.isArray(detail)) return undefined;

  const issues = detail.flatMap((item): ValidationIssue[] => {
    if (!isRecord(item)) return [];

    const issue = item as FastApiValidationDetail;
    const location = safeValidationLocation(issue.loc);
    const type = safeValidationType(issue.type);

    return [{ location, message: validationMessage(type), ...(type ? { type } : {}) }];
  });

  return issues.length > 0 ? issues : undefined;
}

function parseErrorBody(body: unknown): {
  recognizedDetail?: string;
  details?: ReadonlyArray<ValidationIssue>;
} {
  if (!isRecord(body)) return {};

  const detail = (body as FastApiErrorBody).detail;
  const details = parseValidationIssues(detail);
  if (details) return { details };
  return typeof detail === "string" ? { recognizedDetail: detail } : {};
}

function kindForStatus(status: number, detail?: string): ApiErrorKind {
  if (status === 401) return "unauthorized";
  if (status === 403) {
    return detail === "Missing CSRF token." || detail === "Invalid CSRF token."
      ? "csrf"
      : "forbidden";
  }
  if (status === 404) return "not-found";
  if (status === 409) return "conflict";
  if (status === 422) return "validation";
  if (status === 429) return "rate-limited";
  if (status >= 500 && status <= 599) return "server";
  return "unknown";
}

function defaultMessage(status: number): string {
  if (status === 401) return "Authentication is required.";
  if (status === 403) return "The request is not permitted.";
  if (status === 404) return "The requested resource was not found.";
  if (status === 409) return "The request conflicts with the current state.";
  if (status === 422) return "The request failed validation.";
  if (status === 429) return "Too many requests. Please try again later.";
  if (status >= 500) return "The server could not complete the request.";
  return `The request failed with HTTP ${status}.`;
}

function frontendMessage(status: number, detail?: string): string {
  if (status === 403 && detail === "Missing CSRF token.") {
    return "A CSRF token is required.";
  }
  if (status === 403 && detail === "Invalid CSRF token.") {
    return "The CSRF token is invalid or expired.";
  }
  if (status === 403 && detail === "Origin not allowed.") {
    return "The request origin is not allowed.";
  }
  if (status === 403 && detail === "Insufficient permissions.") {
    return "You do not have permission to perform this action.";
  }
  if (status === 401 && detail === "Invalid email or password.") {
    return "Invalid email or password.";
  }
  if (status === 429 && detail === "Too many login attempts. Please try again later.") {
    return "Too many login attempts. Please try again later.";
  }
  return defaultMessage(status);
}

function parseRetryAfter(value?: string | null): number | undefined {
  if (!value) return undefined;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number(trimmed);
    return Number.isSafeInteger(seconds) && seconds >= 0 && seconds <= 604800
      ? seconds
      : undefined;
  }

  const httpDatePattern =
    /^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT$/;
  if (!httpDatePattern.test(trimmed)) return undefined;

  const timestamp = Date.parse(trimmed);
  if (Number.isNaN(timestamp)) return undefined;
  const seconds = Math.max(0, Math.ceil((timestamp - Date.now()) / 1000));
  return seconds <= 604800 ? seconds : undefined;
}

export function apiErrorFromResponse(
  status: number,
  body: unknown,
  retryAfter?: string | null,
): ApiError {
  const parsed = parseErrorBody(body);
  const kind = kindForStatus(status, parsed.recognizedDetail);

  return new ApiError(kind, frontendMessage(status, parsed.recognizedDetail), {
    status,
    details: parsed.details,
    retryAfterSeconds: parseRetryAfter(retryAfter),
  });
}

export function apiConfigurationError(message: string): ApiError {
  return new ApiError("configuration", message);
}

export function apiCsrfMissingError(): ApiError {
  return new ApiError(
    "csrf-missing",
    "A CSRF token is required before sending this request.",
  );
}

export function apiNetworkError(): ApiError {
  return new ApiError("network", "The API could not be reached.");
}

export function apiCancellationError(status?: number): ApiError {
  return new ApiError("cancelled", "The request was cancelled.", {
    ...(status === undefined ? {} : { status }),
  });
}

export function apiTimeoutError(status?: number): ApiError {
  return new ApiError("timeout", "The API request timed out.", {
    ...(status === undefined ? {} : { status }),
  });
}

export function apiInvalidResponseError(
  status?: number,
  retryAfter?: string | null,
): ApiError {
  return new ApiError(
    "invalid-response",
    "The API returned an unexpected response.",
    {
      ...(status === undefined ? {} : { status }),
      retryAfterSeconds: parseRetryAfter(retryAfter),
    },
  );
}
