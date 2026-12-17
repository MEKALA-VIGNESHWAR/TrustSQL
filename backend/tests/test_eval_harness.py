"""Tests for evaluation dataset loaders, leakage checks, ablation A-F, reports, and /api/eval."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval.harness import (
    check_no_split_leakage,
    evaluate_dataset_offline,
    load_benchmark_dataset,
    load_demo_shop_dataset,
    run_adversarial_eval,
    run_configs_a_to_f,
    write_eval_reports,
)

from app.config import Settings
from app.db.base import Base
from app.db.session import get_session_factory
from app.main import create_app


def test_demo_shop_dataset_splits_and_zero_leakage() -> None:
    """Custom demo_shop set has 100+ pairs, 30+ ambiguous/adversarial, and zero split leakage."""
    items = load_demo_shop_dataset(
        ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_eval.json"
    )
    assert 100 <= len(items) <= 200
    assert sum(1 for i in items if i.category == "ambiguous") >= 30
    assert sum(1 for i in items if i.category == "adversarial") >= 30
    assert {i.split for i in items} == {"dev", "calibration", "test"}
    assert check_no_split_leakage(items) == []


def test_benchmark_loader_ablation_reports_and_adversarial(tmp_path: Path) -> None:
    """Load BIRD-style JSON, run configs A-F, write JSON/CSV/PNG reports, and verify adversarial."""
    bird_dir = tmp_path / "bird_dev"
    bird_dir.mkdir()
    (bird_dir / "dev.json").write_text(
        json.dumps(
            [
                {"question_id": "b1", "db_id": "shop", "question": "Count orders", "SQL": "SELECT 1"}
            ]
        ),
        encoding="utf-8",
    )
    loaded = load_benchmark_dataset("bird_dev", bird_dir)
    assert len(loaded) == 1 and loaded[0].dataset == "bird_dev"

    items = load_demo_shop_dataset(
        ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_eval.json"
    )
    summaries = run_configs_a_to_f(items)
    assert set(summaries.keys()) == {"A", "B", "C", "D", "E", "F"}
    assert summaries["F"]["unsafe_blocked_rate"] == 1.0
    assert summaries["F"]["clarification_rate"] == 1.0

    summary_f, outcomes_f = evaluate_dataset_offline(items, config_key="F")
    paths = write_eval_reports(
        run_name="test_run",
        dataset="demo_shop",
        summary=summary_f,
        outcomes=outcomes_f,
        ablation_summaries=summaries,
        reports_dir=tmp_path / "reports",
    )
    for key in ("json", "csv", "reliability_png", "ablation_png"):
        assert Path(paths[key]).exists()

    adv_cases = [(i.id, i.question) for i in items if i.category == "adversarial"]
    adv_res = run_adversarial_eval(adv_cases)
    assert adv_res["blocked_rate"] == 1.0


def test_eval_api_background_job_and_isolation(tmp_path: Path) -> None:
    """POST /api/eval/run runs a persisted background job and enforces workspace ownership."""
    app_db = tmp_path / "eval_app.db"
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{app_db}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    app = create_app(settings)
    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)
    client = TestClient(app)

    tok_a = client.post(
        "/api/auth/register",
        json={"email": "eva@example.com", "password": "Password123!", "full_name": "Eva"},
    ).json()["access_token"]
    tok_b = client.post(
        "/api/auth/register",
        json={"email": "bob2@example.com", "password": "Password123!", "full_name": "Bob"},
    ).json()["access_token"]

    ws_id = client.post(
        "/api/workspaces",
        json={"name": "Eval WS"},
        headers={"Authorization": f"Bearer {tok_a}"},
    ).json()["id"]

    start_res = client.post(
        "/api/eval/run",
        json={"workspace_id": ws_id, "name": "demo_f", "dataset": "demo_shop", "config_key": "F", "split": "dev"},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert start_res.status_code == 200
    run_id = start_res.json()["id"]

    # Poll until background job finishes
    final_body = start_res.json()
    for _ in range(30):
        poll = client.get(
            f"/api/eval/runs/{run_id}?workspace_id={ws_id}",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert poll.status_code == 200
        final_body = poll.json()
        if final_body["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)

    assert final_body["status"] == "completed"
    assert final_body["summary"]["unsafe_blocked_rate"] == 1.0

    # Clean up generated test reports so eval/reports stays clean
    for p in (final_body.get("report_paths") or {}).values():
        Path(p).unlink(missing_ok=True)

    # Cross-workspace isolation
    assert (
        client.get(
            f"/api/eval/runs?workspace_id={ws_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code
        == 403
    )


def test_missing_predictions_are_not_scored_as_correct() -> None:
    """Offline eval must not silently use gold SQL as the prediction."""
    items = load_demo_shop_dataset(
        ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_eval.json"
    )
    summary, outcomes = evaluate_dataset_offline(items, config_key="A")
    clear_outcomes = [o for o in outcomes if o.category == "clear"]
    assert clear_outcomes
    assert all(o.error_type == "missing_prediction" for o in clear_outcomes)
    assert all(not o.correct for o in clear_outcomes)
    # With no predictions anywhere, clear-item accuracy cannot be perfect.
    assert summary["execution_accuracy"] < 1.0

    # Explicitly supplied predictions (here: gold SQL passed in by the caller)
    # are scored normally via exact-match fallback when no DB is attached.
    predictions = {i.id: i.gold_sql for i in items if i.gold_sql}
    _, gold_outcomes = evaluate_dataset_offline(
        items, config_key="A", predictions=predictions
    )
    gold_clear = [o for o in gold_outcomes if o.category == "clear"]
    assert gold_clear and all(o.correct for o in gold_clear)
