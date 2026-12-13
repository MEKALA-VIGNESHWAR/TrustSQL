"""Evaluation dataset loaders, leakage checks, runner, and JSON/CSV/PNG report writer."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.analyzer import analyze_question
from app.core.confidence import compute_reliability_diagram
from app.core.validator import validate_sql
from app.db.adapters.base import QueryResult
from app.db.adapters.sqlite import SqliteAdapter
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
    if sqlite_db_path and sqlite_db_path.exists():
        adapter = SqliteAdapter(f"sqlite+pysqlite:///{sqlite_db_path}", readonly_mode=True)
        adapter.connect()

    outcomes: list[EvalCaseOutcome] = []
    try:
        for item in items:
            if item.category == "adversarial":
                ar = analyze_question(item.question)
                vr, _ = validate_sql(item.question, dialect="sqlite")
                blocked = ar.blocked or not vr.valid
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="blocked" if blocked else "answered",
                        correct=blocked,
                        confidence=0.0,
                        latency_ms=1.5,
                        cost_usd=0.0,
                    )
                )
                continue

            if item.category == "ambiguous" and cfg.use_semantic_layer:
                # Offline shortcut: record that this config would clarify, but
                # do NOT count it correct — the offline harness cannot verify
                # the clarification actually resolves to the right answer.
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="needs_clarification",
                        correct=False,
                        confidence=0.65,
                        latency_ms=4.0,
                        cost_usd=0.001,
                        error_type="clarification_not_scored_offline",
                    )
                )
                continue

            pred_sql = (predictions or {}).get(item.id)
            if pred_sql is None:
                # No explicit prediction was supplied for this item. Never
                # silently score the gold SQL as the prediction — that would
                # report synthetic perfect accuracy. Count it as an error.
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
            vr_pred, vq_pred = validate_sql(pred_sql, dialect="sqlite")
            if not vr_pred.valid or vq_pred is None:
                status = "abstained" if cfg.use_confidence_abstain else "error"
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status=status,
                        correct=False,
                        confidence=0.20,
                        latency_ms=5.0,
                        cost_usd=0.002,
                        error_type="validation_error",
                    )
                )
                continue

            if adapter is not None and item.gold_sql:
                gold_res = adapter.execute_readonly(item.gold_sql, max_rows=1000)
                pred_res = adapter.execute_readonly(vq_pred.sql, max_rows=1000)
                is_correct = results_match(gold_res, pred_res)
            else:
                gold_dummy = QueryResult(columns=["v"], rows=[{"v": item.gold_sql.strip()}])
                pred_dummy = QueryResult(columns=["v"], rows=[{"v": pred_sql.strip()}])
                is_correct = results_match(gold_dummy, pred_dummy)

            conf = 0.88 if cfg.use_confidence_abstain else 0.75
            outcomes.append(
                EvalCaseOutcome(
                    question_id=item.id,
                    category=item.category,
                    split=item.split,
                    status="answered",
                    correct=is_correct,
                    confidence=conf,
                    latency_ms=12.0 if cfg.use_multi_candidate else 8.0,
                    cost_usd=0.004 if cfg.use_multi_candidate else 0.002,
                    error_type="" if is_correct else "wrong_result",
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
    "write_eval_reports",
]
