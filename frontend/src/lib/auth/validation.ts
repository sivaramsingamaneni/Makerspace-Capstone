import type {
  AuthUser,
  CsrfTokenResponse,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";
import { apiInvalidResponseError } from "../api/errors";
import { isValidCsrfToken } from "./csrf-token";

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO_TIMESTAMP_PATTERN =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(?:Z|[+-](\d{2}):(\d{2}))$/;

function invalidResponse(): never {
  throw apiInvalidResponseError();
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function requiredString(value: unknown): string {
  return typeof value === "string" ? value : invalidResponse();
}

function requiredTimestamp(value: unknown): string {
  if (typeof value !== "string") {
    return invalidResponse();
  }

  const match = ISO_TIMESTAMP_PATTERN.exec(value);
  if (!match) return invalidResponse();

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);
  const offsetHour = match[8] ? Number(match[8]) : 0;
  const offsetMinute = match[9] ? Number(match[9]) : 0;
  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();

  if (
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > daysInMonth ||
    hour > 23 ||
    minute > 59 ||
    second > 59 ||
    offsetHour > 23 ||
    offsetMinute > 59 ||
    Number.isNaN(Date.parse(value))
  ) {
    return invalidResponse();
  }

  return value;
}

function nullableString(value: unknown): string | null {
  if (value === null) return null;
  return typeof value === "string" ? value : invalidResponse();
}

function requiredStringArray(value: unknown): string[] {
  if (!Array.isArray(value) || !value.every((item) => typeof item === "string")) {
    return invalidResponse();
  }

  return [...value];
}

function requiredCsrfToken(value: unknown): string {
  if (!isValidCsrfToken(value)) {
    return invalidResponse();
  }

  return value;
}

export function validateAuthUser(value: unknown): AuthUser {
  if (!isRecord(value)) return invalidResponse();

  const id = requiredString(value.id);
  if (!UUID_PATTERN.test(id)) return invalidResponse();

  const user: AuthUser = {
    id,
    email: requiredString(value.email),
    full_name: requiredString(value.full_name),
    is_active:
      typeof value.is_active === "boolean"
        ? value.is_active
        : invalidResponse(),
  };

  if ("student_or_staff_id" in value) {
    user.student_or_staff_id = nullableString(value.student_or_staff_id);
  }
  if ("department" in value) {
    user.department = nullableString(value.department);
  }
  if ("last_login_at" in value) {
    user.last_login_at =
      value.last_login_at === null
        ? null
        : requiredTimestamp(value.last_login_at);
  }

  return user;
}

export function validateLoginResponse(value: unknown): LoginResponse {
  if (!isRecord(value)) return invalidResponse();

  return {
    user: validateAuthUser(value.user),
    csrf_token: requiredCsrfToken(value.csrf_token),
    idle_expires_at: requiredTimestamp(value.idle_expires_at),
    absolute_expires_at: requiredTimestamp(value.absolute_expires_at),
  };
}

export function validateMeResponse(value: unknown): MeResponse {
  if (!isRecord(value)) return invalidResponse();

  return {
    user: validateAuthUser(value.user),
    roles: requiredStringArray(value.roles),
    permissions: requiredStringArray(value.permissions),
    idle_expires_at: requiredTimestamp(value.idle_expires_at),
    absolute_expires_at: requiredTimestamp(value.absolute_expires_at),
  };
}

export function validateCsrfTokenResponse(
  value: unknown,
): CsrfTokenResponse {
  if (!isRecord(value)) return invalidResponse();

  return {
    csrf_token: requiredCsrfToken(value.csrf_token),
  };
}

export function validateLogoutResponse(value: unknown): LogoutResponse {
  if (!isRecord(value)) return invalidResponse();

  return {
    detail: requiredString(value.detail),
  };
}
