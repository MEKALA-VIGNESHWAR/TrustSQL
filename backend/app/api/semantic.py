"""Semantic layer API endpoints (DB single source of truth, versioning, bootstrap, test)."""

import json
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_workspace_admin,
    get_workspace_analyst,
    get_workspace_for_user,
)
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret
from app.core.errors import AppError
from app.core.semantic import (
    bootstrap_semantic_draft,
    count_approval_status,
    export_semantic_yaml,
    import_semantic_yaml,
    test_metric_expression,
)
from app.db.models import (
    DataSource,
    SchemaMetadata,
    SemanticLayerVersion,
    User,
    Workspace,
)
from app.db.session import get_db
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import (
    DefinitionStatus,
    MetricTestRequest,
    MetricTestResponse,
    SemanticLayerPayload,
    SemanticLayerVersionResponse,
    SemanticYamlPayload,
)

router = APIRouter(tags=["semantic"])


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


def _to_version_response(row: SemanticLayerVersion) -> SemanticLayerVersionResponse:
    """Convert SemanticLayerVersion ORM row to API response."""
    layer = SemanticLayerPayload.model_validate(json.loads(row.definition_json))
    approved, unverified = count_approval_status(layer)
    return SemanticLayerVersionResponse(
        id=row.id,
        workspace_id=row.workspace_id,
        source_id=row.source_id,
        version=row.version,
        status=cast(DefinitionStatus, row.status),
        approved_count=approved,
        unverified_count=unverified,
        layer=layer,
        created_by=row.created_by,
        created_at=row.created_at,
    )


def _save_new_version(
    db: Session,
    workspace_id: str,
    source_id: str,
    user_id: str,
    layer: SemanticLayerPayload,
) -> SemanticLayerVersion:
    """Persist a new immutable semantic layer version in the database."""
    max_ver = db.scalar(
        select(func.max(SemanticLayerVersion.version)).where(
            SemanticLayerVersion.workspace_id == workspace_id,
            SemanticLayerVersion.source_id == source_id,
        )
    )
    next_ver = int(max_ver or 0) + 1
    approved, unverified = count_approval_status(layer)
    overall_status: Literal["inferred", "needs_review", "confirmed"]
    if approved > 0 and unverified == 0:
        overall_status = "confirmed"
    elif approved > 0:
        overall_status = "needs_review"
    else:
        overall_status = "inferred"

    row = SemanticLayerVersion(
        workspace_id=workspace_id,
        source_id=source_id,
        version=next_ver,
        status=overall_status,
        definition_json=json.dumps(layer.model_dump()),
        created_by=user_id,
    )
    db.add(row)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=user_id,
        action="semantic_layer_updated",
        detail={"source_id": source_id, "version": next_ver, "status": overall_status},
    )
    db.commit()
    db.refresh(row)
    return row


@router.get(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic",
    response_model=SemanticLayerVersionResponse,
)
def get_semantic_layer(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SemanticLayerVersionResponse:
    """Read the latest version of the semantic layer for a source."""
    _get_source(db, workspace.id, source_id)
    row = db.scalar(
        select(SemanticLayerVersion)
        .where(
            SemanticLayerVersion.workspace_id == workspace.id,
            SemanticLayerVersion.source_id == source_id,
        )
        .order_by(SemanticLayerVersion.version.desc())
    )
    if row is None:
        raise AppError(
            code="SEMANTIC_NOT_FOUND",
            message="No semantic layer version exists for this source yet.",
            status_code=404,
        )
    return _to_version_response(row)


@router.put(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic",
    response_model=SemanticLayerVersionResponse,
)
def update_semantic_layer(
    source_id: str,
    payload: SemanticLayerPayload,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SemanticLayerVersionResponse:
    """Save a new semantic layer version in the database."""
    _get_source(db, workspace.id, source_id)
    row = _save_new_version(db, workspace.id, source_id, current_user.id, payload)
    return _to_version_response(row)


@router.post(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic/bootstrap",
    response_model=SemanticLayerVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def bootstrap_semantic_layer(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SemanticLayerVersionResponse:
    """Bootstrap an inferred semantic layer draft from profiled schema metadata."""
    _get_source(db, workspace.id, source_id)
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.workspace_id == workspace.id,
            SchemaMetadata.source_id == source_id,
        )
    )
    if meta is None:
        raise AppError(
            code="SCHEMA_NOT_PROFILED",
            message="Profile the data source schema before bootstrapping semantic definitions.",
            status_code=400,
        )
    tables = [TableProfile.model_validate(t) for t in json.loads(meta.tables_json)]
    rels = [RelationshipProfile.model_validate(r) for r in json.loads(meta.relationships_json)]
    draft = bootstrap_semantic_draft(tables, rels)
    row = _save_new_version(db, workspace.id, source_id, current_user.id, draft)
    return _to_version_response(row)


@router.post(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic/test-metric",
    response_model=MetricTestResponse,
)
def test_semantic_metric(
    source_id: str,
    payload: MetricTestRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_analyst)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> MetricTestResponse:
    """Validate and execute a metric expression through the read-only adapter."""
    src = _get_source(db, workspace.id, source_id)
    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(src.dialect, dsn, timeout_s=settings.query_timeout_s, schema=src.staging_schema or None)
    try:
        return test_metric_expression(
            adapter,
            sql_expression=payload.sql_expression,
            table_name=payload.table_name,
            filters=payload.filters,
        )
    finally:
        adapter.close()


@router.get(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic/export-yaml",
    response_model=SemanticYamlPayload,
)
def export_semantic_to_yaml(
    source_id: str,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SemanticYamlPayload:
    """Export the latest semantic layer version as YAML."""
    current = get_semantic_layer(source_id=source_id, workspace=workspace, db=db)
    return SemanticYamlPayload(yaml_text=export_semantic_yaml(current.layer))


@router.post(
    "/workspaces/{workspace_id}/sources/{source_id}/semantic/import-yaml",
    response_model=SemanticLayerVersionResponse,
)
def import_semantic_from_yaml(
    source_id: str,
    payload: SemanticYamlPayload,
    workspace: Annotated[Workspace, Depends(get_workspace_admin)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> SemanticLayerVersionResponse:
    """Import a YAML semantic layer into a new database version."""
    _get_source(db, workspace.id, source_id)
    layer = import_semantic_yaml(payload.yaml_text)
    row = _save_new_version(db, workspace.id, source_id, current_user.id, layer)
    return _to_version_response(row)
