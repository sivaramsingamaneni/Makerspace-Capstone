import { describe, expect, it } from "vitest";
import {
  validateAuthUser,
  validateCsrfTokenResponse,
  validateLoginResponse,
  validateLogoutResponse,
  validateMeResponse,
} from "./validation";

const validUser = {
  id: "00000000-0000-0000-0000-000000000000",
  email: "user@example.com",
  full_name: "User",
  student_or_staff_id: null,
  department: null,
  is_active: true,
  last_login_at: null,
};

const validTimestamp = "2026-12-24T12:00:00.123456+05:30";
const validToken = "a".repeat(64);

describe("authentication response validators", () => {
  it("validates backend-shaped responses and discards unknown fields", () => {
    const user = validateAuthUser({
      ...validUser,
      unknown: "discarded",
    });
    expect(user).not.toHaveProperty("unknown");

    const login = validateLoginResponse({
      user: validUser,
      csrf_token: validToken,
      idle_expires_at: validTimestamp,
      absolute_expires_at: validTimestamp,
      unknown: "discarded",
    });
    expect(login).not.toHaveProperty("unknown");

    const me = validateMeResponse({
      user: validUser,
      roles: ["admin"],
      permissions: ["inventory:read"],
      idle_expires_at: validTimestamp,
      absolute_expires_at: validTimestamp,
    });
    expect(me.roles).toEqual(["admin"]);
  });

  it("supports nullable and optional profile fields", () => {
    expect(validateAuthUser({
      id: validUser.id,
      email: validUser.email,
      full_name: validUser.full_name,
      is_active: true,
    })).toEqual({
      id: validUser.id,
      email: validUser.email,
      full_name: validUser.full_name,
      is_active: true,
    });
  });

  it("rejects malformed UUIDs, required fields, arrays, and tokens", () => {
    expect(() => validateAuthUser({ ...validUser, id: "not-a-uuid" }))
      .toThrow();
    expect(() => validateLoginResponse({
      user: validUser,
      csrf_token: "invalid",
      idle_expires_at: validTimestamp,
      absolute_expires_at: validTimestamp,
    })).toThrow();
    expect(() => validateMeResponse({
      user: validUser,
      roles: ["admin", 1],
      permissions: [],
      idle_expires_at: validTimestamp,
      absolute_expires_at: validTimestamp,
    })).toThrow();
    expect(() => validateLogoutResponse({})).toThrow();
    expect(() => validateCsrfTokenResponse({ csrf_token: "invalid" }))
      .toThrow();
    expect(() => validateCsrfTokenResponse({
      csrf_token: "A".repeat(43),
    })).toThrow();
    expect(() => validateCsrfTokenResponse({
      csrf_token: "a".repeat(63),
    })).toThrow();
    expect(() => validateCsrfTokenResponse({
      csrf_token: `${"a".repeat(63)}g`,
    })).toThrow();
  });

  it("accepts the backend CSRF format: lowercase hexadecimal, exactly 64 characters", () => {
    expect(validateCsrfTokenResponse({
      csrf_token: "0123456789abcdef".repeat(4),
    }).csrf_token).toBe("0123456789abcdef".repeat(4));
  });

  it("rejects impossible timestamps and accepts backend-supported timestamps", () => {
    const invalid = [
      "2026-02-29T12:00:00Z",
      "2026-13-01T12:00:00Z",
      "2026-12-01T24:00:00Z",
      "2026-12-01T12:00:00",
      "2026-12-01T12:00:00+25:00",
      "2026-12-01T12:00:00+01:60",
    ];

    for (const timestamp of invalid) {
      expect(() => validateLoginResponse({
        user: validUser,
        csrf_token: validToken,
        idle_expires_at: timestamp,
        absolute_expires_at: timestamp,
      })).toThrow();
    }

    for (const timestamp of [
      "2026-12-24T12:00:00Z",
      "2026-12-24T12:00:00+00:00",
      "2026-12-24T12:00:00.123456-04:00",
    ]) {
      expect(validateLoginResponse({
        user: validUser,
        csrf_token: validToken,
        idle_expires_at: timestamp,
        absolute_expires_at: timestamp,
      }).idle_expires_at).toBe(timestamp);
    }
  });
});
