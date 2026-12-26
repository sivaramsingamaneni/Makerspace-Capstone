import { ApiError } from "@/lib/api/errors";

export type Deferred<T> = {
  promise: Promise<T>;
  resolve: (value: T | PromiseLike<T>) => void;
  reject: (reason?: unknown) => void;
  readonly settled: boolean;
};

export function createDeferred<T>(): Deferred<T> {
  let resolvePromise: (value: T | PromiseLike<T>) => void = () => undefined;
  let rejectPromise: (reason?: unknown) => void = () => undefined;
  let settled = false;

  const promise = new Promise<T>((resolve, reject) => {
    resolvePromise = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    rejectPromise = (reason) => {
      if (settled) return;
      settled = true;
      reject(reason);
    };
  });

  promise.catch(() => undefined);

  return {
    promise,
    resolve: resolvePromise,
    reject: rejectPromise,
    get settled() {
      return settled;
    },
  };
}

export function createAbortAwareDeferred<T>(
  signal: AbortSignal,
): Deferred<T> {
  const deferred = createDeferred<T>();
  const onAbort = () => {
    deferred.reject(
      new ApiError("cancelled", "The deferred request was cancelled."),
    );
  };

  if (signal.aborted) {
    onAbort();
  } else {
    signal.addEventListener("abort", onAbort, { once: true });
    void deferred.promise.then(
      () => signal.removeEventListener("abort", onAbort),
      () => signal.removeEventListener("abort", onAbort),
    );
  }

  return deferred;
}
