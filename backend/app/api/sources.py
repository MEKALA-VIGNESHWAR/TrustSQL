"""Data source registration, testing, and catalog endpoints."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_admin, get_workspace_for_user
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import AppError
from app.db.adapters.base import DataAdapter, compute_schema_hash
from app.db.adapters.duckdb_adapter import DuckDBAdapter
from app.db.adapters.mysql import MySQLAdapter
from app.db.adapters.postgres import PostgresAdapter
from app.db.adapters.sqlite import SqliteAdapter
from app.db.models import DataSource, User, Workspace
from app.db.session import get_db
from app.schemas.sources import (
    DataSourceRegisterRequest,
    DataSourceResponse,
    DataSourceTestResponse,
    DataSourceUpdateRequest,
    ServerSourceCatalogItem,
)

router = APIRouter(tags=["sources"])


def build_adapter(
    dialect: str, dsn: str, timeout_s: int = 10, schema: str | None = None
) -> DataAdapter:
    """Instantiate the appropriate DataAdapter for the given dialect.

    ``schema`` restricts PostgreSQL adapters to one dataset schema
    (uploaded datasets); SQLite isolation is by per-dataset database file.
    """
    if dialect == "postgresql":
        return PostgresAdapter(dsn=dsn, timeout_s=timeout_s, schema=schema or "public")
    if dialect == "sqlite":
        return SqliteAdapter(dsn=dsn, timeout_s=timeout_s)
    if dialect == "duckdb":
        return DuckDBAdapter(dsn=dsn, timeout_s=timeout_s)
    if dialect == "mysql":
        return MySQLAdapter(dsn=dsn, timeout_s=timeout_s, schema=schema)
    raise AppError(
        code="UNSUPPORTED_DIALECT",
        message=f"Unsupported dialect '{dialect}'.",
        status_code=400,
    )


def _to_source_response(src: DataSource) -> DataSourceResponse:
    """Convert a DataSource ORM row to DataSourceResponse (never exposing secrets)."""
    return DataSourceResponse(
        id=src.id,
        workspace_id=src.workspace_id,
        catalog_id=src.catalog_id,
        name=src.name,
        dialect=src.dialect,
        status=src.status,
        schema_hash=src.schema_hash,
        last_tested_at=src.last_tested_at,
        created_at=src.created_at,
    )


@router.get("/sources/catalog", response_model=list[ServerSourceCatalogItem])
def list_source_catalog(
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[ServerSourceCatalogItem]:
    """List server-configured data sources available for workspace registration."""
    del current_user
    return [
        ServerSourceCatalogItem(id=item["id"], name=item["name"], dialect=item["dialect"])
        for item in settings.get_server_sources_catalog()
    ]


@router.get(
    "/workspaces/{workspace_id}/sources",
    response_model=list[DataSourceResponse],
)
def list_workspace_sources(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DataSourceResponse]:
    """List registered data sources belonging to the caller's workspace."""
    rows = db.scalars(
        select(DataSource)
        .where(DataSource.workspace_id == workspace.id)
        .order_by(DataSource.created_at.asc())
    ).all()
    return [_to_source_response(row) for row in rows]


@router.get(
    "/workspaces/{workspace_id}/sources/{source_id}",
    response_model=DataSourceResponse,
)
def get_workspace_source(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DataSourceResponse:
    """Retrieve metadata for a single registered data source (VIEWER+, no DSN)."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace.id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    return _to_source_response(src)


@router.patch(
    "/workspaces/{workspace_id}/sources/{source_id}",
    response_model=DataSourceResponse,
)
def update_workspace_source(
    source_id: str,
    payload: DataSourceUpdateRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DataSourceResponse:
    """Update a registered data source's display name (ADMIN+)."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace.id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    src.name = payload.name.strip()
    db.add(src)
    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="source_updated",
        detail={"source_id": src.id, "name": src.name},
    )
    db.commit()
    db.refresh(src)
    return _to_source_response(src)


@router.post(
    "/workspaces/{workspace_id}/sources",
    response_model=DataSourceResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_workspace_source(
    payload: DataSourceRegisterRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DataSourceResponse:
    """Register a server-configured source after verifying its DB role cannot write."""
    catalog = {item["id"]: item for item in settings.get_server_sources_catalog()}
    entry = catalog.get(payload.catalog_id)
    if entry is None:
        raise AppError(
            code="UNKNOWN_SOURCE_CATALOG_ID",
            message=f"Data source '{payload.catalog_id}' is not declared in server config.",
            status_code=400,
        )

    adapter = build_adapter(entry["dialect"], entry["dsn"], timeout_s=settings.query_timeout_s)
    try:
        ro_check = adapter.test()
        if not ro_check.is_readonly:
            raise AppError(
                code="READONLY_VERIFICATION_FAILED",
                message=ro_check.reason,
                status_code=400,
            )
        tables = adapter.get_schema()
        rels = adapter.get_relationships()
        schema_hash = compute_schema_hash(tables, rels)
    finally:
        adapter.close()

    encrypted_dsn = encrypt_secret(entry["dsn"], settings.encryption_key)
    now = datetime.now(UTC)
    src = DataSource(
        workspace_id=workspace.id,
        catalog_id=entry["id"],
        name=(payload.name or entry["name"]).strip(),
        dialect=entry["dialect"],
        encrypted_dsn=encrypted_dsn,
        status="verified",
        schema_hash=schema_hash,
        last_tested_at=now,
    )
    db.add(src)
    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="source_registered",
        detail={"catalog_id": entry["id"], "name": src.name, "dialect": src.dialect},
    )
    db.commit()
    db.refresh(src)
    return _to_source_response(src)


@router.post(
    "/workspaces/{workspace_id}/sources/{source_id}/test",
    response_model=DataSourceTestResponse,
)
def test_workspace_source(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DataSourceTestResponse:
    """Test a registered source's connectivity, read-only role, and schema hash."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace.id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )

    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(src.dialect, dsn, timeout_s=settings.query_timeout_s, schema=src.staging_schema or None)
    try:
        ro_check = adapter.test()
        new_hash = src.schema_hash
        if ro_check.is_readonly:
            new_hash = compute_schema_hash(adapter.get_schema(), adapter.get_relationships())
    finally:
        adapter.close()

    schema_changed = bool(src.schema_hash and new_hash != src.schema_hash)
    src.status = "verified" if ro_check.is_readonly else "invalid"
    src.schema_hash = new_hash
    src.last_tested_at = datetime.now(UTC)
    db.commit()

    return DataSourceTestResponse(
        id=src.id,
        is_readonly=ro_check.is_readonly,
        reason=ro_check.reason,
        schema_hash=new_hash,
        schema_changed=schema_changed,
    )


@router.delete(
    "/workspaces/{workspace_id}/sources/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_workspace_source(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Remove a registered data source from the caller's workspace (ADMIN+)."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace.id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="source_deleted",
        detail={"source_id": src.id, "name": src.name},
    )
    db.delete(src)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
