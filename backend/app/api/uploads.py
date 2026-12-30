"""File upload, profiling, isolated staging import, and cleanup endpoints."""

import contextlib
import json
import shutil
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_admin, get_workspace_for_user
from app.api.schema import _index_profile_for_retrieval
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.dataset_analytics import compute_dataset_analytics, query_dataset_preview
from app.core.errors import AppError
from app.core.profiler import profile_source
from app.core.semantic import bootstrap_semantic_draft
from app.core.uploads import (
    build_quality_profile,
    drop_staging_table,
    import_dataframe_to_staging,
    parse_upload_dataframe,
    rename_staging_table,
    sanitize_filename,
    sanitize_identifier,
    sniff_and_validate_upload,
)
from app.core.zip_bundle import extract_zip_bundle_securely, stage_zip_entries
from app.db.adapters.base import compute_schema_hash
from app.db.models import (
    DataSource,
    SchemaMetadata,
    SemanticLayerVersion,
    UploadedDataset,
    User,
    Workspace,
)
from app.db.session import get_db, get_engine
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload, SemanticRelationshipDef
from app.schemas.uploads import (
    DatasetAnalytics,
    DatasetDetailResponse,
    DatasetImportRequest,
    DatasetPreviewResponse,
    DatasetProfileRequest,
    DatasetQualityProfile,
    DatasetResponse,
    DatasetTableRenameRequest,
    ZipRelationshipReviewRequest,
    ZipUploadResponse,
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
    file_type = cast(Literal["csv", "xlsx", "json", "zip"], ds.file_type)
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
        file_size_bytes=ds.file_size_bytes,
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

    staging_root = Path(settings.upload_staging_dir).resolve()
    ws_dir = (staging_root / sanitize_identifier(workspace_id, fallback="ws")).resolve()
    if staging_root not in ws_dir.parents and ws_dir != staging_root:
        raise AppError(
            code="UNSAFE_PATH",
            message="Workspace staging directory escaped configured upload root.",
            status_code=400,
        )
    # Preserve exact workspace_id directory name when safe UUID/identifier
    if "/" not in workspace_id and "\\" not in workspace_id and ".." not in workspace_id:
        ws_dir = (staging_root / workspace_id).resolve()
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_file = (ws_dir / f"{dataset_id}.db").resolve()
    if ws_dir not in db_file.parents:
        raise AppError(
            code="UNSAFE_PATH",
            message="Dataset staging database path escaped workspace directory.",
            status_code=400,
        )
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
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
) -> DatasetResponse:
    """Upload a .csv or .xlsx file after size, magic-byte, and zip-bomb validation."""
    filename = sanitize_filename(file.filename, fallback="upload.csv")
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
    staging_root = Path(settings.upload_staging_dir).resolve()
    ws_dir = (staging_root / workspace.id).resolve()
    if staging_root not in ws_dir.parents:
        raise AppError(code="UNSAFE_PATH", message="Invalid workspace staging path.", status_code=400)
    ws_dir.mkdir(parents=True, exist_ok=True)
    stored_path = (ws_dir / f"{dataset_id}.{file_type}").resolve()
    if ws_dir not in stored_path.parents:
        raise AppError(code="UNSAFE_PATH", message="Invalid upload storage path.", status_code=400)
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
        file_size_bytes=len(raw_bytes),
    )

    try:
        analytics = compute_dataset_analytics(
            stored_path,
            file_type=file_type,
            original_filename=filename[:255],
            file_size_bytes=len(raw_bytes),
            sheet_name=ds.selected_sheet or None,
        )
        ds.row_count = analytics.row_count
        ds.analytics_json = analytics.model_dump_json()
        ds.status = "analyzed"
    except AppError:
        stored_path.unlink(missing_ok=True)
        raise

    db.add(ds)
    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="dataset_uploaded",
        detail={
            "dataset_id": ds.id,
            "filename": ds.original_filename,
            "file_type": ds.file_type,
            "rows": ds.row_count,
        },
    )
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)


def _preview_staged_table(
    db: Session,
    settings: Settings,
    ds: UploadedDataset,
    *,
    table_name: str = "",
    search: str = "",
    page: int = 1,
    page_size: int = 25,
) -> DatasetPreviewResponse | None:
    """Query paginated, searchable preview rows from a dataset's read-only staged DataSource."""
    if not ds.source_id or not ds.table_name:
        return None
    src = db.get(DataSource, ds.source_id)
    if src is None or src.workspace_id != ds.workspace_id:
        return None
    known_tables = [t.strip() for t in ds.table_name.split(",") if t.strip()]
    if not known_tables:
        return None
    target_tbl = table_name.strip() or known_tables[0]
    if target_tbl not in known_tables:
        raise AppError(
            code="TABLE_NOT_FOUND",
            message=f"Table '{target_tbl}' does not belong to this dataset.",
            status_code=404,
        )

    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(
        src.dialect,
        dsn,
        timeout_s=settings.query_timeout_s,
        schema=src.staging_schema or None,
    )
    try:
        schema_tables = {t.name: t for t in adapter.get_schema()}
        tbl_info = schema_tables.get(target_tbl)
        if tbl_info is None:
            return None
        cols = [c.name for c in tbl_info.columns]
        q_tbl = '"' + target_tbl.replace('"', '""') + '"'
        res_all = adapter.execute_readonly(
            f"SELECT * FROM {q_tbl} LIMIT 1000",  # nosec B608 — q_tbl verified against adapter.get_schema()
            timeout_s=settings.query_timeout_s,
            max_rows=1000,
        )
        rows = res_all.rows
        q_search = search.strip().lower()
        if q_search:
            rows = [
                r
                for r in rows
                if any(q_search in str(v).lower() for v in r.values() if v is not None)
            ]
        else:
            cnt_res = adapter.execute_readonly(
                f"SELECT COUNT(*) AS cnt FROM {q_tbl}",  # nosec B608 — q_tbl verified against schema
                timeout_s=settings.query_timeout_s,
                max_rows=1,
            )
            exact_total = int(cnt_res.rows[0]["cnt"]) if cnt_res.rows else len(rows)
            offset = (max(1, page) - 1) * page_size
            if offset + page_size <= len(rows):
                return DatasetPreviewResponse(
                    dataset_id=ds.id,
                    columns=cols,
                    rows=rows[offset : offset + page_size],
                    total_rows=exact_total,
                    page=page,
                    page_size=page_size,
                )
            paged = adapter.execute_readonly(
                f"SELECT * FROM {q_tbl} LIMIT {int(page_size)} OFFSET {int(offset)}",  # nosec B608 — verified schema table + int bounds
                timeout_s=settings.query_timeout_s,
                max_rows=page_size,
            )
            return DatasetPreviewResponse(
                dataset_id=ds.id,
                columns=cols,
                rows=paged.rows,
                total_rows=exact_total,
                page=page,
                page_size=page_size,
            )

        offset = (max(1, page) - 1) * page_size
        return DatasetPreviewResponse(
            dataset_id=ds.id,
            columns=cols,
            rows=rows[offset : offset + page_size],
            total_rows=len(rows),
            page=page,
            page_size=page_size,
        )
    finally:
        adapter.close()


def _load_dataset_schema_meta(
    db: Session,
    ds: UploadedDataset,
) -> tuple[list[TableProfile], list[RelationshipProfile]]:
    """Load profiled tables and relationships for an imported dataset if present."""
    if not ds.source_id:
        return [], []
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == ds.source_id,
            SchemaMetadata.workspace_id == ds.workspace_id,
        )
    )
    if meta is None:
        return [], []
    tables = [TableProfile.model_validate(t) for t in json.loads(meta.tables_json or "[]")]
    rels = [
        RelationshipProfile.model_validate(r)
        for r in json.loads(meta.relationships_json or "[]")
    ]
    return tables, rels


@router.get(
    "/workspaces/{workspace_id}/datasets/{dataset_id}",
    response_model=DatasetDetailResponse,
)
def get_dataset_detail(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DatasetDetailResponse:
    """Return dataset metadata, persisted analytics, tables, relationships, and initial preview."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    raw_analytics = json.loads(ds.analytics_json or "{}")
    analytics = (
        DatasetAnalytics.model_validate(raw_analytics) if raw_analytics else None
    )

    if analytics is None and ds.file_type in ("csv", "xlsx", "json"):
        file_path = Path(ds.file_path)
        if file_path.is_file():
            analytics = compute_dataset_analytics(
                file_path,
                file_type=ds.file_type,
                original_filename=ds.original_filename,
                file_size_bytes=ds.file_size_bytes or file_path.stat().st_size,
                sheet_name=ds.selected_sheet or None,
            )
            ds.analytics_json = analytics.model_dump_json()
            ds.row_count = analytics.row_count
            db.add(ds)
            db.commit()
            db.refresh(ds)

    preview: DatasetPreviewResponse | None = None
    file_path = Path(ds.file_path)
    if ds.file_type in ("csv", "xlsx", "json") and file_path.is_file():
        preview = query_dataset_preview(
            file_path,
            file_type=ds.file_type,
            dataset_id=ds.id,
            sheet_name=ds.selected_sheet or None,
            page=1,
            page_size=25,
        )
    elif ds.source_id:
        preview = _preview_staged_table(db, settings, ds, page=1, page_size=25)

    tables, relationships = _load_dataset_schema_meta(db, ds)
    if ds.source_id and not tables:
        src = db.get(DataSource, ds.source_id)
        if src is not None:
            dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
            adapter = build_adapter(
                src.dialect,
                dsn,
                timeout_s=settings.query_timeout_s,
                schema=src.staging_schema or None,
            )
            try:
                schema_hash, tables, relationships, entity_drafts, _, _ = profile_source(
                    adapter, include_samples=settings.send_sample_values
                )
                db.add(
                    SchemaMetadata(
                        workspace_id=workspace.id,
                        source_id=src.id,
                        schema_hash=schema_hash,
                        send_sample_values=settings.send_sample_values,
                        tables_json=json.dumps([t.model_dump() for t in tables]),
                        relationships_json=json.dumps([r.model_dump() for r in relationships]),
                        entity_drafts_json=json.dumps([e.model_dump() for e in entity_drafts]),
                    )
                )
                db.commit()
            finally:
                adapter.close()

    return DatasetDetailResponse(
        dataset=_to_dataset_response(ds),
        analytics=analytics,
        preview=preview,
        tables=tables,
        relationships=relationships,
    )


@router.post(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/analytics/refresh",
    response_model=DatasetAnalytics,
)
def refresh_dataset_analytics(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> DatasetAnalytics:
    """Recompute and persist dataset analytics from the stored uploaded file."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    file_path = Path(ds.file_path)
    if not file_path.is_file():
        raise AppError(
            code="DATASET_FILE_NOT_FOUND",
            message="Stored dataset file is not available for analytics refresh.",
            status_code=404,
        )
    analytics = compute_dataset_analytics(
        file_path,
        file_type=ds.file_type,
        original_filename=ds.original_filename,
        file_size_bytes=ds.file_size_bytes or file_path.stat().st_size,
        sheet_name=ds.selected_sheet or None,
    )
    ds.analytics_json = analytics.model_dump_json()
    ds.row_count = analytics.row_count
    ds.status = "analyzed" if ds.status == "uploaded" else ds.status
    db.add(ds)
    db.commit()
    return analytics


@router.get(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/preview",
    response_model=DatasetPreviewResponse,
)
def get_dataset_preview(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    search: str = "",
    table_name: str = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> DatasetPreviewResponse:
    """Return searchable, paginated preview rows for an uploaded file or staged table."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    if (table_name.strip() or ds.file_type == "zip") and ds.source_id:
        staged_preview = _preview_staged_table(
            db,
            settings,
            ds,
            table_name=table_name,
            search=search,
            page=page,
            page_size=page_size,
        )
        if staged_preview is not None:
            return staged_preview

    file_path = Path(ds.file_path)
    if not file_path.is_file():
        staged_fallback = _preview_staged_table(
            db,
            settings,
            ds,
            table_name=table_name,
            search=search,
            page=page,
            page_size=page_size,
        )
        if staged_fallback is not None:
            return staged_fallback
        raise AppError(
            code="DATASET_FILE_NOT_FOUND",
            message="Stored dataset file is not available for preview.",
            status_code=404,
        )
    return query_dataset_preview(
        file_path,
        file_type=ds.file_type,
        dataset_id=ds.id,
        sheet_name=ds.selected_sheet or None,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/profile",
    response_model=DatasetResponse,
)
def profile_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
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
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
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
    was_already_imported = ds.status == "imported"
    try:
        for sheet in sheets_to_import:
            df = parse_upload_dataframe(Path(ds.file_path), ds.file_type, sheet_name=sheet)
            if profile is None:
                profile = build_quality_profile(df)
            table_base = desired_table if sheet is None or len(sheets_to_import) == 1 else str(sheet)
            candidate_table = sanitize_identifier(table_base, fallback="uploaded_data")
            if candidate_table in used_table_names:
                suffix = 2
                while f"{candidate_table}_{suffix}" in used_table_names:
                    suffix += 1
                candidate_table = f"{candidate_table}_{suffix}"
            clean_table = import_dataframe_to_staging(
                df=df,
                engine=rw_engine,
                table_name=candidate_table,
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
        record_audit_event(
            db,
            workspace_id=workspace.id,
            actor=current_user.email,
            action="dataset_imported",
            detail={"dataset_id": ds.id, "source_id": src.id, "tables": clean_tables},
        )
        db.commit()
        db.refresh(ds)
        return _to_dataset_response(ds)
    except Exception:
        db.rollback()
        if not was_already_imported:
            for tbl in clean_tables:
                with contextlib.suppress(Exception):
                    drop_staging_table(rw_engine, tbl, staging_schema=staging_schema or None)
            if ro_dialect == "sqlite":
                rw_engine.dispose()
                sqlite_file = Path(settings.upload_staging_dir) / workspace.id / f"{ds.id}.db"
                sqlite_file.unlink(missing_ok=True)
        raise


@router.delete(
    "/workspaces/{workspace_id}/datasets/{dataset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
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
        if file_path.is_dir():
            shutil.rmtree(file_path, ignore_errors=True)
        else:
            file_path.unlink()

    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="dataset_deleted",
        detail={"dataset_id": ds.id, "filename": ds.original_filename},
    )
    db.delete(ds)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/{workspace_id}/datasets/upload-zip",
    response_model=ZipUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_zip_dataset(
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
) -> ZipUploadResponse:
    """Upload a .zip bundle, securely extract, profile all files, and detect relationships."""
    filename = sanitize_filename(file.filename, fallback="bundle.zip")
    if Path(filename).suffix.lower() != ".zip":
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message="Only .zip archives are accepted by upload-zip.",
            status_code=400,
        )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    raw_bytes = file.file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"ZIP upload exceeds the {settings.max_upload_mb} MB limit.",
            status_code=413,
        )
    dataset_id = str(uuid4())

    staging_root = Path(settings.upload_staging_dir).resolve()
    ws_dir = (staging_root / workspace.id).resolve()
    if staging_root not in ws_dir.parents:
        raise AppError(code="UNSAFE_PATH", message="Invalid workspace staging path.", status_code=400)
    extract_dir = (ws_dir / f"zip_{dataset_id}").resolve()
    if ws_dir not in extract_dir.parents:
        raise AppError(code="UNSAFE_PATH", message="Invalid ZIP extraction path.", status_code=400)

    rw_engine: Engine | None = None
    staging_schema = ""
    ro_dialect = ""
    staged_tables: list[str] = []
    try:
        extraction = extract_zip_bundle_securely(
            raw_bytes,
            extract_dir,
            max_upload_mb=settings.max_upload_mb,
            max_uncompressed_mb=settings.max_zip_uncompressed_mb,
        )
        rw_engine, staging_schema, ro_dialect, ro_dsn = _get_staging_target(
            settings, workspace.id, dataset_id
        )
        summaries, parse_skipped, staged_tables, first_profile = stage_zip_entries(
            extraction.entries,
            rw_engine=rw_engine,
            staging_schema=staging_schema or None,
        )

        all_skipped = [*extraction.skipped, *parse_skipped]
        total_rows = sum(s.row_count for s in summaries)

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
            schema_hash, tables, relationships, entity_drafts, _, _ = profile_source(
                adapter, include_samples=settings.send_sample_values
            )
        finally:
            adapter.close()

        encrypted_dsn = encrypt_secret(ro_dsn, settings.encryption_key)
        bundle_label = Path(filename).stem or "zip_bundle"
        src = DataSource(
            workspace_id=workspace.id,
            catalog_id=f"upload:{dataset_id}",
            name=f"ZIP Bundle: {bundle_label}",
            dialect=ro_dialect,
            encrypted_dsn=encrypted_dsn,
            status="verified",
            schema_hash=schema_hash,
            staging_schema=staging_schema,
        )
        db.add(src)
        db.flush()

        db.add(
            SchemaMetadata(
                workspace_id=workspace.id,
                source_id=src.id,
                schema_hash=schema_hash,
                send_sample_values=settings.send_sample_values,
                tables_json=json.dumps([t.model_dump() for t in tables]),
                relationships_json=json.dumps([r.model_dump() for r in relationships]),
                entity_drafts_json=json.dumps([e.model_dump() for e in entity_drafts]),
            )
        )

        draft_layer = bootstrap_semantic_draft(tables, relationships)
        db.add(
            SemanticLayerVersion(
                workspace_id=workspace.id,
                source_id=src.id,
                version=1,
                status="inferred",
                definition_json=draft_layer.model_dump_json(),
                created_by=workspace.owner_id,
            )
        )

        ds = UploadedDataset(
            id=dataset_id,
            workspace_id=workspace.id,
            original_filename=filename[:255],
            file_type="zip",
            file_path=str(extract_dir),
            sheet_names_json=json.dumps([s.table_name for s in summaries]),
            selected_sheet=staged_tables[0],
            table_name=",".join(staged_tables),
            staging_schema=staging_schema,
            source_id=src.id,
            status="imported",
            file_size_bytes=len(raw_bytes),
            row_count=total_rows,
            profile_json=json.dumps(first_profile.model_dump()) if first_profile else "{}",
        )
        db.add(ds)
        record_audit_event(
            db,
            workspace_id=workspace.id,
            actor=current_user.email,
            action="dataset_uploaded",
            detail={
                "dataset_id": ds.id,
                "filename": ds.original_filename,
                "file_type": "zip",
                "tables": staged_tables,
            },
        )
        db.commit()
        db.refresh(ds)
    except Exception:
        db.rollback()
        if rw_engine is not None:
            for tbl in staged_tables:
                with contextlib.suppress(Exception):
                    drop_staging_table(rw_engine, tbl, staging_schema=staging_schema or None)
            if ro_dialect == "sqlite":
                rw_engine.dispose()
                (ws_dir / f"{dataset_id}.db").unlink(missing_ok=True)
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise

    _index_profile_for_retrieval(settings, workspace.id, src.id, tables)

    return ZipUploadResponse(
        dataset=_to_dataset_response(ds),
        source_id=src.id,
        files_processed=summaries,
        skipped_files=all_skipped,
        tables=tables,
        relationships=relationships,
    )


@router.put(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/relationships",
    response_model=list[RelationshipProfile],
)
def review_zip_relationships(
    dataset_id: str,
    payload: ZipRelationshipReviewRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> list[RelationshipProfile]:
    """Confirm, edit, or reject detected relationships for an uploaded dataset."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    if not ds.source_id:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Dataset has not been imported into a queryable source yet.",
            status_code=400,
        )

    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == ds.source_id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Schema metadata not found for dataset.",
            status_code=404,
        )

    known_tables = {
        t.name.lower(): {c.name.lower() for c in t.columns}
        for t in [TableProfile.model_validate(item) for item in json.loads(meta.tables_json)]
    }

    updated_rels: list[RelationshipProfile] = []
    sem_rels: list[SemanticRelationshipDef] = []
    for rel in payload.relationships:
        if not rel.confirmed:
            continue
        ft = rel.from_table.strip()
        fc = rel.from_column.strip()
        tt = rel.to_table.strip()
        tc = rel.to_column.strip()
        if (
            ft.lower() not in known_tables
            or tt.lower() not in known_tables
            or fc.lower() not in known_tables[ft.lower()]
            or tc.lower() not in known_tables[tt.lower()]
        ):
            raise AppError(
                code="INVALID_RELATIONSHIP",
                message=f"Unknown table or column in relationship {ft}.{fc} -> {tt}.{tc}.",
                status_code=400,
            )
        updated_rels.append(
            RelationshipProfile(
                from_table=ft,
                from_column=fc,
                to_table=tt,
                to_column=tc,
                origin="user_confirmed",
                confidence=1.0,
            )
        )
        sem_rels.append(
            SemanticRelationshipDef(
                from_table=ft,
                from_column=fc,
                to_table=tt,
                to_column=tc,
                origin="user_confirmed",
                status="confirmed",
            )
        )

    meta.relationships_json = json.dumps([r.model_dump() for r in updated_rels])
    db.add(meta)

    latest_sem = db.scalar(
        select(SemanticLayerVersion)
        .where(
            SemanticLayerVersion.source_id == ds.source_id,
            SemanticLayerVersion.workspace_id == workspace.id,
        )
        .order_by(SemanticLayerVersion.version.desc())
    )
    if latest_sem is not None:
        layer = SemanticLayerPayload.model_validate_json(latest_sem.definition_json)
        layer.relationships = sem_rels
        db.add(
            SemanticLayerVersion(
                workspace_id=workspace.id,
                source_id=ds.source_id,
                version=latest_sem.version + 1,
                status="confirmed" if sem_rels else latest_sem.status,
                definition_json=layer.model_dump_json(),
                created_by=workspace.owner_id,
            )
        )

    db.commit()
    return updated_rels


@router.patch(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/tables/{table_name}",
    response_model=DatasetDetailResponse,
)
def rename_dataset_table(
    dataset_id: str,
    table_name: str,
    payload: DatasetTableRenameRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DatasetDetailResponse:
    """Rename a staged table inside an imported dataset and refresh its profiled metadata."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    if not ds.source_id or not ds.table_name:
        raise AppError(
            code="DATASET_NOT_IMPORTED",
            message="Dataset must be imported before renaming tables.",
            status_code=400,
        )

    current_tables = [t.strip() for t in ds.table_name.split(",") if t.strip()]
    if table_name not in current_tables:
        raise AppError(
            code="TABLE_NOT_FOUND",
            message=f"Table '{table_name}' does not exist in this dataset.",
            status_code=404,
        )

    clean_new = sanitize_identifier(payload.new_name, fallback="")
    if not clean_new:
        raise AppError(
            code="INVALID_TABLE_NAME",
            message="New table name must contain alphanumeric characters.",
            status_code=400,
        )
    if clean_new != table_name and clean_new in current_tables:
        raise AppError(
            code="TABLE_ALREADY_EXISTS",
            message=f"A table named '{clean_new}' already exists in this dataset.",
            status_code=409,
        )

    if clean_new != table_name:
        rw_engine, staging_schema, ro_dialect, ro_dsn = _get_staging_target(
            settings, workspace.id, ds.id
        )
        renamed = rename_staging_table(
            rw_engine,
            old_name=table_name,
            new_name=clean_new,
            staging_schema=ds.staging_schema or staging_schema or None,
        )
        updated_list = [renamed if t == table_name else t for t in current_tables]
        ds.table_name = ",".join(updated_list)
        if ds.selected_sheet == table_name:
            ds.selected_sheet = renamed
        db.add(ds)

        src = db.get(DataSource, ds.source_id)
        if src is not None:
            if len(updated_list) == 1:
                src.name = f"Upload: {renamed}"
            adapter = build_adapter(
                ro_dialect,
                ro_dsn,
                timeout_s=settings.query_timeout_s,
                schema=ds.staging_schema or staging_schema or None,
            )
            try:
                schema_hash, tables, relationships, entity_drafts, _, _ = profile_source(
                    adapter, include_samples=settings.send_sample_values
                )
            finally:
                adapter.close()
            src.schema_hash = schema_hash
            db.add(src)

            meta = db.scalar(
                select(SchemaMetadata).where(
                    SchemaMetadata.source_id == src.id,
                    SchemaMetadata.workspace_id == workspace.id,
                )
            )
            if meta is not None:
                # Preserve user_confirmed origins across table rename
                prev_rels = [
                    RelationshipProfile.model_validate(r)
                    for r in json.loads(meta.relationships_json or "[]")
                ]
                confirmed_keys = {
                    (
                        renamed if r.from_table == table_name else r.from_table,
                        r.from_column,
                        renamed if r.to_table == table_name else r.to_table,
                        r.to_column,
                    )
                    for r in prev_rels
                    if r.origin == "user_confirmed"
                }
                merged_rels = [
                    r.model_copy(update={"origin": "user_confirmed", "confidence": 1.0})
                    if (r.from_table, r.from_column, r.to_table, r.to_column) in confirmed_keys
                    else r
                    for r in relationships
                ]
                meta.schema_hash = schema_hash
                meta.tables_json = json.dumps([t.model_dump() for t in tables])
                meta.relationships_json = json.dumps([r.model_dump() for r in merged_rels])
                meta.entity_drafts_json = json.dumps([e.model_dump() for e in entity_drafts])
                db.add(meta)
            else:
                db.add(
                    SchemaMetadata(
                        workspace_id=workspace.id,
                        source_id=src.id,
                        schema_hash=schema_hash,
                        send_sample_values=settings.send_sample_values,
                        tables_json=json.dumps([t.model_dump() for t in tables]),
                        relationships_json=json.dumps([r.model_dump() for r in relationships]),
                        entity_drafts_json=json.dumps([e.model_dump() for e in entity_drafts]),
                    )
                )
            _index_profile_for_retrieval(settings, workspace.id, src.id, tables)

        db.commit()
        db.refresh(ds)

    return get_dataset_detail(dataset_id=ds.id, workspace=workspace, settings=settings, db=db)


@router.put(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/reupload",
    response_model=DatasetResponse,
)
def reupload_dataset(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
) -> DatasetResponse:
    """Replace an existing dataset's file and staged tables while preserving its ID and DataSource."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    filename = sanitize_filename(file.filename, fallback=ds.original_filename or "upload.csv")
    max_bytes = settings.max_upload_mb * 1024 * 1024
    raw_bytes = file.file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File exceeds the {settings.max_upload_mb} MB upload limit.",
            status_code=413,
        )

    ext = Path(filename).suffix.lower()
    rw_engine, staging_schema, ro_dialect, ro_dsn = _get_staging_target(
        settings, workspace.id, ds.id
    )
    old_tables = [t.strip() for t in (ds.table_name or "").split(",") if t.strip()]

    if ext == ".zip":
        staging_root = Path(settings.upload_staging_dir).resolve()
        extract_dir = (staging_root / workspace.id / f"zip_{ds.id}_next").resolve()
        try:
            extraction = extract_zip_bundle_securely(
                raw_bytes,
                extract_dir,
                max_upload_mb=settings.max_upload_mb,
                max_uncompressed_mb=settings.max_zip_uncompressed_mb,
            )
            for old_tbl in old_tables:
                drop_staging_table(
                    rw_engine, old_tbl, staging_schema=ds.staging_schema or staging_schema or None
                )
            summaries, _skipped, staged_tables, first_profile = stage_zip_entries(
                extraction.entries,
                rw_engine=rw_engine,
                staging_schema=ds.staging_schema or staging_schema or None,
            )
        except Exception:
            shutil.rmtree(extract_dir, ignore_errors=True)
            raise

        prev_path = Path(ds.file_path)
        if prev_path.exists() and prev_path != extract_dir:
            if prev_path.is_dir():
                shutil.rmtree(prev_path, ignore_errors=True)
            else:
                prev_path.unlink(missing_ok=True)
        final_dir = (staging_root / workspace.id / f"zip_{ds.id}").resolve()
        if extract_dir != final_dir:
            shutil.rmtree(final_dir, ignore_errors=True)
            extract_dir.rename(final_dir)

        ds.original_filename = filename[:255]
        ds.file_type = "zip"
        ds.file_path = str(final_dir)
        ds.file_size_bytes = len(raw_bytes)
        ds.sheet_names_json = json.dumps([s.table_name for s in summaries])
        ds.selected_sheet = staged_tables[0]
        ds.table_name = ",".join(staged_tables)
        ds.row_count = sum(s.row_count for s in summaries)
        ds.profile_json = json.dumps(first_profile.model_dump()) if first_profile else "{}"
        ds.analytics_json = "{}"
    else:
        file_type, sheet_names = sniff_and_validate_upload(
            filename=filename,
            raw_bytes=raw_bytes,
            max_upload_mb=settings.max_upload_mb,
            max_zip_uncompressed_mb=settings.max_zip_uncompressed_mb,
        )
        staging_root = Path(settings.upload_staging_dir).resolve()
        ws_dir = (staging_root / workspace.id).resolve()
        ws_dir.mkdir(parents=True, exist_ok=True)
        new_path = (ws_dir / f"{ds.id}.{file_type}").resolve()
        new_path.write_bytes(raw_bytes)

        selected_sheet = sheet_names[0] if sheet_names else None
        analytics = compute_dataset_analytics(
            new_path,
            file_type=file_type,
            original_filename=filename[:255],
            file_size_bytes=len(raw_bytes),
            sheet_name=selected_sheet,
        )
        df = parse_upload_dataframe(new_path, file_type, sheet_name=selected_sheet)
        q_profile = build_quality_profile(df)

        target_tbl = old_tables[0] if len(old_tables) == 1 else sanitize_identifier(Path(filename).stem, fallback="uploaded_data")
        for old_tbl in old_tables:
            if old_tbl != target_tbl:
                drop_staging_table(
                    rw_engine, old_tbl, staging_schema=ds.staging_schema or staging_schema or None
                )
        clean_table = import_dataframe_to_staging(
            df=df,
            engine=rw_engine,
            table_name=target_tbl,
            staging_schema=ds.staging_schema or staging_schema or None,
        )

        prev_path = Path(ds.file_path)
        if prev_path.exists() and prev_path.resolve() != new_path:
            if prev_path.is_dir():
                shutil.rmtree(prev_path, ignore_errors=True)
            else:
                prev_path.unlink(missing_ok=True)

        ds.original_filename = filename[:255]
        ds.file_type = file_type
        ds.file_path = str(new_path)
        ds.file_size_bytes = len(raw_bytes)
        ds.sheet_names_json = json.dumps(sheet_names)
        ds.selected_sheet = selected_sheet or ""
        ds.table_name = clean_table
        ds.row_count = q_profile.row_count
        ds.profile_json = json.dumps(q_profile.model_dump())
        ds.analytics_json = analytics.model_dump_json()

    if ds.source_id:
        src = db.get(DataSource, ds.source_id)
        if src is not None:
            adapter = build_adapter(
                ro_dialect,
                ro_dsn,
                timeout_s=settings.query_timeout_s,
                schema=ds.staging_schema or staging_schema or None,
            )
            try:
                schema_hash, tables, relationships, entity_drafts, _, _ = profile_source(
                    adapter, include_samples=settings.send_sample_values
                )
            finally:
                adapter.close()
            src.schema_hash = schema_hash
            db.add(src)
            meta = db.scalar(
                select(SchemaMetadata).where(
                    SchemaMetadata.source_id == src.id,
                    SchemaMetadata.workspace_id == workspace.id,
                )
            )
            if meta is not None:
                meta.schema_hash = schema_hash
                meta.tables_json = json.dumps([t.model_dump() for t in tables])
                meta.relationships_json = json.dumps([r.model_dump() for r in relationships])
                meta.entity_drafts_json = json.dumps([e.model_dump() for e in entity_drafts])
                db.add(meta)
            ds.status = "imported"
            _index_profile_for_retrieval(settings, workspace.id, src.id, tables)

    db.add(ds)
    record_audit_event(
        db,
        workspace_id=workspace.id,
        actor=current_user.email,
        action="dataset_reuploaded",
        detail={"dataset_id": ds.id, "filename": ds.original_filename, "rows": ds.row_count},
    )
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)
