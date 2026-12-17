"""Schema discovery, column profiling, relationship inference, and diff detection."""

import re
from typing import Any, Literal

from app.db.adapters.base import DataAdapter, TableInfo, compute_schema_hash
from app.schemas.schema import (
    ColumnProfile,
    EntityDraft,
    RelationshipProfile,
    TableProfile,
)

_NUMERIC_HINTS = ("int", "num", "dec", "float", "real", "double", "money")


_DATE_SAMPLE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})")
_IDENTIFIER_SUFFIXES = ("_id", "_code", "_key", "_no", "_number")


def is_identifier_name(column_name: str) -> bool:
    """Return True when a column name looks like a key/code identifier."""
    lowered = column_name.strip().lower()
    return lowered == "id" or lowered.endswith(_IDENTIFIER_SUFFIXES)


def classify_column(
    *,
    name: str,
    data_type: str,
    is_primary_key: bool,
    null_pct: float,
    unique_pct: float,
    sample_values: list[str],
) -> tuple[Literal["measure", "dimension", "date", "identifier", "text"], bool]:
    """Classify a profiled column (measure/dimension/date/identifier/text).

    Returns (role, pk_candidate). Heuristics use declared type, name shape,
    uniqueness/null stats, and sample values — no domain assumptions.
    """
    lowered = name.strip().lower()
    dtype = data_type.lower()
    date_like_samples = sum(1 for s in sample_values if _DATE_SAMPLE_RE.match(s.strip()))
    looks_date = (
        any(h in dtype for h in ("date", "time"))
        or any(h in lowered for h in ("_dt", "_date", "date_", "timestamp"))
        or (sample_values and date_like_samples >= max(1, len(sample_values) // 2))
    )
    identifier_name = is_identifier_name(name)
    pk_candidate = bool(is_primary_key) or (
        unique_pct >= 99.9 and null_pct == 0.0 and identifier_name
    )
    if looks_date and not pk_candidate:
        return "date", pk_candidate
    if is_primary_key or pk_candidate or (identifier_name and unique_pct >= 90.0):
        return "identifier", pk_candidate
    if any(h in dtype for h in _NUMERIC_HINTS):
        return "measure", pk_candidate
    if "bool" in dtype:
        return "dimension", pk_candidate
    if unique_pct < 80.0:
        return "dimension", pk_candidate
    return "text", pk_candidate


def _quote_ident(identifier: str) -> str:
    """Safely quote a catalog-discovered identifier."""
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def _fetch_distinct_values(
    adapter: DataAdapter,
    table_name: str,
    col_name: str,
    limit: int = 200,
) -> set[str]:
    """Fetch up to `limit` non-null distinct stringified values for overlap checks."""
    q_table = _quote_ident(table_name)
    q_col = _quote_ident(col_name)
    res = adapter.execute_readonly(
        f"SELECT DISTINCT {q_col} AS val FROM {q_table} "
        f"WHERE {q_col} IS NOT NULL LIMIT {limit}",
        max_rows=limit,
    )
    return {str(row["val"]) for row in res.rows if row.get("val") is not None}


def _profile_column(
    adapter: DataAdapter,
    table_name: str,
    col_name: str,
    data_type: str,
    nullable: bool,
    is_primary_key: bool,
    include_samples: bool,
    sample_limit: int = 5,
) -> ColumnProfile:
    """Compute null_pct, unique_pct, and optional sample values for one column."""
    q_table = _quote_ident(table_name)
    q_col = _quote_ident(col_name)
    stats = adapter.execute_readonly(
        f"SELECT COUNT(*) AS total_cnt, "
        f"COUNT({q_col}) AS non_null_cnt, "
        f"COUNT(DISTINCT {q_col}) AS distinct_cnt "
        f"FROM {q_table}",
        max_rows=1,
    )
    row: dict[str, Any] = stats.rows[0] if stats.rows else {}
    total_cnt = int(row.get("total_cnt") or 0)
    non_null_cnt = int(row.get("non_null_cnt") or 0)
    distinct_cnt = int(row.get("distinct_cnt") or 0)

    if total_cnt > 0:
        null_pct = round(((total_cnt - non_null_cnt) / total_cnt) * 100.0, 2)
    else:
        null_pct = 0.0

    if non_null_cnt > 0:
        unique_pct = round((distinct_cnt / non_null_cnt) * 100.0, 2)
    else:
        unique_pct = 0.0

    samples: list[str] = []
    if include_samples and non_null_cnt > 0:
        sample_res = adapter.execute_readonly(
            f"SELECT DISTINCT {q_col} AS val FROM {q_table} "
            f"WHERE {q_col} IS NOT NULL LIMIT {sample_limit}",
            max_rows=sample_limit,
        )
        samples = [
            str(r["val"])[:80] for r in sample_res.rows if r.get("val") is not None
        ]

    role, pk_candidate = classify_column(
        name=col_name,
        data_type=data_type,
        is_primary_key=is_primary_key,
        null_pct=null_pct,
        unique_pct=unique_pct,
        sample_values=samples,
    )
    return ColumnProfile(
        name=col_name,
        data_type=data_type,
        nullable=nullable,
        is_primary_key=is_primary_key,
        null_pct=null_pct,
        unique_pct=unique_pct,
        sample_values=samples,
        display_name=col_name,
        column_role=role,
        pk_candidate=pk_candidate,
    )


def infer_relationships(
    adapter: DataAdapter,
    tables: list[TableInfo],
    enforced_rels: list[RelationshipProfile],
) -> list[RelationshipProfile]:
    """Infer candidate joins via column-name match and value overlap (origin='inferred')."""
    enforced_pairs = {
        (r.from_table, r.from_column, r.to_table, r.to_column) for r in enforced_rels
    }
    # Candidate targets: enforced PKs plus identifier-named columns (uploaded
    # datasets usually have no declared PKs). Uniqueness is verified per
    # target below before any inferred relationship is emitted.
    pk_targets: list[tuple[str, str]] = []
    for tbl in tables:
        for col in tbl.columns:
            if col.is_primary_key or is_identifier_name(col.name):
                pk_targets.append((tbl.name, col.name))

    inferred: list[RelationshipProfile] = []
    pk_cache: dict[tuple[str, str], set[str]] = {}
    unique_cache: dict[tuple[str, str], bool] = {}

    def _target_is_unique(table_name: str, col_name: str) -> bool:
        """Return True when the target column is unique over non-null rows."""
        key = (table_name, col_name)
        if key not in unique_cache:
            q_table = _quote_ident(table_name)
            q_col = _quote_ident(col_name)
            res = adapter.execute_readonly(
                f"SELECT COUNT({q_col}) AS nn, COUNT(DISTINCT {q_col}) AS dc FROM {q_table}",
                max_rows=1,
            )
            row = res.rows[0] if res.rows else {}
            nn, dc = int(row.get("nn") or 0), int(row.get("dc") or 0)
            unique_cache[key] = nn > 0 and dc == nn
        return unique_cache[key]

    for tbl in tables:
        for col in tbl.columns:
            if col.is_primary_key:
                continue
            col_lower = col.name.lower()
            for target_tbl, target_col in pk_targets:
                if target_tbl == tbl.name:
                    continue
                if (tbl.name, col.name, target_tbl, target_col) in enforced_pairs:
                    continue
                target_lower = target_col.lower()
                name_match = col_lower == target_lower or (
                    col_lower.endswith("_id")
                    and target_tbl.lower().startswith(col_lower[:-3])
                )
                if not name_match:
                    continue

                src_vals = _fetch_distinct_values(adapter, tbl.name, col.name)
                if not src_vals:
                    continue
                if (target_tbl, target_col) not in pk_cache:
                    pk_cache[(target_tbl, target_col)] = _fetch_distinct_values(
                        adapter, target_tbl, target_col
                    )
                dst_vals = pk_cache[(target_tbl, target_col)]
                if not dst_vals:
                    continue

                if not _target_is_unique(target_tbl, target_col):
                    continue
                overlap = len(src_vals & dst_vals) / len(src_vals)
                if overlap >= 0.9:
                    inferred.append(
                        RelationshipProfile(
                            from_table=tbl.name,
                            from_column=col.name,
                            to_table=target_tbl,
                            to_column=target_col,
                            origin="inferred",
                            confidence=round(overlap, 3),
                        )
                    )
    return inferred


def build_entity_drafts(
    tables: list[TableProfile],
    relationships: list[RelationshipProfile],
) -> list[EntityDraft]:
    """Build inferred entity drafts (always marked status='inferred' until confirmed)."""
    fk_source_tables = {r.from_table for r in relationships}
    drafts: list[EntityDraft] = []
    for tbl in tables:
        has_numeric = any(
            not c.is_primary_key and any(h in c.data_type.lower() for h in _NUMERIC_HINTS)
            for c in tbl.columns
        )
        role: Literal["fact", "dimension"] = (
            "fact" if (tbl.name in fk_source_tables and has_numeric) else "dimension"
        )
        pretty = tbl.name.replace("_", " ").title()
        drafts.append(
            EntityDraft(
                table_name=tbl.name,
                entity_name=pretty,
                role=role,
                status="inferred",
                summary=f"Estimated {role} entity for {tbl.name} ({tbl.row_count} rows).",
            )
        )
    return drafts


def detect_schema_changes(
    previous_hash: str,
    new_hash: str,
    previous_tables: list[TableProfile],
    new_tables: list[TableProfile],
) -> tuple[bool, list[str]]:
    """Compare previous and current schema hashes and identify changed tables."""
    if not previous_hash or previous_hash == new_hash:
        return False, []

    prev_map = {t.name: [(c.name, c.data_type) for c in t.columns] for t in previous_tables}
    new_map = {t.name: [(c.name, c.data_type) for c in t.columns] for t in new_tables}

    affected: list[str] = []
    for name in sorted(set(prev_map) | set(new_map)):
        if prev_map.get(name) != new_map.get(name):
            affected.append(name)
    return True, affected


def profile_source(
    adapter: DataAdapter,
    *,
    include_samples: bool,
    previous_hash: str = "",
    previous_tables: list[TableProfile] | None = None,
) -> tuple[str, list[TableProfile], list[RelationshipProfile], list[EntityDraft], bool, list[str]]:
    """Run full schema discovery, profiling, relationship inference, and diff detection."""
    raw_tables = adapter.get_schema()
    raw_rels = adapter.get_relationships()
    schema_hash = compute_schema_hash(raw_tables, raw_rels)

    table_profiles: list[TableProfile] = []
    for tbl in raw_tables:
        q_table = _quote_ident(tbl.name)
        cnt_res = adapter.execute_readonly(f"SELECT COUNT(*) AS cnt FROM {q_table}", max_rows=1)
        row_count = int(cnt_res.rows[0]["cnt"]) if cnt_res.rows else 0
        col_profiles = [
            _profile_column(
                adapter,
                tbl.name,
                col.name,
                col.data_type,
                col.nullable,
                col.is_primary_key,
                include_samples=include_samples,
            )
            for col in tbl.columns
        ]
        table_profiles.append(
            TableProfile(
                name=tbl.name,
                schema_name=tbl.schema_name,
                row_count=row_count,
                columns=col_profiles,
            )
        )

    enforced_rels = [
        RelationshipProfile(
            from_table=r.from_table,
            from_column=r.from_column,
            to_table=r.to_table,
            to_column=r.to_column,
            origin="enforced",
            confidence=1.0,
        )
        for r in raw_rels
    ]
    inferred_rels = infer_relationships(adapter, raw_tables, enforced_rels)
    all_rels = enforced_rels + inferred_rels
    drafts = build_entity_drafts(table_profiles, all_rels)
    roles_by_table = {d.table_name: d.role for d in drafts}
    for table in table_profiles:
        table.table_role = roles_by_table.get(table.name, "dimension")
    changed, affected = detect_schema_changes(
        previous_hash,
        schema_hash,
        previous_tables or [],
        table_profiles,
    )
    return schema_hash, table_profiles, all_rels, drafts, changed, affected
