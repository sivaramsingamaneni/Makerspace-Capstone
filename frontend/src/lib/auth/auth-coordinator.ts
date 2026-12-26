export type AuthOperationKind =
  | "login"
  | "restoration"
  | "logout"
  | "recovery";

export class AuthOperationConflictError extends Error {
  readonly activeKind: AuthOperationKind;

  constructor(activeKind: AuthOperationKind) {
    super("An authentication operation is already in progress.");
    this.name = "AuthOperationConflictError";
    this.activeKind = activeKind;
  }
}

export class AuthOperationDisposedError extends Error {
  constructor() {
    super("The authentication operation owner is disposed.");
    this.name = "AuthOperationDisposedError";
  }
}

export class AuthOperationStaleError extends Error {
  constructor() {
    super("The authentication operation is no longer current.");
    this.name = "AuthOperationStaleError";
  }
}

export type AuthOperation = {
  id: number;
  kind: AuthOperationKind;
  owner: symbol;
  generation: number;
  signal: AbortSignal;
  isCurrent: () => boolean;
  isOwned: () => boolean;
  isReleased: () => boolean;
  assertCurrent: () => void;
  release: () => void;
};

export type AuthCoordinator = {
  activate: () => void;
  dispose: () => void;
  isActive: () => boolean;
  getGeneration: () => number;
  acquire: (
    kind: AuthOperationKind,
    options?: { signal?: AbortSignal },
  ) => AuthOperation;
};

type ActiveOperation = {
  id: number;
  kind: AuthOperationKind;
  owner: symbol;
  generation: number;
  controller: AbortController;
  settlementCallbacks: Set<() => void>;
};

let nextOperationId = 0;
let activeOperation: ActiveOperation | undefined;

export function createAuthCoordinator(): AuthCoordinator {
  let lifecycleGeneration = 0;
  let disposed = false;
  const owner = Symbol("auth-coordinator");

  function isCurrent(operation: ActiveOperation): boolean {
    return (
      !disposed &&
      !operation.controller.signal.aborted &&
      activeOperation?.id === operation.id &&
      activeOperation.owner === owner &&
      operation.generation === lifecycleGeneration
    );
  }

  function acquire(
    kind: AuthOperationKind,
    options: { signal?: AbortSignal } = {},
  ): AuthOperation {
    if (disposed) throw new AuthOperationDisposedError();
    if (activeOperation) {
      throw new AuthOperationConflictError(activeOperation.kind);
    }

    const controller = new AbortController();
    const externalSignal = options.signal;
    const abortFromCaller = () => controller.abort();

    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort();
      } else {
        externalSignal.addEventListener("abort", abortFromCaller, {
          once: true,
        });
      }
    }

    const operation: ActiveOperation = {
      id: ++nextOperationId,
      kind,
      owner,
    generation: lifecycleGeneration,
    controller,
      settlementCallbacks: new Set(),
    };
    activeOperation = operation;
    let released = false;

    return {
      id: operation.id,
      kind: operation.kind,
      owner: operation.owner,
      generation: operation.generation,
      signal: operation.controller.signal,
      isCurrent: () => isCurrent(operation),
      isOwned: () =>
        activeOperation?.id === operation.id &&
        activeOperation.owner === operation.owner,
      isReleased: () => released,
      assertCurrent: () => {
        if (!isCurrent(operation)) throw new AuthOperationStaleError();
      },
      release: () => {
        if (released) return;
        released = true;
        externalSignal?.removeEventListener("abort", abortFromCaller);

        if (
          activeOperation?.id === operation.id &&
          activeOperation.owner === operation.owner
        ) {
          activeOperation = undefined;
        }

        for (const callback of operation.settlementCallbacks) {
          operation.settlementCallbacks.delete(callback);
          callback();
        }
      },
    };
  }

  function activate(): void {
    disposed = false;
    lifecycleGeneration += 1;
  }

  function dispose(): void {
    disposed = true;
    lifecycleGeneration += 1;

    if (activeOperation?.owner === owner) {
      activeOperation.controller.abort();
    }
  }

  return {
    activate,
    dispose,
    isActive: () => activeOperation !== undefined,
    getGeneration: () => lifecycleGeneration,
    acquire,
  };
}

export function onAuthOperationSettled(callback: () => void): () => void {
  const operation = activeOperation;
  if (!operation) {
    callback();
    return () => undefined;
  }

  let subscribed = true;
  const settlementCallback = () => {
    if (!subscribed) return;
    subscribed = false;
    callback();
  };
  operation.settlementCallbacks.add(settlementCallback);

  return () => {
    subscribed = false;
    operation.settlementCallbacks.delete(settlementCallback);
  };
}
