"""Deterministic and schema-aware semantic SQL verification engine.

Verifies whether a syntactically valid SQL query actually answers the user's
business question across metric selection, aggregation choice, date filters,
GROUP BY dimensions, join correctness, fan-out grain safety, null handling,
and confirmed semantic-layer definitions.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import sqlglot
from sqlglot import exp

from app.core.validator import SQLDialect, to_sqlglot_dialect
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload

IssueSeverity = Literal["error", "warning"]

_WORD_RE = re.compile(r"[a-z0-9_]+")

_MONETARY_QUESTION_RE = re.compile(
    r"\b(revenue|sales|turnover|spend|spent|amount|gmv|arr|mrr|profit|margin|cost|price|fees?|paid|payment|refunds?|discounts?)\b",
    re.IGNORECASE,
)
_QUANTITY_ONLY_QUESTION_RE = re.compile(
    r"\b(quantity|quantities|units?\s+sold|items?\s+sold|total\s+units|total\s+qty)\b",
    re.IGNORECASE,
)
_COUNT_QUESTION_RE = re.compile(
    r"\b(how\s+many|number\s+of|count\s+of|count\s+all|total\s+number\s+of)\b",
    re.IGNORECASE,
)
_AVG_QUESTION_RE = re.compile(
    r"\b(average|avg|mean)\b",
    re.IGNORECASE,
)
_SUM_TOTAL_QUESTION_RE = re.compile(
    r"\b(total|sum\s+of)\b",
    re.IGNORECASE,
)
_STRICT_RELATIVE_DATE_RE = re.compile(
    r"\b("
    r"last\s+month|previous\s+month|this\s+month|"
    r"last\s+week|previous\s+week|this\s+week|"
    r"last\s+quarter|previous\s+quarter|this\s+quarter|"
    r"last\s+year|previous\s+year|"
    r"yesterday|today|"
    r"last\s+\d+\s+(?:days?|weeks?|months?|years?)|"
    r"past\s+\d+\s+(?:days?|weeks?|months?|years?)|"
    r"in\s+q[1-4](?:\s+(?:19|20)\d{2})?|"
    r"in\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)(?:\s+(?:19|20)\d{2})?|"
    r"between\s+\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?\s+and\s+\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?"
    r")\b",
    re.IGNORECASE,
)
_BARE_YEAR_RE = re.compile(r"\bin\s+((?:19|20)\d{2})\b", re.IGNORECASE)
_GROUP_BY_PHRASE_RE = re.compile(
    r"\b(?:by|per|for\s+each|broken\s+down\s+by|grouped\s+by)\s+([a-zA-Z_][a-zA-Z0-9_ ]{1,30})",
    re.IGNORECASE,
)

_MONETARY_COL_TOKENS: frozenset[str] = frozenset(
    {
        "amt",
        "amount",
        "tot_amt",
        "net_amt",
        "disc_amt",
        "ship_amt",
        "rf_amt",
        "pay_amt",
        "rev",
        "revenue",
        "sales",
        "price",
        "prc",
        "unit_prc",
        "cost",
        "cost_prc",
        "fee",
        "fees",
        "profit",
        "total",
        "val",
        "value",
        "spend",
        "salary",
        "balance",
    }
)
_QUANTITY_OR_ID_COL_TOKENS: frozenset[str] = frozenset(
    {
        "qty",
        "quantity",
        "units",
        "cnt",
        "count",
        "id",
    }
)
_DATE_COL_HINTS: tuple[str, ...] = (
    "date",
    "time",
    "_dt",
    "_at",
    "created",
    "updated",
    "month",
    "year",
    "day",
    "timestamp",
)
_AGG_FUNC_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Sum,
    exp.Count,
    exp.Avg,
    exp.Min,
    exp.Max,
)


@dataclass(frozen=True)
class SemanticIssue:
    """Single semantic discrepancy detected in generated SQL."""

    code: str
    severity: IssueSeverity
    message: str
    evidence: str


@dataclass(frozen=True)
class SemanticVerificationResult:
    """Structured outcome of deterministic semantic SQL verification."""

    verified: bool
    score: float
    issues: list[SemanticIssue] = field(default_factory=list)
    explanation: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    suggested_repair: str | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None
    confidence_features: dict[str, float] = field(default_factory=dict)

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize verification outcome for API responses and persistence."""
        return {
            "verified": self.verified,
            "score": self.score,
            "issues": [asdict(i) for i in self.issues],
            "explanation": self.explanation,
            "evidence": self.evidence,
            "suggested_repair": self.suggested_repair,
            "needs_clarification": self.needs_clarification,
            "clarification_question": self.clarification_question,
            "confidence_features": self.confidence_features,
        }


def _col_is_monetary(col_name: str) -> bool:
    """Return True if a column identifier carries monetary/price/revenue semantics."""
    lower = col_name.lower()
    if lower in _MONETARY_COL_TOKENS:
        return True
    tokens = set(lower.split("_"))
    return bool(tokens & _MONETARY_COL_TOKENS) or any(
        lower.endswith(sfx) for sfx in ("_amt", "_prc", "_price", "_cost", "_rev", "_fee", "_sales")
    )


def _col_is_quantity_or_id(col_name: str) -> bool:
    """Return True if a column identifier represents a non-monetary count, quantity, or ID."""
    lower = col_name.lower()
    if lower in _QUANTITY_OR_ID_COL_TOKENS or lower.endswith("_id"):
        return True
    tokens = set(lower.split("_"))
    return bool(tokens & {"qty", "quantity", "units"}) and not _col_is_monetary(col_name)


def _col_is_date(col_name: str, data_type: str = "", column_role: str = "") -> bool:
    """Return True if a column is a date/timestamp attribute."""
    if column_role == "date":
        return True
    dt_lower = data_type.lower()
    if "date" in dt_lower or "time" in dt_lower:
        return True
    c_lower = col_name.lower()
    return any(c_lower.endswith(h) or h in c_lower for h in _DATE_COL_HINTS)


def _is_inside_window(node: exp.Expr) -> bool:
    """Return True when an aggregate node is wrapped directly in a window OVER (...) clause."""
    parent = node.parent
    while parent is not None and not isinstance(parent, exp.Select):
        if isinstance(parent, exp.Window):
            return True
        parent = parent.parent
    return False


def _collect_schema_maps(
    tables: list[TableProfile],
) -> tuple[
    dict[str, TableProfile],
    set[str],
    set[str],
    dict[str, set[str]],
]:
    """Extract lookup maps for tables, monetary columns, date columns, and PK/unique columns."""
    table_map: dict[str, TableProfile] = {}
    monetary_cols: set[str] = set()
    date_cols: set[str] = set()
    unique_cols_by_table: dict[str, set[str]] = {}

    for tbl in tables:
        t_low = tbl.name.lower()
        table_map[t_low] = tbl
        uniq: set[str] = set()
        for col in tbl.columns:
            c_low = col.name.lower()
            if _col_is_monetary(c_low):
                monetary_cols.add(c_low)
            if _col_is_date(c_low, col.data_type, col.column_role):
                date_cols.add(c_low)
            if col.is_primary_key or (tbl.row_count >= 5 and col.unique_pct >= 99.9 and col.null_pct == 0.0):
                uniq.add(c_low)
        unique_cols_by_table[t_low] = uniq

    return table_map, monetary_cols, date_cols, unique_cols_by_table


def verify_sql_semantics(
    *,
    question: str,
    sql: str,
    dialect: SQLDialect = "postgresql",
    tables: list[TableProfile] | None = None,
    relationships: list[RelationshipProfile] | None = None,
    semantic_layer: SemanticLayerPayload | None = None,
) -> SemanticVerificationResult:
    """Deterministically verify whether `sql` semantically answers `question`."""
    sg_dialect = to_sqlglot_dialect(dialect)
    try:
        tree = sqlglot.parse_one(sql, read=sg_dialect)
    except Exception as exc:  # noqa: BLE001
        issue = SemanticIssue(
            code="PARSE_ERROR",
            severity="error",
            message="SQL could not be parsed for semantic verification.",
            evidence=str(exc),
        )
        return SemanticVerificationResult(
            verified=False,
            score=0.0,
            issues=[issue],
            explanation=issue.message,
            confidence_features={
                "semantic_verification_score": 0.0,
                "metric_alignment": 0.0,
                "join_safety": 0.0,
                "grain_safety": 0.0,
                "filter_alignment": 0.0,
            },
        )

    table_list = tables or []
    rel_list = relationships or []
    table_map, schema_monetary_cols, schema_date_cols, unique_cols_by_table = _collect_schema_maps(
        table_list
    )

    issues: list[SemanticIssue] = []
    repair_hints: list[str] = []
    q_lower = question.strip().lower()

    cte_names = {
        (cte.alias_or_name or "").strip().lower()
        for cte in tree.find_all(exp.CTE)
        if (cte.alias_or_name or "").strip()
    }

    referenced_tables: list[str] = []
    alias_to_table: dict[str, str] = {}
    for tbl_node in tree.find_all(exp.Table):
        t_name = (tbl_node.name or "").strip().lower()
        has_db = bool((tbl_node.db or "").strip())
        if not t_name:
            continue
        if not has_db and t_name in cte_names:
            continue
        if t_name not in referenced_tables:
            referenced_tables.append(t_name)
        alias = (tbl_node.alias_or_name or t_name).strip().lower()
        alias_to_table[alias] = t_name
        alias_to_table[t_name] = t_name

    # Collect aggregations and columns inside aggregations
    agg_funcs: list[str] = []
    sum_avg_cols: list[str] = []
    has_multiplication_in_sum = False
    for agg in tree.find_all(*_AGG_FUNC_TYPES):
        if _is_inside_window(agg):
            continue
        agg_name = type(agg).__name__.upper()
        agg_funcs.append(agg_name)
        if isinstance(agg, (exp.Sum, exp.Avg)):
            if next(agg.find_all(exp.Mul), None) is not None:
                has_multiplication_in_sum = True
            for col in agg.find_all(exp.Column):
                cname = (col.name or "").strip().lower()
                if cname and cname != "*":
                    sum_avg_cols.append(cname)

    all_referenced_cols = {
        (c.name or "").strip().lower()
        for c in tree.find_all(exp.Column)
        if (c.name or "").strip() and (c.name or "").strip() != "*"
    }

    metric_alignment = 1.0
    filter_alignment = 1.0
    join_safety = 1.0
    grain_safety = 1.0

    # 1. Metric selection check (e.g., "total revenue" -> SELECT SUM(quantity) FROM orders)
    asks_monetary = bool(_MONETARY_QUESTION_RE.search(q_lower)) and not bool(
        _QUANTITY_ONLY_QUESTION_RE.search(q_lower)
    )
    asks_count_only = bool(_COUNT_QUESTION_RE.search(q_lower)) and not asks_monetary

    if asks_monetary and sum_avg_cols:
        uses_any_monetary = has_multiplication_in_sum or any(
            _col_is_monetary(c) for c in sum_avg_cols
        )
        uses_only_qty_or_id = all(_col_is_quantity_or_id(c) for c in sum_avg_cols)
        if not uses_any_monetary and (uses_only_qty_or_id or bool(schema_monetary_cols)):
            metric_alignment = 0.0
            avail_hint = (
                f" Available monetary columns: {', '.join(sorted(schema_monetary_cols))}."
                if schema_monetary_cols
                else " No monetary column exists in the available schema."
            )
            issues.append(
                SemanticIssue(
                    code="METRIC_COLUMN_MISMATCH",
                    severity="error",
                    message=(
                        f"Question asks for a monetary metric, but SQL aggregates "
                        f"non-monetary column(s) ({', '.join(sorted(set(sum_avg_cols)))})."
                    ),
                    evidence=f"Aggregated columns: {sorted(set(sum_avg_cols))}.{avail_hint}",
                )
            )
            if schema_monetary_cols:
                repair_hints.append(
                    f"Replace non-monetary column ({', '.join(sorted(set(sum_avg_cols)))}) "
                    f"with an appropriate monetary column ({', '.join(sorted(schema_monetary_cols))})."
                )

    # 2. Confirmed semantic-layer metric definition compliance
    if semantic_layer is not None and semantic_layer.metrics:
        confirmed_matches = [
            m
            for m in semantic_layer.metrics
            if m.status == "confirmed"
            and (
                m.name.strip().lower() in q_lower
                or any(s.strip().lower() in q_lower for s in m.synonyms if s.strip())
            )
        ]
        if len(confirmed_matches) == 1:
            cm = confirmed_matches[0]
            try:
                cm_ast = sqlglot.parse_one(cm.sql_expression, read=sg_dialect)
                expected_cols = {
                    (c.name or "").strip().lower()
                    for c in cm_ast.find_all(exp.Column)
                    if (c.name or "").strip() and (c.name or "").strip() != "*"
                }
            except Exception:  # noqa: BLE001
                expected_cols = set()
            if expected_cols and not (expected_cols & all_referenced_cols):
                metric_alignment = min(metric_alignment, 0.2)
                issues.append(
                    SemanticIssue(
                        code="SEMANTIC_DEFINITION_MISMATCH",
                        severity="error",
                        message=(
                            f"SQL ignores confirmed semantic metric '{cm.name}' "
                            f"({cm.sql_expression})."
                        ),
                        evidence=f"Expected columns {sorted(expected_cols)}, found {sorted(all_referenced_cols)}.",
                    )
                )
                repair_hints.append(
                    f"Compute '{cm.name}' using confirmed expression `{cm.sql_expression}` on `{cm.table_name}`."
                )

    # 3. Aggregation function alignment
    has_conditional_sum = any(
        next(s.find_all(exp.Case), None) is not None
        for s in tree.find_all(exp.Sum)
        if not _is_inside_window(s)
    )
    if (
        asks_count_only
        and agg_funcs
        and "COUNT" not in agg_funcs
        and not has_conditional_sum
        and ("SUM" in agg_funcs or "AVG" in agg_funcs)
    ):
        metric_alignment = min(metric_alignment, 0.2)
        issues.append(
            SemanticIssue(
                code="WRONG_AGGREGATION_FUNCTION",
                severity="error",
                message="Question asks for a count ('how many' / 'number of'), but SQL uses SUM/AVG without COUNT.",
                evidence=f"Aggregations used: {agg_funcs}",
            )
        )
        repair_hints.append("Use COUNT(...) instead of SUM/AVG to answer a count question.")

    asks_avg_only = (
        bool(_AVG_QUESTION_RE.search(q_lower))
        and not bool(_SUM_TOTAL_QUESTION_RE.search(q_lower))
        and not asks_count_only
    )
    has_division = next(tree.find_all(exp.Div), None) is not None
    if asks_avg_only and agg_funcs and "AVG" not in agg_funcs and not has_division:
        metric_alignment = min(metric_alignment, 0.2)
        issues.append(
            SemanticIssue(
                code="WRONG_AGGREGATION_FUNCTION",
                severity="error",
                message="Question asks for an average, but SQL does not use AVG(...) or a ratio.",
                evidence=f"Aggregations used: {agg_funcs}",
            )
        )
        repair_hints.append("Use AVG(...) to compute the requested average.")

    # 4. Date range filter check (only when schema actually contains date/time columns)
    date_match = _STRICT_RELATIVE_DATE_RE.search(q_lower)
    year_match = _BARE_YEAR_RE.search(q_lower) if not date_match else None
    if (date_match or year_match) and schema_date_cols:
        predicate_cols: set[str] = set()
        for where_node in tree.find_all(exp.Where):
            for col in where_node.find_all(exp.Column):
                predicate_cols.add((col.name or "").strip().lower())
        for hav_node in tree.find_all(exp.Having):
            for col in hav_node.find_all(exp.Column):
                predicate_cols.add((col.name or "").strip().lower())
        has_date_pred = bool(predicate_cols & schema_date_cols) or any(
            _col_is_date(c) for c in predicate_cols
        )
        if not has_date_pred and date_match is not None:
            filter_alignment = 0.2
            issues.append(
                SemanticIssue(
                    code="MISSING_DATE_FILTER",
                    severity="error",
                    message=(
                        f"Question specifies time range '{date_match.group(0)}', "
                        "but SQL applies no date/timestamp filter."
                    ),
                    evidence=f"Available date columns: {sorted(schema_date_cols)}; filtered columns: {sorted(predicate_cols)}.",
                )
            )
            repair_hints.append(
                f"Add a WHERE filter for '{date_match.group(0)}' on date column ({', '.join(sorted(schema_date_cols))})."
            )
        elif not has_date_pred and year_match is not None:
            filter_alignment = min(filter_alignment, 0.85)
            issues.append(
                SemanticIssue(
                    code="UNVERIFIED_YEAR_SCOPE",
                    severity="warning",
                    message=(
                        f"Question mentions year '{year_match.group(1)}' without an explicit WHERE date filter "
                        "(acceptable only if the table already represents that single year)."
                    ),
                    evidence=f"Available date columns: {sorted(schema_date_cols)}.",
                )
            )

    # 5. Grouping dimensions & SQL SELECT/GROUP BY grain check
    if isinstance(tree, exp.Select):
        has_top_agg = False
        non_agg_proj_cols: list[str] = []
        for proj in tree.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            proj_aggs = [
                a for a in inner.find_all(*_AGG_FUNC_TYPES) if not _is_inside_window(a)
            ]
            if proj_aggs:
                has_top_agg = True
            elif isinstance(inner, exp.Column) and not isinstance(inner.this, exp.Star):
                non_agg_proj_cols.append((inner.name or "").strip().lower())

        group_node = tree.args.get("group")
        has_group_by = group_node is not None
        if has_top_agg and non_agg_proj_cols and not has_group_by:
            grain_safety = 0.0
            issues.append(
                SemanticIssue(
                    code="UNGROUPED_PROJECTION",
                    severity="error",
                    message=(
                        "SELECT mixes aggregate functions with ungrouped columns "
                        f"({', '.join(non_agg_proj_cols)}) without a GROUP BY clause."
                    ),
                    evidence=f"Ungrouped projected columns: {non_agg_proj_cols}",
                )
            )
            repair_hints.append(
                f"Add GROUP BY {', '.join(non_agg_proj_cols)} or aggregate those columns."
            )

        if has_top_agg and not has_group_by and table_list:
            known_dims: set[str] = set()
            for t in table_list:
                for c in t.columns:
                    if not c.is_primary_key and not _col_is_monetary(c.name):
                        known_dims.add(c.name.lower())
                        if c.display_name:
                            known_dims.add(c.display_name.lower())
            known_dims.update({"day", "week", "month", "quarter", "year"})

            for gb_match in _GROUP_BY_PHRASE_RE.finditer(q_lower):
                phrase = gb_match.group(1).strip()
                first_tok = _WORD_RE.findall(phrase)
                if not first_tok:
                    continue
                cand_dim = first_tok[0].lower()
                two_tok = "_".join(first_tok[:2]).lower() if len(first_tok) >= 2 else cand_dim
                if cand_dim in known_dims or two_tok in known_dims:
                    grain_safety = min(grain_safety, 0.25)
                    issues.append(
                        SemanticIssue(
                            code="MISSING_GROUP_BY_DIMENSION",
                            severity="error",
                            message=(
                                f"Question asks for results broken down by '{cand_dim}', "
                                "but SQL omits GROUP BY."
                            ),
                            evidence=f"Matched grouping dimension '{cand_dim}' with no GROUP BY.",
                        )
                    )
                    repair_hints.append(
                        f"Select and GROUP BY the '{cand_dim}' dimension."
                    )
                    break

    # 6. Join predicate correctness & relationship validation
    known_rel_pairs: set[frozenset[str]] = {
        frozenset({r.from_table.lower(), r.to_table.lower()}) for r in rel_list
    }
    if semantic_layer is not None:
        for sr in semantic_layer.relationships:
            known_rel_pairs.add(frozenset({sr.from_table.lower(), sr.to_table.lower()}))

    for join_node in tree.find_all(exp.Join):
        on_expr = join_node.args.get("on")
        if isinstance(on_expr, exp.Expr):
            on_cols = list(on_expr.find_all(exp.Column))
            if not on_cols:
                join_safety = 0.0
                issues.append(
                    SemanticIssue(
                        code="INVALID_JOIN_PREDICATE",
                        severity="error",
                        message="JOIN ON condition references no columns (tautological/constant join).",
                        evidence=on_expr.sql(dialect=sg_dialect),
                    )
                )
                repair_hints.append("Join tables using their primary/foreign key columns.")
            else:
                qualifiers = {
                    (c.table or "").strip().lower()
                    for c in on_cols
                    if (c.table or "").strip()
                }
                if len(on_cols) >= 2 and len(qualifiers) == 1:
                    col_names_in_on = {(c.name or "").strip().lower() for c in on_cols}
                    if len(col_names_in_on) == 1:
                        join_safety = 0.0
                        issues.append(
                            SemanticIssue(
                                code="INVALID_JOIN_PREDICATE",
                                severity="error",
                                message="JOIN ON compares a single table's column to itself instead of the joined table.",
                                evidence=on_expr.sql(dialect=sg_dialect),
                            )
                        )
                        repair_hints.append("Compare key columns across both joined tables in JOIN ON.")

    if known_rel_pairs and len(referenced_tables) >= 2:
        for idx, t1 in enumerate(referenced_tables):
            if t1 not in table_map:
                continue
            has_any_known_neighbor = any(
                frozenset({t1, t2}) in known_rel_pairs
                for jdx, t2 in enumerate(referenced_tables)
                if idx != jdx
            )
            if not has_any_known_neighbor:
                join_safety = min(join_safety, 0.7)
                issues.append(
                    SemanticIssue(
                        code="UNDECLARED_JOIN_PATH",
                        severity="warning",
                        message=f"Table '{t1}' is joined without a declared foreign-key or confirmed relationship.",
                        evidence=f"Referenced tables: {referenced_tables}",
                    )
                )

    # 7. 1-to-Many fan-out duplicate aggregation risk
    for sel_node in tree.find_all(exp.Select):
        sel_joins = list(sel_node.args.get("joins") or [])
        if not sel_joins or not table_map:
            continue
        from_node = sel_node.args.get("from_")
        if not isinstance(from_node, exp.From) or not isinstance(from_node.this, exp.Table):
            continue

        scope_alias_to_tbl: dict[str, str] = {}
        base_tbl = (from_node.this.name or "").strip().lower()
        if base_tbl in table_map:
            scope_alias_to_tbl[(from_node.this.alias_or_name or base_tbl).strip().lower()] = base_tbl

        fanout_parents: set[str] = set()
        for jn in sel_joins:
            if not isinstance(jn, exp.Join) or not isinstance(jn.this, exp.Table):
                continue
            j_tbl = (jn.this.name or "").strip().lower()
            j_alias = (jn.this.alias_or_name or j_tbl).strip().lower()
            if j_tbl in table_map:
                scope_alias_to_tbl[j_alias] = j_tbl

            on_expr = jn.args.get("on")
            if isinstance(on_expr, exp.EQ) and isinstance(on_expr.left, exp.Column) and isinstance(on_expr.right, exp.Column):
                l_qual = (on_expr.left.table or "").strip().lower()
                r_qual = (on_expr.right.table or "").strip().lower()
                l_col = (on_expr.left.name or "").strip().lower()
                r_col = (on_expr.right.name or "").strip().lower()
                l_tbl = scope_alias_to_tbl.get(l_qual, "")
                r_tbl = scope_alias_to_tbl.get(r_qual, "")
                if l_tbl and r_tbl and l_tbl != r_tbl:
                    l_is_unique = l_col in unique_cols_by_table.get(l_tbl, set())
                    r_is_unique = r_col in unique_cols_by_table.get(r_tbl, set())
                    if l_is_unique and not r_is_unique:
                        fanout_parents.add(l_tbl)
                    elif r_is_unique and not l_is_unique:
                        fanout_parents.add(r_tbl)

        if fanout_parents:
            for fan_agg in sel_node.find_all(exp.Sum, exp.Avg, exp.Count):
                if _is_inside_window(fan_agg):
                    continue
                if next(fan_agg.find_all(exp.Distinct), None) is not None:
                    continue
                for col in fan_agg.find_all(exp.Column):
                    if isinstance(col.this, exp.Star):
                        continue
                    c_qual = (col.table or "").strip().lower()
                    c_name = (col.name or "").strip().lower()
                    c_tbl = scope_alias_to_tbl.get(c_qual, "")
                    if not c_tbl:
                        owners = [
                            t_n
                            for t_n in set(scope_alias_to_tbl.values())
                            if any(col_p.name.lower() == c_name for col_p in table_map[t_n].columns)
                        ]
                        if len(owners) == 1:
                            c_tbl = owners[0]
                    if c_tbl in fanout_parents:
                        grain_safety = 0.0
                        issues.append(
                            SemanticIssue(
                                code="FANOUT_DUPLICATE_AGGREGATION_RISK",
                                severity="error",
                                message=(
                                    f"Aggregating '{c_tbl}.{c_name}' directly after a 1-to-many join "
                                    f"causes duplicate row fan-out inflation."
                                ),
                                evidence=f"Parent table '{c_tbl}' joined to many-side detail rows in same SELECT.",
                            )
                        )
                        repair_hints.append(
                            f"Use COUNT(DISTINCT {c_tbl}.{c_name}) or pre-aggregate `{c_tbl}` / child rows in a CTE before joining."
                        )

    # 8. Null handling (`= NULL` / `!= NULL`) & division-by-zero checks
    for cmp_node in tree.find_all(exp.EQ, exp.NEQ):
        if isinstance(cmp_node.left, exp.Null) or isinstance(cmp_node.right, exp.Null):
            filter_alignment = 0.0
            issues.append(
                SemanticIssue(
                    code="UNSAFE_NULL_COMPARISON",
                    severity="error",
                    message="SQL uses '= NULL' or '!= NULL', which evaluates to UNKNOWN instead of matching NULLs.",
                    evidence=cmp_node.sql(dialect=sg_dialect),
                )
            )
            repair_hints.append("Replace '= NULL' / '!= NULL' with 'IS NULL' / 'IS NOT NULL'.")

    for div_node in tree.find_all(exp.Div):
        denom = div_node.expression
        if denom is None:
            continue
        if isinstance(denom, exp.Literal) and not denom.is_string:
            try:
                if float(denom.name) == 0.0:
                    issues.append(
                        SemanticIssue(
                            code="DIVISION_BY_ZERO",
                            severity="error",
                            message="SQL divides directly by literal zero.",
                            evidence=div_node.sql(dialect=sg_dialect),
                        )
                    )
                    repair_hints.append("Remove literal zero denominator.")
                continue
            except ValueError:
                pass
        has_nullif_guard = isinstance(denom, (exp.Nullif, exp.Case)) or (
            next(denom.find_all(exp.Nullif), None) is not None
        )
        if not has_nullif_guard:
            issues.append(
                SemanticIssue(
                    code="DIVISION_BY_ZERO_RISK",
                    severity="warning",
                    message="Division denominator is not wrapped in NULLIF(..., 0).",
                    evidence=div_node.sql(dialect=sg_dialect),
                )
            )

    error_issues = [i for i in issues if i.severity == "error"]
    warning_issues = [i for i in issues if i.severity == "warning"]

    raw_score = (
        0.35 * metric_alignment
        + 0.25 * grain_safety
        + 0.20 * filter_alignment
        + 0.20 * join_safety
        - 0.05 * len(warning_issues)
    )
    if error_issues:
        raw_score = min(raw_score, 0.35)
    score = round(max(0.0, min(1.0, raw_score)), 4)
    verified = len(error_issues) == 0

    if verified and not warning_issues:
        explanation = "Verified: SQL metrics, aggregations, filters, joins, and grain match the business question."
    elif verified:
        explanation = "Verified with warnings: " + "; ".join(w.message for w in warning_issues)
    else:
        explanation = "Semantic verification failed: " + "; ".join(e.message for e in error_issues)

    # If question asks for monetary metric when the entire schema lacks any monetary column, flag unanswerable
    no_monetary_in_schema = (
        asks_monetary
        and bool(table_list)
        and not schema_monetary_cols
        and any(i.code == "METRIC_COLUMN_MISMATCH" for i in error_issues)
    )
    suggested_repair = (
        None
        if no_monetary_in_schema or not repair_hints
        else " ".join(dict.fromkeys(repair_hints))
    )

    confidence_features = {
        "semantic_verification_score": score,
        "metric_alignment": round(metric_alignment, 4),
        "join_safety": round(join_safety, 4),
        "grain_safety": round(grain_safety, 4),
        "filter_alignment": round(filter_alignment, 4),
    }

    return SemanticVerificationResult(
        verified=verified,
        score=score,
        issues=issues,
        explanation=explanation,
        evidence={
            "asks_monetary": asks_monetary,
            "asks_count_only": asks_count_only,
            "referenced_tables": referenced_tables,
            "aggregations": agg_funcs,
            "sum_avg_columns": sorted(set(sum_avg_cols)),
            "no_monetary_column_in_schema": no_monetary_in_schema,
        },
        suggested_repair=suggested_repair,
        needs_clarification=False,
        clarification_question=None,
        confidence_features=confidence_features,
    )
