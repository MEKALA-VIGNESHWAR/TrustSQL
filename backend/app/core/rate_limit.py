"""Sliding-window API rate limiter with in-memory default and optional Redis backend."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status

logger = logging.getLogger("trustsql.rate_limit")


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating a single rate-limit request."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_s: int


class InMemoryRateLimitStore:
    """Thread-safe in-memory sliding-window store for single-instance & test deployments."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        """Initialize sliding-window store with an optional monotonic clock."""
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, window_s: float) -> RateLimitDecision:
        """Record a hit if below limit, else return rejection with Retry-After seconds."""
        now = self._clock()
        cutoff = now - window_s
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                oldest = dq[0]
                retry_after = max(1, math.ceil((oldest + window_s) - now))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_s=retry_after,
                )

            dq.append(now)
            remaining = max(0, limit - len(dq))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_s=0,
            )

    def reset(self) -> None:
        """Clear all recorded rate-limit windows (used by tests)."""
        with self._lock:
            self._buckets.clear()


class SlidingWindowRateLimiter:
    """Rate limiter supporting in-memory storage and optional Redis via REDIS_URL."""

    def __init__(
        self,
        redis_url: str = "",
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Create a rate limiter backed by Redis if available, else in-memory."""
        self._memory = InMemoryRateLimitStore(clock=clock)
        self._redis: Any | None = None
        if redis_url.strip():
            self._redis = self._try_connect_redis(redis_url.strip())

    @staticmethod
    def _try_connect_redis(redis_url: str) -> Any | None:
        """Attempt to initialize a Redis client when optional `redis` package is installed."""
        try:
            import redis  # type: ignore[import-not-found]

            client = redis.Redis.from_url(redis_url, decode_responses=True)
            client.ping()
            logger.info("SlidingWindowRateLimiter connected to Redis backend.")
            return client
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "REDIS_URL set but Redis unavailable (%s); falling back to in-memory limiter.",
                type(exc).__name__,
            )
            return None

    def check(self, key: str, limit: int, window_s: float) -> RateLimitDecision:
        """Evaluate rate limit for `key` within `window_s` seconds."""
        if self._redis is not None:
            try:
                now = time.time()
                cutoff = now - window_s
                rkey = f"trustsql:rl:{key}"
                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(rkey, 0, cutoff)
                pipe.zcard(rkey)
                _, current_count = pipe.execute()
                if int(current_count) >= limit:
                    oldest_items = self._redis.zrange(rkey, 0, 0, withscores=True)
                    oldest_ts = float(oldest_items[0][1]) if oldest_items else now
                    retry_after = max(1, math.ceil((oldest_ts + window_s) - now))
                    return RateLimitDecision(
                        allowed=False,
                        limit=limit,
                        remaining=0,
                        retry_after_s=retry_after,
                    )
                member = f"{now}:{time.perf_counter_ns()}"
                pipe = self._redis.pipeline()
                pipe.zadd(rkey, {member: now})
                pipe.expire(rkey, max(1, math.ceil(window_s)))
                pipe.execute()
                return RateLimitDecision(
                    allowed=True,
                    limit=limit,
                    remaining=max(0, limit - int(current_count) - 1),
                    retry_after_s=0,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Redis rate-limit check failed (%s); falling back to in-memory store.",
                    type(exc).__name__,
                )
        return self._memory.check(key, limit, window_s)

    def reset(self) -> None:
        """Clear in-memory buckets (used in tests)."""
        self._memory.reset()


def parse_rate_spec(spec: str, default_limit: int = 30, default_window_s: float = 60.0) -> tuple[int, float]:
    """Parse specs like '30/minute', '10/second', '500/hour' into (limit, window_s)."""
    raw = (spec or "").strip().lower()
    if "/" not in raw:
        return default_limit, default_window_s
    count_str, unit = raw.split("/", 1)
    try:
        limit = max(1, int(count_str.strip()))
    except ValueError:
        return default_limit, default_window_s
    unit_clean = unit.strip().rstrip("s")
    windows = {"second": 1.0, "minute": 60.0, "hour": 3600.0, "day": 86400.0}
    return limit, windows.get(unit_clean, default_window_s)


default_rate_limiter = SlidingWindowRateLimiter()


def rate_limit_dependency(
    bucket: str,
    *,
    limit: int,
    window_s: float = 60.0,
    limiter_instance: SlidingWindowRateLimiter | None = None,
) -> Callable[[Request], None]:
    """Return a FastAPI dependency enforcing `limit` requests per `window_s` with Retry-After."""
    active_limiter = limiter_instance or default_rate_limiter

    def _enforce(request: Request) -> None:
        client_host = request.client.host if request.client else "unknown"
        key = f"{bucket}:{client_host}"
        decision = active_limiter.check(key, limit=limit, window_s=window_s)
        if not decision.allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry after the indicated delay.",
                headers={
                    "Retry-After": str(decision.retry_after_s),
                    "X-RateLimit-Limit": str(decision.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

    return _enforce
