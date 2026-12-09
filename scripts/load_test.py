"""Lightweight concurrent load test reporting p50, p95 latency, and error rate."""

from __future__ import annotations

import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import httpx


def _hit(client: httpx.Client, url: str) -> tuple[float, bool]:
    t0 = time.perf_counter()
    try:
        r = client.get(url)
        dt = (time.perf_counter() - t0) * 1000.0
        return dt, r.status_code < 400
    except Exception:
        dt = (time.perf_counter() - t0) * 1000.0
        return dt, False


def main() -> None:
    """Run concurrent requests against a running TrustSQL instance and print p50/p95."""
    parser = argparse.ArgumentParser(description="TrustSQL lightweight load test.")
    parser.add_argument("--url", default="http://127.0.0.1:8000/api/health")
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()

    with httpx.Client(timeout=10.0) as client:
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            results = list(pool.map(lambda _: _hit(client, args.url), range(args.requests)))

    latencies = sorted(lat for lat, _ in results)
    errors = sum(1 for _, ok in results if not ok)
    p50 = statistics.median(latencies)
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    print(
        f"requests={args.requests} concurrency={args.concurrency} "
        f"p50_ms={p50:.2f} p95_ms={p95:.2f} error_rate={errors / len(results):.4f}"
    )


if __name__ == "__main__":
    main()
