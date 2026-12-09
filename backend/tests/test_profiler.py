"""Tests for schema discovery, column profiling, relationship inference, and diff detection."""

import sqlite3
from pathlib import Path

from app.core.profiler import profile_source
from app.db.adapters.sqlite import SqliteAdapter


def _build_demo_sqlite(db_path: Path) -> str:
    """Create a SQLite DB with both an enforced FK and an unenforced FK-like column."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE cust_mst (cust_id INTEGER PRIMARY KEY, region TEXT)")
        conn.execute("CREATE TABLE cat_mst (cat_id INTEGER PRIMARY KEY, cat_nm TEXT)")
        conn.execute(
            "CREATE TABLE ord_hdr ("
            "ord_id INTEGER PRIMARY KEY, "
            "cust_id INTEGER REFERENCES cust_mst(cust_id), "
            "cat_id INTEGER, "
            "total_amt REAL"
            ")"
        )
        conn.execute("INSERT INTO cust_mst VALUES (1, 'South'), (2, 'South')")
        conn.execute("INSERT INTO cat_mst VALUES (10, 'Tea'), (20, 'Coffee')")
        conn.execute("INSERT INTO ord_hdr VALUES (100, 1, 10, 250.0)")
        conn.execute("INSERT INTO ord_hdr VALUES (101, 2, 20, NULL)")
        conn.execute("INSERT INTO ord_hdr VALUES (102, 1, 10, 500.0)")
        conn.commit()
    return f"sqlite+pysqlite:///{db_path.as_posix()}"


def test_profiler_stats_privacy_inferred_rels_and_diff(tmp_path: Path) -> None:
    """Profiler computes null/unique pct, respects privacy, infers FKs, and detects diffs."""
    db_path = tmp_path / "profile.db"
    dsn = _build_demo_sqlite(db_path)
    adapter = SqliteAdapter(dsn)
    try:
        h1, tables, rels, drafts, changed, affected = profile_source(
            adapter, include_samples=True
        )
        assert changed is False
        assert affected == []

        ord_tbl = next(t for t in tables if t.name == "ord_hdr")
        assert ord_tbl.row_count == 3
        amt_col = next(c for c in ord_tbl.columns if c.name == "total_amt")
        assert amt_col.null_pct == 33.33
        assert amt_col.unique_pct == 100.0
        assert len(amt_col.sample_values) == 2

        cust_tbl = next(t for t in tables if t.name == "cust_mst")
        region_col = next(c for c in cust_tbl.columns if c.name == "region")
        assert region_col.null_pct == 0.0
        assert region_col.unique_pct == 50.0

        enforced = [r for r in rels if r.origin == "enforced"]
        inferred = [r for r in rels if r.origin == "inferred"]
        assert any(r.from_table == "ord_hdr" and r.to_table == "cust_mst" for r in enforced)
        assert any(r.from_table == "ord_hdr" and r.to_table == "cat_mst" for r in inferred)

        assert all(d.status == "inferred" for d in drafts)
        assert any(d.table_name == "ord_hdr" and d.role == "fact" for d in drafts)

        # Privacy switch off strips sample values
        _, tables_priv, _, _, _, _ = profile_source(adapter, include_samples=False)
        for tbl in tables_priv:
            for col in tbl.columns:
                assert col.sample_values == []
    finally:
        adapter.close()

    # Simulate DDL change and verify schema_hash diff flags affected table
    with sqlite3.connect(db_path) as conn:
        conn.execute("ALTER TABLE ord_hdr ADD COLUMN notes TEXT")
        conn.commit()

    adapter2 = SqliteAdapter(dsn)
    try:
        h2, _, _, _, changed2, affected2 = profile_source(
            adapter2,
            include_samples=True,
            previous_hash=h1,
            previous_tables=tables,
        )
        assert h2 != h1
        assert changed2 is True
        assert affected2 == ["ord_hdr"]
    finally:
        adapter2.close()
