"""SQL candidate generation, early-exit, concurrent sampling, ranking, and 1-step repair."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.executor import ExecutionOutcome, execute_validated_query
from app.core.observability import metrics_registry
from app.core.semantic_verifier import SemanticVerificationResult, verify_sql_semantics
from app.core.validator import SQLDialect, ValidationResult, validate_sql
from app.db.adapters.base import DataAdapter
from app.llm.base import LLMProvider, LLMRequest
from app.llm.prompts import (
    PROMPT_VERSION,
    build_sql_generation_prompt,
    build_sql_repair_prompt,
)
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload


class SQLGenerationOutput(BaseModel):
    """Structured LLM output for combined ambiguity check + SQL generation."""

    needs_clarification: bool = False
    clarification_question: str | None = None
    clarification_options: list[str] = field(default_factory=list)
    sql: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    uses_approved_metric: bool = False


class SQLRepairOutput(BaseModel):
    """Structured LLM output for a single SQL repair attempt."""

    sql: str
    assumptions: list[str] = Field(default_factory=list)


@dataclass
class EvaluatedCandidate:
    """A generated SQL candidate with validation, semantic verification, execution, and ranking score."""

    index: int
    sql: str
    assumptions: list[str]
    uses_approved_metric: bool
    validation: ValidationResult
    semantic_verification: SemanticVerificationResult | None = None
    outcome: ExecutionOutcome | None = None
    execution_error: str | None = None
    score: float = 0.0
    from_repair: bool = False


@dataclass
class GenerationResult:
    """Combined output of candidate generation, execution, ranking, and repair."""

    candidates: list[EvaluatedCandidate] = field(default_factory=list)
    selected: EvaluatedCandidate | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None
    clarification_options: list[str] = field(default_factory=list)
    repair_used: bool = False
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    total_cost_usd: float = 0.0
    stage_timings_ms: dict[str, float] = field(default_factory=dict)


def _evaluate_candidate(
    *,
    index: int,
    sql: str,
    assumptions: list[str],
    uses_approved_metric: bool,
    dialect: SQLDialect,
    allowed_schema: dict[str, set[str]],
    default_schema: str | None = None,
    adapter: DataAdapter,
    row_limit: int,
    cost_threshold: int,
    timeout_s: int,
    question: str,
    tables: list[TableProfile] | None = None,
    relationships: list[RelationshipProfile] | None = None,
    semantic_layer: SemanticLayerPayload | None = None,
    enable_semantic_verification: bool = True,
    from_repair: bool = False,
    stage_timings: dict[str, float] | None = None,
) -> EvaluatedCandidate:
    """Validate (mandatory safety boundary), optionally semantically verify, and safely execute SQL."""
    with metrics_registry.measure_stage(
        "sql_validation", stage_timings, {"dialect": dialect, "candidate_index": index}
    ):
        validation, validated = validate_sql(
            sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            row_limit=row_limit,
            cost_threshold=cost_threshold,
        )
    if not validation.valid or validated is None:
        return EvaluatedCandidate(
            index=index,
            sql=sql,
            assumptions=assumptions,
            uses_approved_metric=uses_approved_metric,
            validation=validation,
            from_repair=from_repair,
        )

    sem_ver: SemanticVerificationResult | None = None
    if enable_semantic_verification:
        with metrics_registry.measure_stage(
            "semantic_verification", stage_timings, {"dialect": dialect, "candidate_index": index}
        ):
            sem_ver = verify_sql_semantics(
                question=question,
                sql=validated.sql,
                dialect=dialect,
                tables=tables,
                relationships=relationships,
                semantic_layer=semantic_layer,
            )
    effective_approved_metric = uses_approved_metric and (sem_ver is None or sem_ver.verified)

    try:
        with metrics_registry.measure_stage(
            "query_execution", stage_timings, {"dialect": dialect, "candidate_index": index}
        ):
            outcome = execute_validated_query(
                adapter,
                validated,
                timeout_s=timeout_s,
                row_limit=row_limit,
                question=question,
            )
        return EvaluatedCandidate(
            index=index,
            sql=validated.sql,
            assumptions=assumptions,
            uses_approved_metric=effective_approved_metric,
            validation=validation,
            semantic_verification=sem_ver,
            outcome=outcome,
            from_repair=from_repair,
        )
    except Exception as exc:  # noqa: BLE001
        return EvaluatedCandidate(
            index=index,
            sql=validated.sql,
            assumptions=assumptions,
            uses_approved_metric=effective_approved_metric,
            validation=validation,
            semantic_verification=sem_ver,
            execution_error=str(exc),
            from_repair=from_repair,
        )


def rank_candidates(
    candidates: list[EvaluatedCandidate],
    *,
    has_verified_examples: bool = False,
) -> EvaluatedCandidate | None:
    """Score and select the best semantically verified candidate, down-weighting 0-row results."""
    executable = [
        c
        for c in candidates
        if c.validation.valid
        and c.outcome is not None
        and (c.semantic_verification is None or c.semantic_verification.verified)
    ]
    if not executable:
        return None

    hash_counts = Counter(
        c.outcome.result_hash for c in executable if c.outcome is not None
    )
    total_exec = len(executable)

    for cand in executable:
        assert cand.outcome is not None
        score = 3.0  # valid AST & schema
        score += 2.0  # execution success
        if cand.semantic_verification is not None:
            score += 1.5 * cand.semantic_verification.score
        if cand.uses_approved_metric:
            score += 1.5
        if not cand.outcome.sanity_flags:
            score += 1.0
        else:
            score -= 0.75 * len(cand.outcome.sanity_flags)
        score -= 0.2 * len(cand.assumptions)
        if has_verified_examples:
            score += 0.5
        group_size = hash_counts.get(cand.outcome.result_hash, 1)
        score += 1.0 * (group_size / max(total_exec, 1))
        if len(cand.outcome.result.rows) == 0:
            score -= 1.5
        cand.score = round(score, 4)

    executable.sort(
        key=lambda c: (
            c.score,
            1 if c.uses_approved_metric else 0,
            -c.index,
        ),
        reverse=True,
    )
    return executable[0]


async def generate_and_rank_candidates(
    llm: LLMProvider,
    *,
    model: str,
    dialect: SQLDialect,
    question: str,
    schema_context: str,
    semantic_context: str,
    examples_context: str,
    allowed_schema: dict[str, set[str]],
    default_schema: str | None = None,
    adapter: DataAdapter,
    num_candidates: int = 3,
    row_limit: int = 1000,
    cost_threshold: int = 100000,
    timeout_s: int = 10,
    llm_timeout_s: float = 30.0,
    resolved_clarification: bool = False,
    has_verified_examples: bool = False,
    tables: list[TableProfile] | None = None,
    relationships: list[RelationshipProfile] | None = None,
    semantic_layer: SemanticLayerPayload | None = None,
    enable_validation_repair: bool = True,
) -> GenerationResult:
    """Generate candidate 1 at temp=0 with early-exit, or sample more + 1 repair attempt."""
    gen_res = GenerationResult()

    async def _call_gen(temp: float) -> tuple[SQLGenerationOutput, int, int, float]:
        sys_p, usr_p = build_sql_generation_prompt(
            dialect=dialect,
            question=question,
            schema_context=schema_context,
            semantic_context=semantic_context,
            examples_context=examples_context,
            temperature=temp,
        )
        with metrics_registry.measure_stage(
            "llm_generation",
            gen_res.stage_timings_ms,
            {"dialect": dialect, "model": model, "temperature": temp},
        ):
            parsed, resp = await llm.generate_structured(
                LLMRequest(
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                    model=model,
                    temperature=temp,
                    timeout_s=llm_timeout_s,
                    prompt_version=PROMPT_VERSION,
                ),
                SQLGenerationOutput,
            )
        return parsed, resp.input_tokens, resp.output_tokens, resp.cost_usd

    out1, in1, out_tok1, cost1 = await _call_gen(0.0)
    gen_res.total_tokens_in += in1
    gen_res.total_tokens_out += out_tok1
    gen_res.total_cost_usd += cost1

    if out1.needs_clarification and not resolved_clarification and out1.clarification_question:
        gen_res.needs_clarification = True
        gen_res.clarification_question = out1.clarification_question
        gen_res.clarification_options = out1.clarification_options
        return gen_res

    if out1.sql:
        cand1 = _evaluate_candidate(
            index=0,
            sql=out1.sql,
            assumptions=out1.assumptions,
            uses_approved_metric=out1.uses_approved_metric,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            row_limit=row_limit,
            cost_threshold=cost_threshold,
            timeout_s=timeout_s,
            question=question,
            tables=tables,
            relationships=relationships,
            semantic_layer=semantic_layer,
            enable_semantic_verification=enable_validation_repair,
            stage_timings=gen_res.stage_timings_ms,
        )
        gen_res.candidates.append(cand1)

        # Early exit when candidate 1 passes validation & semantic verification, uses approved metric, has no assumptions, and returns rows
        if (
            cand1.validation.valid
            and cand1.outcome is not None
            and (cand1.semantic_verification is None or cand1.semantic_verification.verified)
            and cand1.uses_approved_metric
            and not cand1.assumptions
            and len(cand1.outcome.result.rows) > 0
        ):
            cand1.score = 9.5
            gen_res.selected = cand1
            return gen_res

    # Generate remaining candidates concurrently
    extra_temps = [0.5, 0.7][: max(0, num_candidates - 1)]
    if extra_temps:
        extra_results = await asyncio.gather(
            *[_call_gen(t) for t in extra_temps],
            return_exceptions=True,
        )
        for idx, item in enumerate(extra_results, start=1):
            if isinstance(item, BaseException):
                continue
            out_i, in_i, out_tok_i, cost_i = item
            gen_res.total_tokens_in += in_i
            gen_res.total_tokens_out += out_tok_i
            gen_res.total_cost_usd += cost_i
            if out_i.sql:
                cand_i = _evaluate_candidate(
                    index=idx,
                    sql=out_i.sql,
                    assumptions=out_i.assumptions,
                    uses_approved_metric=out_i.uses_approved_metric,
                    dialect=dialect,
                    allowed_schema=allowed_schema,
                    default_schema=default_schema,
                    adapter=adapter,
                    row_limit=row_limit,
                    cost_threshold=cost_threshold,
                    timeout_s=timeout_s,
                    question=question,
                    tables=tables,
                    relationships=relationships,
                    semantic_layer=semantic_layer,
                    stage_timings=gen_res.stage_timings_ms,
                )
                gen_res.candidates.append(cand_i)

    selected = rank_candidates(
        gen_res.candidates, has_verified_examples=has_verified_examples
    )
    if selected is not None:
        gen_res.selected = selected
        return gen_res

    # Single structured repair attempt using the first failed candidate's error
    if enable_validation_repair and gen_res.candidates:
        first_failed = gen_res.candidates[0]
        sem_fail = (
            first_failed.semantic_verification
            if first_failed.semantic_verification is not None
            and not first_failed.semantic_verification.verified
            else None
        )
        if sem_fail is not None and sem_fail.evidence.get("no_monetary_column_in_schema"):
            return gen_res

        sem_err_msg = ""
        if sem_fail is not None:
            sem_err_msg = sem_fail.explanation
            if sem_fail.suggested_repair:
                sem_err_msg = f"{sem_err_msg} Suggested fix: {sem_fail.suggested_repair}"

        err_msg = (
            "; ".join(first_failed.validation.errors)
            or sem_err_msg
            or first_failed.execution_error
            or "Validation or execution failed."
        )
        sys_r, usr_r = build_sql_repair_prompt(
            dialect=dialect,
            question=question,
            failed_sql=first_failed.sql,
            error_reason=err_msg,
            schema_context=schema_context,
        )
        try:
            with metrics_registry.measure_stage(
                "llm_generation",
                gen_res.stage_timings_ms,
                {"dialect": dialect, "model": model, "repair": True},
            ):
                repaired_out, resp_r = await llm.generate_structured(
                    LLMRequest(
                        system_prompt=sys_r,
                        user_prompt=usr_r,
                        model=model,
                        temperature=0.0,
                        timeout_s=llm_timeout_s,
                        prompt_version=PROMPT_VERSION,
                    ),
                    SQLRepairOutput,
                )
            gen_res.repair_used = True
            gen_res.total_tokens_in += resp_r.input_tokens
            gen_res.total_tokens_out += resp_r.output_tokens
            gen_res.total_cost_usd += resp_r.cost_usd
            repaired_cand = _evaluate_candidate(
                index=len(gen_res.candidates),
                sql=repaired_out.sql,
                assumptions=repaired_out.assumptions,
                uses_approved_metric=False,
                dialect=dialect,
                allowed_schema=allowed_schema,
                default_schema=default_schema,
                adapter=adapter,
                row_limit=row_limit,
                cost_threshold=cost_threshold,
                timeout_s=timeout_s,
                question=question,
                tables=tables,
                relationships=relationships,
                semantic_layer=semantic_layer,
                enable_semantic_verification=enable_validation_repair,
                from_repair=True,
                stage_timings=gen_res.stage_timings_ms,
            )
            gen_res.candidates.append(repaired_cand)
            gen_res.selected = rank_candidates(
                gen_res.candidates, has_verified_examples=has_verified_examples
            )
        except Exception:  # noqa: BLE001
            gen_res.repair_used = True

    return gen_res
