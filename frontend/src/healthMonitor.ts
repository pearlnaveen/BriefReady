export type ApiHealth = "checking" | "waking" | "online" | "offline";

export const DEFAULT_HEALTH_TIMEOUT_MS = 90_000;
export const DEFAULT_HEALTH_RETRY_DELAYS_MS = [2_000, 5_000, 10_000] as const;

export interface HealthProbeOptions {
  retryDelaysMs?: readonly number[];
  signal?: AbortSignal;
  onStateChange?: (state: ApiHealth) => void;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
}

function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }

    const onAbort = () => {
      globalThis.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };

    const timer = globalThis.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);

    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

/**
 * Probe backend health with bounded backoff so Render Free cold starts show
 * "waking" instead of flashing "offline" after a single timeout or transient error.
 */
export async function probeHealthWithRetries(
  checkFn: (signal?: AbortSignal) => Promise<unknown>,
  options: HealthProbeOptions = {}
): Promise<ApiHealth> {
  const retryDelaysMs = options.retryDelaysMs ?? DEFAULT_HEALTH_RETRY_DELAYS_MS;
  const maxAttempts = retryDelaysMs.length + 1;
  const sleep = options.sleep ?? defaultSleep;
  const { signal, onStateChange } = options;

  onStateChange?.("checking");

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    if (signal?.aborted) {
      return "checking";
    }

    try {
      await checkFn(signal);
      if (signal?.aborted) {
        return "checking";
      }
      onStateChange?.("online");
      return "online";
    } catch (err) {
      if (signal?.aborted || (isAbortError(err) && signal?.aborted)) {
        return "checking";
      }

      const hasMoreAttempts = attempt < maxAttempts - 1;
      if (!hasMoreAttempts) {
        onStateChange?.("offline");
        return "offline";
      }

      onStateChange?.("waking");
      try {
        await sleep(retryDelaysMs[attempt], signal);
      } catch {
        return "checking";
      }
    }
  }

  onStateChange?.("offline");
  return "offline";
}

export interface HealthCheckCoordinator {
  start: () => Promise<ApiHealth>;
  markOnline: () => void;
  dispose: () => void;
}

/**
 * Coordinate health checks so overlapping requests never occur and a successful
 * API response immediately promotes state to "online" and cancels stale retries.
 */
export function createHealthCheckCoordinator(
  checkFn: (signal?: AbortSignal) => Promise<unknown>,
  onStateChange: (state: ApiHealth) => void,
  options: Omit<HealthProbeOptions, "signal" | "onStateChange"> = {}
): HealthCheckCoordinator {
  let activePromise: Promise<ApiHealth> | null = null;
  let activeController: AbortController | null = null;
  let disposed = false;

  const abortActive = () => {
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
  };

  return {
    start(): Promise<ApiHealth> {
      if (disposed) {
        return Promise.resolve("checking");
      }
      if (activePromise) {
        return activePromise;
      }

      const controller = new AbortController();
      activeController = controller;

      const promise = probeHealthWithRetries(checkFn, {
        ...options,
        signal: controller.signal,
        onStateChange: (state) => {
          if (!disposed && !controller.signal.aborted) {
            onStateChange(state);
          }
        },
      }).finally(() => {
        if (activePromise === promise) {
          activePromise = null;
        }
        if (activeController === controller) {
          activeController = null;
        }
      });

      activePromise = promise;
      return promise;
    },

    markOnline(): void {
      abortActive();
      activePromise = null;
      if (!disposed) {
        onStateChange("online");
      }
    },

    dispose(): void {
      disposed = true;
      abortActive();
      activePromise = null;
    },
  };
}
