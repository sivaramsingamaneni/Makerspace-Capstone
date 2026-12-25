import type {
  CsrfTokenResponse,
  LoginRequest,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";
import { apiRequest, apiRequestWithStatus } from "./client";
import {
  validateCsrfTokenResponse,
  validateLoginResponse,
  validateLogoutResponse,
  validateMeResponse,
} from "../auth/validation";

export type AuthRequestOptions = {
  signal?: AbortSignal;
  timeoutMs?: number;
};

export async function login(
  credentials: LoginRequest,
  options: AuthRequestOptions = {},
): Promise<LoginResponse> {
  return validateLoginResponse(
    await apiRequest<unknown, LoginRequest>("/auth/login", {
      method: "POST",
      body: credentials,
      signal: options.signal,
      timeoutMs: options.timeoutMs,
    }),
  );
}

export async function getCurrentUser(
  options: AuthRequestOptions = {},
): Promise<MeResponse> {
  return validateMeResponse(
    await apiRequest<unknown>("/auth/me", {
      signal: options.signal,
      timeoutMs: options.timeoutMs,
    }),
  );
}

export async function refreshCsrf(
  options: AuthRequestOptions = {},
): Promise<CsrfTokenResponse> {
  return validateCsrfTokenResponse(
    await apiRequest<unknown>("/auth/csrf", {
      signal: options.signal,
      timeoutMs: options.timeoutMs,
    }),
  );
}

export async function logout(
  options: AuthRequestOptions = {},
): Promise<LogoutResponse> {
  const transportResponse = await apiRequestWithStatus<unknown>(
    "/auth/logout",
    {
      method: "POST",
      signal: options.signal,
      timeoutMs: options.timeoutMs,
    },
  );
  return validateLogoutResponse(transportResponse.data);
}
