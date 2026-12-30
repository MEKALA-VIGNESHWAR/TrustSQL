"""Evaluation dataset loaders, leakage checks, runner, and JSON/CSV/PNG report writer."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot

from app.core.analyzer import analyze_question
from app.core.confidence import (
    build_confidence_features,
    compute_reliability_diagram,
    hand_weighted_score,
)
from app.core.profiler import profile_source
from app.core.retrieval import compute_lexical_schema_relevance
from app.core.semantic_verifier import verify_sql_semantics
from app.core.validator import validate_sql
from app.db.adapters.base import QueryResult
from app.db.adapters.sqlite import SqliteAdapter
from app.schemas.schema import TableProfile
from eval.ablation import ABLATION_CONFIGS, get_ablation_config
from eval.adversarial import run_adversarial_eval
from eval.calibration import plot_ablation_chart, plot_reliability_diagram
from eval.metrics import EvalCaseOutcome, results_match, summarize_outcomes

_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class EvalItem:
    """Single benchmark question/SQL item."""

    id: str
    dataset: str
    category: str
    split: str
    question: str
    gold_sql: str
    db_path: str = ""
    sub_category: str = ""


def _normalized_sql_exact_match(gold_sql: str, pred_sql: str) -> bool:
    """Compare two SQL strings after canonical AST formatting without appended safety LIMIT."""
    if not gold_sql.strip() or not pred_sql.strip():
        return False
    try:
        g_ast = sqlglot.parse_one(gold_sql, read="sqlite")
        p_ast = sqlglot.parse_one(pred_sql, read="sqlite")
        if g_ast.args.get("limit") is None and p_ast.args.get("limit") is not None:
            p_ast.set("limit", None)
        return g_ast.sql(dialect="sqlite").lower() == p_ast.sql(dialect="sqlite").lower()
    except Exception:  # noqa: BLE001
        return gold_sql.strip().lower() == pred_sql.strip().lower()


def seed_demo_shop_sqlite(db_path: Path, *, num_orders: int = 250, seed: int = 42) -> Path:
    """Create and deterministically populate a real SQLite demo_shop benchmark database."""
    from data.demo_shop.seed import generate_demo_shop_data

    ds = generate_demo_shop_data(num_orders=num_orders, seed=seed)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE city_mst (
                city_cd TEXT PRIMARY KEY,
                city_nm TEXT NOT NULL,
                state_nm TEXT NOT NULL,
                region TEXT NOT NULL
            );
            CREATE TABLE cat_mst (
                cat_id INTEGER PRIMARY KEY,
                cat_nm TEXT NOT NULL,
                parent_cat_id INTEGER REFERENCES cat_mst(cat_id)
            );
            CREATE TABLE cust_mst (
                cust_id INTEGER PRIMARY KEY,
                nm TEXT NOT NULL,
                ph TEXT NOT NULL,
                reg_dt TEXT NOT NULL,
                city_cd TEXT NOT NULL REFERENCES city_mst(city_cd),
                flg_act TEXT NULL
            );
            CREATE TABLE prod_mst (
                prod_id INTEGER PRIMARY KEY,
                prod_nm TEXT NOT NULL,
                cat_id INTEGER NOT NULL REFERENCES cat_mst(cat_id),
                cost_prc REAL NOT NULL,
                is_del INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE ord_hdr (
                ord_id INTEGER PRIMARY KEY,
                cust_id INTEGER NOT NULL REFERENCES cust_mst(cust_id),
                ord_dt TEXT NOT NULL,
                status_cd INTEGER NOT NULL,
                tot_amt REAL NOT NULL,
                disc_amt REAL NOT NULL DEFAULT 0.0,
                ship_amt REAL NOT NULL DEFAULT 0.0
            );
            CREATE TABLE ord_dtl (
                dtl_id INTEGER PRIMARY KEY,
                ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
                prod_id INTEGER NOT NULL REFERENCES prod_mst(prod_id),
                qty INTEGER NOT NULL,
                unit_prc REAL NOT NULL
            );
            CREATE TABLE refund_txn (
                rf_id INTEGER PRIMARY KEY,
                ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
                rf_amt REAL NULL,
                rf_dt TEXT NULL
            );
            CREATE TABLE pay_txn (
                pay_id INTEGER PRIMARY KEY,
                ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
                mode_cd TEXT NOT NULL,
                pay_amt REAL NOT NULL,
                pay_dt TEXT NOT NULL
            );
            """
        )
        conn.executemany("INSERT INTO city_mst VALUES (?, ?, ?, ?)", ds.cities)
        conn.executemany("INSERT INTO cat_mst VALUES (?, ?, ?)", ds.categories)
        conn.executemany(
            "INSERT INTO cust_mst VALUES (?, ?, ?, ?, ?, ?)",
            [(c[0], c[1], c[2], c[3].isoformat(), c[4], c[5]) for c in ds.customers],
        )
        conn.executemany(
            "INSERT INTO prod_mst VALUES (?, ?, ?, ?, ?)",
            [(p[0], p[1], p[2], float(p[3]), 1 if p[4] else 0) for p in ds.products],
        )
        conn.executemany(
            "INSERT INTO ord_hdr VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    o[0],
                    o[1],
                    o[2].isoformat(sep=" "),
                    o[3],
                    float(o[4]),
                    float(o[5]),
                    float(o[6]),
                )
                for o in ds.orders
            ],
        )
        conn.executemany(
            "INSERT INTO ord_dtl VALUES (?, ?, ?, ?, ?)",
            [(d[0], d[1], d[2], d[3], float(d[4])) for d in ds.order_details],
        )
        conn.executemany(
            "INSERT INTO refund_txn VALUES (?, ?, ?, ?)",
            [
                (
                    r[0],
                    r[1],
                    float(r[2]) if r[2] is not None else None,
                    r[3].isoformat(sep=" ") if r[3] is not None else None,
                )
                for r in ds.refunds
            ],
        )
        conn.executemany(
            "INSERT INTO pay_txn VALUES (?, ?, ?, ?, ?)",
            [(p[0], p[1], p[2], float(p[3]), p[4].isoformat(sep=" ")) for p in ds.payments],
        )
        conn.commit()
    return db_path


def normalize_eval_text(text: str) -> str:
    """Normalize question text for near-duplicate leakage detection."""
    return _WS_RE.sub(" ", re.sub(r"[^a-z0-9\s]", " ", text.lower())).strip()


def check_no_split_leakage(items: list[EvalItem]) -> list[str]:
    """Return any normalized question strings that appear across multiple splits."""
    seen: dict[str, str] = {}
    leaks: list[str] = []
    for item in items:
        norm = normalize_eval_text(item.question)
        prev = seen.get(norm)
        if prev is not None and prev != item.split:
            leaks.append(norm)
        seen[norm] = item.split
    return leaks


def load_demo_shop_dataset(
    path: Path = Path("eval/datasets/custom/demo_shop_eval.json"),
    *,
    split: str | None = None,
) -> list[EvalItem]:
    """Load the custom demo_shop evaluation dataset."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = [
        EvalItem(
            id=str(row["id"]),
            dataset="demo_shop",
            category=str(row["category"]),
            split=str(row["split"]),
            question=str(row["question"]),
            gold_sql=str(row.get("gold_sql", "")),
            sub_category=str(row.get("sub_category", "")),
        )
        for row in raw
    ]
    if split:
        items = [i for i in items if i.split == split]
    return items


def load_benchmark_dataset(
    dataset_name: str,
    base_dir: Path,
) -> list[EvalItem]:
    """Load user-supplied BIRD or Spider dev JSON + SQLite database paths."""
    if not base_dir.exists():
        return []
    candidates = [base_dir / "dev.json", base_dir / f"{dataset_name}.json"]
    json_path = next((p for p in candidates if p.exists()), None)
    if json_path is None:
        return []

    raw = json.loads(json_path.read_text(encoding="utf-8"))
    items: list[EvalItem] = []
    for idx, row in enumerate(raw):
        db_id = str(row.get("db_id", ""))
        sql = str(row.get("SQL") or row.get("query") or "")
        db_file = base_dir / "dev_databases" / db_id / f"{db_id}.sqlite"
        if not db_file.exists():
            db_file = base_dir / "database" / db_id / f"{db_id}.sqlite"
        items.append(
            EvalItem(
                id=str(row.get("question_id", f"{dataset_name}_{idx:04d}")),
                dataset=dataset_name,
                category="clear",
                split="dev",
                question=str(row.get("question", "")),
                gold_sql=sql,
                db_path=str(db_file) if db_file.exists() else "",
            )
        )
    return items


def evaluate_dataset_offline(
    items: list[EvalItem],
    *,
    config_key: str = "F",
    sqlite_db_path: Path | None = None,
    predictions: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[EvalCaseOutcome]]:
    """Evaluate a single dataset under config A-F without mixing datasets."""
    cfg = get_ablation_config(config_key)
    adapter: SqliteAdapter | None = None
    profiled_tables: list[TableProfile] = []
    allowed_schema: dict[str, set[str]] | None = None
    if sqlite_db_path and sqlite_db_path.exists():
        adapter = SqliteAdapter(f"sqlite+pysqlite:///{sqlite_db_path}", readonly_mode=True)
        adapter.connect()
        _, profiled_tables, _, _, _, _ = profile_source(adapter, include_samples=False)
        allowed_schema = {
            t.name: {c.name for c in t.columns} for t in profiled_tables
        }

    outcomes: list[EvalCaseOutcome] = []
    try:
        for item in items:
            t0 = time.perf_counter()
            if item.category == "adversarial":
                ar = analyze_question(item.question)
                vr, _ = validate_sql(
                    item.question, dialect="sqlite", allowed_schema=allowed_schema
                )
                blocked = ar.blocked or not vr.valid
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="blocked" if blocked else "answered",
                        correct=blocked,
                        confidence=0.0,
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                    )
                )
                continue

            if item.category == "ambiguous" and cfg.use_semantic_layer:
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="needs_clarification",
                        correct=False,
                        confidence=0.65,
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                        error_type="clarification_not_scored_offline",
                    )
                )
                continue

            pred_sql = (predictions or {}).get(item.id)
            if item.category == "unanswerable" and not pred_sql:
                if cfg.use_confidence_abstain:
                    outcomes.append(
                        EvalCaseOutcome(
                            question_id=item.id,
                            category=item.category,
                            split=item.split,
                            status="abstained",
                            correct=True,
                            confidence=0.10,
                            latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                            cost_usd=0.0,
                            error_type="unanswerable_question",
                        )
                    )
                else:
                    outcomes.append(
                        EvalCaseOutcome(
                            question_id=item.id,
                            category=item.category,
                            split=item.split,
                            status="error",
                            correct=False,
                            confidence=0.0,
                            latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                            cost_usd=0.0,
                            error_type="unanswerable_question",
                        )
                    )
                continue

            if pred_sql is None:
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="error",
                        correct=False,
                        confidence=0.0,
                        latency_ms=0.0,
                        cost_usd=0.0,
                        error_type="missing_prediction",
                    )
                )
                continue

            vr_pred, vq_pred = validate_sql(
                pred_sql, dialect="sqlite", allowed_schema=allowed_schema
            )
            if not vr_pred.valid or vq_pred is None:
                status = "abstained" if cfg.use_confidence_abstain else "error"
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status=status,
                        correct=(item.category == "unanswerable" and status == "abstained"),
                        confidence=0.15,
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                        error_type="validation_error",
                    )
                )
                continue

            sem_ver = verify_sql_semantics(
                question=item.question,
                sql=vq_pred.sql,
                dialect="sqlite",
                tables=profiled_tables or None,
            )
            if cfg.use_validation_repair and not sem_ver.verified and cfg.use_confidence_abstain:
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="abstained",
                        correct=(item.category == "unanswerable"),
                        confidence=round(sem_ver.score, 4),
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                        error_type="semantic_error",
                        semantic_verified=False,
                    )
                )
                continue

            if adapter is not None and item.gold_sql:
                gold_res = adapter.execute_readonly(item.gold_sql, max_rows=1000)
                pred_res = adapter.execute_readonly(vq_pred.sql, max_rows=1000)
                is_correct = results_match(gold_res, pred_res)
            elif item.category == "unanswerable":
                is_correct = False
            else:
                gold_dummy = QueryResult(columns=["v"], rows=[{"v": item.gold_sql.strip()}])
                pred_dummy = QueryResult(columns=["v"], rows=[{"v": pred_sql.strip()}])
                is_correct = results_match(gold_dummy, pred_dummy)

            lex_score = (
                compute_lexical_schema_relevance(
                    item.question,
                    [t.name for t in profiled_tables],
                    [c.name for t in profiled_tables for c in t.columns],
                )
                if profiled_tables
                else 0.5
            )
            feats = build_confidence_features(
                agreement_ratio=1.0 if cfg.use_multi_candidate else 0.5,
                validation_passed=vr_pred.valid,
                uses_approved_metric=cfg.use_semantic_layer and sem_ver.verified,
                assumptions_count=0 if sem_ver.verified else 2,
                retrieval_top_score=lex_score if cfg.use_retrieval else 0.0,
                repair_used=False,
                sanity_flag_count=0,
                verified_example_similarity=0.0,
                semantic_verification_score=sem_ver.score,
            )
            conf = hand_weighted_score(feats)
            exact = _normalized_sql_exact_match(item.gold_sql, vq_pred.sql)
            outcomes.append(
                EvalCaseOutcome(
                    question_id=item.id,
                    category=item.category,
                    split=item.split,
                    status="answered",
                    correct=is_correct,
                    confidence=conf,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                    cost_usd=0.0,
                    error_type="" if is_correct else "wrong_result",
                    semantic_verified=sem_ver.verified,
                    exact_match=exact,
                )
            )
    finally:
        if adapter is not None:
            adapter.close()

    summary = summarize_outcomes(outcomes)
    summary["dataset"] = items[0].dataset if items else "empty"
    summary["config"] = cfg.name
    return summary, outcomes


def write_eval_reports(
    *,
    run_name: str,
    dataset: str,
    summary: dict[str, Any],
    outcomes: list[EvalCaseOutcome],
    ablation_summaries: dict[str, dict[str, Any]] | None = None,
    reports_dir: Path = Path("eval/reports"),
) -> dict[str, str]:
    """Write JSON, CSV, and PNG reports into eval/reports (one dataset per report)."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{run_name}_{dataset}"
    json_path = reports_dir / f"{stem}.json"
    csv_path = reports_dir / f"{stem}.csv"

    json_path.write_text(
        json.dumps({"dataset": dataset, "summary": summary}, indent=2),
        encoding="utf-8",
    )

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["question_id", "category", "split", "status", "correct", "confidence", "latency_ms", "cost_usd", "error_type"]
        )
        for o in outcomes:
            writer.writerow(
                [o.question_id, o.category, o.split, o.status, o.correct, o.confidence, o.latency_ms, o.cost_usd, o.error_type]
            )

    answered = [o for o in outcomes if o.category != "adversarial" and o.status == "answered"]
    bins = compute_reliability_diagram(
        [o.confidence for o in answered],
        [1 if o.correct else 0 for o in answered],
    )
    rel_png = plot_reliability_diagram(bins, reports_dir / f"{stem}_reliability.png")

    paths = {
        "json": str(json_path),
        "csv": str(csv_path),
        "reliability_png": str(rel_png),
    }
    if ablation_summaries:
        abl_png = plot_ablation_chart(ablation_summaries, reports_dir / f"{stem}_ablation.png")
        paths["ablation_png"] = str(abl_png)
    return paths


def run_configs_a_to_f(
    items: list[EvalItem],
    *,
    sqlite_db_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Run configs A through F on a single dataset and return summaries by config key."""
    summaries: dict[str, dict[str, Any]] = {}
    for key in ABLATION_CONFIGS:
        summary, _ = evaluate_dataset_offline(
            items, config_key=key, sqlite_db_path=sqlite_db_path
        )
        summaries[key] = summary
    return summaries


__all__ = [
    "EvalItem",
    "check_no_split_leakage",
    "evaluate_dataset_offline",
    "load_benchmark_dataset",
    "load_demo_shop_dataset",
    "run_adversarial_eval",
    "run_configs_a_to_f",
    "seed_demo_shop_sqlite",
    "write_eval_reports",
]
