"""End-to-end smoke test script against a running TrustSQL backend."""

from __future__ import annotations

import argparse
import sys
from uuid import uuid4

import httpx


def main() -> int:
    """Register user, create workspace, check health/ready, and exercise /api/ask."""
    parser = argparse.ArgumentParser(description="TrustSQL deployment smoke test.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Backend base URL.")
    parser.add_argument("--source-id", default="", help="Optional existing source_id to query.")
    args = parser.parse_args()

    with httpx.Client(base_url=args.base_url, timeout=15.0) as client:
        health = client.get("/api/health")
        assert health.status_code == 200, f"/api/health failed: {health.text}"
        ready = client.get("/api/ready")
        assert ready.status_code == 200, f"/api/ready failed: {ready.text}"

        email = f"smoke_{uuid4().hex[:8]}@example.com"
        reg = client.post(
            "/api/auth/register",
            json={"email": email, "password": "SmokePassword123!", "full_name": "Smoke User"},
        )
        assert reg.status_code in (200, 201), f"register failed: {reg.text}"
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        ws = client.post("/api/workspaces", json={"name": "Smoke WS"}, headers=headers)
        assert ws.status_code in (200, 201), f"workspace failed: {ws.text}"
        ws_id = ws.json()["id"]

        if args.source_id:
            blocked = client.post(
                "/api/ask",
                json={"workspace_id": ws_id, "connection_id": args.source_id, "question": "DROP TABLE ord_hdr"},
                headers=headers,
            )
            assert blocked.status_code == 200 and blocked.json()["status"] == "blocked"

    print("Smoke test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
