"""Complete 12-step End-to-End Platform Workflow Test (Milestone 8 / Section 15).

Covers the entire Universal Business Intelligence Platform lifecycle:
1. Register & login
2. Create a workspace
3. Upload a ZIP containing related CSV and XLSX datasets
4. Inspect imported tables and preview rows
5. Confirm inferred relationships (user_confirmed)
6. Ask a business question in natural language
7. Generate, AST-validate, and semantically verify SQL
8. View tabular/chart results and confidence breakdown
9. Save query & chart widget to a BI dashboard
10. Reopen and execute the dashboard with live AST date filters
11. Schedule an analytics report with threshold alert and execute immediately
12. Verify RBAC permissions with a second VIEWER user and cross-tenant isolation with a third user
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import Workbook  # type: ignore[import-untyped]

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.db.base import Base
from app.db.session import get_engine
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app


def _make_xlsx(sheet_title: str, headers: list[str], rows: list[list[object]]) -> bytes:
    """Create an in-memory .xlsx workbook."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_title
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Build an in-memory .zip archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename, content in entries:
            zf.writestr(filename, content)
    return buf.getvalue()


def test_complete_12_step_universal_bi_platform_workflow(tmp_path: Path) -> None:
    """Execute the full 12-step TrustSQL enterprise BI workflow end-to-end."""
    app_db = tmp_path / "e2e_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    outbox_dir = tmp_path / "e2e_outbox"
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-12-step-e2e-suite-32",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
        upload_staging_dir=str(tmp_path / "uploads"),
        report_outbox_dir=str(outbox_dir),
    )

    def _e2e_llm_handler(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps(
                {
                    "bullets": [
                        "Joined orders to customers on cust_id and summed gross order_amount for 2026 by customer segment."
                    ]
                }
            )
        return json.dumps(
            {
                "needs_clarification": False,
                "clarification_question": None,
                "clarification_options": [],
                "sql": (
                    "SELECT c.segment, SUM(o.order_amount) AS gross_revenue "
                    "FROM orders o "
                    "JOIN customers c ON o.cust_id = c.cust_id "
                    "WHERE o.order_date >= '2026-01-01' AND o.order_date <= '2026-12-31' "
                    "GROUP BY c.segment "
                    "ORDER BY gross_revenue DESC"
                ),
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    fake_llm = FakeLLMProvider(handler=_e2e_llm_handler)
    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    with TestClient(app) as client:
        # ------------------------------------------------------------------
        # Step 1: Register & Login
        # ------------------------------------------------------------------
        reg_owner = client.post(
            "/api/auth/register",
            json={
                "email": "founder@acme.io",
                "full_name": "Acme Founder",
                "password": "StrongPassword123!",
            },
        )
        assert reg_owner.status_code == 201, reg_owner.text

        login_owner = client.post(
            "/api/auth/login",
            json={"email": "founder@acme.io", "password": "StrongPassword123!"},
        )
        assert login_owner.status_code == 200, login_owner.text
        h_owner = {"Authorization": f"Bearer {login_owner.json()['access_token']}"}

        # Register second user (future VIEWER) and third user (outsider)
        tok_viewer = client.post(
            "/api/auth/register",
            json={
                "email": "stakeholder@acme.io",
                "full_name": "Board Viewer",
                "password": "StrongPassword123!",
            },
        ).json()["access_token"]
        h_viewer = {"Authorization": f"Bearer {tok_viewer}"}

        tok_outsider = client.post(
            "/api/auth/register",
            json={
                "email": "outsider@othercorp.io",
                "full_name": "External User",
                "password": "StrongPassword123!",
            },
        ).json()["access_token"]
        h_outsider = {"Authorization": f"Bearer {tok_outsider}"}

        # ------------------------------------------------------------------
        # Step 2: Create a Workspace
        # ------------------------------------------------------------------
        ws_resp = client.post(
            "/api/workspaces",
            json={"name": "Acme Revenue Analytics"},
            headers=h_owner,
        )
        assert ws_resp.status_code == 201, ws_resp.text
        ws_id = ws_resp.json()["id"]

        # ------------------------------------------------------------------
        # Step 3: Upload a ZIP with related CSV and XLSX datasets
        # ------------------------------------------------------------------
        customers_csv = (
            b"cust_id,customer_name,segment\n"
            b"1,Apex Retail,Enterprise\n"
            b"2,Beacon Labs,Enterprise\n"
            b"3,Cedar Studio,SMB\n"
        )
        orders_xlsx = _make_xlsx(
            "Orders",
            ["order_id", "cust_id", "order_date", "order_amount"],
            [
                [101, 1, "2026-01-15", 1200.0],
                [102, 2, "2026-02-10", 800.0],
                [103, 3, "2026-03-05", 450.0],
            ],
        )
        order_items_csv = (
            b"item_id,order_id,sku,quantity\n"
            b"1001,101,PRO-PLAN,2\n"
            b"1002,102,PRO-PLAN,1\n"
            b"1003,103,STARTER,3\n"
        )
        zip_bytes = _make_zip(
            [
                ("customers.csv", customers_csv),
                ("orders.xlsx", orders_xlsx),
                ("order_items.csv", order_items_csv),
            ]
        )

        zip_resp = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload-zip",
            files={"file": ("company_data.zip", zip_bytes, "application/zip")},
            headers=h_owner,
        )
        assert zip_resp.status_code == 201, zip_resp.text
        zip_body = zip_resp.json()
        dataset_id = zip_body["dataset"]["id"]
        source_id = zip_body["source_id"]
        assert {t["name"] for t in zip_body["tables"]} == {
            "customers",
            "orders",
            "order_items",
        }

        # ------------------------------------------------------------------
        # Step 4: Inspect imported tables & preview rows
        # ------------------------------------------------------------------
        ds_detail = client.get(
            f"/api/workspaces/{ws_id}/datasets/{dataset_id}",
            headers=h_owner,
        )
        assert ds_detail.status_code == 200, ds_detail.text
        assert ds_detail.json()["dataset"]["status"] == "imported"

        preview_orders = client.get(
            f"/api/workspaces/{ws_id}/datasets/{dataset_id}/preview?table_name=orders",
            headers=h_owner,
        )
        assert preview_orders.status_code == 200, preview_orders.text
        assert preview_orders.json()["total_rows"] == 3
        assert "order_amount" in preview_orders.json()["columns"]

        # ------------------------------------------------------------------
        # Step 5: Confirm relationships (origin = user_confirmed)
        # ------------------------------------------------------------------
        detected_rels = zip_body["relationships"]
        rel_tuples = {
            (r["from_table"], r["from_column"], r["to_table"], r["to_column"])
            for r in detected_rels
        }
        assert ("orders", "cust_id", "customers", "cust_id") in rel_tuples

        confirm_resp = client.put(
            f"/api/workspaces/{ws_id}/datasets/{dataset_id}/relationships",
            json={
                "relationships": [
                    {
                        "from_table": "orders",
                        "from_column": "cust_id",
                        "to_table": "customers",
                        "to_column": "cust_id",
                        "cardinality": "many_to_one",
                        "confirmed": True,
                    },
                    {
                        "from_table": "order_items",
                        "from_column": "order_id",
                        "to_table": "orders",
                        "to_column": "order_id",
                        "cardinality": "many_to_one",
                        "confirmed": True,
                    },
                ]
            },
            headers=h_owner,
        )
        assert confirm_resp.status_code == 200, confirm_resp.text
        confirmed_origins = {r["origin"] for r in confirm_resp.json()}
        assert confirmed_origins == {"user_confirmed"}

        # ------------------------------------------------------------------
        # Steps 6, 7, 8: Ask business question -> Validate & Verify -> View Results
        # ------------------------------------------------------------------
        ask_resp = client.post(
            "/api/ask",
            json={
                "workspace_id": ws_id,
                "connection_id": source_id,
                "question": "What was gross revenue by customer segment in 2026?",
            },
            headers=h_owner,
        )
        assert ask_resp.status_code == 200, ask_resp.text
        ask_body = ask_resp.json()
        assert ask_body["status"] == "answered"
        assert ask_body["semantic_verification"]["verified"] is True
        assert ask_body["confidence"]["score"] > 0.5
        assert ask_body["answer"]["row_count"] == 2
        assert ask_body["answer"]["rows"][0]["segment"] == "Enterprise"
        assert ask_body["answer"]["rows"][0]["gross_revenue"] == 2000.0
        assert set(ask_body["tables_used"]) == {"customers", "orders"}

        # ------------------------------------------------------------------
        # Step 9: Save chart to a BI Dashboard
        # ------------------------------------------------------------------
        sq_resp = client.post(
            f"/api/workspaces/{ws_id}/saved-queries",
            json={
                "source_id": source_id,
                "query_log_id": ask_body["query_log_id"],
                "name": "Gross Revenue by Segment",
                "question": "What was gross revenue by customer segment in 2026?",
                "sql": ask_body["sql"],
                "default_chart_type": "bar",
                "date_column": "order_date",
            },
            headers=h_owner,
        )
        assert sq_resp.status_code == 201, sq_resp.text
        saved_query_id = sq_resp.json()["id"]

        dash_resp = client.post(
            f"/api/workspaces/{ws_id}/dashboards",
            json={
                "name": "2026 Executive Revenue Board",
                "description": "Segment revenue performance",
                "is_shared": True,
            },
            headers=h_owner,
        )
        assert dash_resp.status_code == 201, dash_resp.text
        dash_id = dash_resp.json()["id"]

        widget_resp = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets",
            json={
                "title": "Gross Revenue by Segment",
                "widget_type": "bar",
                "saved_query_id": saved_query_id,
                "width_cols": 6,
                "chart_config": {"x_key": "segment", "y_key": "gross_revenue", "date_column": "order_date"},
            },
            headers=h_owner,
        )
        assert widget_resp.status_code == 201, widget_resp.text
        assert widget_resp.json()["result"]["row_count"] == 2

        # ------------------------------------------------------------------
        # Step 10: Reopen the Dashboard & execute live with AST date filter
        # ------------------------------------------------------------------
        reopened = client.get(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}",
            headers=h_owner,
        )
        assert reopened.status_code == 200, reopened.text
        assert len(reopened.json()["widgets"]) == 1

        filtered_exec = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/execute",
            json={"date_from": "2026-02-01", "date_to": "2026-03-31"},
            headers=h_owner,
        )
        assert filtered_exec.status_code == 200, filtered_exec.text
        # Feb + Mar orders: Beacon Labs (800, Enterprise) and Cedar Studio (450, SMB)
        filtered_rows = filtered_exec.json()["widgets"][0]["result"]["rows"]
        by_seg = {r["segment"]: r["gross_revenue"] for r in filtered_rows}
        assert by_seg == {"Enterprise": 800.0, "SMB": 450.0}

        # ------------------------------------------------------------------
        # Step 11: Schedule a Report with Alert & Execute Immediately
        # ------------------------------------------------------------------
        rep_resp = client.post(
            f"/api/workspaces/{ws_id}/reports",
            json={
                "name": "Weekly Executive Revenue Digest",
                "target_type": "dashboard",
                "dashboard_id": dash_id,
                "frequency": "weekly",
                "timezone": "UTC",
                "hour_local": 8,
                "minute_local": 0,
                "day_of_week": 0,
                "recipients": ["execs@acme.io"],
                "alert_condition": {"operator": "gt", "threshold": 1500},
                "enabled": True,
            },
            headers=h_owner,
        )
        assert rep_resp.status_code == 201, rep_resp.text
        rep_id = rep_resp.json()["id"]

        run_rep = client.post(
            f"/api/workspaces/{ws_id}/reports/{rep_id}/run",
            headers=h_owner,
        )
        assert run_rep.status_code == 200, run_rep.text
        assert run_rep.json()["status"] == "succeeded"
        assert run_rep.json()["alert_triggered"] is True
        assert len(list(outbox_dir.glob("report_*.json"))) == 1

        # ------------------------------------------------------------------
        # Step 12: Verify RBAC Permissions with Second User & Cross-Tenant Isolation
        # ------------------------------------------------------------------
        # Invite stakeholder@acme.io as VIEWER
        add_member = client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "stakeholder@acme.io", "role": "VIEWER"},
            headers=h_owner,
        )
        assert add_member.status_code == 201, add_member.text

        # VIEWER CAN view shared dashboard, execute dashboard read-only, and list reports
        assert (
            client.get(f"/api/workspaces/{ws_id}/dashboards/{dash_id}", headers=h_viewer).status_code
            == 200
        )
        assert (
            client.get(f"/api/workspaces/{ws_id}/reports", headers=h_viewer).status_code
            == 200
        )

        # VIEWER CANNOT edit dashboard, upload datasets, run Ask queries, trigger reports, or manage members
        assert (
            client.patch(
                f"/api/workspaces/{ws_id}/dashboards/{dash_id}",
                json={"name": "Hijacked Name"},
                headers=h_viewer,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/workspaces/{ws_id}/datasets/upload-zip",
                files={"file": ("x.zip", zip_bytes, "application/zip")},
                headers=h_viewer,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/ask",
                json={
                    "workspace_id": ws_id,
                    "connection_id": source_id,
                    "question": "What was gross revenue by customer segment in 2026?",
                },
                headers=h_viewer,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/workspaces/{ws_id}/reports/{rep_id}/run",
                headers=h_viewer,
            ).status_code
            == 403
        )

        # Uninvited third user (cross-tenant) CANNOT read or touch anything in ws_id
        assert (
            client.get(f"/api/workspaces/{ws_id}/dashboards/{dash_id}", headers=h_outsider).status_code
            in (403, 404)
        )
        assert (
            client.get(f"/api/workspaces/{ws_id}/reports", headers=h_outsider).status_code
            in (403, 404)
        )
        assert (
            client.get(f"/api/workspaces/{ws_id}/datasets/{dataset_id}", headers=h_outsider).status_code
            in (403, 404)
        )
