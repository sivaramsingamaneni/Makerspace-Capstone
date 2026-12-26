/**
 * Authentication contracts mirrored from the backend Pydantic schemas.
 *
 * These are compile-time TypeScript types only. The API client will still need
 * to validate response shapes at runtime if untrusted or changed responses
 * must be rejected explicitly.
 */

export type AuthUser = {
  id: string;
  email: string;
  full_name: string;
  student_or_staff_id?: string | null;
  department?: string | null;
  is_active: boolean;
  last_login_at?: string | null;
};

export type LoginRequest = {
  email: string;
  password: string;
};

export type LoginResponse = {
  user: AuthUser;
  csrf_token: string;
  idle_expires_at: string;
  absolute_expires_at: string;
};

export type MeResponse = {
  user: AuthUser;
  roles: string[];
  permissions: string[];
  idle_expires_at: string;
  absolute_expires_at: string;
};

export type LogoutResponse = {
  detail: string;
};

export type CsrfTokenResponse = {
  csrf_token: string;
};
