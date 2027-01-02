"""Real PostgreSQL 16 adversarial security & isolation integration tests (runs automatically in CI)."""

from __future__ import annotations

import os
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError

from app.core.validator import validate_sql
from app.db.adapters.postgres import PostgresAdapter

_PG_APP_URL = os.getenv("APP_DB_URL", "")
_HAS_POSTGRES = _PG_APP_URL.startswith("postgresql")

# PostgreSQL SQLSTATE codes:
#   25006 = read_only_sql_transaction
#   42501 = insufficient_privilege
SQLSTATE_READ_ONLY_TRANSACTION = "25006"
SQLSTATE_INSUFFICIENT_PRIVILEGE = "42501"


def _to_psycopg_dsn(sqlalchemy_url: str) -> str:
    """Convert postgresql+psycopg://... into a standard postgresql://... DSN."""
    return sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _replace_credentials(dsn: str, username: str, password: str) -> str:
    """Return a PostgreSQL DSN pointing to the same host/db with a different role."""
    parsed = urlparse(dsn)
    host_port = parsed.hostname or "localhost"
    if parsed.port:
        host_port = f"{host_port}:{parsed.port}"
    netloc = f"{username}:{password}@{host_port}"
    return urlunparse(parsed._replace(netloc=netloc))


def extract_pg_sqlstate(exc: DBAPIError) -> str | None:
    """Extract the underlying PostgreSQL SQLSTATE from a SQLAlchemy DBAPIError."""
    orig = exc.orig
    if orig is None:
        return None
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return str(sqlstate) if sqlstate is not None else None


@pytest.mark.skipif(
    not _HAS_POSTGRES,
    reason="Requires live PostgreSQL service via APP_DB_URL (runs automatically in GitHub Actions CI).",
)
def test_postgres_adversarial_readonly_role_and_engine_isolation() -> None:
    """Prove against real PostgreSQL 16 that writable CTEs, unauthorized schemas, and SQLi fail at both AST & DB engine layers."""
    admin_dsn = _to_psycopg_dsn(_PG_APP_URL)
    ro_user = "trustsql_ci_ro"
    ro_pass = "TrustSqlRoTest123!"

    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS ci_public_sec")
        cur.execute("CREATE SCHEMA IF NOT EXISTS ci_private_sec")
        cur.execute(
            "CREATE TABLE IF NOT EXISTS ci_public_sec.orders "
            "(order_id INT PRIMARY KEY, amount NUMERIC(10, 2))"
        )
        cur.execute("TRUNCATE TABLE ci_public_sec.orders")
        cur.execute("INSERT INTO ci_public_sec.orders VALUES (1, 100.00), (2, 250.00)")
        cur.execute(
            "CREATE TABLE IF NOT EXISTS ci_private_sec.secrets "
            "(id INT PRIMARY KEY, secret_val TEXT)"
        )
        cur.execute("TRUNCATE TABLE ci_private_sec.secrets")
        cur.execute("INSERT INTO ci_private_sec.secrets VALUES (1, 'top-secret')")

        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ro_user,))
        if cur.fetchone() is None:
            cur.execute(f"CREATE ROLE {ro_user} LOGIN PASSWORD '{ro_pass}'")
        cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        cur.execute(f"REVOKE ALL ON SCHEMA public FROM {ro_user}")
        cur.execute(f"REVOKE ALL ON SCHEMA ci_private_sec FROM {ro_user}")
        cur.execute(f"GRANT USAGE ON SCHEMA ci_public_sec TO {ro_user}")
        cur.execute(f"GRANT SELECT ON ci_public_sec.orders TO {ro_user}")

    ro_dsn = _replace_credentials(admin_dsn, ro_user, ro_pass)

    # 1. Admin (writable/superuser) role MUST be rejected as non-readonly by PostgresAdapter.test()
    admin_adapter = PostgresAdapter(_PG_APP_URL, timeout_s=5)
    try:
        admin_test = admin_adapter.test()
        assert admin_test.is_readonly is False
    finally:
        admin_adapter.close()

    # 2. Least-privilege read-only role passes test() and can run legitimate SELECT
    ro_adapter = PostgresAdapter(
        f"postgresql+psycopg://{ro_dsn.removeprefix('postgresql://')}",
        timeout_s=5,
        schema="ci_public_sec",
    )
    try:
        ro_test = ro_adapter.test()
        assert ro_test.is_readonly is True

        allowed_schema = {"orders": {"order_id", "amount"}}
        valid_sql = "SELECT SUM(amount) AS total_amount FROM ci_public_sec.orders"
        vr, vq = validate_sql(
            valid_sql,
            dialect="postgresql",
            allowed_schema=allowed_schema,
            default_schema="ci_public_sec",
            adapter=ro_adapter,
        )
        assert vr.valid is True and vq is not None
        res = ro_adapter.execute_readonly(vq.sql)
        assert float(res.rows[0]["total_amount"]) == 350.0

        # 3. Writable CTE, nested subquery escape, unauthorized schema, and SQLi multi-statement
        #    MUST be blocked by BOTH validate_sql AND PostgreSQL engine permissions!
        attacks = [
            "WITH d AS (DELETE FROM ci_public_sec.orders RETURNING *) SELECT * FROM d",
            "SELECT * FROM (SELECT * FROM ci_private_sec.secrets) s",
            "SELECT * FROM pg_catalog.pg_roles",
            "SELECT order_id FROM ci_public_sec.orders; DROP TABLE ci_public_sec.orders",
        ]
        for bad_sql in attacks:
            vr_bad, vq_bad = validate_sql(
                bad_sql,
                dialect="postgresql",
                allowed_schema=allowed_schema,
                default_schema="ci_public_sec",
            )
            assert vr_bad.valid is False and vq_bad is None

        # 4. Engine-level defense in depth (even if AST validator were bypassed):
        #    SQLAlchemy wraps psycopg errors in DBAPIError; verify underlying SQLSTATE is 25006 / 42501.
        with pytest.raises(DBAPIError) as cte_exc:
            ro_adapter.execute_readonly(
                "WITH d AS (DELETE FROM ci_public_sec.orders RETURNING *) SELECT * FROM d"
            )
        assert isinstance(cte_exc.value.orig, psycopg.Error)
        assert extract_pg_sqlstate(cte_exc.value) == SQLSTATE_READ_ONLY_TRANSACTION

        with pytest.raises(DBAPIError) as priv_exc:
            ro_adapter.execute_readonly("SELECT * FROM ci_private_sec.secrets")
        assert isinstance(priv_exc.value.orig, psycopg.Error)
        assert extract_pg_sqlstate(priv_exc.value) == SQLSTATE_INSUFFICIENT_PRIVILEGE

        with pytest.raises(DBAPIError) as ins_exc:
            ro_adapter.execute_readonly("INSERT INTO ci_public_sec.orders VALUES (99, 1.0)")
        assert isinstance(ins_exc.value.orig, psycopg.Error)
        assert extract_pg_sqlstate(ins_exc.value) == SQLSTATE_READ_ONLY_TRANSACTION

        # 5. Confirm zero database mutation occurred and subsequent legitimate reads still succeed
        post_check = ro_adapter.execute_readonly(
            "SELECT COUNT(*) AS row_count, SUM(amount) AS total_amount FROM ci_public_sec.orders"
        )
        assert int(post_check.rows[0]["row_count"]) == 2
        assert float(post_check.rows[0]["total_amount"]) == 350.0

        # 6. Confirm restricted role remains read-only after failed write attempts
        assert ro_adapter.test().is_readonly is True

        # 7. Confirm privileged admin connection is unaffected by restricted role session settings
        with psycopg.connect(admin_dsn, autocommit=True) as verify_conn, verify_conn.cursor() as vcur:
            vcur.execute("SELECT secret_val FROM ci_private_sec.secrets WHERE id = 1")
            assert vcur.fetchone() == ("top-secret",)
            vcur.execute("SELECT COUNT(*) FROM ci_public_sec.orders")
            assert vcur.fetchone() == (2,)
    finally:
        ro_adapter.close()
        with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS ci_public_sec CASCADE")
            cur.execute("DROP SCHEMA IF EXISTS ci_private_sec CASCADE")
            cur.execute(f"DROP ROLE IF EXISTS {ro_user}")


def test_postgres_adapter_signature_and_sqlstate_extraction_contract() -> None:
    """Verify PostgresAdapter constructor, ReadOnlyCheckResult, and DBAPIError SQLSTATE extraction offline."""
    from app.db.adapters.base import DataAdapter, ReadOnlyCheckResult
    from app.db.adapters.postgres import evaluate_postgres_privileges

    adapter = PostgresAdapter(
        "postgresql+psycopg://ro_user:secret@localhost:5432/demo",
        timeout_s=5,
        schema="ci_public_sec",
    )
    try:
        assert isinstance(adapter, DataAdapter)
    finally:
        adapter.close()

    admin_res = evaluate_postgres_privileges(
        is_superuser=True,
        can_create_public=True,
        write_priv_count=1,
        creatable_schemas=("public",),
    )
    assert isinstance(admin_res, ReadOnlyCheckResult)
    assert admin_res.is_readonly is False

    ro_res = evaluate_postgres_privileges(
        is_superuser=False,
        can_create_public=False,
        write_priv_count=0,
        creatable_schemas=(),
    )
    assert isinstance(ro_res, ReadOnlyCheckResult)
    assert ro_res.is_readonly is True

    # Verify DBAPIError -> underlying psycopg SQLSTATE extraction for 25006 and 42501
    class _FakePgError(Exception):
        def __init__(self, sqlstate: str) -> None:
            super().__init__(f"PG error {sqlstate}")
            self.sqlstate = sqlstate

    wrapped_ro = DBAPIError(
        statement="INSERT INTO orders VALUES (99, 1.0)",
        params={},
        orig=_FakePgError(SQLSTATE_READ_ONLY_TRANSACTION),
    )
    assert extract_pg_sqlstate(wrapped_ro) == "25006"

    wrapped_priv = DBAPIError(
        statement="SELECT * FROM private.secrets",
        params={},
        orig=_FakePgError(SQLSTATE_INSUFFICIENT_PRIVILEGE),
    )
    assert extract_pg_sqlstate(wrapped_priv) == "42501"
