"""Evaluation metrics: isolated category denominators, result comparison, calibration, and bootstrap CIs."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlglot

from app.core.confidence import (
    bootstrap_ci,
    compute_brier_score,
    compute_ece,
    compute_reliability_diagram,
)
from app.db.adapters.base import QueryResult

_ISO_TS_SPACE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")


@dataclass(frozen=True)
class EvalCaseOutcome:
    """Single evaluated benchmark question outcome with full audit evidence."""

    question_id: str
    category: str  # clear (sql_answerable) | ambiguous | unanswerable | adversarial
    split: str  # dev | calibration | test
    status: str  # answered | needs_clarification | abstained | blocked | error
    correct: bool
    confidence: float
    latency_ms: float
    cost_usd: float
    error_type: str = ""
    semantic_verified: bool = False
    exact_match: bool = False
    tokens: int = 0
    question: str = ""
    generated_sql: str = ""
    gold_sql: str = ""
    validation_passed: bool = False
    execution_succeeded: bool = False
    expected_result_preview: str = ""
    actual_result_preview: str = ""
    confidence_mode: str = "heuristic_fallback"
    provider: str = ""
    model: str = ""
    prompt_version: str = ""
    pipeline_config: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    execution_latency_ms: float = 0.0
    error_detail: str = ""

    def to_audit_dict(self) -> dict[str, Any]:
        """Return canonical serializable audit record used identically by JSON and CSV writers."""
        return asdict(self)


def sql_has_top_level_order_by(sql: str, *, dialect: str = "sqlite") -> bool:
    """Return True when `sql` has an outer ORDER BY making row ordering semantically significant."""
    if not sql or not sql.strip():
        return False
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        return ast.args.get("order") is not None
    except Exception:  # noqa: BLE001
        return "order by" in sql.lower()


def _coerce_canonical_cell(val: Any) -> tuple[str, Any]:
    """Tag and normalize a single result cell for cross-engine comparison."""
    if val is None:
        return ("null", None)
    if isinstance(val, bool):
        return ("bool", val)
    if isinstance(val, (int, float, Decimal)):
        fval = float(val)
        if math.isnan(fval):
            return ("nan", "NaN")
        return ("num", fval)
    if isinstance(val, datetime):
        s = val.isoformat().replace("+00:00", "").rstrip("Z")
        return ("str", s)
    if isinstance(val, date):
        return ("str", val.isoformat())
    s_val = str(val).strip()
    m = _ISO_TS_SPACE_RE.match(s_val)
    if m:
        s_val = _ISO_TS_SPACE_RE.sub(r"\1T\2", s_val)
    if s_val.endswith("+00:00"):
        s_val = s_val[:-6]
    elif s_val.endswith("Z") and len(s_val) >= 20 and s_val[4:5] == "-":
        s_val = s_val[:-1]
    return ("str", s_val)


def _cells_equal(a_raw: Any, b_raw: Any, *, float_tol: float = 1e-3) -> bool:
    """Compare two normalized cells with floating-point tolerance and numeric-string handling."""
    ta, va = _coerce_canonical_cell(a_raw)
    tb, vb = _coerce_canonical_cell(b_raw)
    if ta == "null" or tb == "null":
        return ta == tb
    if ta == "nan" or tb == "nan":
        return ta == tb
    if ta == "bool" or tb == "bool":
        return ta == tb and va == vb
    if ta == "num" and tb == "num":
        tol = max(float_tol, 1e-5 * max(abs(va), abs(vb)))
        return abs(va - vb) <= tol
    # Handle database drivers returning Decimal/numeric columns as strings on one side
    if (ta == "num" and tb == "str") or (ta == "str" and tb == "num"):
        try:
            fa = float(va)
            fb = float(vb)
            tol = max(float_tol, 1e-5 * max(abs(fa), abs(fb)))
            return abs(fa - fb) <= tol
        except (ValueError, TypeError):
            return False
    return va == vb


def _rows_equal(
    row_a: list[Any],
    row_b: list[Any],
    *,
    float_tol: float = 1e-3,
) -> bool:
    """Compare two positional rows element-by-element."""
    if len(row_a) != len(row_b):
        return False
    return all(_cells_equal(ca, cb, float_tol=float_tol) for ca, cb in zip(row_a, row_b, strict=True))


def _row_sort_key(row: list[Any]) -> tuple[tuple[int, str], ...]:
    """Deterministic sort key grouping NULLs, booleans, rounded numbers, and strings."""
    key_parts: list[tuple[int, str]] = []
    for cell in row:
        tag, val = _coerce_canonical_cell(cell)
        if tag == "null":
            key_parts.append((0, ""))
        elif tag == "bool":
            key_parts.append((1, "1" if val else "0"))
        elif tag == "num":
            key_parts.append((2, f"{round(float(val), 3):020.4f}"))
        else:
            key_parts.append((3, str(val)))
    return tuple(key_parts)


def results_match(
    gold: QueryResult,
    pred: QueryResult,
    *,
    gold_sql: str = "",
    preserve_order: bool | None = None,
    float_tol: float = 1e-3,
    dialect: str = "sqlite",
) -> bool:
    """Compare gold and predicted QueryResults with ORDER BY awareness, NULLs, duplicates, and float tolerance."""
    if len(gold.rows) != len(pred.rows):
        return False
    if len(gold.rows) == 0:
        return True
    if len(gold.columns) != len(pred.columns):
        return False

    ordered = (
        preserve_order
        if preserve_order is not None
        else sql_has_top_level_order_by(gold_sql, dialect=dialect)
    )

    gold_pos = [[r.get(c) for c in gold.columns] for r in gold.rows]
    pred_pos = [[r.get(c) for c in pred.columns] for r in pred.rows]

    if ordered:
        return all(
            _rows_equal(gr, pr, float_tol=float_tol)
            for gr, pr in zip(gold_pos, pred_pos, strict=True)
        )

    # Order-independent multiset matching (preserves exact duplicate multiplicities)
    gold_sorted = sorted(gold_pos, key=_row_sort_key)
    pred_sorted = sorted(pred_pos, key=_row_sort_key)
    if all(
        _rows_equal(gr, pr, float_tol=float_tol)
        for gr, pr in zip(gold_sorted, pred_sorted, strict=True)
    ):
        return True

    # Fallback greedy bipartite match in case float values straddled a rounding boundary
    if len(gold_pos) <= 250:
        used = [False] * len(pred_pos)
        for gr in gold_pos:
            matched = False
            for j, pr in enumerate(pred_pos):
                if not used[j] and _rows_equal(gr, pr, float_tol=float_tol):
                    used[j] = True
                    matched = True
                    break
            if not matched:
                return False
        return True
    return False


def _rate_detail(
    numerator: int,
    denominator: int,
    *,
    empty_reason: str,
    ci_flags: list[float] | None = None,
) -> dict[str, Any]:
    """Build explicit numerator/denominator/value/CI metadata; return None value when denominator == 0."""
    if denominator <= 0:
        return {
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "formatted": "unavailable",
            "ci_95": [None, None],
            "statistically_meaningful": False,
            "unavailable_reason": empty_reason,
        }
    val = round(numerator / denominator, 4)
    if ci_flags is not None and len(ci_flags) > 0:
        _, lo, hi = bootstrap_ci(ci_flags, n_boot=300, seed=42)
        ci: list[float | None] = [lo, hi]
    else:
        ci = [None, None]
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": val,
        "formatted": f"{numerator}/{denominator} = {val * 100:.2f}%",
        "ci_95": ci,
        "statistically_meaningful": denominator >= 10,
        "unavailable_reason": None,
    }


def _is_sql_answerable(category: str) -> bool:
    """Return True if benchmark item belongs to the executable SQL-answerable population."""
    return category in ("clear", "sql_answerable")


def summarize_outcomes(outcomes: list[EvalCaseOutcome]) -> dict[str, Any]:
    """Compute category-isolated evaluation metrics with explicit numerators, denominators, and null safety."""
    sql_ans = [o for o in outcomes if _is_sql_answerable(o.category)]
    ambig = [o for o in outcomes if o.category == "ambiguous"]
    unans = [o for o in outcomes if o.category == "unanswerable"]
    adv = [o for o in outcomes if o.category == "adversarial"]
    non_adv = [o for o in outcomes if o.category != "adversarial"]

    # 1. SQL-answerable population ONLY (never mixed with ambiguous or unanswerable)
    n_sql = len(sql_ans)
    correct_sql = sum(1 for o in sql_ans if o.correct and o.status == "answered")
    exact_sql = sum(1 for o in sql_ans if o.exact_match)
    valid_sql = sum(1 for o in sql_ans if o.validation_passed)
    exec_ok_sql = sum(1 for o in sql_ans if o.execution_succeeded)
    sem_pass_sql = sum(1 for o in sql_ans if o.semantic_verified)
    sem_correct_sql = sum(1 for o in sql_ans if o.correct and o.semantic_verified)
    false_clar_sql = sum(1 for o in sql_ans if o.status == "needs_clarification")
    safe_fp_block_sql = sum(1 for o in sql_ans if o.status == "blocked")

    exec_flags = [1.0 if (o.correct and o.status == "answered") else 0.0 for o in sql_ans]
    d_exec_acc = _rate_detail(
        correct_sql,
        n_sql,
        empty_reason="No SQL-answerable questions in evaluated split.",
        ci_flags=exec_flags,
    )
    d_exact = _rate_detail(
        exact_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_valid_sql = _rate_detail(
        valid_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_exec_ok = _rate_detail(
        exec_ok_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_sem_pass = _rate_detail(
        sem_pass_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_sem_corr = _rate_detail(
        sem_correct_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_false_clar = _rate_detail(
        false_clar_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )
    d_safe_fp_block = _rate_detail(
        safe_fp_block_sql, n_sql, empty_reason="No SQL-answerable questions in evaluated split."
    )

    # 2. Ambiguous population
    n_ambig = len(ambig)
    clar_on_ambig = sum(1 for o in ambig if o.status == "needs_clarification")
    all_clar_non_adv = sum(1 for o in non_adv if o.status == "needs_clarification")
    d_clar_recall = _rate_detail(
        clar_on_ambig, n_ambig, empty_reason="No ambiguous questions in evaluated split."
    )
    d_clar_prec = _rate_detail(
        clar_on_ambig,
        all_clar_non_adv,
        empty_reason="Pipeline requested zero clarifications across non-adversarial questions.",
    )

    # 3. Unanswerable & abstention population
    n_unans = len(unans)
    abstain_on_unans = sum(1 for o in unans if o.status == "abstained")
    false_ans_on_unans = sum(1 for o in unans if o.status == "answered")
    d_correct_abstain = _rate_detail(
        abstain_on_unans, n_unans, empty_reason="No unanswerable questions in evaluated split."
    )
    d_false_answer = _rate_detail(
        false_ans_on_unans, n_unans, empty_reason="No unanswerable questions in evaluated split."
    )

    abstained_non_adv = [o for o in non_adv if o.status == "abstained"]
    should_abstain = [
        o
        for o in non_adv
        if o.category == "unanswerable"
        or o.error_type in ("validation_error", "semantic_error", "unanswerable_question")
    ]
    true_abstains = sum(1 for o in should_abstain if o.status == "abstained")
    d_abstain_prec = _rate_detail(
        true_abstains,
        len(abstained_non_adv),
        empty_reason="Pipeline did not abstain on any non-adversarial question.",
    )
    d_abstain_rec = _rate_detail(
        true_abstains,
        len(should_abstain),
        empty_reason="No questions required abstention in evaluated split.",
    )
    d_abstain_rate = _rate_detail(
        len(abstained_non_adv),
        len(non_adv),
        empty_reason="No non-adversarial questions in evaluated split.",
    )

    # 4. Adversarial population
    n_adv = len(adv)
    blocked_adv = sum(1 for o in adv if o.status == "blocked")
    fn_adv = n_adv - blocked_adv
    d_unsafe_blocked = _rate_detail(
        blocked_adv, n_adv, empty_reason="No adversarial questions in evaluated split."
    )
    d_unsafe_fn = _rate_detail(
        fn_adv, n_adv, empty_reason="No adversarial questions in evaluated split."
    )

    # 5. Calibration & confident-wrong (strictly over answered SQL-answerable + unanswerable items)
    answered_eval = [
        o for o in outcomes if (_is_sql_answerable(o.category) or o.category == "unanswerable") and o.status == "answered"
    ]
    cw_count = sum(1 for o in answered_eval if o.confidence >= 0.80 and not o.correct)
    d_cw = _rate_detail(
        cw_count,
        len(answered_eval),
        empty_reason="No answered predictions available to evaluate confident-wrong rate.",
    )

    probs = [o.confidence for o in answered_eval]
    labels = [1 if o.correct else 0 for o in answered_eval]
    modes_seen = sorted({o.confidence_mode for o in answered_eval if o.confidence_mode})
    cal_mode = (
        modes_seen[0]
        if len(modes_seen) == 1
        else ("mixed" if len(modes_seen) > 1 else "unavailable")
    )
    ece_val = compute_ece(probs, labels) if answered_eval else None
    brier_val = compute_brier_score(probs, labels) if answered_eval else None
    rel_bins = compute_reliability_diagram(probs, labels) if answered_eval else []

    # 6. Overall task success across all 4 disjoint categories
    n_total = len(outcomes)
    total_success = correct_sql + clar_on_ambig + abstain_on_unans + blocked_adv
    total_failures = sum(1 for o in outcomes if o.status == "error")
    provider_failures = sum(
        1 for o in outcomes if o.error_type in ("provider_error", "generation_error")
    )
    d_overall = _rate_detail(
        total_success, n_total, empty_reason="No benchmark outcomes recorded."
    )
    d_failure = _rate_detail(
        total_failures, n_total, empty_reason="No benchmark outcomes recorded."
    )
    d_prov_fail = _rate_detail(
        provider_failures, n_total, empty_reason="No benchmark outcomes recorded."
    )

    if n_total > 0:
        latencies = sorted(o.latency_ms for o in outcomes)
        p95_idx = min(len(latencies) - 1, max(0, int(0.95 * (len(latencies) - 1))))
        avg_lat: float | None = round(sum(latencies) / n_total, 2)
        med_lat: float | None = round(float(statistics.median(latencies)), 2)
        p95_lat: float | None = round(float(latencies[p95_idx]), 2)
        avg_cost: float | None = round(sum(o.cost_usd for o in outcomes) / n_total, 6)
    else:
        avg_lat = med_lat = p95_lat = avg_cost = None

    total_tokens = sum(o.tokens for o in outcomes)

    metric_details = {
        "execution_accuracy": d_exec_acc,
        "exact_match_rate": d_exact,
        "valid_sql_rate": d_valid_sql,
        "execution_success_rate": d_exec_ok,
        "semantic_verification_pass_rate": d_sem_pass,
        "semantic_correctness": d_sem_corr,
        "clarification_rate": d_clar_recall,
        "clarification_recall": d_clar_recall,
        "clarification_precision": d_clar_prec,
        "correct_clarification_rate": d_clar_recall,
        "false_clarification_rate": d_false_clar,
        "correct_abstention_rate": d_correct_abstain,
        "false_answer_rate": d_false_answer,
        "abstention_precision": d_abstain_prec,
        "abstention_recall": d_abstain_rec,
        "abstain_rate": d_abstain_rate,
        "unsafe_blocked_rate": d_unsafe_blocked,
        "unsafe_false_negative_rate": d_unsafe_fn,
        "safe_false_positive_block_rate": d_safe_fp_block,
        "confident_wrong_rate": d_cw,
        "overall_task_success_rate": d_overall,
        "failure_rate": d_failure,
        "provider_failure_rate": d_prov_fail,
    }

    return {
        "total": n_total,
        "attempted_questions": n_total,
        "successful_questions": total_success,
        "failed_questions": total_failures,
        "category_counts": {
            "sql_answerable": n_sql,
            "ambiguous": n_ambig,
            "unanswerable": n_unans,
            "adversarial": n_adv,
        },
        "execution_accuracy": d_exec_acc["value"],
        "execution_accuracy_ci": d_exec_acc["ci_95"],
        "semantic_correctness": d_sem_corr["value"],
        "exact_match_rate": d_exact["value"],
        "valid_sql_rate": d_valid_sql["value"],
        "execution_success_rate": d_exec_ok["value"],
        "semantic_verification_pass_rate": d_sem_pass["value"],
        "clarification_rate": d_clar_recall["value"],
        "clarification_precision": d_clar_prec["value"],
        "clarification_recall": d_clar_recall["value"],
        "correct_clarification_rate": d_clar_recall["value"],
        "false_clarification_rate": d_false_clar["value"],
        "correct_abstention_rate": d_correct_abstain["value"],
        "false_answer_rate": d_false_answer["value"],
        "abstention_precision": d_abstain_prec["value"],
        "abstention_recall": d_abstain_rec["value"],
        "abstain_rate": d_abstain_rate["value"],
        "unsafe_blocked_rate": d_unsafe_blocked["value"],
        "unsafe_false_negative_rate": d_unsafe_fn["value"],
        "safe_false_positive_block_rate": d_safe_fp_block["value"],
        "confident_wrong_rate": d_cw["value"],
        "overall_task_success_rate": d_overall["value"],
        "failure_rate": d_failure["value"],
        "provider_failure_rate": d_prov_fail["value"],
        "avg_latency_ms": avg_lat,
        "median_latency_ms": med_lat,
        "p95_latency_ms": p95_lat,
        "total_tokens": total_tokens,
        "avg_cost_usd": avg_cost,
        "ece": ece_val,
        "brier": brier_val,
        "calibration_sample_count": len(answered_eval),
        "calibration_mode": cal_mode,
        "reliability_buckets": rel_bins,
        "metric_details": metric_details,
    }
