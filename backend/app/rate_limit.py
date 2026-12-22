"""Lightweight, dependency-free in-memory sliding-window rate limiter.

Limitations:
- State is stored per Python worker process and resets on restart/redeploy/sleep.
- Not shared across multiple workers or horizontally scaled instances.
- Keys on `request.client.host` without trusting arbitrary client-supplied
  forwarding headers (e.g., spoofable `X-Forwarded-For`). Behind a reverse proxy
  like Render, multiple end users may share the proxy IP unless uvicorn is
  configured with a trusted proxy allow-list.
- For multi-instance distributed rate limiting in production, place an edge
  rule (e.g., Cloudflare WAF/Rate Limiting) or shared store (e.g., Redis) in
  front of `/api/analyze`.
"""

from __future__ import annotations

from collections import deque
import math
import threading
import time


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window rate limiter."""

    def __init__(self, max_clients: int = 2048) -> None:
        self._max_clients = max(1, max_clients)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune_bucket(
        self, bucket: deque[float], cutoff: float
    ) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _evict_if_full(self, cutoff: float) -> None:
        if len(self._buckets) < self._max_clients:
            return
        stale_keys = [
            key
            for key, bucket in self._buckets.items()
            if not bucket or bucket[-1] <= cutoff
        ]
        for key in stale_keys:
            self._buckets.pop(key, None)

        if len(self._buckets) >= self._max_clients:
            # Drop the bucket whose most recent request is oldest.
            oldest_key = min(
                self._buckets,
                key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
            )
            self._buckets.pop(oldest_key, None)

    def check(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Record a request if under quota.

        Returns `(allowed, retry_after_seconds)`.
        """
        if max_requests <= 0 or window_seconds <= 0:
            return True, 0

        current = time.monotonic() if now is None else now
        cutoff = current - window_seconds
        normalized_key = (key or "unknown").strip() or "unknown"

        with self._lock:
            bucket = self._buckets.get(normalized_key)
            if bucket is not None:
                self._prune_bucket(bucket, cutoff)
                if not bucket:
                    self._buckets.pop(normalized_key, None)
                    bucket = None

            if bucket is not None and len(bucket) >= max_requests:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - current))
                return False, retry_after

            if bucket is None:
                self._evict_if_full(cutoff)
                bucket = deque()
                self._buckets[normalized_key] = bucket

            bucket.append(current)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


analyze_rate_limiter = SlidingWindowRateLimiter()
