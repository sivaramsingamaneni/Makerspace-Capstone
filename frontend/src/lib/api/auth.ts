import type {
  CsrfTokenResponse,
  LoginRequest,
  LoginResponse,
  LogoutResponse,
  MeResponse,
} from "@/types/auth";
import { apiRequest, apiRequestWithStatus } from "./client";
import { ApiError } from "./errors";
import {
  validateCsrfTokenResponse,
  validateLoginResponse,
  validateLogoutResponse,
  validateMeResponse,
} from "../auth/validation";
import {
  clearCsrfToken,
  setCsrfToken,
} from "../auth/csrf-store";

export type AuthRequestOptions = {
  signal?: AbortSignal;
  timeoutMs?: number;
};

function isUncertainAuthenticationResponse(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;

  const status = error.status;
  const statusIsUncertain =
    status === undefined ||
    status >= 500 ||
    (status >= 200 && status < 300);

  return (
    ((error.kind === "invalid-response" ||
      error.kind === "network" ||
      error.kind === "timeout" ||
      error.kind === "cancelled") &&
      statusIsUncertain) ||
    (status !== undefined && status >= 500)
  );
}

export async function login(
  credentials: LoginRequest,
  options: AuthRequestOptions = {},
): Promise<LoginResponse> {
  try {
    const response = validateLoginResponse(
      await apiRequest<unknown, LoginRequest>("/auth/login", {
        method: "POST",
        body: credentials,
        signal: options.signal,
        timeoutMs: options.timeoutMs,
      }),
    );

    setCsrfToken(response.csrf_token);
    return response;
  } catch (error) {
    if (isUncertainAuthenticationResponse(error)) {
      clearCsrfToken();
    }

    throw error;
  }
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
  try {
    const response = validateCsrfTokenResponse(
      await apiRequest<unknown>("/auth/csrf", {
        signal: options.signal,
        timeoutMs: options.timeoutMs,
      }),
    );

    setCsrfToken(response.csrf_token);
    return response;
  } catch (error) {
    if (
      isUncertainAuthenticationResponse(error) ||
      (error instanceof ApiError && error.status === 401)
    ) {
      clearCsrfToken();
    }

    throw error;
  }
}

export async function logout(
  options: AuthRequestOptions = {},
): Promise<LogoutResponse> {
  let responseStatus: number | undefined;

  try {
    const transportResponse = await apiRequestWithStatus<unknown>(
      "/auth/logout",
      {
        method: "POST",
        signal: options.signal,
        timeoutMs: options.timeoutMs,
      },
    );
    responseStatus = transportResponse.status;
    const response = validateLogoutResponse(transportResponse.data);

    clearCsrfToken();
    return response;
  } catch (error) {
    const errorStatus = error instanceof ApiError ? error.status : undefined;
    const knownStatus = responseStatus ?? errorStatus;

    if (
      error instanceof ApiError &&
      (knownStatus === 401 ||
        (knownStatus !== undefined &&
          knownStatus >= 200 &&
          knownStatus < 300))
    ) {
      clearCsrfToken();
    }

    throw error;
  }
}
