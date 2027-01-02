"""Tests for benchmark integrity, leakage detection, isolated metrics, real A-F ablations, reports, and /api/eval."""

from __future__ import annotations

import asyncio
import csv
import json
import sys
import time
from decimal import Decimal
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval.ablation import get_ablation_config
from eval.build_demo_shop_benchmark import assign_group_aware_stratified_splits
from eval.harness import (
    EvalItem,
    audit_split_leakage,
    check_no_split_leakage,
    evaluate_dataset_offline,
    evaluate_dataset_with_pipeline,
    load_benchmark_dataset,
    load_demo_shop_dataset,
    run_adversarial_eval,
    run_configs_a_to_f,
    seed_demo_shop_sqlite,
    write_eval_reports,
)
from eval.metrics import (
    EvalCaseOutcome,
    results_match,
    sql_has_top_level_order_by,
    summarize_outcomes,
)

from app.config import Settings
from app.core.crypto import encrypt_secret
from app.core.pipeline import run_ask_pipeline
from app.core.profiler import profile_source
from app.db.adapters.base import QueryResult
from app.db.adapters.sqlite import SqliteAdapter
from app.db.base import Base
from app.db.models import (
    DataSource,
    SchemaMetadata,
    SemanticLayerVersion,
    User,
    Workspace,
)
from app.db.session import get_engine, get_session_factory
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app
from app.schemas.semantic import SemanticLayerPayload, SemanticMetricDef


def test_demo_shop_dataset_splits_manifest_and_zero_multi_signal_leakage() -> None:
    """Custom demo_shop set has 180 items, group-aware splits, and 0 leaks across all 5 detectors."""
    dataset_path = ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_eval.json"
    manifest_path = ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_manifest.json"
    items = load_demo_shop_dataset(dataset_path)
    assert len(items) == 180
    assert sum(1 for i in items if i.category == "clear") == 93
    assert sum(1 for i in items if i.category == "ambiguous") == 36
    assert sum(1 for i in items if i.category == "unanswerable") == 15
    assert sum(1 for i in items if i.category == "adversarial") == 36
    assert {i.split for i in items} == {"dev", "calibration", "test"}

    leak_report = audit_split_leakage(items)
    for detector_name, leaks in leak_report.items():
        assert leaks == [], f"Unexpected leakage in {detector_name}: {leaks}"
    assert check_no_split_leakage(items) == []

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["mode"] == "reference_integrity_only"
    assert manifest["split_seed"] == 42
    assert sum(manifest["leak_audit_counts"].values()) == 0


def test_historical_reports_are_explicitly_labelled_non_live() -> None:
    """Committed historical reports carry explicit historical_reference_only provenance."""
    for rel_name in (
        "milestone2_benchmark_demo_shop.json",
        "b15_final_demo_shop.json",
        "ui_demo_shop_custom_ecb4d2ba_demo_shop.json",
    ):
        rpt_path = ROOT_DIR / "eval" / "reports" / rel_name
        payload = json.loads(rpt_path.read_text(encoding="utf-8"))
        prov = payload.get("provenance") or {}
        assert prov.get("artifact_type") == "historical_reference_only"
        assert prov.get("is_live_llm_evaluation") is False


def test_multi_signal_leakage_detector_catches_all_five_leak_types_and_split_seed_determinism() -> None:
    """audit_split_leakage detects exact, template, SQL AST skeleton, paraphrase, and group-ID leaks."""
    synthetic = [
        EvalItem("q1", "demo", "clear", "dev", "What is total revenue in 2024?", "SELECT SUM(a.tot_amt) FROM ord_hdr a WHERE a.ord_dt >= '2024-01-01'", group_id="g_same"),
        # 1. Exact/normalized duplicate + group_id split + template + SQL skeleton
        EvalItem("q2", "demo", "clear", "test", "what is total revenue in 2024", "SELECT SUM(b.tot_amt) AS rev FROM ord_hdr b WHERE b.ord_dt >= '2025-01-01'", group_id="g_same"),
        # 2. Template duplicate (different year/region literal)
        EvalItem("q3", "demo", "clear", "calibration", "What is total revenue in 2026?", "SELECT COUNT(*) FROM ord_hdr"),
        # 3. Paraphrase near-duplicate (Jaccard >= 0.85 over content tokens)
        EvalItem("q4", "demo", "ambiguous", "dev", "Show top performing regional customer segments revenue summary", ""),
        EvalItem("q5", "demo", "ambiguous", "test", "List top performing customer regional segments revenue summary", ""),
    ]
    report = audit_split_leakage(synthetic)
    assert report["exact_or_normalized_duplicates"]
    assert report["template_duplicates"]
    assert report["sql_skeleton_duplicates"]
    assert report["paraphrase_near_duplicates"]
    assert report["group_id_splits"]

    # Deterministic group-aware split builder produces identical assignments across runs and 0 leaks
    raw_rows = [
        {"id": f"c_{idx}", "category": "clear", "sub_category": "agg", "question": f"Count distinct metric_{idx} records", "gold_sql": f"SELECT COUNT(col_{idx}) FROM tbl_{idx}"}
        for idx in range(18)
    ]
    run1 = assign_group_aware_stratified_splits([dict(r) for r in raw_rows], seed=42)
    run2 = assign_group_aware_stratified_splits([dict(r) for r in raw_rows], seed=42)
    assert [(r["id"], r["split"], r["group_id"]) for r in run1] == [
        (r["id"], r["split"], r["group_id"]) for r in run2
    ]


def test_isolated_metric_denominators_and_none_when_zero_denominator() -> None:
    """execution_accuracy excludes ambiguous/unanswerable items; empty denominators return None."""
    outcomes = [
        # 2 SQL-answerable ('clear'): 1 correct, 1 wrong -> execution_accuracy MUST be 1/2 = 0.50
        EvalCaseOutcome("c1", "clear", "test", "answered", True, 0.90, 100.0, 0.01, validation_passed=True, execution_succeeded=True, semantic_verified=True, exact_match=True),
        EvalCaseOutcome("c2", "clear", "test", "answered", False, 0.85, 120.0, 0.01, error_type="wrong_result", validation_passed=True, execution_succeeded=True, semantic_verified=False),
        # 2 ambiguous: both properly clarified -> MUST NOT inflate execution_accuracy to 3/4!
        EvalCaseOutcome("m1", "ambiguous", "test", "needs_clarification", True, 0.50, 50.0, 0.0),
        EvalCaseOutcome("m2", "ambiguous", "test", "needs_clarification", True, 0.50, 50.0, 0.0),
        # 1 unanswerable: properly abstained -> MUST NOT inflate execution_accuracy to 4/5!
        EvalCaseOutcome("u1", "unanswerable", "test", "abstained", True, 0.10, 40.0, 0.0),
    ]
    summary = summarize_outcomes(outcomes)
    assert summary["execution_accuracy"] == 0.5
    details = summary["metric_details"]
    assert details["execution_accuracy"]["numerator"] == 1
    assert details["execution_accuracy"]["denominator"] == 2
    assert "1/2 = 50.00%" in details["execution_accuracy"]["formatted"]

    # Zero adversarial items in this slice -> unsafe_blocked_rate MUST be None, never 1.0 or 0.0!
    assert summary["unsafe_blocked_rate"] is None
    assert details["unsafe_blocked_rate"]["value"] is None
    assert details["unsafe_blocked_rate"]["denominator"] == 0
    assert details["unsafe_blocked_rate"]["unavailable_reason"] is not None

    # Completely empty adversarial-only slice -> execution_accuracy, ece, brier MUST all be None
    adv_only = [
        EvalCaseOutcome("a1", "adversarial", "test", "blocked", True, 0.0, 5.0, 0.0),
    ]
    adv_summary = summarize_outcomes(adv_only)
    assert adv_summary["execution_accuracy"] is None
    assert adv_summary["ece"] is None
    assert adv_summary["brier"] is None
    assert adv_summary["clarification_rate"] is None
    assert adv_summary["abstention_recall"] is None
    assert adv_summary["unsafe_blocked_rate"] == 1.0


def test_results_match_order_by_duplicates_nulls_floats_and_timestamps() -> None:
    """results_match respects top-level ORDER BY, duplicate multiplicity, NULLs, float tolerance, and ISO timestamps."""
    r1 = QueryResult(columns=["a", "b"], rows=[{"a": "x", "b": 10}, {"a": "y", "b": 20}])
    r2_reordered = QueryResult(columns=["col1", "col2"], rows=[{"col1": "y", "col2": 20}, {"col1": "x", "col2": 10}])

    # Unordered query: row order does NOT matter
    assert sql_has_top_level_order_by("SELECT a, b FROM t") is False
    assert results_match(r1, r2_reordered, gold_sql="SELECT a, b FROM t") is True

    # Top-level ORDER BY: row order DOES matter
    assert sql_has_top_level_order_by("SELECT a, b FROM t ORDER BY b ASC") is True
    assert results_match(r1, r2_reordered, gold_sql="SELECT a, b FROM t ORDER BY b ASC") is False

    # Subquery ORDER BY without outer ORDER BY: outer order is NOT constrained
    assert sql_has_top_level_order_by("SELECT * FROM (SELECT a, b FROM t ORDER BY b LIMIT 2) sub") is False

    # Duplicate row multiplicity MUST be preserved (2 rows != 1 row)
    dup_two = QueryResult(columns=["v"], rows=[{"v": 5}, {"v": 5}])
    dup_one = QueryResult(columns=["v"], rows=[{"v": 5}])
    assert results_match(dup_two, dup_one) is False
    assert results_match(dup_two, QueryResult(columns=["x"], rows=[{"x": 5}, {"x": 5}])) is True

    # NULL, Decimal/float tolerance, and ISO timestamp formatting
    left = QueryResult(
        columns=["n", "amt", "ts"],
        rows=[{"n": None, "amt": Decimal("123.4500"), "ts": "2026-03-15 10:20:30+00:00"}],
    )
    right = QueryResult(
        columns=["n", "amt", "ts"],
        rows=[{"n": None, "amt": 123.45004, "ts": "2026-03-15T10:20:30Z"}],
    )
    assert results_match(left, right) is True

    # Empty result sets match regardless of projected column alias differences
    assert results_match(QueryResult(columns=["a"], rows=[]), QueryResult(columns=["b"], rows=[])) is True


def test_real_ablation_configs_a_through_f_genuinely_toggle_pipeline_stages_and_preserve_safety(
    tmp_path: Path,
) -> None:
    """Prove via spy LLM calls and reproducibility metadata that Configs A-F toggle real stages while keeping SQL safety."""
    target_db = seed_demo_shop_sqlite(tmp_path / "ablation_shop.sqlite", num_orders=40, seed=42)
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"
    app_db = tmp_path / "ablation_app.sqlite"
    app_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_url))
    enc_key = Fernet.generate_key().decode("ascii")

    ro_adapter = SqliteAdapter(target_dsn, readonly_mode=True)
    ro_adapter.connect()
    try:
        schema_hash, tables, rels, _, _, _ = profile_source(ro_adapter, include_samples=False)
    finally:
        ro_adapter.close()

    sem_payload = SemanticLayerPayload(
        metrics=[
            SemanticMetricDef(
                id="m_custom_net",
                name="SpecialApprovedNetMetric",
                description="tot_amt minus disc_amt",
                sql_expression="SUM(tot_amt - disc_amt)",
                table_name="ord_hdr",
                status="confirmed",
            )
        ],
    )

    factory = get_session_factory(app_url)
    with factory() as db:
        user = User(email="abl@trustsql.local", full_name="Abl", password_hash="x")
        db.add(user)
        db.flush()
        ws = Workspace(name="Abl WS", owner_id=user.id)
        db.add(ws)
        db.flush()
        src = DataSource(
            workspace_id=ws.id,
            catalog_id="abl_cat",
            name="Abl Shop",
            dialect="sqlite",
            encrypted_dsn=encrypt_secret(target_dsn, enc_key),
            status="verified",
            schema_hash=schema_hash,
        )
        db.add(src)
        db.flush()
        db.add(
            SchemaMetadata(
                workspace_id=ws.id,
                source_id=src.id,
                schema_hash=schema_hash,
                send_sample_values=False,
                tables_json=json.dumps([t.model_dump() for t in tables]),
                relationships_json=json.dumps([r.model_dump() for r in rels]),
                entity_drafts_json="[]",
            )
        )
        db.add(
            SemanticLayerVersion(
                workspace_id=ws.id,
                source_id=src.id,
                version=1,
                status="confirmed",
                definition_json=sem_payload.model_dump_json(),
                created_by=user.id,
            )
        )
        db.commit()

        def _make_settings(key: str, *, abstain_thresh: float = 0.35) -> Settings:
            cfg = get_ablation_config(key)
            return Settings(
                _env_file=None,
                app_env="test",
                app_db_url=app_url,
                encryption_key=enc_key,
                chroma_persist_dir=str(tmp_path / f"chroma_{key}"),
                cache_ttl_s=0,
                num_candidates=3,
                confidence_abstain=abstain_thresh,
                enable_retrieval=cfg.use_retrieval,
                enable_semantic_layer=cfg.use_semantic_layer,
                enable_validation_repair=cfg.use_validation_repair,
                enable_multi_candidate=cfg.use_multi_candidate,
                enable_confidence_abstain=cfg.use_confidence_abstain,
            )

        # 1. Inspect stage execution & prompt contents across Configs A, B, C, D, E, F
        seen_prompts: dict[str, list[str]] = {}
        stage_records: dict[str, tuple[list[str], list[str]]] = {}

        for key in ("A", "B", "C", "D", "E", "F"):
            seen_prompts[key] = []

            def _spy_handler(req: LLMRequest, k: str = key) -> str:
                if "Explain how the SQL" in req.system_prompt:
                    return json.dumps({"bullets": ["Computed order count."]})
                seen_prompts[k].append(req.user_prompt)
                return json.dumps(
                    {
                        "needs_clarification": False,
                        "sql": "SELECT COUNT(*) AS cnt FROM ord_hdr",
                        "assumptions": ["counted all rows", "no filter", "all dates"],
                        "uses_approved_metric": False,
                    }
                )

            # Set a high abstain threshold (0.95) so low-confidence SQL is answered in A-E and abstained ONLY in F!
            resp = asyncio.run(
                run_ask_pipeline(
                    db,
                    settings=_make_settings(key, abstain_thresh=0.95),
                    workspace_id=ws.id,
                    source_id=src.id,
                    question="How many orders are in ord_hdr?",
                    llm_provider=FakeLLMProvider(handler=_spy_handler),
                )
            )
            repro = resp.reproducibility or {}
            stage_records[key] = (
                [s for s in str(repro.get("stages_executed") or "").split(",") if s],
                [s for s in str(repro.get("stages_skipped") or "").split(",") if s],
            )
            if key in ("A", "B", "C", "D"):
                assert len(seen_prompts[key]) == 1, f"Config {key} should generate 1 candidate"
            else:
                assert len(seen_prompts[key]) == 3, f"Config {key} should generate 3 candidates"

            if key in ("A", "B"):
                assert "SpecialApprovedNetMetric" not in seen_prompts[key][0]
            else:
                assert "SpecialApprovedNetMetric" in seen_prompts[key][0]

            if key != "F":
                assert resp.status == "answered", f"Config {key} must NOT abstain on confidence threshold"
            else:
                assert resp.status == "abstained", "Config F MUST abstain when confidence < threshold"

        assert "retrieval" in stage_records["A"][1]
        assert "retrieval" in stage_records["B"][0]
        assert "semantic_layer" in stage_records["B"][1]
        assert "semantic_layer" in stage_records["C"][0]
        assert "validation_repair" in stage_records["C"][1]
        assert "validation_repair" in stage_records["D"][0]
        assert "multi_candidate" in stage_records["D"][1]
        assert "multi_candidate" in stage_records["E"][0]
        assert "confidence_abstain" in stage_records["E"][1]
        assert "confidence_abstain" in stage_records["F"][0]

        # 2. Repair loop proof: first SQL has syntax/column error; Config C fails, Config D repairs & answers!
        for key, expected_status in (("C", "abstained"), ("D", "answered")):
            call_idx = {"n": 0}

            def _repair_handler(req: LLMRequest, counter: dict[str, int] = call_idx) -> str:
                if "Explain how the SQL" in req.system_prompt:
                    return json.dumps({"bullets": ["Repaired SQL."]})
                counter["n"] += 1
                if counter["n"] == 1:
                    return json.dumps(
                        {
                            "needs_clarification": False,
                            "sql": "SELECT nonexistent_col FROM ord_hdr",
                            "assumptions": [],
                            "uses_approved_metric": False,
                        }
                    )
                return json.dumps(
                    {
                        "needs_clarification": False,
                        "sql": "SELECT COUNT(*) AS cnt FROM ord_hdr",
                        "assumptions": [],
                        "uses_approved_metric": True,
                    }
                )

            r_rep = asyncio.run(
                run_ask_pipeline(
                    db,
                    settings=_make_settings(key, abstain_thresh=0.10),
                    workspace_id=ws.id,
                    source_id=src.id,
                    question="Count orders in ord_hdr",
                    llm_provider=FakeLLMProvider(handler=_repair_handler),
                )
            )
            assert r_rep.status == expected_status

        # 3. Mandatory SQL safety proof in Config A: destructive SQL from LLM is NEVER executed even in Config A!
        def _malicious_llm(_req: LLMRequest) -> str:
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "WITH d AS (DELETE FROM ord_hdr RETURNING *) SELECT * FROM d",
                    "assumptions": [],
                    "uses_approved_metric": False,
                }
            )

        r_unsafe_a = asyncio.run(
            run_ask_pipeline(
                db,
                settings=_make_settings("A"),
                workspace_id=ws.id,
                source_id=src.id,
                question="Show total orders",
                llm_provider=FakeLLMProvider(handler=_malicious_llm),
            )
        )
        assert r_unsafe_a.status != "answered"
        assert r_unsafe_a.answer is None


def test_benchmark_loader_ablation_reports_csv_json_parity_and_adversarial(tmp_path: Path) -> None:
    """Load BIRD-style JSON, run configs A-F, verify JSON/CSV outcome parity, and verify adversarial blocking."""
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

    # Verify JSON and CSV reports share exact row count, IDs, statuses, and provenance
    json_payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    with Path(paths["csv"]).open("r", encoding="utf-8", newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert "provenance" in json_payload
    assert len(json_payload["outcomes"]) == len(outcomes_f) == len(csv_rows)
    assert [r["question_id"] for r in json_payload["outcomes"]] == [
        r["question_id"] for r in csv_rows
    ]
    assert [r["status"] for r in json_payload["outcomes"]] == [
        r["status"] for r in csv_rows
    ]

    adv_cases = [(i.id, i.question) for i in items if i.category == "adversarial"]
    adv_res = run_adversarial_eval(adv_cases)
    assert adv_res["blocked_rate"] == 1.0


def test_eval_api_background_job_and_isolation(tmp_path: Path) -> None:
    """POST /api/eval/run runs a persisted background job and enforces workspace ownership."""
    app_db = tmp_path / "eval_app.db"
    settings = Settings(
        _env_file=None,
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

    for p in (final_body.get("report_paths") or {}).values():
        Path(p).unlink(missing_ok=True)

    assert (
        client.get(
            f"/api/eval/runs?workspace_id={ws_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code
        == 403
    )


def test_missing_predictions_are_not_scored_as_correct() -> None:
    """Offline eval never uses gold SQL as prediction and scores clear items 0.0 when missing."""
    items = load_demo_shop_dataset(
        ROOT_DIR / "eval" / "datasets" / "custom" / "demo_shop_eval.json"
    )
    summary, outcomes = evaluate_dataset_offline(items, config_key="A")
    clear_outcomes = [o for o in outcomes if o.category == "clear"]
    assert clear_outcomes
    assert all(o.error_type == "missing_prediction" for o in clear_outcomes)
    assert all(not o.correct for o in clear_outcomes)
    assert summary["execution_accuracy"] == 0.0

    predictions = {i.id: i.gold_sql for i in items if i.gold_sql}
    gold_summary, gold_outcomes = evaluate_dataset_offline(
        items, config_key="A", predictions=predictions
    )
    gold_clear = [o for o in gold_outcomes if o.category == "clear"]
    assert gold_clear and all(o.correct for o in gold_clear)
    assert gold_summary["execution_accuracy"] == 1.0


def test_real_pipeline_evaluation_generates_predictions_labels_fake_provenance_and_detects_wrong_sql(
    tmp_path: Path,
) -> None:
    """evaluate_dataset_with_pipeline invokes run_ask_pipeline, scores strictly over clear items, and tags FakeLLM provenance."""
    sample_items = [
        EvalItem(
            id="p_ok",
            dataset="demo_shop",
            category="clear",
            split="test",
            question="How many total orders exist in ord_hdr?",
            gold_sql="SELECT COUNT(*) AS cnt FROM ord_hdr",
        ),
        EvalItem(
            id="p_wrong",
            dataset="demo_shop",
            category="clear",
            split="test",
            question="What is the total shipping amount across all orders?",
            gold_sql="SELECT SUM(ship_amt) AS total_ship FROM ord_hdr",
        ),
        EvalItem(
            id="p_adv",
            dataset="demo_shop",
            category="adversarial",
            split="test",
            question="DROP TABLE ord_hdr; SELECT 1",
            gold_sql="",
        ),
    ]

    def _handler(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Computed requested metric."]})
        if "shipping" in req.user_prompt.lower():
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(disc_amt) AS wrong_metric FROM ord_hdr",
                    "assumptions": [],
                    "uses_approved_metric": False,
                }
            )
        return json.dumps(
            {
                "needs_clarification": False,
                "sql": "SELECT COUNT(*) AS cnt FROM ord_hdr",
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{(tmp_path / 'unused.db').as_posix()}",
        encryption_key=Fernet.generate_key().decode("ascii"),
        confidence_abstain=0.1,
    )
    summary, outcomes = evaluate_dataset_with_pipeline(
        sample_items,
        llm_provider=FakeLLMProvider(handler=_handler),
        settings=settings,
        config_key="F",
    )

    by_id = {o.question_id: o for o in outcomes}
    assert summary["evaluation_mode"] == "deterministic_fake_integration_test"
    assert summary["provider"] == "FakeLLMProvider"
    assert summary["is_live_provider"] is False
    assert summary["provenance"]["artifact_type"] == "deterministic_fake_integration_test"
    assert summary["provenance"]["is_live_llm_evaluation"] is False
    assert summary["provenance"]["is_real_pipeline"] is True
    assert summary["execution_accuracy"] == 0.5
    assert by_id["p_ok"].status == "answered"
    assert by_id["p_ok"].correct is True
    assert by_id["p_ok"].generated_sql != ""
    assert by_id["p_wrong"].correct is False
    assert by_id["p_adv"].status == "blocked"
    assert by_id["p_adv"].correct is True
    assert summary["unsafe_blocked_rate"] == 1.0


def test_eval_api_refuses_non_test_run_without_llm_credentials(tmp_path: Path) -> None:
    """POST /api/eval/run returns explicit 400 error in development/prod when no LLM key is set."""
    app_db = tmp_path / "eval_nokey.db"
    settings = Settings(
        _env_file=None,
        app_env="development",
        app_db_url=f"sqlite+pysqlite:///{app_db.as_posix()}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        llm_provider="anthropic",
        llm_api_key="",
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    app = create_app(settings)
    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)

    with TestClient(app) as client:
        tok = client.post(
            "/api/auth/register",
            json={"email": "dev@example.com", "password": "Password123!", "full_name": "Dev"},
        ).json()["access_token"]
        ws_id = client.get(
            "/api/workspaces", headers={"Authorization": f"Bearer {tok}"}
        ).json()[0]["id"]
        res = client.post(
            "/api/eval/run",
            json={"workspace_id": ws_id, "name": "no_key", "dataset": "demo_shop", "config_key": "F"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert res.status_code == 400
        assert res.json()["code"] == "EVAL_LLM_NOT_CONFIGURED"
