import { afterEach, describe, expect, it } from "vitest";
import {
  createPendingSignOutIntent,
  evaluateMarkerAge,
  generateSignOutIntentId,
  readPersistedSignOutIntent,
  removeInvalidPersistedSignOutIntent,
  removePersistedSignOutIntent,
  SIGN_OUT_SCHEMA_VERSION,
  SIGN_OUT_STALE_THRESHOLD_MS,
  SIGN_OUT_STORAGE_KEY,
  type PersistedSignOutIntentV1,
  type SignOutStorage,
  updatePersistedSignOutIntent,
} from "./auth-signout-persistence";

const userId = "11111111-1111-4111-8111-111111111111";
const otherUserId = "22222222-2222-4222-8222-222222222222";

class MemoryStorage implements SignOutStorage {
  private readonly values = new Map<string, string>();
  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.values.set(key, value);
  }
  removeItem(key: string): void {
    this.values.delete(key);
  }
}

class ThrowingStorage implements SignOutStorage {
  constructor(private readonly operation: "get" | "set" | "remove") {}
  getItem(): string | null {
    if (this.operation === "get") throw new Error("storage unavailable");
    return null;
  }
  setItem(): void {
    if (this.operation === "set") throw new Error("storage unavailable");
  }
  removeItem(): void {
    if (this.operation === "remove") throw new Error("storage unavailable");
  }
}

class SeededThrowingRemovalStorage extends ThrowingStorage {
  constructor(private readonly storedValue: string) {
    super("remove");
  }
  override getItem(): string {
    return this.storedValue;
  }
}

function createMarker(
  storage: SignOutStorage,
  status: "pending" | "unresolved" | "confirmed" = "pending",
) {
  const result = createPendingSignOutIntent(userId, {
    storage,
    intentId: "intent-fixed-00000001",
    createdAt: 1_700_000_000_000,
  });
  expect(result.kind).toBe("created");
  if (result.kind !== "created") throw new Error("marker setup failed");
  if (status !== "pending") {
    const update = updatePersistedSignOutIntent(
      result.marker.intentId,
      status,
      storage,
    );
    expect(update.kind).toBe("updated");
  }
  return result.marker;
}

afterEach(() => {
  // This test file intentionally uses injected storage and never mutates globals.
});

describe("auth sign-out persistence", () => {
  it("creates and serializes only the permitted marker fields", () => {
    const storage = new MemoryStorage();
    const result = createPendingSignOutIntent(userId, {
      storage,
      intentId: "intent-fixed-00000001",
      createdAt: 1_700_000_000_000,
    });

    expect(result.kind).toBe("created");
    expect(storage.getItem(SIGN_OUT_STORAGE_KEY)).toBe(
      JSON.stringify({
        schemaVersion: SIGN_OUT_SCHEMA_VERSION,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: 1_700_000_000_000,
        userId,
      }),
    );
  });

  it("reads absent, fresh, and every supported lifecycle status", () => {
    const storage = new MemoryStorage();
    expect(readPersistedSignOutIntent(storage)).toEqual({ kind: "absent" });

    for (const status of ["pending", "unresolved", "confirmed"] as const) {
      const marker = createPendingSignOutIntent(userId, {
        storage,
        intentId: "intent-fixed-00000001",
        createdAt: Date.now(),
      });
      expect(marker.kind).toBe("created");
      if (marker.kind !== "created") throw new Error("marker setup failed");
      if (status !== "pending") {
        expect(
          updatePersistedSignOutIntent(marker.marker.intentId, status, storage)
            .kind,
        ).toBe("updated");
      }
      const result = readPersistedSignOutIntent(storage);
      expect(result.kind).toBe("present");
      if (result.kind === "present") {
        expect(result.marker.status).toBe(status);
        expect(result.age.kind).toBe("fresh");
      }
      storage.removeItem(SIGN_OUT_STORAGE_KEY);
    }
  });

  it.each([
    ["{", "malformed-json"],
    [JSON.stringify(null), "not-an-object"],
    [JSON.stringify({ schemaVersion: 2 }), "missing-fields"],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: 1_700_000_000_000,
      }),
      "missing-fields",
    ],
    [
      JSON.stringify({
        schemaVersion: 2,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: 1_700_000_000_000,
        userId,
      }),
      "unsupported-schema",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "short",
        status: "pending",
        createdAt: 1_700_000_000_000,
        userId,
      }),
      "invalid-intent-id",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "unknown",
        createdAt: 1_700_000_000_000,
        userId,
      }),
      "invalid-status",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: -1,
        userId,
      }),
      "invalid-created-at",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: Number.POSITIVE_INFINITY,
        userId,
      }),
      "invalid-created-at",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: Date.now() + 10 * 60 * 1000,
        userId,
      }),
      "invalid-created-at",
    ],
    [
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: 1_700_000_000_000,
        userId: "not-a-uuid",
      }),
      "invalid-user-id",
    ],
  ])("classifies invalid marker data: %s", (value, reason) => {
    const storage = new MemoryStorage();
    storage.setItem(SIGN_OUT_STORAGE_KEY, value);
    expect(readPersistedSignOutIntent(storage)).toMatchObject({
      kind: "invalid",
      reason,
    });
  });

  it("rejects unexpected fields without exposing the stored value", () => {
    const storage = new MemoryStorage();
    storage.setItem(
      SIGN_OUT_STORAGE_KEY,
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "pending",
        createdAt: 1_700_000_000_000,
        userId,
        password: "synthetic-secret-must-not-be-returned",
      }),
    );
    const result = readPersistedSignOutIntent(storage);
    expect(result).toMatchObject({ kind: "invalid", reason: "unexpected-fields" });
    expect(JSON.stringify(result)).not.toContain("synthetic-secret");
  });

  it("removes an invalid marker only when its observed entry is unchanged", () => {
    const storage = new MemoryStorage();
    const raw = "{malformed";
    storage.setItem(SIGN_OUT_STORAGE_KEY, raw);
    storage.setItem("unrelated.key", "preserve-me");
    const read = readPersistedSignOutIntent(storage);
    expect(read.kind).toBe("invalid");
    if (read.kind !== "invalid") throw new Error("invalid marker setup failed");

    expect(
      removeInvalidPersistedSignOutIntent(read.receipt, storage),
    ).toEqual({ kind: "removed" });
    expect(storage.getItem(SIGN_OUT_STORAGE_KEY)).toBeNull();
    expect(storage.getItem("unrelated.key")).toBe("preserve-me");
  });

  it("rejects invalid-marker cleanup after the observed entry changes", () => {
    const storage = new MemoryStorage();
    storage.setItem(SIGN_OUT_STORAGE_KEY, "{malformed");
    const read = readPersistedSignOutIntent(storage);
    expect(read.kind).toBe("invalid");
    if (read.kind !== "invalid") throw new Error("invalid marker setup failed");

    storage.setItem(SIGN_OUT_STORAGE_KEY, "changed");
    expect(
      removeInvalidPersistedSignOutIntent(read.receipt, storage),
    ).toEqual({ kind: "ownership-mismatch" });
    expect(storage.getItem(SIGN_OUT_STORAGE_KEY)).toBe("changed");
  });

  it("classifies stale boundaries without deleting the marker", () => {
    const now = Date.now();
    expect(
      evaluateMarkerAge(
        { createdAt: now - SIGN_OUT_STALE_THRESHOLD_MS + 1 },
        now,
      ).kind,
    ).toBe("fresh");
    expect(
      evaluateMarkerAge(
        { createdAt: now - SIGN_OUT_STALE_THRESHOLD_MS },
        now,
      ).kind,
    ).toBe("stale");

    const storage = new MemoryStorage();
    const marker = createPendingSignOutIntent(userId, {
      storage,
      intentId: "intent-fixed-00000001",
      createdAt: now,
    });
    expect(marker.kind).toBe("created");
    const stored = JSON.parse(storage.getItem(SIGN_OUT_STORAGE_KEY)!);
    stored.createdAt = now - SIGN_OUT_STALE_THRESHOLD_MS;
    storage.setItem(SIGN_OUT_STORAGE_KEY, JSON.stringify(stored));
    expect(readPersistedSignOutIntent(storage).kind).toBe("present");
    expect(storage.getItem(SIGN_OUT_STORAGE_KEY)).not.toBeNull();
  });

  it("updates a matching marker while preserving identity and creation time", () => {
    const storage = new MemoryStorage();
    const marker = createMarker(storage);
    const result = updatePersistedSignOutIntent(
      marker.intentId,
      "unresolved",
      storage,
    );
    expect(result).toEqual({
      kind: "updated",
      marker: { ...marker, status: "unresolved" },
    });
    const read = readPersistedSignOutIntent(storage);
    expect(read.kind).toBe("present");
    if (read.kind === "present") {
      expect(read.marker.userId).toBe(userId);
      expect(read.marker.createdAt).toBe(marker.createdAt);
    }
  });

  it("rejects mismatched ownership and cannot remove a newer marker", () => {
    const storage = new MemoryStorage();
    createMarker(storage);
    expect(
      updatePersistedSignOutIntent("intent-other-00000001", "confirmed", storage),
    ).toEqual({ kind: "ownership-mismatch" });
    expect(
      removePersistedSignOutIntent("intent-other-00000001", storage),
    ).toEqual({ kind: "ownership-mismatch" });
    expect(readPersistedSignOutIntent(storage).kind).toBe("present");
  });

  it("does not let a new marker replace an existing marker", () => {
    const storage = new MemoryStorage();
    const original = createMarker(storage, "unresolved");
    const replacement = createPendingSignOutIntent(otherUserId, {
      storage,
      intentId: "intent-newer-00000001",
    });
    expect(replacement).toEqual({ kind: "ownership-mismatch" });
    const current = readPersistedSignOutIntent(storage);
    expect(current.kind).toBe("present");
    if (current.kind === "present") {
      expect(current.marker.intentId).toBe(original.intentId);
      expect(current.marker.userId).toBe(userId);
      expect(current.marker.createdAt).toBe(original.createdAt);
    }
  });

  it("rejects invalid lifecycle transitions", () => {
    const storage = new MemoryStorage();
    const marker = createMarker(storage, "confirmed");
    expect(
      updatePersistedSignOutIntent(marker.intentId, "pending", storage),
    ).toEqual({ kind: "invalid-transition" });
    expect(
      updatePersistedSignOutIntent(marker.intentId, "unresolved", storage),
    ).toEqual({ kind: "invalid-transition" });
  });

  it("removes only a matching marker", () => {
    const storage = new MemoryStorage();
    const marker = createMarker(storage);
    expect(removePersistedSignOutIntent(marker.intentId, storage)).toEqual({
      kind: "removed",
    });
    expect(readPersistedSignOutIntent(storage)).toEqual({ kind: "absent" });
  });

  it("classifies storage access, read, write, and removal failures", () => {
    expect(readPersistedSignOutIntent()).toEqual({
      kind: "storage-unavailable",
    });
    expect(readPersistedSignOutIntent(new ThrowingStorage("get"))).toEqual({
      kind: "storage-failure",
    });
    expect(
      createPendingSignOutIntent(userId, {
        storage: new ThrowingStorage("set"),
        intentId: "intent-fixed-00000001",
      }),
    ).toEqual({ kind: "storage-failure" });

    const storage = new SeededThrowingRemovalStorage(
      JSON.stringify({
        schemaVersion: 1,
        intentId: "intent-fixed-00000001",
        status: "confirmed",
        createdAt: Date.now(),
        userId,
      }),
    );
    const marker: PersistedSignOutIntentV1 = {
      schemaVersion: 1,
      intentId: "intent-fixed-00000001",
      status: "confirmed",
      createdAt: Date.now(),
      userId,
    };
    expect(removePersistedSignOutIntent(marker.intentId, storage)).toEqual({
      kind: "storage-failure",
    });
  });

  it("rejects invalid creation inputs and never overwrites identity", () => {
    const storage = new MemoryStorage();
    expect(
      createPendingSignOutIntent(otherUserId, {
        storage,
        intentId: "intent-fixed-00000001",
      }).kind,
    ).toBe("created");
    expect(
      createPendingSignOutIntent("invalid-user-id", { storage }),
    ).toEqual({ kind: "invalid-input", field: "user-id" });
    expect(
      createPendingSignOutIntent(userId, {
        storage,
        intentId: "short",
      }),
    ).toEqual({ kind: "invalid-input", field: "intent-id" });

    const read = readPersistedSignOutIntent(storage);
    expect(read.kind).toBe("present");
    if (read.kind === "present") expect(read.marker.userId).toBe(otherUserId);
  });

  it("generates unique opaque intent identifiers", () => {
    const first = generateSignOutIntentId();
    const second = generateSignOutIntentId();
    expect(first).not.toBe(second);
    expect(first).toMatch(/^[A-Za-z0-9][A-Za-z0-9._~-]{15,127}$/);
    expect(second).toMatch(/^[A-Za-z0-9][A-Za-z0-9._~-]{15,127}$/);
  });

  it("executes without browser globals and persists no prohibited fields", () => {
    const storage = new MemoryStorage();
    const result = createPendingSignOutIntent(userId, {
      storage,
      intentId: "intent-fixed-00000001",
    });
    expect(result.kind).toBe("created");
    const serialized = storage.getItem(SIGN_OUT_STORAGE_KEY)!;
    expect(serialized).not.toMatch(
      /password|csrf|role|permission|email|session|token/i,
    );
  });
});
