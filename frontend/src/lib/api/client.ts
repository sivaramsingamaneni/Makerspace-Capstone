import {
  apiCancellationError,
  apiCsrfMissingError,
  apiConfigurationError,
  apiErrorFromResponse,
  apiInvalidResponseError,
  apiNetworkError,
  apiTimeoutError,
  ApiError,
} from "./errors";
import { getCsrfToken } from "../auth/csrf-store";

export type QueryValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | ReadonlyArray<string | number | boolean | null | undefined>;

export type ApiRequestOptions<TRequest = unknown> = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: TRequest;
  query?: Readonly<Record<string, QueryValue>>;
  headers?: HeadersInit;
  signal?: AbortSignal;
  timeoutMs?: number;
};

export type ApiResponse<TResponse> = {
  data: TResponse;
  status: number;
};

const DEFAULT_TIMEOUT_MS = 15_000;
const API_PREFIX = "/api/v1";
const PROTECTED_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const SUPPORTED_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

function getApiBaseUrl(): URL {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!configured) {
    throw apiConfigurationError(
      "NEXT_PUBLIC_API_BASE_URL is required for API requests.",
    );
  }

  let baseUrl: URL;
  try {
    baseUrl = new URL(configured);
  } catch {
    throw apiConfigurationError(
      "NEXT_PUBLIC_API_BASE_URL must be a valid absolute URL.",
    );
  }

  if (baseUrl.protocol !== "http:" && baseUrl.protocol !== "https:") {
    throw apiConfigurationError(
      "NEXT_PUBLIC_API_BASE_URL must use HTTP or HTTPS.",
    );
  }
  if (baseUrl.username || baseUrl.password) {
    throw apiConfigurationError(
      "NEXT_PUBLIC_API_BASE_URL must not contain credentials.",
    );
  }
  if (baseUrl.search || baseUrl.hash) {
    throw apiConfigurationError(
      "NEXT_PUBLIC_API_BASE_URL must not contain a query string or fragment.",
    );
  }

  const normalizedPath = baseUrl.pathname.replace(/\/+$/, "");
  if (normalizedPath !== API_PREFIX) {
    throw apiConfigurationError(
      `NEXT_PUBLIC_API_BASE_URL must end with ${API_PREFIX}.`,
    );
  }

  baseUrl.pathname = `${normalizedPath}/`;
  return baseUrl;
}

function buildUrl(
  path: string,
  query: Readonly<Record<string, QueryValue>> | undefined,
): { url: URL; canonicalPath: string } {
  if (!path.startsWith("/") || path.startsWith("//")) {
    throw apiConfigurationError("API paths must be relative paths beginning with '/'.");
  }
  if (path.includes("?") || path.includes("#") || path.includes("\\")) {
    throw apiConfigurationError(
      "API paths must not contain query strings, fragments, or backslashes.",
    );
  }

  let decodedPath: string;
  try {
    decodedPath = decodeURIComponent(path);
  } catch {
    throw apiConfigurationError("API path encoding is invalid.");
  }
  if (path !== decodedPath) {
    throw apiConfigurationError(
      "API paths must use canonical unencoded endpoint names.",
    );
  }
  if (
    decodedPath.includes("\\") ||
    /%2f|%5c/i.test(path) ||
    /[\u0000-\u001f\u007f]/.test(decodedPath)
  ) {
    throw apiConfigurationError(
      "API paths must not contain encoded separators or backslashes.",
    );
  }
  if (decodedPath.split("/").some((segment) => segment === "." || segment === "..")) {
    throw apiConfigurationError("API paths must not contain traversal segments.");
  }

  const baseUrl = getApiBaseUrl();
  if (
    path === API_PREFIX ||
    path.startsWith(`${API_PREFIX}/`) ||
    decodedPath === API_PREFIX ||
    decodedPath.startsWith(`${API_PREFIX}/`)
  ) {
    throw apiConfigurationError(
      "API paths must be relative to the configured /api/v1 base URL.",
    );
  }

  const url = new URL(
    `${baseUrl.pathname}${path.slice(1)}`,
    baseUrl.origin,
  );
  if (url.origin !== baseUrl.origin || !url.pathname.startsWith(baseUrl.pathname)) {
    throw apiConfigurationError("API path resolved outside the configured API base URL.");
  }

  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null) continue;
      const values = Array.isArray(value) ? value : [value];
      for (const item of values) {
        if (item !== undefined && item !== null) {
          url.searchParams.append(key, String(item));
        }
      }
    }
  }

  return { url, canonicalPath: decodedPath };
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function isResponseBodyEmpty(response: Response, body: string): boolean {
  return response.status === 204 || body.trim().length === 0;
}

function parseJsonBody(
  body: string,
  status?: number,
  retryAfter?: string | null,
): unknown {
  try {
    return JSON.parse(body);
  } catch {
    throw apiInvalidResponseError(status, retryAfter);
  }
}

export async function apiRequestWithStatus<TResponse, TRequest = unknown>(
  path: string,
  options: ApiRequestOptions<TRequest> = {},
): Promise<ApiResponse<TResponse>> {
  const method = options.method ?? "GET";
  if (!SUPPORTED_METHODS.has(method)) {
    throw apiConfigurationError("Unsupported HTTP method.");
  }
  if (typeof window === "undefined") {
    throw apiConfigurationError(
      "Browser API requests cannot be executed on the server.",
    );
  }
  if (method === "GET" && options.body !== undefined) {
    throw apiConfigurationError(`${method} requests must not contain a body.`);
  }

  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw apiConfigurationError("Request timeout must be a positive finite number.");
  }

  const builtUrl = buildUrl(path, options.query);
  const { url, canonicalPath } = builtUrl;
  const isProtectedMutation = PROTECTED_METHODS.has(method);
  const isLoginRequest =
    method === "POST" && canonicalPath === "/auth/login";
  let headers: Headers;
  try {
    headers = new Headers(options.headers);
  } catch {
    throw apiConfigurationError("Request headers are invalid.");
  }
  headers.set("Accept", "application/json");

  if (isProtectedMutation && !isLoginRequest) {
    const csrfToken = getCsrfToken();
    if (!csrfToken) {
      throw apiCsrfMissingError();
    }
    headers.set("X-CSRF-Token", csrfToken);
  } else {
    headers.delete("X-CSRF-Token");
  }

  let requestBody: string | undefined;
  if (options.body !== undefined) {
    try {
      requestBody = JSON.stringify(options.body);
    } catch {
      throw apiConfigurationError("The request body could not be serialized as JSON.");
    }
    headers.set("Content-Type", "application/json");
  }

  const controller = new AbortController();
  let timedOut = false;
  const callerSignal = options.signal;
  const abortFromCaller = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) {
      throw apiCancellationError();
    }
    callerSignal.addEventListener("abort", abortFromCaller, { once: true });
  }
  const timeoutId = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers,
        body: requestBody,
        cache: "no-store",
        credentials: "include",
        mode: "cors",
        redirect: "error",
        signal: controller.signal,
      });
    } catch (error) {
      if (callerSignal?.aborted) throw apiCancellationError();
      if (timedOut) throw apiTimeoutError();
      if (isAbortError(error)) throw apiCancellationError();
      throw apiNetworkError();
    }

    let responseBody: string;
    try {
      responseBody = await response.text();
    } catch (error) {
      if (callerSignal?.aborted) {
        throw apiCancellationError(response.status);
      }
      if (timedOut) {
        throw apiTimeoutError(response.status);
      }
      if (isAbortError(error)) {
        throw apiCancellationError(response.status);
      }
      throw apiInvalidResponseError(
        response.status,
        response.headers.get("Retry-After"),
      );
    }
    if (!response.ok) {
      let parsedBody: unknown;
      if (responseBody.trim()) {
        try {
          parsedBody = parseJsonBody(responseBody, response.status);
        } catch {
          parsedBody = undefined;
        }
      }
      throw apiErrorFromResponse(
        response.status,
        parsedBody,
        response.headers.get("Retry-After"),
      );
    }

    if (isResponseBodyEmpty(response, responseBody)) {
      return {
        data: undefined as TResponse,
        status: response.status,
      };
    }

    return {
      data: parseJsonBody(
        responseBody,
        response.status,
        response.headers.get("Retry-After"),
      ) as TResponse,
      status: response.status,
    };
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (callerSignal?.aborted) throw apiCancellationError();
    if (timedOut) throw apiTimeoutError();
    if (isAbortError(error)) throw apiCancellationError();
    throw apiNetworkError();
  } finally {
    clearTimeout(timeoutId);
    callerSignal?.removeEventListener("abort", abortFromCaller);
  }
}

export async function apiRequest<TResponse, TRequest = unknown>(
  path: string,
  options: ApiRequestOptions<TRequest> = {},
): Promise<TResponse> {
  const response = await apiRequestWithStatus<TResponse, TRequest>(
    path,
    options,
  );
  return response.data;
}
