"""End-to-end Ask pipeline orchestrator with stage persistence, caching, and reproducibility."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.sources import build_adapter
from app.config import Settings
from app.core.analyzer import analyze_question
from app.core.cache import (
    compute_cache_key,
    get_cached_response,
    normalize_question,
    set_cached_response,
)
from app.core.confidence import (
    build_confidence_features,
    load_confidence_model,
    score_confidence,
)
from app.core.crypto import decrypt_secret
from app.core.errors import AppError
from app.core.explainer import (
    compose_headline,
    explain_query,
    extract_lineage,
    select_chart_hint,
)
from app.core.generator import EvaluatedCandidate, generate_and_rank_candidates
from app.core.observability import metrics_registry
from app.core.retrieval import (
    ColumnValueDoc,
    JoinEdge,
    VerifiedExampleDoc,
    build_retriever,
    compute_lexical_schema_relevance,
    format_retrieval_context,
)
from app.core.semantic import match_semantic_terms
from app.core.usage import enforce_usage_quotas
from app.core.validator import (
    SQLDialect,
    default_schema_for_dialect,
    mask_pii_rows,
    normalize_dialect,
)
from app.db.models import (
    Clarification,
    DataSource,
    QueryCandidate,
    QueryLog,
    SchemaMetadata,
    SemanticLayerVersion,
    VerifiedExample,
)
from app.llm import LLMProvider, build_llm_provider
from app.llm.prompts import PROMPT_VERSION
from app.schemas.ask import (
    AskAnswerData,
    AskClarification,
    AskConfidence,
    AskResponse,
    AskTiming,
    ClarificationOption,
    ConfidenceFactor,
)
from app.schemas.schema import ColumnProfile, RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload

logger = logging.getLogger("trustsql.pipeline")


def _confidence_label(score: float) -> str:
    """Map numeric confidence score to high/medium/low label."""
    if score >= 0.80:
        return "high"
    if score >= 0.50:
        return "medium"
    return "low"


def _compute_hand_weighted_confidence(
    *,
    selected: EvaluatedCandidate,
    all_candidates: list[EvaluatedCandidate],
    assumptions_count: int,
    repair_used: bool,
    has_verified_examples: bool,
) -> tuple[AskConfidence, list[ConfidenceFactor]]:
    """Compute initial hand-weighted 0-1 confidence score and factor breakdown."""
    executable = [c for c in all_candidates if c.validation.valid and c.outcome is not None]
    sel_hash = selected.outcome.result_hash if selected.outcome else None
    agree_count = sum(
        1 for c in executable if c.outcome is not None and c.outcome.result_hash == sel_hash
    )
    agreement_ratio = agree_count / max(len(executable), 1)
    sanity_count = len(selected.outcome.sanity_flags) if selected.outcome else 0

    score = 0.55
    score += 0.20 * agreement_ratio
    score += 0.15 if selected.uses_approved_metric else 0.0
    score += 0.05 if has_verified_examples else 0.0
    score -= min(0.15, 0.05 * assumptions_count)
    score -= 0.20 if repair_used else 0.0
    score -= min(0.25, 0.15 * sanity_count)
    if selected.outcome and len(selected.outcome.result.rows) == 0:
        score -= 0.10
    score = round(max(0.0, min(1.0, score)), 4)

    factors = [
        ConfidenceFactor(
            name="candidate_agreement",
            value=round(agreement_ratio, 3),
            effect="+0.20 max" if agreement_ratio > 0.5 else "mixed",
        ),
        ConfidenceFactor(
            name="approved_metric",
            value=1.0 if selected.uses_approved_metric else 0.0,
            effect="+0.15" if selected.uses_approved_metric else "0.00",
        ),
        ConfidenceFactor(
            name="assumptions_count",
            value=float(assumptions_count),
            effect=f"-{min(0.15, 0.05 * assumptions_count):.2f}",
        ),
        ConfidenceFactor(
            name="repair_used",
            value=1.0 if repair_used else 0.0,
            effect="-0.20" if repair_used else "0.00",
        ),
        ConfidenceFactor(
            name="sanity_flags",
            value=float(sanity_count),
            effect=f"-{min(0.25, 0.15 * sanity_count):.2f}",
        ),
    ]
    label = _confidence_label(score)
    return AskConfidence(score=score, label=label), factors  # type: ignore[arg-type]


def _build_schema_context(
    tables: list[TableProfile],
    *,
    relationships: list[RelationshipProfile] | None = None,
    include_samples: bool,
) -> tuple[str, dict[str, set[str]]]:
    """Build prompt-safe schema text (including descriptions, roles, and joins) and allow-list."""
    allowed_schema: dict[str, set[str]] = {}
    lines: list[str] = []
    for tbl in tables:
        allowed_schema[tbl.name] = {col.name for col in tbl.columns}
        col_parts: list[str] = []
        for col in tbl.columns:
            role_tag = " PK" if col.is_primary_key else (f" {col.column_role}" if col.column_role else "")
            part = f"{col.name} ({col.data_type}{role_tag})"
            if col.display_name and col.display_name.lower() != col.name.lower():
                part += f" '{col.display_name}'"
            if include_samples and col.sample_values:
                samples = ", ".join(col.sample_values[:3])
                part += f" [samples: {samples}]"
            col_parts.append(part)
        role_hdr = f" [{tbl.table_role}]" if getattr(tbl, "table_role", "") else ""
        lines.append(f"Table {tbl.name}{role_hdr} (rows={tbl.row_count}): " + "; ".join(col_parts))

    if relationships:
        rel_lines = [
            f"- {r.from_table}.{r.from_column} -> {r.to_table}.{r.to_column} ({r.origin})"
            for r in relationships[:30]
        ]
        if rel_lines:
            lines.append("Known table relationships:\n" + "\n".join(rel_lines))
    return "\n".join(lines), allowed_schema


def _build_rich_semantic_context(
    question: str,
    semantic_layer: SemanticLayerPayload | None,
) -> tuple[str, list[str]]:
    """Build detailed semantic definitions context (SQL expressions, dimensions, glossary)."""
    if semantic_layer is None:
        return "", []

    matched_ids = match_semantic_terms(question, semantic_layer)
    metric_id_set = set(matched_ids.get("metrics", []))
    dim_id_set = set(matched_ids.get("dimensions", []))
    glossary_set = set(matched_ids.get("glossary", []))

    metrics_payload: list[dict[str, Any]] = []
    matched_metric_names: list[str] = []
    for m in semantic_layer.metrics:
        if m.id in metric_id_set or (m.status == "confirmed" and len(metrics_payload) < 8):
            metrics_payload.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "table": m.table_name,
                    "sql_expression": m.sql_expression,
                    "description": m.description,
                    "status": m.status,
                }
            )
            if m.id in metric_id_set:
                matched_metric_names.append(m.name)

    dims_payload = [
        {
            "id": d.id,
            "name": d.name,
            "table": d.table_name,
            "column": d.column_name,
            "status": d.status,
        }
        for d in semantic_layer.dimensions
        if d.id in dim_id_set
    ]
    glossary_payload = [
        {"term": g.term, "definition": g.definition, "status": g.status}
        for g in semantic_layer.glossary
        if g.term in glossary_set or g.status == "confirmed"
    ]

    if not metrics_payload and not dims_payload and not glossary_payload:
        return "", []

    context_obj = {
        "metrics": metrics_payload,
        "dimensions": dims_payload,
        "glossary": glossary_payload,
    }
    return json.dumps(context_obj), matched_metric_names


def _update_stage(db: Session, qlog: QueryLog, stage: str) -> None:
    """Persist current pipeline stage to query_logs for SSE/polling visibility."""
    qlog.current_stage = stage
    db.add(qlog)
    db.commit()


def _is_cancelled(db: Session, query_id: str) -> bool:
    """Check whether the user cancelled the in-flight query."""
    db.expire_all()
    row = db.get(QueryLog, query_id)
    return bool(row and row.cancelled)


def _build_cancelled_response(
    query_log_id: str,
    *,
    reproducibility: dict[str, str] | None = None,
    started: float | None = None,
    stage_timings: dict[str, float] | None = None,
) -> AskResponse:
    """Construct a consistent terminal AskResponse for a cancelled query."""
    elapsed = round((time.perf_counter() - started) * 1000, 2) if started is not None else 0.0
    return AskResponse(
        status="error",
        query_log_id=query_log_id,
        error_code="CANCELLED",
        error_message="Query was cancelled by user.",
        current_stage="done",
        reproducibility=reproducibility,
        timing=AskTiming(
            latency_ms=elapsed,
            tokens=0,
            cost_usd=0.0,
            stage_timings_ms=dict(stage_timings or {}),
        ),
    )


def _persist_final_response(
    db: Session,
    qlog: QueryLog,
    response: AskResponse,
    *,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost_usd: float = 0.0,
    dialect: str = "postgresql",
) -> AskResponse:
    """Persist final AskResponse, status, and metrics onto QueryLog.

    Race-condition guard: if `qlog.cancelled` was set concurrently by `/cancel`,
    never overwrite the cancelled state with `answered` or `abstained`.
    """
    db.expire(qlog)
    fresh = db.get(QueryLog, qlog.id)
    if fresh is not None and fresh.cancelled and response.error_code != "CANCELLED":
        cancelled_resp = _build_cancelled_response(
            qlog.id,
            reproducibility=response.reproducibility,
            stage_timings=response.timing.stage_timings_ms if response.timing else None,
        )
        metrics_registry.record_ask_outcome(status="cancelled", dialect=dialect)
        fresh.status = "error"
        fresh.current_stage = "done"
        fresh.response_json = cancelled_resp.model_dump_json()
        db.add(fresh)
        db.commit()
        return cancelled_resp

    metrics_registry.record_ask_outcome(status=response.status, dialect=dialect)
    qlog.status = response.status
    qlog.current_stage = "done"
    qlog.final_sql = response.sql
    qlog.confidence_score = response.confidence.score if response.confidence else None
    qlog.confidence_label = response.confidence.label if response.confidence else None
    qlog.latency_ms = response.timing.latency_ms if response.timing else 0.0
    qlog.tokens_in = tokens_in
    qlog.tokens_out = tokens_out
    qlog.cost_usd = cost_usd
    qlog.response_json = response.model_dump_json()
    db.add(qlog)
    db.commit()
    return response


async def run_ask_pipeline(
    db: Session,
    *,
    settings: Settings,
    workspace_id: str,
    source_id: str,
    question: str,
    llm_provider: LLMProvider | None = None,
    query_log: QueryLog | None = None,
    clarification_answer: str | None = None,
    resolved_clarification: bool = False,
    parent_query_id: str | None = None,
) -> AskResponse:
    """Execute the full TrustSQL Ask pipeline with validation, ranking, and persistence."""
    started = time.perf_counter()
    enforce_usage_quotas(
        db,
        workspace_id=workspace_id,
        settings=settings,
        exclude_query_id=query_log.id if query_log is not None else None,
    )

    source = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace_id,
        )
    )
    if source is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )

    schema_meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == source.id,
            SchemaMetadata.workspace_id == workspace_id,
        )
    )
    executed_stages: list[str] = ["sql_safety_validation"]
    skipped_stages: list[str] = []

    if settings.enable_semantic_layer:
        semantic_row = db.scalar(
            select(SemanticLayerVersion)
            .where(
                SemanticLayerVersion.source_id == source.id,
                SemanticLayerVersion.workspace_id == workspace_id,
            )
            .order_by(SemanticLayerVersion.version.desc())
        )
        semantic_version = semantic_row.version if semantic_row else 0
        semantic_status = semantic_row.status if semantic_row else "inferred"
        semantic_layer = (
            SemanticLayerPayload.model_validate_json(semantic_row.definition_json)
            if semantic_row
            else None
        )
        executed_stages.append("semantic_layer")
    else:
        semantic_version = 0
        semantic_status = "disabled"
        semantic_layer = None
        skipped_stages.append("semantic_layer")

    if settings.enable_retrieval:
        executed_stages.append("retrieval")
    else:
        skipped_stages.append("retrieval")

    if settings.enable_validation_repair:
        executed_stages.append("validation_repair")
    else:
        skipped_stages.append("validation_repair")

    if settings.enable_multi_candidate and settings.num_candidates > 1:
        executed_stages.append("multi_candidate")
    else:
        skipped_stages.append("multi_candidate")

    if settings.enable_confidence_abstain:
        executed_stages.append("confidence_abstain")
    else:
        skipped_stages.append("confidence_abstain")

    schema_hash = schema_meta.schema_hash if schema_meta else source.schema_hash
    repro = {
        "schema_hash": schema_hash,
        "semantic_version": str(semantic_version),
        "prompt_version": PROMPT_VERSION,
        "model": settings.llm_model,
        "fast_model": settings.llm_model_fast,
        "stages_executed": ",".join(executed_stages),
        "stages_skipped": ",".join(skipped_stages),
    }

    effective_question = question.strip()
    if parent_query_id:
        parent_log = db.scalar(
            select(QueryLog).where(
                QueryLog.id == parent_query_id,
                QueryLog.workspace_id == workspace_id,
                QueryLog.source_id == source.id,
            )
        )
        if parent_log is not None and parent_log.final_sql:
            effective_question = (
                f"{effective_question}\n"
                f"Follow-up context (previous question: {parent_log.question}; "
                f"previous SQL: {parent_log.final_sql})"
            )
    if clarification_answer:
        effective_question = f"{effective_question}\nClarification: {clarification_answer}"
    norm_q = normalize_question(effective_question)

    if query_log is None:
        query_log = QueryLog(
            workspace_id=workspace_id,
            source_id=source.id,
            question=question,
            normalized_question=norm_q,
            status="running",
            current_stage="understanding",
            clarification_resolved=resolved_clarification,
            schema_hash=schema_hash,
            semantic_version=semantic_version,
            prompt_version=PROMPT_VERSION,
            model_name=settings.llm_model,
        )
        db.add(query_log)
        db.commit()
        db.refresh(query_log)
    else:
        query_log.clarification_resolved = resolved_clarification
        query_log.status = "running"
        query_log.current_stage = "understanding"
        db.add(query_log)
        db.commit()

    # Check cache only when not resuming an unresolved flow
    cache_key = compute_cache_key(
        workspace_id=workspace_id,
        source_id=source.id,
        normalized_question=norm_q,
        schema_hash=schema_hash,
        semantic_version=semantic_version,
    )
    cached = get_cached_response(
        db, workspace_id=workspace_id, source_id=source.id, cache_key=cache_key
    )
    if cached is not None and cached.status == "answered":
        cached_copy = cached.model_copy(
            update={
                "query_log_id": query_log.id,
                "current_stage": "done",
                "timing": AskTiming(
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    tokens=0,
                    cost_usd=0.0,
                ),
            }
        )
        return _persist_final_response(db, query_log, cached_copy)

    # Stage 1: Understanding / Rule-first Analyzer
    analysis = analyze_question(
        effective_question,
        semantic_layer=semantic_layer,
        semantic_status=semantic_status,
        resolved=resolved_clarification,
    )
    if analysis.blocked:
        resp = AskResponse(
            status="blocked",
            query_log_id=query_log.id,
            warnings=[analysis.block_reason or "Request blocked by safety policy."],
            blocked_reason_class=analysis.blocked_reason_class,
            reproducibility=repro,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=0,
                cost_usd=0.0,
            ),
        )
        return _persist_final_response(db, query_log, resp)

    if analysis.needs_clarification and analysis.clarification is not None:
        clar_row = Clarification(
            workspace_id=workspace_id,
            query_log_id=query_log.id,
            question_text=analysis.clarification.question_text,
            options_json=json.dumps(
                [opt.model_dump() for opt in analysis.clarification.options]
            ),
        )
        db.add(clar_row)
        db.commit()
        resp = AskResponse(
            status="needs_clarification",
            query_log_id=query_log.id,
            clarification=analysis.clarification,
            assumptions=analysis.assumptions,
            reproducibility=repro,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=0,
                cost_usd=0.0,
            ),
        )
        return _persist_final_response(db, query_log, resp)

    if _is_cancelled(db, query_log.id):
        resp = AskResponse(
            status="error",
            query_log_id=query_log.id,
            error_code="CANCELLED",
            error_message="Query was cancelled by user.",
            current_stage="done",
            reproducibility=repro,
        )
        return _persist_final_response(db, query_log, resp)

    # Stage 2: Finding data (Schema + Semantic matches)
    _update_stage(db, query_log, "finding_data")
    dsn = decrypt_secret(source.encrypted_dsn, settings.encryption_key)
    dialect: SQLDialect = normalize_dialect(source.dialect)
    stage_timings: dict[str, float] = {}
    adapter = build_adapter(source.dialect, dsn, timeout_s=settings.query_timeout_s, schema=source.staging_schema or None)

    try:
        relationships: list[RelationshipProfile] = []
        if schema_meta is not None:
            raw_tables = json.loads(schema_meta.tables_json)
            tables = [TableProfile.model_validate(item) for item in raw_tables]
            if schema_meta.relationships_json:
                relationships = [
                    RelationshipProfile.model_validate(r)
                    for r in json.loads(schema_meta.relationships_json)
                ]
            include_samples = bool(settings.send_sample_values and schema_meta.send_sample_values)
        else:
            raw_info = adapter.get_schema()
            tables = [
                TableProfile(
                    name=t.name,
                    schema_name=t.schema_name,
                    row_count=0,
                    columns=[
                        ColumnProfile(
                            name=c.name,
                            data_type=c.data_type,
                            nullable=c.nullable,
                            is_primary_key=c.is_primary_key,
                            null_pct=0.0,
                            unique_pct=0.0,
                        )
                        for c in t.columns
                    ],
                )
                for t in raw_info
            ]
            relationships = [
                RelationshipProfile(
                    from_table=r.from_table,
                    from_column=r.from_column,
                    to_table=r.to_table,
                    to_column=r.to_column,
                    origin=r.origin,
                    confidence=1.0,
                )
                for r in adapter.get_relationships()
            ]
            include_samples = settings.send_sample_values

        schema_context, allowed_schema = _build_schema_context(
            tables,
            relationships=relationships,
            include_samples=include_samples,
        )
        if settings.enable_semantic_layer:
            semantic_context, matched_metric_names = _build_rich_semantic_context(
                effective_question, semantic_layer
            )
        else:
            semantic_context, matched_metric_names = "", []

        # Compute real lexical relevance baseline (never a hardcoded constant)
        lexical_relevance = compute_lexical_schema_relevance(
            effective_question,
            [t.name for t in tables],
            [c.name for t in tables for c in t.columns],
        )

        # Retrieval: surface join paths + verified examples + value hints (bypassed when enable_retrieval=False)
        examples_context = ""
        has_verified_examples = False
        retrieval_top_score = lexical_relevance if settings.enable_retrieval else 0.0
        verified_example_similarity = 0.0
        if settings.enable_retrieval:
            ret_cm = metrics_registry.measure_stage(
                "retrieval", stage_timings, {"dialect": dialect, "source_id": source.id}
            )
            ret_cm.__enter__()
            try:
                join_edges: list[JoinEdge] = [
                    JoinEdge(
                        from_table=rel.from_table,
                        from_column=rel.from_column,
                        to_table=rel.to_table,
                        to_column=rel.to_column,
                        origin=rel.origin,
                        approved=True,
                    )
                    for rel in relationships
                    if rel.origin in ("enforced", "user_confirmed")
                ]
                if semantic_layer is not None:
                    for srel in semantic_layer.relationships:
                        if srel.status == "confirmed":
                            join_edges.append(
                                JoinEdge(
                                    from_table=srel.from_table,
                                    from_column=srel.from_column,
                                    to_table=srel.to_table,
                                    to_column=srel.to_column,
                                    origin="inferred",
                                    approved=True,
                                )
                            )

                sample_value_docs: list[ColumnValueDoc] = []
                if include_samples:
                    for tbl in tables:
                        for col in tbl.columns:
                            for sv in col.sample_values[:5]:
                                if sv and len(sv) <= 80:
                                    sample_value_docs.append(
                                        ColumnValueDoc(
                                            table_name=tbl.name,
                                            column_name=col.name,
                                            value=sv,
                                        )
                                    )

                retriever = build_retriever(
                    settings.chroma_persist_dir,
                    settings.embedding_model,
                    preload_embeddings=settings.retrieval_preload_embeddings,
                )

                # Sync any persisted VerifiedExample DB rows into Chroma if not yet present
                db_examples = db.scalars(
                    select(VerifiedExample)
                    .where(
                        VerifiedExample.workspace_id == query_log.workspace_id,
                        VerifiedExample.source_id == source.id,
                    )
                    .order_by(VerifiedExample.created_at.desc())
                    .limit(20)
                ).all()
                if db_examples:
                    retriever.index_verified_examples(
                        query_log.workspace_id,
                        source.id,
                        [
                            VerifiedExampleDoc(
                                example_id=str(ex.id),
                                question=ex.question,
                                sql=ex.sql,
                                is_benchmark=False,
                            )
                            for ex in db_examples
                        ],
                    )

                retrieval_result = retriever.retrieve(
                    workspace_id=query_log.workspace_id,
                    source_id=source.id,
                    question=effective_question,
                    top_k=settings.retrieval_top_k,
                    join_edges=join_edges or None,
                    high_cardinality_values=sample_value_docs or None,
                )
                examples_context = format_retrieval_context(retrieval_result)
                has_verified_examples = bool(retrieval_result.verified_examples)
                retrieval_top_score = max(retrieval_result.top_schema_score, lexical_relevance)
                verified_example_similarity = retrieval_result.top_example_similarity
                if len(tables) > 8 and retrieval_result.expanded_tables:
                    keep = {t.lower() for t in retrieval_result.expanded_tables}
                    filtered = [t for t in tables if t.name.lower() in keep]
                    if filtered:
                        filtered_rels = [
                            r
                            for r in relationships
                            if r.from_table.lower() in keep and r.to_table.lower() in keep
                        ]
                        schema_context, _ = _build_schema_context(
                            filtered,
                            relationships=filtered_rels,
                            include_samples=include_samples,
                        )
            except Exception:
                logger.warning("Retrieval failed; continuing with lexical schema score", exc_info=True)
            finally:
                ret_cm.__exit__(None, None, None)

        if _is_cancelled(db, query_log.id):
            return _persist_final_response(
                db,
                query_log,
                _build_cancelled_response(
                    query_log.id,
                    reproducibility=repro,
                    started=started,
                    stage_timings=stage_timings,
                ),
                dialect=dialect,
            )

        # Stage 3-5: Writing query, Safety checks, Running
        _update_stage(db, query_log, "writing_query")
        provider = llm_provider or build_llm_provider(settings)

        effective_candidates = settings.num_candidates if settings.enable_multi_candidate else 1
        default_schema = default_schema_for_dialect(dialect, source.staging_schema or None)
        gen = await generate_and_rank_candidates(
            provider,
            model=settings.llm_model,
            dialect=dialect,
            question=effective_question,
            schema_context=schema_context,
            semantic_context=semantic_context,
            examples_context=examples_context,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            num_candidates=effective_candidates,
            row_limit=settings.row_limit,
            cost_threshold=settings.cost_threshold,
            timeout_s=settings.query_timeout_s,
            llm_timeout_s=settings.llm_timeout_s,
            resolved_clarification=resolved_clarification,
            has_verified_examples=has_verified_examples,
            tables=tables,
            relationships=relationships,
            semantic_layer=semantic_layer,
            enable_validation_repair=settings.enable_validation_repair,
        )
    except Exception as exc:
        logger.exception("Ask pipeline failed", extra={"query_id": query_log.id})
        resp = AskResponse(
            status="error",
            query_log_id=query_log.id,
            error_code="PIPELINE_ERROR",
            error_message=f"Pipeline failed: {type(exc).__name__}",
            reproducibility=repro,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=0,
                cost_usd=0.0,
                stage_timings_ms=stage_timings,
            ),
        )
        return _persist_final_response(db, query_log, resp, dialect=dialect)
    finally:
        adapter.close()

    for st_key, st_val in gen.stage_timings_ms.items():
        stage_timings[st_key] = round(stage_timings.get(st_key, 0.0) + st_val, 2)

    if _is_cancelled(db, query_log.id):
        return _persist_final_response(
            db,
            query_log,
            _build_cancelled_response(
                query_log.id,
                reproducibility=repro,
                started=started,
                stage_timings=stage_timings,
            ),
            tokens_in=gen.total_tokens_in,
            tokens_out=gen.total_tokens_out,
            cost_usd=gen.total_cost_usd,
            dialect=dialect,
        )

    if gen.needs_clarification and not resolved_clarification and gen.clarification_question:
        opts = [
            ClarificationOption(
                id=f"opt_{idx}",
                label=opt_text,
                meaning=opt_text,
            )
            for idx, opt_text in enumerate(gen.clarification_options)
        ]
        clar_payload = AskClarification(
            question_text=gen.clarification_question,
            options=opts,
            default_option_id=opts[0].id if opts else None,
        )
        db.add(
            Clarification(
                workspace_id=workspace_id,
                query_log_id=query_log.id,
                question_text=clar_payload.question_text,
                options_json=json.dumps([o.model_dump() for o in opts]),
            )
        )
        db.commit()
        resp = AskResponse(
            status="needs_clarification",
            query_log_id=query_log.id,
            clarification=clar_payload,
            assumptions=analysis.assumptions,
            reproducibility=repro,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=gen.total_tokens_in + gen.total_tokens_out,
                cost_usd=round(gen.total_cost_usd, 6),
                stage_timings_ms=stage_timings,
            ),
        )
        return _persist_final_response(
            db,
            query_log,
            resp,
            tokens_in=gen.total_tokens_in,
            tokens_out=gen.total_tokens_out,
            cost_usd=gen.total_cost_usd,
            dialect=dialect,
        )

    # Persist all evaluated candidates
    _update_stage(db, query_log, "safety_checks")
    for cand in gen.candidates:
        db.add(
            QueryCandidate(
                workspace_id=workspace_id,
                query_log_id=query_log.id,
                candidate_index=cand.index,
                sql=cand.sql,
                valid=cand.validation.valid,
                validation_errors_json=json.dumps(cand.validation.errors),
                result_hash=cand.outcome.result_hash if cand.outcome else None,
                row_count=len(cand.outcome.result.rows) if cand.outcome else 0,
                selected=cand is gen.selected,
                score=cand.score,
            )
        )
    db.commit()

    if gen.selected is None or gen.selected.outcome is None:
        best_attempt = gen.candidates[-1] if gen.candidates else None
        best_attempt_sql = best_attempt.sql if best_attempt else None
        sem_summary = (
            best_attempt.semantic_verification.to_summary_dict()
            if best_attempt and best_attempt.semantic_verification is not None
            else None
        )
        abstain_reasons: list[str] = []
        if (
            best_attempt
            and best_attempt.semantic_verification is not None
            and not best_attempt.semantic_verification.verified
        ):
            abstain_reasons.append(
                f"Abstained: {best_attempt.semantic_verification.explanation}"
            )
        elif best_attempt and best_attempt.validation.errors:
            abstain_reasons.append(
                "Abstained: Generated SQL referenced unavailable schema objects or unsafe constructs ("
                + "; ".join(best_attempt.validation.errors[:2])
                + ")."
            )
        else:
            abstain_reasons.append(
                "Could not produce a safe, semantically verified query that executed cleanly."
            )
        resp = AskResponse(
            status="abstained",
            query_log_id=query_log.id,
            sql=best_attempt_sql,
            assumptions=analysis.assumptions,
            warnings=abstain_reasons,
            reproducibility=repro,
            semantic_verification=sem_summary,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=gen.total_tokens_in + gen.total_tokens_out,
                cost_usd=round(gen.total_cost_usd, 6),
                stage_timings_ms=stage_timings,
            ),
        )
        return _persist_final_response(
            db,
            query_log,
            resp,
            tokens_in=gen.total_tokens_in,
            tokens_out=gen.total_tokens_out,
            cost_usd=gen.total_cost_usd,
            dialect=dialect,
        )

    _update_stage(db, query_log, "running")
    selected = gen.selected
    assert selected.outcome is not None
    outcome = selected.outcome
    combined_assumptions = list(dict.fromkeys([*analysis.assumptions, *selected.assumptions]))

    executable = [
        c
        for c in gen.candidates
        if c.validation.valid
        and c.outcome is not None
        and (c.semantic_verification is None or c.semantic_verification.verified)
    ]
    sel_hash = selected.outcome.result_hash if selected.outcome else None
    agree_count = sum(
        1 for c in executable if c.outcome is not None and c.outcome.result_hash == sel_hash
    )
    agreement_ratio = agree_count / max(len(executable), 1)
    sanity_count = len(selected.outcome.sanity_flags) if selected.outcome else 0
    sem_score = (
        selected.semantic_verification.score
        if selected.semantic_verification is not None
        else 1.0
    )
    sem_summary = (
        selected.semantic_verification.to_summary_dict()
        if selected.semantic_verification is not None
        else None
    )
    feats = build_confidence_features(
        agreement_ratio=agreement_ratio,
        validation_passed=selected.validation.valid,
        uses_approved_metric=selected.uses_approved_metric,
        assumptions_count=len(combined_assumptions),
        retrieval_top_score=retrieval_top_score,
        repair_used=gen.repair_used,
        sanity_flag_count=sanity_count,
        verified_example_similarity=verified_example_similarity,
        semantic_verification_score=sem_score,
    )
    confidence_artifact = load_confidence_model(settings.confidence_model_path)
    confidence, factors = score_confidence(feats, artifact=confidence_artifact)

    sem_warnings = [
        i.message
        for i in (selected.semantic_verification.issues if selected.semantic_verification else [])
        if i.severity == "warning"
    ]
    warnings = list(selected.validation.warnings) + sem_warnings + list(outcome.sanity_flags)
    if settings.enable_confidence_abstain and confidence.score < settings.confidence_abstain:
        resp = AskResponse(
            status="abstained",
            query_log_id=query_log.id,
            sql=selected.sql,
            confidence=confidence,
            confidence_factors=factors,
            assumptions=combined_assumptions,
            tables_used=list(selected.validation.tables_used),
            warnings=[
                (
                    f"Confidence {confidence.score:.2f} is below abstain threshold "
                    f"{settings.confidence_abstain:.2f}."
                ),
                *warnings,
            ],
            reproducibility=repro,
            semantic_verification=sem_summary,
            current_stage="done",
            timing=AskTiming(
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                tokens=gen.total_tokens_in + gen.total_tokens_out,
                cost_usd=round(gen.total_cost_usd, 6),
                stage_timings_ms=stage_timings,
            ),
        )
        return _persist_final_response(
            db,
            query_log,
            resp,
            tokens_in=gen.total_tokens_in,
            tokens_out=gen.total_tokens_out,
            cost_usd=gen.total_cost_usd,
            dialect=dialect,
        )

    if _is_cancelled(db, query_log.id):
        return _persist_final_response(
            db,
            query_log,
            _build_cancelled_response(
                query_log.id,
                reproducibility=repro,
                started=started,
                stage_timings=stage_timings,
            ),
            tokens_in=gen.total_tokens_in,
            tokens_out=gen.total_tokens_out,
            cost_usd=gen.total_cost_usd,
            dialect=dialect,
        )

    safe_rows = outcome.result.rows
    if settings.pii_masking_enabled:
        safe_rows, masked_cols = mask_pii_rows(
            outcome.result.columns,
            outcome.result.rows,
            patterns=settings.get_pii_column_patterns(),
        )
        if masked_cols:
            warnings.append(f"Sensitive column(s) masked: {', '.join(masked_cols)}")

    with metrics_registry.measure_stage(
        "result_formatting", stage_timings, {"dialect": dialect}
    ):
        expl_steps, expl_tokens, expl_cost = await explain_query(
            provider,
            model_fast=settings.llm_model_fast,
            question=effective_question,
            sql=selected.sql,
            columns=outcome.result.columns,
            rows=safe_rows,
            timeout_s=settings.llm_timeout_s,
        )
        headline_text = compose_headline(
            outcome.result.columns,
            safe_rows,
            truncated=outcome.result.truncated,
        )
        chosen_chart_hint = select_chart_hint(outcome.result.columns, safe_rows)
        lineage_payload = extract_lineage(
            selected.sql,
            dialect=dialect,
            tables_used=list(selected.validation.tables_used),
            matched_metrics=matched_metric_names,
        )
    total_tokens = gen.total_tokens_in + gen.total_tokens_out + expl_tokens
    total_cost = round(gen.total_cost_usd + expl_cost, 6)

    resp = AskResponse(
        status="answered",
        query_log_id=query_log.id,
        answer=AskAnswerData(
            columns=outcome.result.columns,
            rows=safe_rows,
            row_count=len(safe_rows),
            truncated=outcome.result.truncated,
        ),
        sql=selected.sql,
        explanation=expl_steps,
        confidence=confidence,
        confidence_factors=factors,
        assumptions=combined_assumptions,
        tables_used=list(selected.validation.tables_used),
        warnings=warnings,
        headline=headline_text,
        chart_hint=chosen_chart_hint,
        lineage=lineage_payload,
        reproducibility=repro,
        semantic_verification=sem_summary,
        current_stage="done",
        timing=AskTiming(
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            tokens=total_tokens,
            cost_usd=total_cost,
            stage_timings_ms=stage_timings,
        ),
    )
    _persist_final_response(
        db,
        query_log,
        resp,
        tokens_in=gen.total_tokens_in,
        tokens_out=gen.total_tokens_out + expl_tokens,
        cost_usd=total_cost,
        dialect=dialect,
    )
    set_cached_response(
        db,
        workspace_id=workspace_id,
        source_id=source.id,
        cache_key=cache_key,
        response=resp,
        ttl_s=settings.cache_ttl_s,
    )
    return resp
