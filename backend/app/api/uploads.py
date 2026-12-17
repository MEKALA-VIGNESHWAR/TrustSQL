"""File upload, profiling, isolated staging import, and cleanup endpoints."""

import json
import shutil
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.deps import get_workspace_for_user
from app.api.schema import _index_profile_for_retrieval
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.crypto import encrypt_secret
from app.core.dataset_analytics import compute_dataset_analytics, query_dataset_preview
from app.core.errors import AppError
from app.core.profiler import profile_source
from app.core.semantic import bootstrap_semantic_draft
from app.core.uploads import (
    build_quality_profile,
    drop_staging_table,
    import_dataframe_to_staging,
    parse_upload_dataframe,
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
    db.commit()
    db.refresh(ds)
    return _to_dataset_response(ds)


@router.get(
    "/workspaces/{workspace_id}/datasets/{dataset_id}",
    response_model=DatasetDetailResponse,
)
def get_dataset_detail(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DatasetDetailResponse:
    """Return dataset metadata, persisted analytics, and initial preview page."""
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

    return DatasetDetailResponse(
        dataset=_to_dataset_response(ds),
        analytics=analytics,
        preview=preview,
    )


@router.post(
    "/workspaces/{workspace_id}/datasets/{dataset_id}/analytics/refresh",
    response_model=DatasetAnalytics,
)
def refresh_dataset_analytics(
    dataset_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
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
    db: Annotated[Session, Depends(get_db)],
    search: str = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> DatasetPreviewResponse:
    """Return searchable, paginated preview rows for an uploaded dataset."""
    ds = _get_dataset(db, workspace.id, dataset_id)
    file_path = Path(ds.file_path)
    if not file_path.is_file():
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
        if file_path.is_dir():
            shutil.rmtree(file_path, ignore_errors=True)
        else:
            file_path.unlink()

    db.delete(ds)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/{workspace_id}/datasets/upload-zip",
    response_model=ZipUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_zip_dataset(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
) -> ZipUploadResponse:
    """Upload a .zip bundle, securely extract, profile all files, and detect relationships."""
    raw_bytes = file.file.read()
    filename = file.filename or "bundle.zip"
    dataset_id = str(uuid4())

    ws_dir = Path(settings.upload_staging_dir) / workspace.id
    extract_dir = ws_dir / f"zip_{dataset_id}"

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
    except Exception:
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise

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
        original_filename=filename,
        file_type="zip",
        file_path=str(extract_dir),
        sheet_names_json=json.dumps([s.table_name for s in summaries]),
        selected_sheet=staged_tables[0],
        table_name=",".join(staged_tables),
        staging_schema=staging_schema,
        source_id=src.id,
        status="imported",
        row_count=total_rows,
        profile_json=json.dumps(first_profile.model_dump()) if first_profile else "{}",
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)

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
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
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
                origin="inferred",
                confidence=1.0,
            )
        )
        sem_rels.append(
            SemanticRelationshipDef(
                from_table=ft,
                from_column=fc,
                to_table=tt,
                to_column=tc,
                origin="manual",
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
