import type {
  AuthUser,
  CsrfTokenResponse,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";

const expiry = "2030-01-01T00:00:00.000Z";
const csrfToken = "A".repeat(43);

export const syntheticUserA: AuthUser = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "synthetic.a@example.test",
  full_name: "Synthetic User A",
  is_active: true,
};

export const syntheticUserB: AuthUser = {
  id: "00000000-0000-0000-0000-000000000002",
  email: "synthetic.b@example.test",
  full_name: "Synthetic User B",
  is_active: true,
};

export function loginResponseFor(user: AuthUser = syntheticUserA): LoginResponse {
  return {
    user: { ...user },
    csrf_token: csrfToken,
    idle_expires_at: expiry,
    absolute_expires_at: expiry,
  };
}

export function currentUserResponseFor(
  user: AuthUser = syntheticUserA,
): MeResponse {
  return {
    user: { ...user },
    roles: ["synthetic-member"],
    permissions: ["inventory.read"],
    idle_expires_at: expiry,
    absolute_expires_at: expiry,
  };
}

export function csrfResponse(): CsrfTokenResponse {
  return { csrf_token: csrfToken };
}

export function logoutResponse(): LogoutResponse {
  return { detail: "Logged out." };
}
