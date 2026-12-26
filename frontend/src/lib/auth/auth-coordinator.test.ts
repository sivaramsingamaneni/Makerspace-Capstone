import { afterEach, describe, expect, it } from "vitest";
import {
  AuthOperationConflictError,
  AuthOperationDisposedError,
  AuthOperationStaleError,
  createAuthCoordinator,
  onAuthOperationSettled,
} from "./auth-coordinator";

const coordinators: ReturnType<typeof createAuthCoordinator>[] = [];

function coordinator() {
  const value = createAuthCoordinator();
  coordinators.push(value);
  return value;
}

afterEach(() => {
  for (const value of coordinators.splice(0)) value.dispose();
});

describe("authentication operation coordinator", () => {
  it("acquires a uniquely identified operation with its kind and owner", () => {
    const auth = coordinator();
    const operation = auth.acquire("login");

    expect(operation.id).toBeTypeOf("number");
    expect(operation.kind).toBe("login");
    expect(operation.owner).toBeTypeOf("symbol");
    expect(operation.generation).toBe(0);
    expect(operation.isCurrent()).toBe(true);

    operation.release();
  });

  it("rejects duplicate operations across operation kinds", () => {
    const auth = coordinator();
    const first = auth.acquire("login");

    expect(() => auth.acquire("restoration")).toThrow(
      AuthOperationConflictError,
    );
    expect(auth.isActive()).toBe(true);

    first.release();
  });

  it("releases only the operation that owns the shared lock", () => {
    const firstCoordinator = coordinator();
    const first = firstCoordinator.acquire("login");

    expect(() => coordinator().acquire("logout")).toThrow(
      AuthOperationConflictError,
    );

    first.release();
    const secondCoordinator = coordinator();
    const second = secondCoordinator.acquire("logout");

    first.release();
    expect(secondCoordinator.isActive()).toBe(true);
    expect(second.isCurrent()).toBe(true);

    second.release();
  });

  it("invalidates current operations when the lifecycle is disposed", () => {
    const auth = coordinator();
    const operation = auth.acquire("restoration");

    auth.dispose();

    expect(operation.signal.aborted).toBe(true);
    expect(operation.isCurrent()).toBe(false);
    expect(() => operation.assertCurrent()).toThrow(AuthOperationStaleError);

    operation.release();
  });

  it("rejects acquisition while disposed and permits it after activation", () => {
    const auth = coordinator();
    auth.dispose();

    expect(() => auth.acquire("login")).toThrow(AuthOperationDisposedError);

    auth.activate();
    const operation = auth.acquire("login");
    expect(operation.isCurrent()).toBe(true);
    operation.release();
  });

  it("invalidates the generation across activation and disposal replay", () => {
    const auth = coordinator();
    const first = auth.acquire("login");

    auth.dispose();
    auth.activate();

    expect(first.isCurrent()).toBe(false);
    expect(() => first.assertCurrent()).toThrow(AuthOperationStaleError);
    expect(() => auth.acquire("restoration")).toThrow(
      AuthOperationConflictError,
    );

    first.release();
    const second = auth.acquire("restoration");
    expect(second.generation).toBe(2);
    expect(second.isCurrent()).toBe(true);
    second.release();
  });

  it("aborts only work owned by the disposed coordinator", () => {
    const firstCoordinator = coordinator();
    const first = firstCoordinator.acquire("login");

    firstCoordinator.dispose();

    expect(first.signal.aborted).toBe(true);
    first.release();

    const secondCoordinator = coordinator();
    const second = secondCoordinator.acquire("recovery");
    expect(second.signal.aborted).toBe(false);
    expect(second.isCurrent()).toBe(true);
    second.release();
  });

  it("keeps the lock until asynchronous work explicitly releases it", () => {
    const auth = coordinator();
    const operation = auth.acquire("logout");

    expect(auth.isActive()).toBe(true);
    expect(() => auth.acquire("recovery")).toThrow(
      AuthOperationConflictError,
    );

    operation.release();

    const next = auth.acquire("recovery");
    expect(next.isCurrent()).toBe(true);
    next.release();
  });

  it("supports external cancellation without releasing prematurely", () => {
    const auth = coordinator();
    const controller = new AbortController();
    const operation = auth.acquire("recovery", {
      signal: controller.signal,
    });

    controller.abort();

    expect(operation.signal.aborted).toBe(true);
    expect(auth.isActive()).toBe(true);
    expect(operation.isCurrent()).toBe(false);

    operation.release();
    expect(auth.isActive()).toBe(false);
  });

  it("allows safe acquisition after prior work settles", () => {
    const auth = coordinator();
    const first = auth.acquire("login");
    first.release();

    const second = auth.acquire("restoration");
    expect(second.id).toBeGreaterThan(first.id);
    expect(second.isCurrent()).toBe(true);
    second.release();
  });

  it("runs settlement callbacks after the shared lock is released", () => {
    const auth = coordinator();
    const operation = auth.acquire("login");
    const settled: boolean[] = [];

    onAuthOperationSettled(() => {
      settled.push(auth.isActive());
    });
    operation.release();

    expect(settled).toEqual([false]);
  });

  it("supports cancellation of a pending settlement callback", () => {
    const auth = coordinator();
    const operation = auth.acquire("restoration");
    let called = false;

    const unsubscribe = onAuthOperationSettled(() => {
      called = true;
    });
    unsubscribe();
    operation.release();

    expect(called).toBe(false);
  });
});
