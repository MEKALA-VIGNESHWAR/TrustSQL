"""File upload, profiling, isolated staging import, and cleanup endpoints."""

import json
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.deps import get_workspace_for_user
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.crypto import encrypt_secret
from app.core.errors import AppError
from app.core.uploads import (
    build_quality_profile,
    drop_staging_table,
    import_dataframe_to_staging,
    parse_upload_dataframe,
    sanitize_identifier,
    sniff_and_validate_upload,
)
from app.db.adapters.base import compute_schema_hash
from app.db.models import DataSource, UploadedDataset, Workspace
from app.db.session import get_db, get_engine
from app.schemas.uploads import (
    DatasetImportRequest,
    DatasetProfileRequest,
    DatasetQualityProfile,
    DatasetResponse,
)

router = APIRouter(tags=["datasets"])


def _get_dataset(db: Session, workspace_id: str, dataset_id: str) -> UploadedDataset:
    """Fetch a workspace-scoped UploadedDataset or raise 404."""
    ds = db.scalar(
        select(UploadedDataset).where(
            UploadedDataset.id == dataset_id,
            UploadedDataset.workspace_id == workspace_id,
        )
    )
    if ds is None:
        raise AppError(
            code="DATASET_NOT_FOUND",
            message="Dataset not found in this workspace.",
            status_code=404,
        )
    return ds


def _to_dataset_response(ds: UploadedDataset) -> DatasetResponse:
    """Convert UploadedDataset ORM row to DatasetResponse without exposing file_path."""
    sheets = [str(s) for s in json.loads(ds.sheet_names_json)]
    raw_profile = json.loads(ds.profile_json)
    profile = DatasetQualityProfile.model_validate(raw_profile) if raw_profile else None
    file_type = cast(Literal["csv", "xlsx"], ds.file_type)
    return DatasetResponse(
        id=ds.id,
        workspace_id=ds.workspace_id,
        original_filename=ds.original_filename,
        file_type=file_type,
        sheet_names=sheets,
        selected_sheet=ds.selected_sheet,
        table_name=ds.table_name,
        staging_schema=ds.staging_schema,
        source_id=ds.source_id,
        status=ds.status,
        row_count=ds.row_count,
        profile=profile,
        created_at=ds.created_at,
    )


def dataset_staging_schema(dataset_id: str) -> str:
    """Return the isolated PostgreSQL staging schema for one dataset."""
    short = sanitize_identifier(dataset_id.replace("-", "")[:12], fallback="dataset")
    return f"ds_{short}"


def _get_staging_target(
    settings: Settings,
    workspace_id: str,
    dataset_id: str,
) -> tuple[Engine, str, str, str]:
    """Return (rw_engine, staging_schema, ro_dialect, ro_dsn) for ONE dataset.

    PostgreSQL: a dedicated ``ds_<short-id>`` schema in the app database and
    the app DSN as the read-only connection (never the demo target DSN).
    SQLite: a dedicated ``<dataset_id>.db`` file per dataset.
    """
    staging_schema = dataset_staging_schema(dataset_id)
    if settings.app_db_url.startswith("postgresql"):
        rw_engine = get_engine(settings.app_db_url)
        return rw_engine, staging_schema, "postgresql", settings.app_db_url

    ws_dir = Path(settings.upload_staging_dir) / workspace_id
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_file = (ws_dir / f"{dataset_id}.db").resolve()
    dsn = f"sqlite+pysqlite:///{db_file.as_posix()}"
    return get_engine(dsn), "", "sqlite", dsn


@router.get(
    "/workspaces/{workspace_id}/datasets",
    response_model=list[DatasetResponse],
)
def list_datasets(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DatasetResponse]:
    """List uploaded datasets for the caller's workspace."""
    rows = db.scalars(
        select(UploadedDataset)
        .where(UploadedDataset.workspace_id == workspace.id)
        .order_by(UploadedDataset.created_at.desc())
    ).all()
    return [_to_dataset_response(r) for r in rows]


@router.post(
    "/workspaces/{workspace_id}/datasets/upload",
    response_model=DatasetResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_dataset(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
) -> DatasetResponse:
    """Upload a .csv or .xlsx file after size, magic-byte, and zip-bomb validation."""
    filename = Path(file.filename or "upload.csv").name
    max_bytes = settings.max_upload_mb * 1024 * 1024
    raw_bytes = file.file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File exceeds the {settings.max_upload_mb} MB upload limit.",
            status_code=413,
        )

    file_type, sheet_names = sniff_and_validate_upload(
        filename=filename,
        raw_bytes=raw_bytes,
        max_upload_mb=settings.max_upload_mb,
        max_zip_uncompressed_mb=settings.max_zip_uncompressed_mb,
    )

    dataset_id = str(uuid4())
    ws_dir = Path(settings.upload_staging_dir) / workspace.id
    ws_dir.mkdir(parents=True, exist_ok=True)
    stored_path = ws_dir / f"{dataset_id}.{file_type}"
    stored_path.write_bytes(raw_bytes)

    ds = UploadedDataset(
        id=dataset_id,
        workspace_id=workspace.id,
        original_filename=filename[:255],
        file_type=file_type,
        file_path=str(stored_path),
        sheet_names_json=json.dumps(sheet_names),
        selected_sheet=sheet_names[0] if sheet_names else "",
        status="uploaded",
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)


@router.post(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/profile",
    response_model=DatasetResponse,
)
def profile_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[DatasetProfileRequest | None, Body()] = None,
) -> DatasetResponse:
    """Parse an uploaded file safely and compute data-quality profile."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    sheet = payload.sheet_name if payload and payload.sheet_name else (ds.selected_sheet or None)

    df = parse_upload_dataframe(Path(ds.file_path), ds.file_type, sheet_name=sheet)
    profile = build_quality_profile(df)

    ds.selected_sheet = sheet or ""
    ds.row_count = profile.row_count
    ds.profile_json = json.dumps(profile.model_dump())
    ds.status = "profiled"
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)


@router.post(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/import",
    response_model=DatasetResponse,
)
def import_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[DatasetImportRequest | None, Body()] = None,
) -> DatasetResponse:
    """Import dataset into isolated workspace staging and register a read-only DataSource."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    explicit_sheet = payload.sheet_name if payload and payload.sheet_name else None
    desired_table = (
        payload.table_name
        if payload and payload.table_name
        else Path(ds.original_filename).stem
    )

    # Sheets to import: an explicit choice imports one sheet; otherwise an
    # XLSX workbook imports ALL sheets (one staged table per sheet).
    if ds.file_type == "xlsx" and not explicit_sheet:
        try:
            all_sheets = json.loads(ds.sheet_names_json)
        except (TypeError, ValueError):
            all_sheets = []
        sheets_to_import: list[str | None] = list(all_sheets) or [None]
    else:
        sheets_to_import = [explicit_sheet or (ds.selected_sheet or None)]

    rw_engine, staging_schema, ro_dialect, ro_dsn = _get_staging_target(
        settings, workspace.id, ds.id
    )
    clean_tables: list[str] = []
    profile = None
    used_table_names: set[str] = set()
    for sheet in sheets_to_import:
        df = parse_upload_dataframe(Path(ds.file_path), ds.file_type, sheet_name=sheet)
        if profile is None:
            profile = build_quality_profile(df)
        table_base = desired_table if sheet is None or len(sheets_to_import) == 1 else str(sheet)
        clean_table = import_dataframe_to_staging(
            df=df,
            engine=rw_engine,
            table_name=table_base,
            staging_schema=staging_schema or None,
        )
        # Colliding sanitized sheet names get a numeric suffix instead of
        # silently replacing an earlier sheet's table.
        if clean_table in used_table_names:
            suffix = 2
            while f"{clean_table}_{suffix}" in used_table_names:
                suffix += 1
            clean_table = import_dataframe_to_staging(
                df=df,
                engine=rw_engine,
                table_name=f"{clean_table}_{suffix}",
                staging_schema=staging_schema or None,
            )
        used_table_names.add(clean_table)
        clean_tables.append(clean_table)
    assert profile is not None
    clean_table = clean_tables[0]

    # Register and verify through the exact same read-only DataAdapter pipeline
    adapter = build_adapter(
        ro_dialect, ro_dsn, timeout_s=settings.query_timeout_s, schema=staging_schema or None
    )
    try:
        ro_check = adapter.test()
        if not ro_check.is_readonly:
            raise AppError(
                code="READONLY_VERIFICATION_FAILED",
                message=ro_check.reason,
                status_code=400,
            )
        schema_hash = compute_schema_hash(adapter.get_schema(), adapter.get_relationships())
    finally:
        adapter.close()

    encrypted_dsn = encrypt_secret(ro_dsn, settings.encryption_key)
    src = DataSource(
        workspace_id=workspace.id,
        catalog_id=f"upload:{ds.id}",
        name=f"Upload: {clean_table}",
        dialect=ro_dialect,
        encrypted_dsn=encrypted_dsn,
        status="verified",
        schema_hash=schema_hash,
        staging_schema=staging_schema,
    )
    db.add(src)
    db.flush()

    ds.selected_sheet = str(sheets_to_import[0] or "")
    ds.table_name = ",".join(clean_tables)
    ds.staging_schema = staging_schema
    ds.source_id = src.id
    ds.row_count = profile.row_count
    ds.profile_json = json.dumps(profile.model_dump())
    ds.status = "imported"
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)


@router.delete(
    "/workspaces/{workspace_id}/datasets/{dataset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete dataset, drop its staging table, remove uploaded file, and clean source."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    if ds.table_name:
        rw_engine, staging_schema, _, _ = _get_staging_target(settings, workspace.id, ds.id)
        for staged_table in ds.table_name.split(","):
            if staged_table.strip():
                drop_staging_table(
                    engine=rw_engine,
                    table_name=staged_table.strip(),
                    staging_schema=ds.staging_schema or staging_schema,
                )

    if ds.source_id:
        src = db.get(DataSource, ds.source_id)
        if src is not None and src.workspace_id == workspace.id:
            db.delete(src)

    file_path = Path(ds.file_path)
    if file_path.exists():
        file_path.unlink()

    db.delete(ds)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
