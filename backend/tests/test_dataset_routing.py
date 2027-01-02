"""Tests for centralized dataset registry, per-case SQLite DB routing, API/CLI consistency, and report integrity."""

from __future__ import annotations

import csv
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval.harness import (
    EvalItem,
    evaluate_dataset_with_pipeline,
    run_cli,
    write_eval_reports,
)
from eval.metrics import EvalCaseOutcome
from eval.registry import DatasetSpec, EvalDatasetError, resolve_dataset

from app.config import Settings
from app.db.base import Base
from app.db.session import get_session_factory
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app


def _create_sqlite_db(path: Path, ddl_and_dml: str) -> Path:
    """Create a temporary SQLite database with the given DDL/DML statements."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(ddl_and_dml)
        conn.commit()
    return path


def _build_two_db_benchmark(base_dir: Path, dataset_name: str) -> Path:
    """Create a BIRD/Spider-style multi-database benchmark directory with two distinct schemas."""
    _create_sqlite_db(
        base_dir / "database" / "hr_db" / "hr_db.sqlite",
        """
        CREATE TABLE employees (emp_id INTEGER PRIMARY KEY, dept TEXT, salary REAL);
        INSERT INTO employees VALUES (1, 'Eng', 120000.0), (2, 'Eng', 140000.0), (3, 'Sales', 90000.0);
        """,
    )
    _create_sqlite_db(
        base_dir / "database" / "inv_db" / "inv_db.sqlite",
        """
        CREATE TABLE warehouses (wh_id INTEGER PRIMARY KEY, city TEXT, stock_units INTEGER);
        INSERT INTO warehouses VALUES (10, 'Austin', 400), (20, 'Boston', 650);
        """,
    )
    rows = [
        {
            "question_id": f"{dataset_name}_hr_1",
            "db_id": "hr_db",
            "split": "dev",
            "category": "clear",
            "question": "What is the total salary of all employees?",
            "SQL": "SELECT SUM(salary) AS total_salary FROM employees",
        },
        {
            "question_id": f"{dataset_name}_inv_1",
            "db_id": "inv_db",
            "split": "dev",
            "category": "clear",
            "question": "What is the total stock_units across all warehouses?",
            "SQL": "SELECT SUM(stock_units) AS total_units FROM warehouses",
        },
    ]
    (base_dir / "dev.json").write_text(json.dumps(rows), encoding="utf-8")
    return base_dir


def test_a_dataset_selection_loads_distinct_datasets_without_crossover(tmp_path: Path) -> None:
    """Test A: Selecting dataset A loads dataset A; selecting dataset B loads dataset B."""
    dir_a = _build_two_db_benchmark(tmp_path / "ds_a", "alpha_bench")
    dir_b = tmp_path / "ds_b"
    _create_sqlite_db(
        dir_b / "database" / "books_db" / "books_db.sqlite",
        "CREATE TABLE books (book_id INTEGER PRIMARY KEY, pages INTEGER); INSERT INTO books VALUES (1, 300);",
    )
    (dir_b / "dev.json").write_text(
        json.dumps(
            [
                {
                    "question_id": "beta_1",
                    "db_id": "books_db",
                    "split": "dev",
                    "question": "How many books exist?",
                    "SQL": "SELECT COUNT(*) AS cnt FROM books",
                }
            ]
        ),
        encoding="utf-8",
    )

    custom_registry = {
        "alpha_bench": DatasetSpec("alpha_bench", "Alpha", ("dev",), str(dir_a), "benchmark_json", requires_external_files=True),
        "beta_bench": DatasetSpec("beta_bench", "Beta", ("dev",), str(dir_b), "benchmark_json", requires_external_files=True),
    }

    res_a = resolve_dataset("alpha_bench", split="dev", root_dir=tmp_path, dataset_path_override=dir_a, registry=custom_registry)
    res_b = resolve_dataset("beta_bench", split="dev", root_dir=tmp_path, dataset_path_override=dir_b, registry=custom_registry)

    assert res_a.dataset_name == "alpha_bench"
    assert [i.id for i in res_a.items] == ["alpha_bench_hr_1", "alpha_bench_inv_1"]
    assert res_b.dataset_name == "beta_bench"
    assert [i.id for i in res_b.items] == ["beta_1"]


def test_b_and_e_per_case_database_routing_executes_pred_and_gold_against_same_db(
    tmp_path: Path,
) -> None:
    """Tests B & E: Each item routes to its own SQLite DB, gets its own schema, and compares pred vs gold on that DB."""
    bench_dir = _build_two_db_benchmark(tmp_path / "spider_mini", "spider_mini")
    custom_registry = {
        "spider_mini": DatasetSpec("spider_mini", "Mini Spider", ("dev",), str(bench_dir), "benchmark_json", requires_external_files=True),
    }
    resolved = resolve_dataset(
        "spider_mini",
        split="dev",
        root_dir=tmp_path,
        dataset_path_override=bench_dir,
        registry=custom_registry,
    )

    seen_prompts: list[str] = []

    def _schema_aware_handler(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Computed metric."]})
        seen_prompts.append(req.user_prompt)
        if "employees" in req.user_prompt:
            assert "warehouses" not in req.user_prompt
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(salary) AS total_salary FROM employees",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            )
        if "warehouses" in req.user_prompt:
            assert "employees" not in req.user_prompt
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(stock_units) AS total_units FROM warehouses",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            )
        raise AssertionError(f"Unexpected schema prompt: {req.user_prompt[:200]}")

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{(tmp_path / 'unused.db').as_posix()}",
        encryption_key=Fernet.generate_key().decode("ascii"),
        confidence_abstain=0.1,
    )
    summary, outcomes = evaluate_dataset_with_pipeline(
        resolved.items,
        llm_provider=FakeLLMProvider(handler=_schema_aware_handler),
        settings=settings,
        config_key="F",
    )

    assert len(outcomes) == 2
    assert all(o.status == "answered" and o.correct is True for o in outcomes)
    assert summary["execution_accuracy"] == 1.0
    assert sorted(summary["provenance"]["databases_evaluated"]) == ["hr_db", "inv_db"]
    assert "350000" in outcomes[0].actual_result_preview
    assert "350000" in outcomes[0].expected_result_preview
    assert "1050" in outcomes[1].actual_result_preview
    assert "1050" in outcomes[1].expected_result_preview
    assert len(seen_prompts) >= 2


def test_c_d_g_unknown_dataset_missing_database_and_invalid_split_fail_explicitly(
    tmp_path: Path,
) -> None:
    """Tests C, D, G: Unknown dataset, missing SQLite DB, and invalid split fail explicitly without demo_shop fallback."""
    # Test C: Unknown dataset
    with pytest.raises(EvalDatasetError) as unk:
        resolve_dataset("does_not_exist")
    assert unk.value.code == "UNKNOWN_DATASET"

    # Test G: Invalid split name
    with pytest.raises(EvalDatasetError) as bad_split:
        resolve_dataset("demo_shop", split="nonexistent_split", root_dir=ROOT_DIR)
    assert bad_split.value.code == "INVALID_SPLIT"

    # Test D (registry): Missing SQLite DB fails explicitly
    missing_dir = tmp_path / "broken_bird"
    missing_dir.mkdir()
    (missing_dir / "dev.json").write_text(
        json.dumps([{"question_id": "b1", "db_id": "missing_db", "question": "Count rows", "SQL": "SELECT 1"}]),
        encoding="utf-8",
    )
    reg = {
        "broken_bird": DatasetSpec("broken_bird", "Broken", ("dev",), str(missing_dir), "benchmark_json", requires_external_files=True),
    }
    with pytest.raises(EvalDatasetError) as miss_reg:
        resolve_dataset("broken_bird", split="dev", root_dir=tmp_path, dataset_path_override=missing_dir, registry=reg)
    assert miss_reg.value.code == "MISSING_DATABASE"

    # Test D (pipeline direct): Passing a non-demo_shop item with no db_path MUST NOT fall back to demo_shop!
    orphan_item = EvalItem(
        id="orphan_1",
        dataset="spider_dev",
        category="clear",
        split="dev",
        question="Count rows",
        gold_sql="SELECT 1",
        db_id="missing_db",
        db_path="",
    )
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{(tmp_path / 'unused2.db').as_posix()}",
        encryption_key=Fernet.generate_key().decode("ascii"),
    )
    with pytest.raises(EvalDatasetError) as miss_pipe:
        evaluate_dataset_with_pipeline(
            [orphan_item],
            llm_provider=FakeLLMProvider(),
            settings=settings,
            config_key="A",
        )
    assert miss_pipe.value.code == "MISSING_DATABASE"


def test_f_api_and_cli_share_consistent_dataset_validation_and_error_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test F: Both FastAPI POST /api/eval/run and CLI eval.harness reject unknown/unconfigured datasets & bad splits."""
    # 1. API checks
    app_db = tmp_path / "eval_api_consistency.db"
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{app_db.as_posix()}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    app = create_app(settings)
    Base.metadata.create_all(get_session_factory(settings.app_db_url).kw["bind"])

    with TestClient(app) as client:
        tok = client.post(
            "/api/auth/register",
            json={"email": "ds@example.com", "password": "Password123!", "full_name": "DS"},
        ).json()["access_token"]
        ws_id = client.get("/api/workspaces", headers={"Authorization": f"Bearer {tok}"}).json()[0]["id"]

        r_unk = client.post(
            "/api/eval/run",
            json={"workspace_id": ws_id, "name": "x", "dataset": "unknown_bench", "config_key": "F"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r_unk.status_code == 400
        assert r_unk.json()["code"] == "UNKNOWN_DATASET"

        r_split = client.post(
            "/api/eval/run",
            json={"workspace_id": ws_id, "name": "x", "dataset": "demo_shop", "split": "bad_split", "config_key": "F"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r_split.status_code == 400
        assert r_split.json()["code"] == "INVALID_SPLIT"

        r_unavail = client.post(
            "/api/eval/run",
            json={"workspace_id": ws_id, "name": "x", "dataset": "spider_dev", "split": "dev", "config_key": "F"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r_unavail.status_code == 400
        assert r_unavail.json()["code"] in ("DATASET_NOT_AVAILABLE", "MISSING_DATABASE")

    # 2. CLI checks: run_cli uses the exact same resolve_dataset validator and error codes
    rc_unk = run_cli(["--mode", "validate", "--dataset", "unknown_bench"])
    err_unk = capsys.readouterr().err
    assert rc_unk == 2 and "UNKNOWN_DATASET" in err_unk

    rc_split = run_cli(["--mode", "validate", "--dataset", "demo_shop", "--split", "bad_split"])
    err_split = capsys.readouterr().err
    assert rc_split == 2 and "INVALID_SPLIT" in err_split

    rc_unavail = run_cli(["--mode", "validate", "--dataset", "spider_dev"])
    err_unavail = capsys.readouterr().err
    assert rc_unavail == 2 and ("DATASET_NOT_AVAILABLE" in err_unavail or "MISSING_DATABASE" in err_unavail)


def test_report_integrity_preserves_all_audit_fields_nulls_and_provenance(
    tmp_path: Path,
) -> None:
    """Section 10: write_eval_reports preserves exact dataclass fields, null metrics, flags, and JSON/CSV parity."""
    outcomes = [
        EvalCaseOutcome(
            question_id="r1",
            category="clear",
            split="test",
            status="answered",
            correct=True,
            confidence=0.91,
            latency_ms=42.5,
            cost_usd=0.0012,
            semantic_verified=True,
            exact_match=True,
            tokens=180,
            question="Count orders",
            generated_sql="SELECT COUNT(*) FROM ord_hdr",
            gold_sql="SELECT COUNT(*) FROM ord_hdr",
            validation_passed=True,
            execution_succeeded=True,
            expected_result_preview='{"row_count": 1}',
            actual_result_preview='{"row_count": 1}',
            confidence_mode="calibrated_model",
            provider="FakeLLMProvider",
            model="test-model",
            prompt_version="v2.1",
            pipeline_config="F_full_confidence_abstain",
            tokens_in=120,
            tokens_out=60,
            execution_latency_ms=3.1,
        )
    ]
    summary = {
        "dataset": "demo_shop",
        "config": "F_full_confidence_abstain",
        "evaluation_mode": "deterministic_fake_integration_test",
        "is_live_provider": False,
        "provider": "FakeLLMProvider",
        "model": "test-model",
        "execution_accuracy": 1.0,
        "unsafe_blocked_rate": None,  # Zero-denominator null MUST be preserved in JSON!
        "provenance": {
            "artifact_type": "deterministic_fake_integration_test",
            "is_live_llm_evaluation": False,
            "pipeline_config": "F_full_confidence_abstain",
            "ablation_flags": {"use_retrieval": True, "mandatory_sql_safety": True},
            "databases_evaluated": ["demo_shop"],
            "started_at_utc": "2027-01-01T00:00:00+00:00",
            "completed_at_utc": "2027-01-01T00:00:01+00:00",
        },
    }
    paths = write_eval_reports(
        run_name="audit_integrity",
        dataset="demo_shop",
        summary=summary,
        outcomes=outcomes,
        reports_dir=tmp_path / "reports",
    )

    jdoc = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert jdoc["dataset"] == "demo_shop"
    assert jdoc["summary"]["unsafe_blocked_rate"] is None
    assert jdoc["provenance"]["ablation_flags"]["mandatory_sql_safety"] is True
    assert jdoc["provenance"]["databases_evaluated"] == ["demo_shop"]
    assert jdoc["outcomes"][0]["confidence_mode"] == "calibrated_model"

    with Path(paths["csv"]).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == list(EvalCaseOutcome.__dataclass_fields__.keys())
        rows = list(reader)
    assert len(rows) == len(jdoc["outcomes"]) == 1
    assert rows[0]["question_id"] == "r1"
    assert rows[0]["confidence_mode"] == "calibrated_model"
    assert rows[0]["pipeline_config"] == "F_full_confidence_abstain"


def _setup_two_company_e2e_app(
    tmp_path: Path,
) -> tuple[TestClient, dict[str, str], Path, Path]:
    """Create a live FastAPI app with two independent SQLite databases (Company A and Company B)."""
    from app.api.ask import get_llm_provider_override
    from app.core.crypto import encrypt_secret
    from app.core.profiler import profile_source
    from app.db.adapters.sqlite import SqliteAdapter
    from app.db.models import DataSource, SchemaMetadata

    db_a = _create_sqlite_db(
        tmp_path / "company_a.sqlite",
        """
        CREATE TABLE company_a_sales (sale_id INTEGER PRIMARY KEY, amount REAL);
        INSERT INTO company_a_sales VALUES (1, 400.0), (2, 600.0);
        """,
    )
    db_b = _create_sqlite_db(
        tmp_path / "company_b.sqlite",
        """
        CREATE TABLE company_b_sales (sale_id INTEGER PRIMARY KEY, amount REAL);
        INSERT INTO company_b_sales VALUES (10, 4000.0), (20, 5999.0);
        """,
    )

    app_db = tmp_path / "e2e_multi_db_app.sqlite"
    enc_key = Fernet.generate_key().decode("ascii")
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{app_db.as_posix()}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=enc_key,
        chroma_persist_dir=str(tmp_path / "chroma_e2e"),
        confidence_abstain=0.1,
        cache_ttl_s=300,
    )
    app = create_app(settings)
    Base.metadata.create_all(get_session_factory(settings.app_db_url).kw["bind"])

    def _company_handler(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Summed sales amount."]})
        if "company_a_sales" in req.user_prompt:
            assert "company_b_sales" not in req.user_prompt
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(amount) AS total_sales FROM company_a_sales",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            )
        if "company_b_sales" in req.user_prompt:
            assert "company_a_sales" not in req.user_prompt
            return json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(amount) AS total_sales FROM company_b_sales",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            )
        raise AssertionError(f"Prompt missing expected company table: {req.user_prompt[:200]}")

    app.dependency_overrides[get_llm_provider_override] = lambda: FakeLLMProvider(
        handler=_company_handler
    )

    client = TestClient(app)
    tok_a = client.post(
        "/api/auth/register",
        json={"email": "owner_a@example.com", "password": "Password123!", "full_name": "Owner A"},
    ).json()["access_token"]
    tok_b = client.post(
        "/api/auth/register",
        json={"email": "owner_b@example.com", "password": "Password123!", "full_name": "Owner B"},
    ).json()["access_token"]
    ws_a = client.get("/api/workspaces", headers={"Authorization": f"Bearer {tok_a}"}).json()[0]["id"]
    ws_b = client.get("/api/workspaces", headers={"Authorization": f"Bearer {tok_b}"}).json()[0]["id"]

    factory = get_session_factory(settings.app_db_url)
    with factory() as db:
        for src_id, ws_id, name, path in (
            ("src_company_a", ws_a, "Company A DB", db_a),
            ("src_company_b", ws_a, "Company B DB", db_b),
            ("src_other_ws", ws_b, "Other Workspace DB", db_b),
        ):
            dsn = f"sqlite+pysqlite:///{path.as_posix()}"
            adp = SqliteAdapter(dsn, readonly_mode=True)
            adp.connect()
            try:
                sh, tbls, rels, _, _, _ = profile_source(adp, include_samples=False)
            finally:
                adp.close()
            db.add(
                DataSource(
                    id=src_id,
                    workspace_id=ws_id,
                    catalog_id=src_id,
                    name=name,
                    dialect="sqlite",
                    encrypted_dsn=encrypt_secret(dsn, enc_key),
                    status="verified",
                    schema_hash=sh,
                )
            )
            db.add(
                SchemaMetadata(
                    workspace_id=ws_id,
                    source_id=src_id,
                    schema_hash=sh,
                    send_sample_values=False,
                    tables_json=json.dumps([t.model_dump() for t in tbls]),
                    relationships_json=json.dumps([r.model_dump() for r in rels]),
                    entity_drafts_json="[]",
                )
            )
        db.commit()

    return (
        client,
        {
            "tok_a": tok_a,
            "tok_b": tok_b,
            "ws_a": ws_a,
            "ws_b": ws_b,
            "src_a": "src_company_a",
            "src_b": "src_company_b",
            "src_other": "src_other_ws",
        },
        db_a,
        db_b,
    )


def test_e2e_multi_dataset_isolation_switching_invalid_and_concurrent_requests(
    tmp_path: Path,
) -> None:
    """Priority 2 Scenarios A, B, C, D: independent DBs, invalid/deleted/cross-WS errors, concurrency, and switching."""
    from concurrent.futures import ThreadPoolExecutor

    client, ctx, db_a, _db_b = _setup_two_company_e2e_app(tmp_path)
    ha = {"Authorization": f"Bearer {ctx['tok_a']}"}

    # --- Scenario A & D: Ask same question on Dataset A, then switch to Dataset B (cache must NOT bleed!) ---
    q_same = "What is the sum of amount across all rows?"
    r_a = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_a"], "connection_id": ctx["src_a"], "question": q_same},
        headers=ha,
    )
    assert r_a.status_code == 200
    body_a = r_a.json()
    assert body_a["status"] == "answered"
    assert "company_a_sales" in (body_a["sql"] or "")
    assert float(body_a["answer"]["rows"][0]["total_sales"]) == 1000.0

    r_b = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_a"], "connection_id": ctx["src_b"], "question": q_same},
        headers=ha,
    )
    assert r_b.status_code == 200
    body_b = r_b.json()
    assert body_b["status"] == "answered"
    assert "company_b_sales" in (body_b["sql"] or "")
    assert float(body_b["answer"]["rows"][0]["total_sales"]) == 9999.0

    # --- Scenario C: Concurrent requests across Company A and Company B maintain strict DB isolation ---
    def _ask_target(target_key: str) -> tuple[str, float, str]:
        src_id = ctx["src_a"] if target_key == "A" else ctx["src_b"]
        resp = client.post(
            "/api/ask",
            json={"workspace_id": ctx["ws_a"], "connection_id": src_id, "question": q_same},
            headers=ha,
        )
        assert resp.status_code == 200
        d = resp.json()
        return target_key, float(d["answer"]["rows"][0]["total_sales"]), str(d["sql"] or "")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_ask_target, ["A", "B", "A", "B", "A", "B"]))

    for target_key, total_val, sql_txt in results:
        if target_key == "A":
            assert total_val == 1000.0 and "company_a_sales" in sql_txt
        else:
            assert total_val == 9999.0 and "company_b_sales" in sql_txt

    # --- Scenario B: Unknown source_id, cross-workspace source_id, and deleted SQLite DB file ---
    r_unknown_src = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_a"], "connection_id": "nonexistent_source", "question": "What is total sales?"},
        headers=ha,
    )
    assert r_unknown_src.status_code == 404

    r_cross_ws = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_a"], "connection_id": ctx["src_other"], "question": "What is total sales?"},
        headers=ha,
    )
    assert r_cross_ws.status_code == 404

    # Delete Company A's SQLite file on disk -> MUST fail explicitly (no fallback to Company B or demo_shop!)
    db_a.unlink()
    r_deleted = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_a"], "connection_id": ctx["src_a"], "question": "Count rows in company_a_sales"},
        headers=ha,
    )
    assert r_deleted.status_code in (200, 400, 500)
    if r_deleted.status_code == 200:
        assert r_deleted.json()["status"] in ("error", "abstained")
        assert r_deleted.json().get("answer") is None
