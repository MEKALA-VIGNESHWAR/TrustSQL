"""Schema discovery, profiling, and privacy-switch API endpoints."""

import json
import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_workspace_admin, get_workspace_for_user
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.crypto import decrypt_secret
from app.core.errors import AppError
from app.core.profiler import profile_source
from app.core.retrieval import ColumnValueDoc, SchemaDoc, build_retriever
from app.core.semantic import generate_suggested_questions
from app.db.models import DataSource, SchemaMetadata, Workspace
from app.db.session import get_db
from app.schemas.schema import (
    EntityDraft,
    RelationshipProfile,
    SchemaDiscoveryResponse,
    SchemaPrivacyUpdateRequest,
    SchemaProfileRequest,
    SuggestedQuestionsResponse,
    TableDescriptionUpdateRequest,
    TableProfile,
)

router = APIRouter(tags=["schema"])

logger = logging.getLogger("trustsql.api.schema")


def _index_profile_for_retrieval(
    settings: Settings, workspace_id: str, source_id: str, tables: list[TableProfile]
) -> None:
    """Best-effort indexing of profiled schema/items/values into ChromaDB."""
    try:
        schema_docs: list[SchemaDoc] = []
        value_docs: list[ColumnValueDoc] = []
        for table in tables:
            col_names = ", ".join(c.name for c in table.columns)
            schema_docs.append(
                SchemaDoc(
                    table_name=table.name,
                    text=f"{table.name} table with columns {col_names}",
                )
            )
            for col in table.columns:
                schema_docs.append(
                    SchemaDoc(
                        table_name=table.name,
                        column_name=col.name,
                        text=f"{table.name}.{col.name} {col.data_type}",
                    )
                )
                if settings.send_sample_values:
                    for value in col.sample_values[:5]:
                        value_docs.append(
                            ColumnValueDoc(
                                table_name=table.name, column_name=col.name, value=value
                            )
                        )
        retriever = build_retriever(
            settings.chroma_persist_dir,
            settings.embedding_model,
            preload_embeddings=settings.retrieval_preload_embeddings,
        )
        retriever.index_schema_items(workspace_id, source_id, schema_docs)
        if value_docs:
            retriever.index_column_values(workspace_id, source_id, value_docs[:500])
    except Exception:
        logger.warning("Schema indexing for retrieval failed", exc_info=True)


def _get_source(db: Session, workspace_id: str, source_id: str) -> DataSource:
    """Fetch a workspace-scoped DataSource or raise 404."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace_id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    return src


def _to_discovery_response(meta: SchemaMetadata) -> SchemaDiscoveryResponse:
    """Deserialize persisted SchemaMetadata row into SchemaDiscoveryResponse."""
    tables = [TableProfile.model_validate(item) for item in json.loads(meta.tables_json)]
    rels = [
        RelationshipProfile.model_validate(item)
        for item in json.loads(meta.relationships_json)
    ]
    drafts = [
        EntityDraft.model_validate(item) for item in json.loads(meta.entity_drafts_json)
    ]
    affected = [str(x) for x in json.loads(meta.affected_definitions_json)]
    return SchemaDiscoveryResponse(
        source_id=meta.source_id,
        workspace_id=meta.workspace_id,
        schema_hash=meta.schema_hash,
        send_sample_values=meta.send_sample_values,
        schema_changed=meta.schema_changed,
        affected_definitions=affected,
        tables=tables,
        relationships=rels,
        entity_drafts=drafts,
        profiled_at=meta.profiled_at,
    )


@router.post(
    "/workspaces/{workspace_id}/sources/{source_id}/profile",
    response_model=SchemaDiscoveryResponse,
)
def run_source_profile(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[SchemaProfileRequest | None, Body()] = None,
) -> SchemaDiscoveryResponse:
    """Discover and profile schema, infer relationships, and persist to schema_metadata."""
    src = _get_source(db, workspace.id, source_id)
    existing = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == src.id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )

    include_samples = (
        payload.include_samples
        if payload and payload.include_samples is not None
        else (existing.send_sample_values if existing else settings.send_sample_values)
    )
    prev_hash = existing.schema_hash if existing else ""
    prev_tables = (
        [TableProfile.model_validate(t) for t in json.loads(existing.tables_json)]
        if existing
        else []
    )

    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(src.dialect, dsn, timeout_s=settings.query_timeout_s, schema=src.staging_schema or None)
    try:
        schema_hash, tables, rels, drafts, changed, affected = profile_source(
            adapter,
            include_samples=include_samples,
            previous_hash=prev_hash,
            previous_tables=prev_tables,
        )
    finally:
        adapter.close()

    now = datetime.now(UTC)
    tables_json = json.dumps([t.model_dump() for t in tables])
    rels_json = json.dumps([r.model_dump() for r in rels])
    drafts_json = json.dumps([d.model_dump() for d in drafts])
    affected_json = json.dumps(affected)

    if existing is None:
        meta = SchemaMetadata(
            workspace_id=workspace.id,
            source_id=src.id,
            schema_hash=schema_hash,
            send_sample_values=include_samples,
            tables_json=tables_json,
            relationships_json=rels_json,
            entity_drafts_json=drafts_json,
            schema_changed=changed,
            affected_definitions_json=affected_json,
            profiled_at=now,
        )
        db.add(meta)
    else:
        existing.schema_hash = schema_hash
        existing.send_sample_values = include_samples
        existing.tables_json = tables_json
        existing.relationships_json = rels_json
        existing.entity_drafts_json = drafts_json
        existing.schema_changed = changed
        existing.affected_definitions_json = affected_json
        existing.profiled_at = now
        meta = existing

    src.schema_hash = schema_hash
    db.commit()
    db.refresh(meta)
    _index_profile_for_retrieval(settings, workspace.id, src.id, tables)
    return _to_discovery_response(meta)


@router.get(
    "/workspaces/{workspace_id}/sources/{source_id}/schema",
    response_model=SchemaDiscoveryResponse,
)
def get_source_schema(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SchemaDiscoveryResponse:
    """Return persisted schema metadata and profiles for a data source."""
    _get_source(db, workspace.id, source_id)
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == source_id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Schema has not been profiled yet for this source.",
            status_code=404,
        )
    return _to_discovery_response(meta)


@router.get(
    "/workspaces/{workspace_id}/sources/{source_id}/suggested-questions",
    response_model=SuggestedQuestionsResponse,
)
def get_suggested_questions(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SuggestedQuestionsResponse:
    """Return dataset-specific suggested questions built from the profiled schema."""
    _get_source(db, workspace.id, source_id)
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == source_id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Schema has not been profiled yet for this source.",
            status_code=404,
        )
    tables = [TableProfile.model_validate(t) for t in json.loads(meta.tables_json)]
    return SuggestedQuestionsResponse(
        source_id=source_id,
        questions=generate_suggested_questions(tables),
    )


@router.patch(
    "/workspaces/{workspace_id}/sources/{source_id}/schema/privacy",
    response_model=SchemaDiscoveryResponse,
)
def update_schema_privacy(
    source_id: str,
    payload: SchemaPrivacyUpdateRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> SchemaDiscoveryResponse:
    """Toggle sample value inclusion; strips stored samples immediately when disabled."""
    _get_source(db, workspace.id, source_id)
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == source_id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Schema has not been profiled yet for this source.",
            status_code=404,
        )
    meta.send_sample_values = payload.send_sample_values
    if not payload.send_sample_values:
        tables = [TableProfile.model_validate(t) for t in json.loads(meta.tables_json)]
        for tbl in tables:
            for col in tbl.columns:
                col.sample_values = []
        meta.tables_json = json.dumps([t.model_dump() for t in tables])
    db.commit()
    db.refresh(meta)
    return _to_discovery_response(meta)


@router.patch(
    "/workspaces/{workspace_id}/sources/{source_id}/schema/tables/{table_name}",
    response_model=SchemaDiscoveryResponse,
)
def update_table_description(
    source_id: str,
    table_name: str,
    payload: TableDescriptionUpdateRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> SchemaDiscoveryResponse:
    """Persist a user-edited description for a profiled table."""
    _get_source(db, workspace.id, source_id)
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == source_id,
            SchemaMetadata.workspace_id == workspace.id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Schema has not been profiled yet for this source.",
            status_code=404,
        )
    tables = [TableProfile.model_validate(t) for t in json.loads(meta.tables_json)]
    found = False
    for tbl in tables:
        if tbl.name == table_name:
            tbl.description = payload.description.strip()
            found = True
            break
    if not found:
        raise AppError(
            code="TABLE_NOT_FOUND",
            message=f"Table '{table_name}' not found in profiled schema.",
            status_code=404,
        )
    meta.tables_json = json.dumps([t.model_dump() for t in tables])
    db.commit()
    db.refresh(meta)
    return _to_discovery_response(meta)
