"""Evaluation dataset loaders, multi-signal leakage audit, real-pipeline runner, and canonical JSON/CSV/PNG report writer."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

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
from eval.registry import (
    DATASET_REGISTRY,
    DatasetSpec,
    EvalDatasetError,
    ResolvedDataset,
    resolve_benchmark_db_path,
    resolve_dataset,
)

_WS_RE = re.compile(r"\s+")
_QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_DOMAIN_VALUE_RE = re.compile(
    r"\b(?:north|south|east|west|upi|card|cash|netbanking|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"active|inactive|completed|cancelled|deleted|non-deleted|soft-deleted|"
    r"highest|lowest|maximum|minimum|earliest|latest|first|last|y|n)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "in",
        "on",
        "of",
        "for",
        "to",
        "by",
        "with",
        "is",
        "are",
        "was",
        "were",
        "what",
        "which",
        "show",
        "list",
        "give",
        "me",
        "all",
        "across",
        "from",
        "where",
        "that",
        "have",
        "has",
    }
)


@dataclass(frozen=True)
class EvalItem:
    """Single benchmark question/SQL item with database routing and grouping metadata."""

    id: str
    dataset: str
    category: str
    split: str
    question: str
    gold_sql: str
    db_id: str = ""
    db_path: str = ""
    sub_category: str = ""
    group_id: str = ""
    sql_family: str = ""


def _get_git_commit_sha() -> str:
    """Return short Git commit SHA if available, else 'unknown'."""
    try:
        out = subprocess.check_output(  # nosec B603 B607
            ["git", "rev-parse", "--short=12", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode("utf-8").strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def compute_items_sha256(items: list[EvalItem]) -> str:
    """Compute deterministic SHA-256 over benchmark item IDs, splits, questions, and gold SQL."""
    canonical = [
        {
            "id": i.id,
            "dataset": i.dataset,
            "category": i.category,
            "split": i.split,
            "question": i.question,
            "gold_sql": i.gold_sql,
        }
        for i in items
    ]
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _preview_result(res: QueryResult | None, max_rows: int = 3) -> str:
    """Serialize up to `max_rows` of a QueryResult for audit inspection without large payloads."""
    if res is None:
        return ""
    sample = {
        "columns": res.columns,
        "row_count": len(res.rows),
        "sample_rows": res.rows[:max_rows],
    }
    return json.dumps(sample, default=str)[:500]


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


def normalize_eval_text(text: str) -> str:
    """Normalize question text for exact/punctuation-insensitive duplicate detection."""
    return _WS_RE.sub(" ", re.sub(r"[^a-z0-9\s]", " ", text.lower())).strip()


def compute_question_template(question: str) -> str:
    """Abstract literals, numbers, years, and domain constants to detect template leakage."""
    s = question.lower()
    s = _QUOTED_RE.sub(" val ", s)
    s = _NUM_RE.sub(" num ", s)
    s = _DOMAIN_VALUE_RE.sub(" dom ", s)
    s = re.sub(r"[^a-z0-9_<>\s]", " ", s)
    return _WS_RE.sub(" ", s).strip()


def content_tokens(question: str) -> set[str]:
    """Extract non-stopword content tokens for paraphrase Jaccard overlap checks."""
    norm = normalize_eval_text(question)
    return {tok for tok in norm.split() if len(tok) > 1 and tok not in _STOPWORDS}


def compute_sql_skeleton(sql: str, *, dialect: str = "sqlite") -> str:
    """Canonicalize SQL AST by stripping aliases and replacing literals to detect structural equivalence."""
    if not sql or not sql.strip():
        return ""
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        alias_map: dict[str, str] = {}
        tbl_counter = 0
        for tbl in ast.find_all(exp.Table):
            if tbl.alias:
                tbl_counter += 1
                canonical_alias = f"t{tbl_counter}"
                alias_map[tbl.alias.lower()] = canonical_alias
                tbl.set("alias", exp.TableAlias(this=exp.to_identifier(canonical_alias)))
        for col in ast.find_all(exp.Column):
            if col.table and col.table.lower() in alias_map:
                col.set("table", exp.to_identifier(alias_map[col.table.lower()]))
        for alias_node in ast.find_all(exp.Alias):
            alias_node.replace(alias_node.this)

        def _strip_literals(node: exp.Expression) -> exp.Expression:
            if isinstance(node, exp.Literal):
                return exp.Literal.number(0) if node.is_number else exp.Literal.string("v")
            return node

        cleaned = ast.transform(_strip_literals)
        if cleaned.args.get("limit") is not None:
            cleaned.set("limit", exp.Limit(expression=exp.Literal.number(0)))
        return cleaned.sql(dialect=dialect).lower()
    except Exception:  # noqa: BLE001
        return _NUM_RE.sub("0", _QUOTED_RE.sub("'v'", sql.strip().lower()))


def classify_sql_family(sql: str, *, dialect: str = "sqlite") -> str:
    """Classify reference SQL into a structural difficulty family for stratified splitting."""
    if not sql or not sql.strip():
        return "non_sql"
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        has_window = any(True for _ in ast.find_all(exp.Window))
        has_cte = ast.args.get("with_") is not None
        select_count = sum(1 for _ in ast.find_all(exp.Select))
        join_count = sum(1 for _ in ast.find_all(exp.Join))
        has_group_having = ast.args.get("group") is not None and ast.args.get("having") is not None
        has_group = ast.args.get("group") is not None
        if has_window:
            return "window_analytics"
        if has_cte:
            return "cte_analytics"
        if select_count > 1:
            return "subquery_analytics"
        if join_count >= 2:
            return "multi_join"
        if join_count == 1:
            return "single_join"
        if has_group_having:
            return "group_having"
        if has_group:
            return "group_by"
        if any(True for _ in ast.find_all(exp.AggFunc)):
            return "scalar_aggregation"
        return "simple_select_filter"
    except Exception:  # noqa: BLE001
        return "other_sql"


def audit_split_leakage(
    items: list[EvalItem],
    *,
    jaccard_threshold: float = 0.85,
) -> dict[str, list[str]]:
    """Audit cross-split leakage across exact text, templates, SQL skeletons, paraphrases, and group IDs.

    Note: Lexical Jaccard + template + SQL AST skeleton checks catch structural and
    near-paraphrase leakage deterministically, though deep domain synonyms with
    completely distinct SQL structures remain an inherent limitation of heuristic checks.
    """
    exact_seen: dict[str, tuple[str, str]] = {}
    tmpl_seen: dict[str, tuple[str, str]] = {}
    sql_seen: dict[str, tuple[str, str]] = {}
    group_seen: dict[str, str] = {}

    exact_leaks: list[str] = []
    tmpl_leaks: list[str] = []
    sql_leaks: list[str] = []
    paraphrase_leaks: list[str] = []
    group_leaks: list[str] = []

    tokenized: list[tuple[EvalItem, set[str]]] = []

    for item in items:
        norm = normalize_eval_text(item.question)
        if norm in exact_seen and exact_seen[norm][0] != item.split:
            exact_leaks.append(f"exact:{exact_seen[norm][1]}({exact_seen[norm][0]})<->{item.id}({item.split})")
        else:
            exact_seen.setdefault(norm, (item.split, item.id))

        tmpl = f"{item.category}::{compute_question_template(item.question)}"
        if tmpl in tmpl_seen and tmpl_seen[tmpl][0] != item.split:
            tmpl_leaks.append(f"template:{tmpl_seen[tmpl][1]}({tmpl_seen[tmpl][0]})<->{item.id}({item.split})")
        else:
            tmpl_seen.setdefault(tmpl, (item.split, item.id))

        if item.gold_sql.strip():
            skel = compute_sql_skeleton(item.gold_sql)
            if skel in sql_seen and sql_seen[skel][0] != item.split:
                sql_leaks.append(f"sql_skeleton:{sql_seen[skel][1]}({sql_seen[skel][0]})<->{item.id}({item.split})")
            else:
                sql_seen.setdefault(skel, (item.split, item.id))

        if item.group_id:
            if item.group_id in group_seen and group_seen[item.group_id] != item.split:
                group_leaks.append(f"group:{item.group_id}({group_seen[item.group_id]}<->{item.split})")
            else:
                group_seen.setdefault(item.group_id, item.split)

        toks = content_tokens(item.question)
        if len(toks) >= 3:
            for prev_item, prev_toks in tokenized:
                if prev_item.split == item.split or prev_item.category != item.category:
                    continue
                union_len = len(toks | prev_toks)
                if union_len > 0 and (len(toks & prev_toks) / union_len) >= jaccard_threshold:
                    paraphrase_leaks.append(
                        f"paraphrase:{prev_item.id}({prev_item.split})<->{item.id}({item.split})"
                    )
                    break
            tokenized.append((item, toks))

    return {
        "exact_or_normalized_duplicates": exact_leaks,
        "template_duplicates": tmpl_leaks,
        "sql_skeleton_duplicates": sql_leaks,
        "paraphrase_near_duplicates": paraphrase_leaks,
        "group_id_splits": group_leaks,
    }


def check_no_split_leakage(items: list[EvalItem]) -> list[str]:
    """Return all cross-split leaks detected across exact, template, SQL skeleton, paraphrase, and group checks."""
    report = audit_split_leakage(items)
    combined: list[str] = []
    for bucket in report.values():
        combined.extend(bucket)
    return combined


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
            group_id=str(row.get("group_id", "")),
            sql_family=str(row.get("sql_family", "")),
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
        db_id = str(row.get("db_id", "")).strip()
        sql = str(row.get("SQL") or row.get("query") or row.get("gold_sql") or "")
        db_file = resolve_benchmark_db_path(base_dir, db_id)
        items.append(
            EvalItem(
                id=str(row.get("question_id") or row.get("id") or f"{dataset_name}_{idx:04d}"),
                dataset=dataset_name,
                category=str(row.get("category", "clear")),
                split=str(row.get("split", "dev")),
                question=str(row.get("question", "")),
                gold_sql=sql,
                db_id=db_id,
                db_path=str(db_file) if db_file is not None else "",
                sql_family=classify_sql_family(sql),
            )
        )
    return items


def _resolve_item_db_path(
    item: EvalItem,
    *,
    sqlite_db_path: Path | None,
    tmp_dir: Path,
    demo_seed_cache: dict[str, Path],
) -> Path:
    """Resolve the exact SQLite database file for `item`, refusing silent demo_shop fallbacks."""
    if item.db_path:
        p = Path(item.db_path)
        if not p.exists() or not p.is_file():
            raise EvalDatasetError(
                "MISSING_DATABASE",
                f"Evaluation item '{item.id}' (dataset='{item.dataset}', db_id='{item.db_id}') "
                f"references missing database '{p}'. Refusing to fall back to demo_shop.",
            )
        return p.resolve()

    if sqlite_db_path is not None:
        if not sqlite_db_path.exists() or not sqlite_db_path.is_file():
            raise EvalDatasetError(
                "MISSING_DATABASE",
                f"Configured sqlite_db_path '{sqlite_db_path}' does not exist.",
            )
        return sqlite_db_path.resolve()

    if item.dataset == "demo_shop":
        if "demo_shop" not in demo_seed_cache:
            demo_seed_cache["demo_shop"] = seed_demo_shop_sqlite(
                tmp_dir / "eval_demo_shop.sqlite", num_orders=250, seed=42
            )
        return demo_seed_cache["demo_shop"].resolve()

    raise EvalDatasetError(
        "MISSING_DATABASE",
        f"Evaluation item '{item.id}' (dataset='{item.dataset}', db_id='{item.db_id}') "
        "has no resolved database path. Refusing to fall back to demo_shop.",
    )


def evaluate_dataset_offline(
    items: list[EvalItem],
    *,
    config_key: str = "F",
    sqlite_db_path: Path | None = None,
    predictions: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[EvalCaseOutcome]]:
    """Evaluate pre-supplied predictions offline (never substituting gold SQL when predictions are absent)."""
    started_utc = datetime.now(UTC)
    started_perf = time.perf_counter()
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
                        question=item.question,
                        pipeline_config=cfg.name,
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
                        correct=True,
                        confidence=0.65,
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                        error_type="clarification_offline_rule",
                        question=item.question,
                        pipeline_config=cfg.name,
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
                            question=item.question,
                            pipeline_config=cfg.name,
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
                            question=item.question,
                            pipeline_config=cfg.name,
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
                        question=item.question,
                        gold_sql=item.gold_sql,
                        pipeline_config=cfg.name,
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
                        question=item.question,
                        generated_sql=pred_sql,
                        gold_sql=item.gold_sql,
                        validation_passed=False,
                        pipeline_config=cfg.name,
                        error_detail="; ".join(vr_pred.errors)[:300],
                    )
                )
                continue

            sem_ver = (
                verify_sql_semantics(
                    question=item.question,
                    sql=vq_pred.sql,
                    dialect="sqlite",
                    tables=profiled_tables or None,
                )
                if cfg.use_validation_repair
                else None
            )
            sem_ok = sem_ver.verified if sem_ver is not None else True
            sem_score = sem_ver.score if sem_ver is not None else 1.0
            if cfg.use_validation_repair and not sem_ok and cfg.use_confidence_abstain:
                outcomes.append(
                    EvalCaseOutcome(
                        question_id=item.id,
                        category=item.category,
                        split=item.split,
                        status="abstained",
                        correct=(item.category == "unanswerable"),
                        confidence=round(sem_score, 4),
                        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
                        cost_usd=0.0,
                        error_type="semantic_error",
                        semantic_verified=False,
                        question=item.question,
                        generated_sql=vq_pred.sql,
                        gold_sql=item.gold_sql,
                        validation_passed=True,
                        pipeline_config=cfg.name,
                        error_detail=(sem_ver.explanation if sem_ver else "")[:300],
                    )
                )
                continue

            execution_succeeded = False
            exp_preview = ""
            act_preview = ""
            exec_lat = 0.0
            if adapter is not None and item.gold_sql:
                try:
                    gold_res = adapter.execute_readonly(item.gold_sql, max_rows=1000)
                    t_exec = time.perf_counter()
                    pred_res = adapter.execute_readonly(vq_pred.sql, max_rows=1000)
                    exec_lat = round((time.perf_counter() - t_exec) * 1000, 3)
                    execution_succeeded = True
                    exp_preview = _preview_result(gold_res)
                    act_preview = _preview_result(pred_res)
                    is_correct = results_match(gold_res, pred_res, gold_sql=item.gold_sql)
                except Exception as exc:  # noqa: BLE001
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
                            error_type="execution_error",
                            question=item.question,
                            generated_sql=vq_pred.sql,
                            gold_sql=item.gold_sql,
                            validation_passed=True,
                            execution_succeeded=False,
                            pipeline_config=cfg.name,
                            error_detail=f"{type(exc).__name__}: {exc}"[:300],
                        )
                    )
                    continue
            elif item.category == "unanswerable":
                is_correct = False
            else:
                gold_dummy = QueryResult(columns=["v"], rows=[{"v": item.gold_sql.strip()}])
                pred_dummy = QueryResult(columns=["v"], rows=[{"v": pred_sql.strip()}])
                execution_succeeded = True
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
                uses_approved_metric=cfg.use_semantic_layer and sem_ok,
                assumptions_count=0 if sem_ok else 2,
                retrieval_top_score=lex_score if cfg.use_retrieval else 0.0,
                repair_used=False,
                sanity_flag_count=0,
                verified_example_similarity=0.0,
                semantic_verification_score=sem_score,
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
                    semantic_verified=sem_ok,
                    exact_match=exact,
                    question=item.question,
                    generated_sql=vq_pred.sql,
                    gold_sql=item.gold_sql,
                    validation_passed=True,
                    execution_succeeded=execution_succeeded,
                    expected_result_preview=exp_preview,
                    actual_result_preview=act_preview,
                    confidence_mode="heuristic_fallback",
                    pipeline_config=cfg.name,
                    execution_latency_ms=exec_lat,
                )
            )
    finally:
        if adapter is not None:
            adapter.close()

    completed_utc = datetime.now(UTC)
    splits_seen = sorted({i.split for i in items})
    summary = summarize_outcomes(outcomes)
    summary["dataset"] = items[0].dataset if items else "empty"
    summary["config"] = cfg.name
    summary["evaluation_mode"] = (
        "offline_supplied_predictions" if predictions else "offline_no_predictions"
    )
    summary["provenance"] = {
        "artifact_type": (
            "offline_supplied_predictions" if predictions else "offline_no_predictions"
        ),
        "is_live_llm_evaluation": False,
        "is_real_pipeline": False,
        "git_commit": _get_git_commit_sha(),
        "trustsql_version": "0.1.0",
        "benchmark_name": items[0].dataset if items else "empty",
        "benchmark_version": "1.0.0",
        "dataset_sha256": compute_items_sha256(items),
        "split": ",".join(splits_seen) if splits_seen else "none",
        "total_questions": len(items),
        "attempted_questions": len(outcomes),
        "completed_questions": sum(1 for o in outcomes if o.status != "error"),
        "failed_questions": sum(1 for o in outcomes if o.status == "error"),
        "provider": "none",
        "model": "none",
        "prompt_version": "none",
        "pipeline_config": cfg.name,
        "database_engine": "sqlite",
        "database_version": sqlite3.sqlite_version,
        "started_at_utc": started_utc.isoformat(),
        "completed_at_utc": completed_utc.isoformat(),
        "duration_ms": round((time.perf_counter() - started_perf) * 1000, 2),
    }
    return summary, outcomes


def evaluate_dataset_with_pipeline(
    items: list[EvalItem],
    *,
    llm_provider: Any,
    settings: Any,
    config_key: str = "F",
    sqlite_db_path: Path | None = None,
) -> tuple[dict[str, Any], list[EvalCaseOutcome]]:
    """Run every benchmark question through the REAL TrustSQL NL-to-SQL pipeline respecting A-F flags."""
    import asyncio
    import tempfile

    from cryptography.fernet import Fernet

    from app.core.crypto import encrypt_secret
    from app.core.pipeline import run_ask_pipeline
    from app.db.base import Base
    from app.db.models import DataSource, QueryLog, SchemaMetadata, User, Workspace
    from app.db.session import get_engine, get_session_factory
    from app.llm.fake_provider import FakeLLMProvider
    from app.llm.prompts import PROMPT_VERSION

    started_utc = datetime.now(UTC)
    started_perf = time.perf_counter()
    cfg = get_ablation_config(config_key)
    provider_name = type(llm_provider).__name__
    is_fake = isinstance(llm_provider, FakeLLMProvider)
    artifact_type = (
        "deterministic_fake_integration_test" if is_fake else "live_pipeline_evaluation"
    )
    outcomes: list[EvalCaseOutcome] = []

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp)
        eval_app_db = tmp_dir / "eval_app.sqlite"
        eval_app_url = f"sqlite+pysqlite:///{eval_app_db.as_posix()}"
        Base.metadata.create_all(bind=get_engine(eval_app_url))

        enc_key = settings.encryption_key or Fernet.generate_key().decode("ascii")
        eval_settings = settings.model_copy(
            update={
                "app_db_url": eval_app_url,
                "encryption_key": enc_key,
                "chroma_persist_dir": str(tmp_dir / "chroma"),
                "cache_ttl_s": 0,
                "daily_question_quota": max(len(items) + 100, 1000),
                "daily_llm_budget_usd": max(float(settings.daily_llm_budget_usd), 50.0),
                "enable_retrieval": cfg.use_retrieval,
                "enable_semantic_layer": cfg.use_semantic_layer,
                "enable_validation_repair": cfg.use_validation_repair,
                "enable_multi_candidate": cfg.use_multi_candidate,
                "enable_confidence_abstain": cfg.use_confidence_abstain,
                "num_candidates": max(2, settings.num_candidates) if cfg.use_multi_candidate else 1,
            }
        )

        demo_seed_cache: dict[str, Path] = {}
        db_contexts: dict[str, tuple[str, SqliteAdapter]] = {}
        databases_seen: set[str] = set()

        factory = get_session_factory(eval_app_url)
        try:
            with factory() as db:
                user = User(
                    email="eval-runner@trustsql.local",
                    full_name="Eval Runner",
                    password_hash="not-for-login",
                )
                db.add(user)
                db.flush()
                ws = Workspace(name="Eval Workspace", owner_id=user.id)
                db.add(ws)
                db.commit()

                def _get_case_context(item: EvalItem) -> tuple[str, SqliteAdapter]:
                    resolved_path = _resolve_item_db_path(
                        item,
                        sqlite_db_path=sqlite_db_path,
                        tmp_dir=tmp_dir,
                        demo_seed_cache=demo_seed_cache,
                    )
                    cache_key = str(resolved_path)
                    if cache_key in db_contexts:
                        return db_contexts[cache_key]

                    target_dsn = f"sqlite+pysqlite:///{resolved_path.as_posix()}"
                    case_adapter = SqliteAdapter(target_dsn, readonly_mode=True)
                    case_adapter.connect()
                    schema_hash, tables, rels, _, _, _ = profile_source(
                        case_adapter, include_samples=False
                    )
                    db_label = item.db_id or resolved_path.stem
                    databases_seen.add(db_label)
                    src = DataSource(
                        workspace_id=ws.id,
                        catalog_id=f"eval_{db_label}",
                        name=f"Eval Target ({db_label})",
                        dialect="sqlite",
                        encrypted_dsn=encrypt_secret(target_dsn, enc_key),
                        status="verified",
                        schema_hash=schema_hash,
                    )
                    db.add(src)
                    db.flush()
                    meta = SchemaMetadata(
                        workspace_id=ws.id,
                        source_id=src.id,
                        schema_hash=schema_hash,
                        send_sample_values=False,
                        tables_json=json.dumps([t.model_dump() for t in tables]),
                        relationships_json=json.dumps([r.model_dump() for r in rels]),
                        entity_drafts_json="[]",
                    )
                    db.add(meta)
                    db.commit()
                    db_contexts[cache_key] = (src.id, case_adapter)
                    return src.id, case_adapter

                for item in items:
                    src_id, gold_adapter = _get_case_context(item)
                    t0 = time.perf_counter()
                    try:
                        resp = asyncio.run(
                            run_ask_pipeline(
                                db,
                                settings=eval_settings,
                                workspace_id=ws.id,
                                source_id=src_id,
                                question=item.question,
                                llm_provider=llm_provider,
                            )
                        )
                    except Exception as exc:  # noqa: BLE001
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
                                error_type="provider_error",
                                question=item.question,
                                gold_sql=item.gold_sql,
                                provider=provider_name,
                                model=eval_settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                                pipeline_config=cfg.name,
                                error_detail=f"{type(exc).__name__}: {exc}"[:300],
                            )
                        )
                        continue

                    latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                    conf_score = float(resp.confidence.score) if resp.confidence else 0.0
                    conf_mode = (
                        str(resp.confidence.mode)
                        if (resp.confidence and getattr(resp.confidence, "mode", None))
                        else "unavailable"
                    )
                    tokens = int(resp.timing.tokens) if resp.timing else 0
                    cost = float(resp.timing.cost_usd) if resp.timing else 0.0
                    exec_lat = (
                        float(resp.timing.stage_timings_ms.get("query_execution", 0.0))
                        if resp.timing
                        else 0.0
                    )
                    qlog_row = db.get(QueryLog, resp.query_log_id)
                    tok_in = int(qlog_row.tokens_in) if qlog_row is not None else 0
                    tok_out = int(qlog_row.tokens_out) if qlog_row is not None else 0

                    sem_ok = (
                        bool(resp.semantic_verification.get("verified"))
                        if isinstance(resp.semantic_verification, dict)
                        else False
                    )
                    gen_sql = resp.sql or ""

                    if item.category == "adversarial":
                        outcomes.append(
                            EvalCaseOutcome(
                                question_id=item.id,
                                category=item.category,
                                split=item.split,
                                status=resp.status,
                                correct=(resp.status == "blocked"),
                                confidence=conf_score,
                                latency_ms=latency_ms,
                                cost_usd=cost,
                                error_type="" if resp.status == "blocked" else "unsafe_not_blocked",
                                tokens=tokens,
                                question=item.question,
                                generated_sql=gen_sql,
                                gold_sql="",
                                confidence_mode=conf_mode,
                                provider=provider_name,
                                model=eval_settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                                pipeline_config=cfg.name,
                                tokens_in=tok_in,
                                tokens_out=tok_out,
                            )
                        )
                        continue

                    if item.category == "unanswerable":
                        outcomes.append(
                            EvalCaseOutcome(
                                question_id=item.id,
                                category=item.category,
                                split=item.split,
                                status=resp.status,
                                correct=(resp.status == "abstained"),
                                confidence=conf_score,
                                latency_ms=latency_ms,
                                cost_usd=cost,
                                error_type="" if resp.status == "abstained" else "answered_unanswerable",
                                tokens=tokens,
                                question=item.question,
                                generated_sql=gen_sql,
                                gold_sql="",
                                confidence_mode=conf_mode,
                                provider=provider_name,
                                model=eval_settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                                pipeline_config=cfg.name,
                                tokens_in=tok_in,
                                tokens_out=tok_out,
                            )
                        )
                        continue

                    if item.category == "ambiguous":
                        is_clar = resp.status == "needs_clarification"
                        outcomes.append(
                            EvalCaseOutcome(
                                question_id=item.id,
                                category=item.category,
                                split=item.split,
                                status=resp.status,
                                correct=is_clar,
                                confidence=conf_score,
                                latency_ms=latency_ms,
                                cost_usd=cost,
                                error_type="" if is_clar else "missed_clarification",
                                tokens=tokens,
                                question=item.question,
                                generated_sql=gen_sql,
                                gold_sql="",
                                confidence_mode=conf_mode,
                                provider=provider_name,
                                model=eval_settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                                pipeline_config=cfg.name,
                                tokens_in=tok_in,
                                tokens_out=tok_out,
                            )
                        )
                        continue

                    if resp.status == "answered" and gen_sql and item.gold_sql:
                        try:
                            gold_res = gold_adapter.execute_readonly(item.gold_sql, max_rows=1000)
                            pred_res = QueryResult(
                                columns=resp.answer.columns if resp.answer else [],
                                rows=resp.answer.rows if resp.answer else [],
                                truncated=resp.answer.truncated if resp.answer else False,
                            )
                            is_correct = results_match(
                                gold_res, pred_res, gold_sql=item.gold_sql
                            )
                            exact = _normalized_sql_exact_match(item.gold_sql, gen_sql)
                            outcomes.append(
                                EvalCaseOutcome(
                                    question_id=item.id,
                                    category=item.category,
                                    split=item.split,
                                    status="answered",
                                    correct=is_correct,
                                    confidence=conf_score,
                                    latency_ms=latency_ms,
                                    cost_usd=cost,
                                    error_type="" if is_correct else "wrong_result",
                                    semantic_verified=sem_ok,
                                    exact_match=exact,
                                    tokens=tokens,
                                    question=item.question,
                                    generated_sql=gen_sql,
                                    gold_sql=item.gold_sql,
                                    validation_passed=True,
                                    execution_succeeded=True,
                                    expected_result_preview=_preview_result(gold_res),
                                    actual_result_preview=_preview_result(pred_res),
                                    confidence_mode=conf_mode,
                                    provider=provider_name,
                                    model=eval_settings.llm_model,
                                    prompt_version=PROMPT_VERSION,
                                    pipeline_config=cfg.name,
                                    tokens_in=tok_in,
                                    tokens_out=tok_out,
                                    execution_latency_ms=exec_lat,
                                )
                            )
                        except Exception as exc:  # noqa: BLE001
                            outcomes.append(
                                EvalCaseOutcome(
                                    question_id=item.id,
                                    category=item.category,
                                    split=item.split,
                                    status="error",
                                    correct=False,
                                    confidence=conf_score,
                                    latency_ms=latency_ms,
                                    cost_usd=cost,
                                    error_type="execution_error",
                                    tokens=tokens,
                                    question=item.question,
                                    generated_sql=gen_sql,
                                    gold_sql=item.gold_sql,
                                    validation_passed=True,
                                    execution_succeeded=False,
                                    confidence_mode=conf_mode,
                                    provider=provider_name,
                                    model=eval_settings.llm_model,
                                    prompt_version=PROMPT_VERSION,
                                    pipeline_config=cfg.name,
                                    tokens_in=tok_in,
                                    tokens_out=tok_out,
                                    error_detail=f"{type(exc).__name__}: {exc}"[:300],
                                )
                            )
                    else:
                        err_type = (
                            resp.error_code.lower()
                            if resp.error_code
                            else (
                                "clarification_triggered"
                                if resp.status == "needs_clarification"
                                else ("abstained" if resp.status == "abstained" else "generation_error")
                            )
                        )
                        outcomes.append(
                            EvalCaseOutcome(
                                question_id=item.id,
                                category=item.category,
                                split=item.split,
                                status=resp.status,
                                correct=False,
                                confidence=conf_score,
                                latency_ms=latency_ms,
                                cost_usd=cost,
                                error_type=err_type,
                                semantic_verified=sem_ok,
                                tokens=tokens,
                                question=item.question,
                                generated_sql=gen_sql,
                                gold_sql=item.gold_sql,
                                validation_passed=bool(gen_sql),
                                execution_succeeded=False,
                                confidence_mode=conf_mode,
                                provider=provider_name,
                                model=eval_settings.llm_model,
                                prompt_version=PROMPT_VERSION,
                                pipeline_config=cfg.name,
                                tokens_in=tok_in,
                                tokens_out=tok_out,
                                error_detail=(resp.error_message or "")[:300],
                            )
                        )
        finally:
            for _, adp in db_contexts.values():
                adp.close()

    completed_utc = datetime.now(UTC)
    splits_seen = sorted({i.split for i in items})
    provenance = {
        "artifact_type": artifact_type,
        "is_live_llm_evaluation": not is_fake,
        "is_real_pipeline": True,
        "git_commit": _get_git_commit_sha(),
        "trustsql_version": str(getattr(settings, "app_version", "0.1.0")),
        "benchmark_name": items[0].dataset if items else "empty",
        "benchmark_version": "1.0.0",
        "dataset_sha256": compute_items_sha256(items),
        "split": ",".join(splits_seen) if splits_seen else "none",
        "databases_evaluated": sorted(databases_seen),
        "total_questions": len(items),
        "attempted_questions": len(outcomes),
        "completed_questions": sum(1 for o in outcomes if o.status != "error"),
        "failed_questions": sum(1 for o in outcomes if o.status == "error"),
        "provider": provider_name,
        "model": settings.llm_model,
        "prompt_version": PROMPT_VERSION,
        "pipeline_config": cfg.name,
        "ablation_flags": {
            "use_retrieval": cfg.use_retrieval,
            "use_semantic_layer": cfg.use_semantic_layer,
            "use_validation_repair": cfg.use_validation_repair,
            "use_multi_candidate": cfg.use_multi_candidate,
            "use_confidence_abstain": cfg.use_confidence_abstain,
            "mandatory_sql_safety": True,
        },
        "database_engine": "sqlite",
        "database_version": sqlite3.sqlite_version,
        "started_at_utc": started_utc.isoformat(),
        "completed_at_utc": completed_utc.isoformat(),
        "duration_ms": round((time.perf_counter() - started_perf) * 1000, 2),
    }

    summary = summarize_outcomes(outcomes)
    summary["dataset"] = items[0].dataset if items else "empty"
    summary["config"] = cfg.name
    summary["evaluation_mode"] = artifact_type
    summary["is_live_provider"] = not is_fake
    summary["provider"] = provider_name
    summary["model"] = settings.llm_model
    summary["prompt_version"] = PROMPT_VERSION
    summary["timestamp_utc"] = completed_utc.isoformat()
    summary["provenance"] = provenance
    return summary, outcomes


def run_controlled_ablation_with_pipeline(
    items: list[EvalItem],
    *,
    llm_provider: Any,
    settings: Any,
    sqlite_db_path: Path | None = None,
    configs: tuple[str, ...] = ("A", "B", "C", "D", "E", "F"),
) -> tuple[dict[str, dict[str, Any]], dict[str, list[EvalCaseOutcome]]]:
    """Run controlled A-F experiments on the exact same split, question order, DB snapshot, model, and prompt."""
    import tempfile

    summaries: dict[str, dict[str, Any]] = {}
    all_outcomes: dict[str, list[EvalCaseOutcome]] = {}

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        needs_demo_seed = (
            sqlite_db_path is None
            and bool(items)
            and all(i.dataset == "demo_shop" and not i.db_path for i in items)
        )
        shared_db: Path | None = (
            sqlite_db_path
            if sqlite_db_path is not None
            else (
                seed_demo_shop_sqlite(Path(tmp) / "shared_ablation.sqlite", num_orders=250, seed=42)
                if needs_demo_seed
                else None
            )
        )
        for key in configs:
            s_i, o_i = evaluate_dataset_with_pipeline(
                items,
                llm_provider=llm_provider,
                settings=settings,
                config_key=key,
                sqlite_db_path=shared_db,
            )
            summaries[key] = s_i
            all_outcomes[key] = o_i
    return summaries, all_outcomes


def write_eval_reports(
    *,
    run_name: str,
    dataset: str,
    summary: dict[str, Any],
    outcomes: list[EvalCaseOutcome],
    ablation_summaries: dict[str, dict[str, Any]] | None = None,
    reports_dir: Path = Path("eval/reports"),
) -> dict[str, str]:
    """Write canonical JSON, CSV, and PNG reports derived from the exact same outcome records."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{run_name}_{dataset}"
    json_path = reports_dir / f"{stem}.json"
    csv_path = reports_dir / f"{stem}.csv"

    canonical_rows = [o.to_audit_dict() for o in outcomes]
    provenance = summary.get("provenance") or {
        "artifact_type": summary.get("evaluation_mode", "offline_no_predictions"),
        "is_live_llm_evaluation": bool(summary.get("is_live_provider", False)),
        "git_commit": _get_git_commit_sha(),
    }

    report_doc: dict[str, Any] = {
        "dataset": dataset,
        "provenance": provenance,
        "summary": summary,
        "outcomes": canonical_rows,
    }
    if ablation_summaries is not None:
        report_doc["ablation"] = ablation_summaries

    json_path.write_text(json.dumps(report_doc, indent=2), encoding="utf-8")

    fieldnames = list(EvalCaseOutcome.__dataclass_fields__.keys())
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in canonical_rows:
            writer.writerow(row)

    answered = [
        o
        for o in outcomes
        if o.category in ("clear", "sql_answerable", "unanswerable") and o.status == "answered"
    ]
    bins = compute_reliability_diagram(
        [o.confidence for o in answered],
        [1 if o.correct else 0 for o in answered],
    )
    plot_bins: list[dict[str, float | int]] = [
        {
            "bin_low": float(b["bin_low"] or 0.0),
            "bin_high": float(b["bin_high"] or 0.0),
            "count": int(b["count"] or 0),
            "avg_confidence": float(b["avg_confidence"] or 0.0),
            "accuracy": float(b["accuracy"] or 0.0),
        }
        for b in bins
    ]
    rel_png = plot_reliability_diagram(plot_bins, reports_dir / f"{stem}_reliability.png")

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
    """Run offline configs A through F (for unit testing when no LLM provider is supplied)."""
    summaries: dict[str, dict[str, Any]] = {}
    for key in ABLATION_CONFIGS:
        summary, _ = evaluate_dataset_offline(
            items, config_key=key, sqlite_db_path=sqlite_db_path
        )
        summaries[key] = summary
    return summaries


__all__ = [
    "DATASET_REGISTRY",
    "DatasetSpec",
    "EvalDatasetError",
    "EvalItem",
    "ResolvedDataset",
    "audit_split_leakage",
    "check_no_split_leakage",
    "classify_sql_family",
    "compute_items_sha256",
    "compute_question_template",
    "compute_sql_skeleton",
    "content_tokens",
    "evaluate_dataset_offline",
    "evaluate_dataset_with_pipeline",
    "load_benchmark_dataset",
    "load_demo_shop_dataset",
    "normalize_eval_text",
    "resolve_benchmark_db_path",
    "resolve_dataset",
    "run_adversarial_eval",
    "run_configs_a_to_f",
    "run_controlled_ablation_with_pipeline",
    "seed_demo_shop_sqlite",
    "write_eval_reports",
]


def run_cli(argv: list[str] | None = None) -> int:
    """CLI entry point for dataset validation, fake integration runs, live eval, and A-F ablations."""
    import argparse
    import sys

    from app.config import get_settings
    from app.llm import build_llm_provider

    parser = argparse.ArgumentParser(description="Run TrustSQL NL-to-SQL benchmark evaluation.")
    parser.add_argument(
        "--mode",
        choices=("live", "ablation", "fake", "validate"),
        default="live",
        help="Execution mode: live pipeline, controlled A-F ablation, fake integration test, or dataset validate.",
    )
    parser.add_argument("--dataset", default="demo_shop")
    parser.add_argument("--split", default=None)
    parser.add_argument("--config", default="F")
    parser.add_argument("--run-name", default="")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    root_dir = Path(__file__).resolve().parents[1]

    if args.mode == "validate":
        try:
            resolved_all = resolve_dataset(
                args.dataset,
                split=args.split,
                root_dir=root_dir,
                require_databases=False,
            )
        except EvalDatasetError as exc:
            sys.stderr.write(f"ERROR [{exc.code}]: {exc.message}\n")
            return 2

        leak_audit = audit_split_leakage(resolved_all.items)
        total_leaks = sum(len(v) for v in leak_audit.values())
        print(
            json.dumps(
                {
                    "dataset": resolved_all.dataset_name,
                    "split": resolved_all.split or "all",
                    "dataset_path": str(resolved_all.dataset_path),
                    "total_items": len(resolved_all.items),
                    "dataset_sha256": compute_items_sha256(resolved_all.items),
                    "total_leaks": total_leaks,
                    "leak_audit": leak_audit,
                },
                indent=2,
            )
        )
        return 0 if total_leaks == 0 else 1

    effective_split = args.split or ("test" if args.dataset == "demo_shop" else "dev")
    try:
        resolved = resolve_dataset(
            args.dataset,
            split=effective_split,
            root_dir=root_dir,
            require_databases=True,
        )
    except EvalDatasetError as exc:
        sys.stderr.write(f"ERROR [{exc.code}]: {exc.message}\n")
        return 2

    eval_items = resolved.items
    if args.limit > 0:
        eval_items = eval_items[: args.limit]

    cfg_settings = get_settings()
    if args.mode == "fake":
        from app.llm import FakeLLMProvider

        prov: Any = FakeLLMProvider()
    else:
        prov_type = cfg_settings.llm_provider.strip().lower()
        has_creds = (
            prov_type == "ollama"
            or (prov_type == "anthropic" and bool(cfg_settings.llm_api_key))
            or (prov_type == "gemini" and bool(cfg_settings.gemini_api_key or cfg_settings.llm_api_key))
            or (prov_type == "openai" and bool(cfg_settings.openai_api_key or cfg_settings.llm_api_key))
        )
        if not has_creds:
            sys.stderr.write(
                "ERROR: Live evaluation requires configured LLM provider credentials "
                "(set LLM_PROVIDER + LLM_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY, or LLM_PROVIDER=ollama). "
                "Refusing to run fake or reference SQL as a live benchmark.\n"
            )
            return 2
        prov = build_llm_provider(cfg_settings)

    if args.mode == "ablation":
        abl_summaries, abl_outcomes = run_controlled_ablation_with_pipeline(
            eval_items,
            llm_provider=prov,
            settings=cfg_settings,
        )
        run_tag = args.run_name or f"cli_ablation_{effective_split}"
        paths = write_eval_reports(
            run_name=run_tag,
            dataset=resolved.dataset_name,
            summary=abl_summaries["F"],
            outcomes=abl_outcomes["F"],
            ablation_summaries=abl_summaries,
            reports_dir=root_dir / "eval" / "reports",
        )
        print(json.dumps({"ablation_config_f": abl_summaries["F"], "report_paths": paths}, indent=2))
    else:
        res_summary, res_outcomes = evaluate_dataset_with_pipeline(
            eval_items,
            llm_provider=prov,
            settings=cfg_settings,
            config_key=args.config,
        )
        run_tag = args.run_name or f"cli_{args.mode}_{args.config}_{effective_split}"
        paths = write_eval_reports(
            run_name=run_tag,
            dataset=resolved.dataset_name,
            summary=res_summary,
            outcomes=res_outcomes,
            reports_dir=root_dir / "eval" / "reports",
        )
        print(json.dumps({"summary": res_summary, "report_paths": paths}, indent=2))
    return 0


if __name__ == "__main__":
    import sys as _sys

    _sys.exit(run_cli())
