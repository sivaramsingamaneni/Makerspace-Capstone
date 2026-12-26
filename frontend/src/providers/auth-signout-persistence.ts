export const SIGN_OUT_STORAGE_KEY = "makerspace.auth.signout.v1";
export const SIGN_OUT_SCHEMA_VERSION = 1 as const;
export const SIGN_OUT_STALE_THRESHOLD_MS = 24 * 60 * 60 * 1000;

const MAX_FUTURE_TIMESTAMP_SKEW_MS = 5 * 60 * 1000;
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const INTENT_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._~-]{15,127}$/;
const ALLOWED_FIELDS = new Set([
  "schemaVersion",
  "intentId",
  "status",
  "createdAt",
  "userId",
]);
const invalidReceiptValues = new WeakMap<InvalidMarkerReceipt, string>();

export type PersistedSignOutStatus =
  | "pending"
  | "unresolved"
  | "confirmed";

export type PersistedSignOutIntentV1 = {
  schemaVersion: 1;
  intentId: string;
  status: PersistedSignOutStatus;
  createdAt: number;
  userId: string;
};

export interface SignOutStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export type MarkerAge =
  | { kind: "fresh"; ageMs: number }
  | { kind: "stale"; ageMs: number };

export type InvalidMarkerReason =
  | "malformed-json"
  | "not-an-object"
  | "missing-fields"
  | "unexpected-fields"
  | "unsupported-schema"
  | "invalid-intent-id"
  | "invalid-status"
  | "invalid-created-at"
  | "invalid-user-id";

export type InvalidMarkerReceipt = {
  fingerprint: string;
};

export type ReadMarkerResult =
  | { kind: "absent" }
  | { kind: "present"; marker: PersistedSignOutIntentV1; age: MarkerAge }
  | {
      kind: "invalid";
      reason: InvalidMarkerReason;
      receipt: InvalidMarkerReceipt;
    }
  | { kind: "storage-unavailable" }
  | { kind: "storage-failure" };

export type PersistenceOperationResult =
  | { kind: "created"; marker: PersistedSignOutIntentV1 }
  | { kind: "updated"; marker: PersistedSignOutIntentV1 }
  | { kind: "removed" }
  | { kind: "absent" }
  | { kind: "ownership-mismatch" }
  | { kind: "invalid"; reason: InvalidMarkerReason }
  | {
      kind: "invalid-input";
      field: "created-at" | "intent-id" | "status" | "user-id";
    }
  | { kind: "invalid-transition" }
  | { kind: "storage-unavailable" }
  | { kind: "storage-failure" };

function getDefaultStorage(): SignOutStorage | undefined {
  if (typeof window === "undefined") return undefined;
  try {
    return window.sessionStorage;
  } catch {
    return undefined;
  }
}

function resolveStorage(
  storage: SignOutStorage | undefined,
): SignOutStorage | undefined {
  return storage ?? getDefaultStorage();
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidIntentId(value: unknown): value is string {
  return typeof value === "string" && INTENT_ID_PATTERN.test(value);
}

function isValidUserId(value: unknown): value is string {
  return typeof value === "string" && UUID_PATTERN.test(value);
}

function isValidStatus(value: unknown): value is PersistedSignOutStatus {
  return value === "pending" || value === "unresolved" || value === "confirmed";
}

function validateMarker(value: unknown): {
  marker?: PersistedSignOutIntentV1;
  reason?: InvalidMarkerReason;
} {
  if (!isPlainRecord(value)) return { reason: "not-an-object" };

  const fields = Object.keys(value);
  if (fields.some((field) => !ALLOWED_FIELDS.has(field))) {
    return { reason: "unexpected-fields" };
  }
  if (
    fields.length !== ALLOWED_FIELDS.size ||
    [...ALLOWED_FIELDS].some((field) => !fields.includes(field))
  ) {
    return { reason: "missing-fields" };
  }
  if (value.schemaVersion !== SIGN_OUT_SCHEMA_VERSION) {
    return { reason: "unsupported-schema" };
  }
  if (!isValidIntentId(value.intentId)) return { reason: "invalid-intent-id" };
  if (!isValidStatus(value.status)) return { reason: "invalid-status" };
  if (
    typeof value.createdAt !== "number" ||
    !Number.isSafeInteger(value.createdAt) ||
    value.createdAt < 0 ||
    value.createdAt > Date.now() + MAX_FUTURE_TIMESTAMP_SKEW_MS
  ) {
    return { reason: "invalid-created-at" };
  }
  if (!isValidUserId(value.userId)) return { reason: "invalid-user-id" };

  return {
    marker: {
      schemaVersion: SIGN_OUT_SCHEMA_VERSION,
      intentId: value.intentId,
      status: value.status,
      createdAt: value.createdAt,
      userId: value.userId,
    },
  };
}

function serializeMarker(marker: PersistedSignOutIntentV1): string {
  return JSON.stringify({
    schemaVersion: SIGN_OUT_SCHEMA_VERSION,
    intentId: marker.intentId,
    status: marker.status,
    createdAt: marker.createdAt,
    userId: marker.userId,
  });
}

function fingerprintStoredValue(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `${value.length.toString(36)}-${(hash >>> 0).toString(16)}`;
}

function createInvalidMarkerReceipt(value: string): InvalidMarkerReceipt {
  const receipt = { fingerprint: fingerprintStoredValue(value) };
  invalidReceiptValues.set(receipt, value);
  return receipt;
}

function readStoredValue(
  storage: SignOutStorage | undefined,
): { kind: "value"; value: string | null } | { kind: "unavailable" | "failure" } {
  if (!storage) return { kind: "unavailable" };
  try {
    return { kind: "value", value: storage.getItem(SIGN_OUT_STORAGE_KEY) };
  } catch {
    return { kind: "failure" };
  }
}

function parseStoredMarker(value: string): ReadMarkerResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    return {
      kind: "invalid",
      reason: "malformed-json",
      receipt: createInvalidMarkerReceipt(value),
    };
  }

  const validation = validateMarker(parsed);
  if (!validation.marker) {
    return {
      kind: "invalid",
      reason: validation.reason!,
      receipt: createInvalidMarkerReceipt(value),
    };
  }

  return {
    kind: "present",
    marker: validation.marker,
    age: evaluateMarkerAge(validation.marker),
  };
}

export function evaluateMarkerAge(
  marker: Pick<PersistedSignOutIntentV1, "createdAt">,
  now = Date.now(),
): MarkerAge {
  const ageMs = Math.max(0, now - marker.createdAt);
  return ageMs >= SIGN_OUT_STALE_THRESHOLD_MS
    ? { kind: "stale", ageMs }
    : { kind: "fresh", ageMs };
}

export function readPersistedSignOutIntent(
  storage?: SignOutStorage,
): ReadMarkerResult {
  const stored = readStoredValue(resolveStorage(storage));
  if (stored.kind !== "value") {
    return {
      kind:
        stored.kind === "unavailable"
          ? "storage-unavailable"
          : "storage-failure",
    };
  }
  if (stored.value === null) return { kind: "absent" };
  return parseStoredMarker(stored.value);
}

export function generateSignOutIntentId(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    // Fall through to a non-cryptographic, process-unique identifier.
  }

  fallbackIntentCounter += 1;
  return `intent-${Date.now().toString(36)}-${fallbackIntentCounter.toString(36)}-${Math.random()
    .toString(36)
    .slice(2, 14)}`;
}

let fallbackIntentCounter = 0;

export function createPendingSignOutIntent(
  userId: string,
  options: {
    storage?: SignOutStorage;
    intentId?: string;
    createdAt?: number;
  } = {},
): PersistenceOperationResult {
  if (!isValidUserId(userId)) {
    return { kind: "invalid-input", field: "user-id" };
  }
  const intentId = options.intentId ?? generateSignOutIntentId();
  if (!isValidIntentId(intentId)) {
    return { kind: "invalid-input", field: "intent-id" };
  }
  const createdAt = options.createdAt ?? Date.now();
  const validation = validateMarker({
    schemaVersion: SIGN_OUT_SCHEMA_VERSION,
    intentId,
    status: "pending",
    createdAt,
    userId,
  });
  if (!validation.marker) {
    return {
      kind: "invalid-input",
      field:
        validation.reason === "invalid-created-at" ? "created-at" : "intent-id",
    };
  }

  const storage = resolveStorage(options.storage);
  if (!storage) return { kind: "storage-unavailable" };
  const existing = readPersistedSignOutIntent(storage);
  if (existing.kind === "storage-unavailable") return existing;
  if (existing.kind === "storage-failure") return existing;
  if (existing.kind === "invalid") return existing;
  if (existing.kind === "present") {
    return { kind: "ownership-mismatch" };
  }
  try {
    storage.setItem(SIGN_OUT_STORAGE_KEY, serializeMarker(validation.marker));
  } catch {
    return { kind: "storage-failure" };
  }
  return { kind: "created", marker: validation.marker };
}

const ALLOWED_TRANSITIONS: Record<
  PersistedSignOutStatus,
  ReadonlySet<PersistedSignOutStatus>
> = {
  pending: new Set(["pending", "unresolved", "confirmed"]),
  unresolved: new Set(["unresolved", "confirmed"]),
  confirmed: new Set(["confirmed"]),
};

export function updatePersistedSignOutIntent(
  intentId: string,
  status: PersistedSignOutStatus,
  storage?: SignOutStorage,
): PersistenceOperationResult {
  if (!isValidIntentId(intentId)) {
    return { kind: "invalid-input", field: "intent-id" };
  }
  if (!isValidStatus(status)) {
    return { kind: "invalid-input", field: "status" };
  }

  const resolvedStorage = resolveStorage(storage);
  const current = readPersistedSignOutIntent(resolvedStorage);
  if (current.kind === "storage-unavailable") return current;
  if (current.kind === "storage-failure") return current;
  if (current.kind === "absent") return current;
  if (current.kind === "invalid") return current;
  if (current.marker.intentId !== intentId) {
    return { kind: "ownership-mismatch" };
  }
  if (!ALLOWED_TRANSITIONS[current.marker.status].has(status)) {
    return { kind: "invalid-transition" };
  }

  const nextMarker: PersistedSignOutIntentV1 = {
    ...current.marker,
    status,
  };
  try {
    resolvedStorage!.setItem(SIGN_OUT_STORAGE_KEY, serializeMarker(nextMarker));
  } catch {
    return { kind: "storage-failure" };
  }
  return { kind: "updated", marker: nextMarker };
}

export function removePersistedSignOutIntent(
  intentId: string,
  storage?: SignOutStorage,
): PersistenceOperationResult {
  if (!isValidIntentId(intentId)) {
    return { kind: "invalid-input", field: "intent-id" };
  }

  const resolvedStorage = resolveStorage(storage);
  const current = readPersistedSignOutIntent(resolvedStorage);
  if (current.kind === "storage-unavailable") return current;
  if (current.kind === "storage-failure") return current;
  if (current.kind === "absent") return current;
  if (current.kind === "invalid") return current;
  if (current.marker.intentId !== intentId) {
    return { kind: "ownership-mismatch" };
  }

  try {
    resolvedStorage!.removeItem(SIGN_OUT_STORAGE_KEY);
  } catch {
    return { kind: "storage-failure" };
  }
  return { kind: "removed" };
}

export function removeInvalidPersistedSignOutIntent(
  receipt: InvalidMarkerReceipt,
  storage?: SignOutStorage,
): PersistenceOperationResult {
  const resolvedStorage = resolveStorage(storage);
  const stored = readStoredValue(resolvedStorage);
  if (stored.kind !== "value") {
    return {
      kind:
        stored.kind === "unavailable"
          ? "storage-unavailable"
          : "storage-failure",
    };
  }
  if (stored.value === null) return { kind: "absent" };
  const observedValue = invalidReceiptValues.get(receipt);
  if (
    observedValue === undefined ||
    stored.value !== observedValue
  ) {
    return { kind: "ownership-mismatch" };
  }

  try {
    resolvedStorage!.removeItem(SIGN_OUT_STORAGE_KEY);
  } catch {
    return { kind: "storage-failure" };
  }
  return { kind: "removed" };
}
