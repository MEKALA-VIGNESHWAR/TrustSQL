"""Unit tests for sliding-window rate limiter, Retry-After headers, and Redis fallback."""

from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.rate_limit import (
    SlidingWindowRateLimiter,
    parse_rate_spec,
    rate_limit_dependency,
)


def test_sliding_window_enforces_limit_and_resets_after_window() -> None:
    """Requests within limit pass, excess requests return Retry-After, and expiry resets."""
    now = {"t": 100.0}
    rl = SlidingWindowRateLimiter(clock=lambda: now["t"])

    d1 = rl.check("ask:1.2.3.4", limit=2, window_s=60.0)
    d2 = rl.check("ask:1.2.3.4", limit=2, window_s=60.0)
    d3 = rl.check("ask:1.2.3.4", limit=2, window_s=60.0)

    assert d1.allowed is True and d1.remaining == 1
    assert d2.allowed is True and d2.remaining == 0
    assert d3.allowed is False and d3.remaining == 0
    assert d3.retry_after_s == 60

    # Different key is isolated
    other = rl.check("ask:9.9.9.9", limit=2, window_s=60.0)
    assert other.allowed is True

    # After window elapses, requests are allowed again
    now["t"] = 161.0
    d4 = rl.check("ask:1.2.3.4", limit=2, window_s=60.0)
    assert d4.allowed is True and d4.remaining == 1


def test_fastapi_rate_limit_dependency_returns_429_with_retry_after() -> None:
    """FastAPI dependency returns HTTP 429 with Retry-After and X-RateLimit headers."""
    rl = SlidingWindowRateLimiter()
    app = FastAPI()

    @app.get(
        "/limited",
        dependencies=[Depends(rate_limit_dependency("ask", limit=2, window_s=30.0, limiter_instance=rl))],
    )
    def limited_endpoint() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/limited").status_code == 200
        assert client.get("/limited").status_code == 200
        r3 = client.get("/limited")
        assert r3.status_code == 429
        assert int(r3.headers["Retry-After"]) >= 1
        assert r3.headers["X-RateLimit-Limit"] == "2"
        assert r3.headers["X-RateLimit-Remaining"] == "0"


def test_redis_url_graceful_fallback_and_rate_spec_parser() -> None:
    """Unreachable Redis URL falls back cleanly to in-memory limiter; rate specs parse accurately."""
    rl = SlidingWindowRateLimiter(redis_url="redis://127.0.0.1:6399/0")
    assert rl.check("uploads:client1", limit=1, window_s=10.0).allowed is True
    assert rl.check("uploads:client1", limit=1, window_s=10.0).allowed is False

    assert parse_rate_spec("30/minute") == (30, 60.0)
    assert parse_rate_spec("10/second") == (10, 1.0)
    assert parse_rate_spec("500/hour") == (500, 3600.0)
    assert parse_rate_spec("invalid") == (30, 60.0)
