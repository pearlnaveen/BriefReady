import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  DEFAULT_HEALTH_RETRY_DELAYS_MS,
  DEFAULT_HEALTH_TIMEOUT_MS,
  createHealthCheckCoordinator,
  probeHealthWithRetries,
} from "./healthMonitor.ts";

describe("healthMonitor", () => {
  it("uses a 90s cold-start friendly default timeout and bounded backoff", () => {
    assert.equal(DEFAULT_HEALTH_TIMEOUT_MS, 90_000);
    assert.deepEqual([...DEFAULT_HEALTH_RETRY_DELAYS_MS], [2_000, 5_000, 10_000]);
  });

  it("handles slow initial response without marking offline", async () => {
    const states = [];
    const result = await probeHealthWithRetries(
      async () => {
        await new Promise((r) => setTimeout(r, 25));
        return { status: "ok" };
      },
      {
        retryDelaysMs: [1, 2],
        sleep: async () => {},
        onStateChange: (s) => states.push(s),
      }
    );

    assert.equal(result, "online");
    assert.deepEqual(states, ["checking", "online"]);
  });

  it("transitions checking -> waking -> online on temporary failure recovery", async () => {
    const states = [];
    const delays = [];
    let calls = 0;

    const result = await probeHealthWithRetries(
      async () => {
        calls += 1;
        if (calls < 3) {
          throw new Error("timeout / cold start 503");
        }
        return { status: "ok" };
      },
      {
        retryDelaysMs: [2000, 5000, 10000],
        sleep: async (ms) => {
          delays.push(ms);
        },
        onStateChange: (s) => states.push(s),
      }
    );

    assert.equal(result, "online");
    assert.equal(calls, 3);
    assert.deepEqual(delays, [2000, 5000]);
    assert.deepEqual(states, ["checking", "waking", "waking", "online"]);
  });

  it("reports offline only after all bounded retries fail", async () => {
    const states = [];
    const delays = [];
    let calls = 0;

    const result = await probeHealthWithRetries(
      async () => {
        calls += 1;
        throw new Error("connection refused");
      },
      {
        retryDelaysMs: [2000, 5000, 10000],
        sleep: async (ms) => {
          delays.push(ms);
        },
        onStateChange: (s) => states.push(s),
      }
    );

    assert.equal(result, "offline");
    assert.equal(calls, 4);
    assert.deepEqual(delays, [2000, 5000, 10000]);
    assert.deepEqual(states, ["checking", "waking", "waking", "waking", "offline"]);
  });

  it("prevents overlapping health-check requests", async () => {
    let calls = 0;
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });

    const states = [];
    const coordinator = createHealthCheckCoordinator(
      async () => {
        calls += 1;
        await gate;
        return { status: "ok" };
      },
      (s) => states.push(s),
      { retryDelaysMs: [10], sleep: async () => {} }
    );

    const p1 = coordinator.start();
    const p2 = coordinator.start();
    assert.equal(p1, p2);
    release();
    const [r1, r2] = await Promise.all([p1, p2]);
    assert.equal(r1, "online");
    assert.equal(r2, "online");
    assert.equal(calls, 1);
  });

  it("cancels pending retries when markOnline is called after successful analyze", async () => {
    const states = [];
    let calls = 0;

    const coordinator = createHealthCheckCoordinator(
      async () => {
        calls += 1;
        throw new Error("cold start");
      },
      (s) => states.push(s),
      {
        retryDelaysMs: [500, 1000],
        sleep: (ms, signal) =>
          new Promise((resolve, reject) => {
            const t = setTimeout(resolve, ms);
            signal?.addEventListener("abort", () => {
              clearTimeout(t);
              reject(new DOMException("Aborted", "AbortError"));
            });
          }),
      }
    );

    const probePromise = coordinator.start();
    await new Promise((r) => setTimeout(r, 15));
    coordinator.markOnline();
    await probePromise;

    assert.equal(calls, 1);
    assert.equal(states[states.length - 1], "online");
    assert.equal(states.includes("offline"), false);
  });

  it("stops retrying cleanly when disposed", async () => {
    const states = [];
    let calls = 0;

    const coordinator = createHealthCheckCoordinator(
      async () => {
        calls += 1;
        throw new Error("still waking");
      },
      (s) => states.push(s),
      {
        retryDelaysMs: [500, 1000],
        sleep: (ms, signal) =>
          new Promise((resolve, reject) => {
            const t = setTimeout(resolve, ms);
            signal?.addEventListener("abort", () => {
              clearTimeout(t);
              reject(new DOMException("Aborted", "AbortError"));
            });
          }),
      }
    );

    const p = coordinator.start();
    await new Promise((r) => setTimeout(r, 15));
    coordinator.dispose();
    await p;

    assert.equal(calls, 1);
    assert.equal(states.includes("offline"), false);
  });
});
