"""Durable DB-persisted background job manager with idempotency, retries, and cancellation."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import BackgroundJob
from app.db.session import get_session_factory

logger = logging.getLogger("trustsql.jobs")

JobHandler = Callable[[Session, BackgroundJob, dict[str, Any]], dict[str, Any]]
JobFailureHandler = Callable[[Session, BackgroundJob, dict[str, Any], str], None]


class JobManager:
    """Bounded worker pool backed by durable `background_jobs` state."""

    def __init__(self, max_workers: int = 4) -> None:
        """Initialize worker thread pool and job type handler registry."""
        self._max_workers = max_workers
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="trustsql-worker"
        )
        self._handlers: dict[str, JobHandler] = {}
        self._failure_handlers: dict[str, JobFailureHandler] = {}
        self._futures: dict[str, Future[None]] = {}
        self._settings: Settings | None = None
        self._llm_provider: Any | None = None

    def _ensure_executor(self) -> ThreadPoolExecutor:
        """Return an active ThreadPoolExecutor, recreating it if previously shut down."""
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers, thread_name_prefix="trustsql-worker"
                )
            return self._executor

    def shutdown(self, wait: bool = False) -> None:
        """Gracefully shut down the worker thread pool."""
        with self._lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=False)

    def configure_settings(self, settings: Settings) -> None:
        """Bind runtime application settings for background worker handlers."""
        self._settings = settings

    def get_active_settings(self) -> Settings:
        """Return bound Settings instance or fallback to environment settings."""
        return self._settings if self._settings is not None else get_settings()

    def configure_llm_provider(self, provider: Any | None) -> None:
        """Bind an optional LLM provider override (used by deterministic tests)."""
        self._llm_provider = provider

    def get_llm_provider(self) -> Any | None:
        """Return configured LLM provider override, or None for default factory."""
        return self._llm_provider

    def register_handler(self, job_type: str, handler: JobHandler) -> None:
        """Register an execution handler for `job_type`."""
        self._handlers[job_type] = handler

    def register_failure_handler(
        self, job_type: str, handler: JobFailureHandler
    ) -> None:
        """Register a terminal failure callback invoked when `job_type` permanently fails."""
        self._failure_handlers[job_type] = handler

    def _notify_permanent_failure(
        self, db: Session, job: BackgroundJob, error_message: str
    ) -> None:
        """Invoke the registered failure handler (if any) without raising."""
        fail_cb = self._failure_handlers.get(job.job_type)
        if fail_cb is None:
            return
        try:
            payload = json.loads(job.payload_json or "{}")
            fail_cb(db, job, payload, error_message)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Failure handler for job %s (%s) raised %s",
                job.id,
                job.job_type,
                type(exc).__name__,
            )

    def enqueue(
        self,
        db: Session,
        *,
        app_db_url: str,
        workspace_id: str,
        job_type: str,
        payload: dict[str, Any],
        idempotency_key: str = "",
        max_attempts: int = 3,
        run_async: bool = True,
    ) -> BackgroundJob:
        """Persist a background job (deduplicating active idempotency keys) and dispatch it."""
        clean_idem = idempotency_key.strip()[:128]
        if clean_idem:
            existing = db.scalar(
                select(BackgroundJob).where(
                    BackgroundJob.workspace_id == workspace_id,
                    BackgroundJob.job_type == job_type,
                    BackgroundJob.idempotency_key == clean_idem,
                    BackgroundJob.status.in_(("queued", "running", "succeeded")),
                )
            )
            if existing is not None:
                return existing

        job = BackgroundJob(
            workspace_id=workspace_id,
            job_type=job_type,
            idempotency_key=clean_idem,
            status="queued",
            payload_json=json.dumps(payload, default=str),
            max_attempts=max(1, min(max_attempts, 5)),
            scheduled_for=datetime.now(UTC),
        )
        db.add(job)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if clean_idem:
                existing = db.scalar(
                    select(BackgroundJob).where(
                        BackgroundJob.workspace_id == workspace_id,
                        BackgroundJob.job_type == job_type,
                        BackgroundJob.idempotency_key == clean_idem,
                        BackgroundJob.status.in_(("queued", "running", "succeeded")),
                    )
                )
                if existing is not None:
                    return existing
            raise
        db.refresh(job)

        if run_async:
            fut = self._ensure_executor().submit(self._run_job_with_retries, app_db_url, job.id)
            self._futures[job.id] = fut
        else:
            self._run_job_with_retries(app_db_url, job.id)
            db.expire(job)
            db.refresh(job)
        return job

    def request_cancel(self, db: Session, *, workspace_id: str, job_id: str) -> BackgroundJob | None:
        """Request cancellation of a queued or running background job."""
        job = db.scalar(
            select(BackgroundJob).where(
                BackgroundJob.id == job_id,
                BackgroundJob.workspace_id == workspace_id,
            )
        )
        if job is None:
            return None
        job.cancel_requested = True
        fut = self._futures.get(job.id)
        if fut is not None and not fut.done():
            fut.cancel()
        if job.status == "queued":
            job.status = "cancelled"
            job.finished_at = datetime.now(UTC)
        db.add(job)
        db.commit()
        db.refresh(job)
        return job

    def cancel_by_idempotency_key(
        self,
        db: Session,
        *,
        workspace_id: str,
        job_type: str,
        idempotency_key: str,
    ) -> BackgroundJob | None:
        """Cancel an active background job matching `(workspace_id, job_type, idempotency_key)`."""
        job = db.scalar(
            select(BackgroundJob).where(
                BackgroundJob.workspace_id == workspace_id,
                BackgroundJob.job_type == job_type,
                BackgroundJob.idempotency_key == idempotency_key,
                BackgroundJob.status.in_(("queued", "running")),
            )
        )
        if job is None:
            return None
        return self.request_cancel(db, workspace_id=workspace_id, job_id=job.id)

    def recover_unfinished_jobs(
        self,
        app_db_url: str,
        *,
        run_async: bool = True,
    ) -> list[str]:
        """Recover queued or abandoned running jobs persisted before a server restart."""
        session_factory = get_session_factory(app_db_url)
        recovered_ids: list[str] = []
        with session_factory() as db:
            unfinished = db.scalars(
                select(BackgroundJob)
                .where(
                    BackgroundJob.status.in_(("queued", "running")),
                    BackgroundJob.cancel_requested.is_(False),
                )
                .order_by(BackgroundJob.created_at.asc())
            ).all()

            for job in unfinished:
                if job.job_type not in self._handlers:
                    continue
                if job.attempts >= job.max_attempts:
                    err_msg = (
                        "Job was interrupted by server restart after reaching max attempts."
                    )
                    fail_res: CursorResult[Any] = db.execute(
                        update(BackgroundJob)
                        .where(
                            BackgroundJob.id == job.id,
                            BackgroundJob.status.in_(("queued", "running")),
                            BackgroundJob.cancel_requested.is_(False),
                            BackgroundJob.attempts >= BackgroundJob.max_attempts,
                        )
                        .values(
                            status="failed",
                            error_message=err_msg,
                            finished_at=datetime.now(UTC),
                        )
                    )  # type: ignore[assignment]
                    if (fail_res.rowcount or 0) == 1:
                        self._notify_permanent_failure(db, job, err_msg)
                    continue

                if job.status == "running":
                    requeue_res: CursorResult[Any] = db.execute(
                        update(BackgroundJob)
                        .where(
                            BackgroundJob.id == job.id,
                            BackgroundJob.status == "running",
                            BackgroundJob.cancel_requested.is_(False),
                            BackgroundJob.attempts < BackgroundJob.max_attempts,
                        )
                        .values(status="queued")
                    )  # type: ignore[assignment]
                    if (requeue_res.rowcount or 0) == 1:
                        recovered_ids.append(job.id)
                else:
                    recovered_ids.append(job.id)
            db.commit()

        for job_id in recovered_ids:
            if run_async:
                fut = self._ensure_executor().submit(
                    self._run_job_with_retries, app_db_url, job_id
                )
                self._futures[job_id] = fut
            else:
                self._run_job_with_retries(app_db_url, job_id)

        if recovered_ids:
            logger.info("Recovered %d unfinished background job(s) on startup.", len(recovered_ids))
        return recovered_ids

    def get_worker_metrics(self, db: Session) -> dict[str, int]:
        """Return counts of background jobs by status plus active worker capacity."""
        rows = db.execute(
            select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(
                BackgroundJob.status
            )
        ).all()
        counts: dict[str, int] = {str(st): int(cnt) for st, cnt in rows}
        active_futures = sum(1 for f in list(self._futures.values()) if not f.done())
        return {
            "max_workers": self._max_workers,
            "active_workers": active_futures,
            "queued": int(counts.get("queued", 0)),
            "running": int(counts.get("running", 0)),
            "succeeded": int(counts.get("succeeded", 0)),
            "failed": int(counts.get("failed", 0)),
            "cancelled": int(counts.get("cancelled", 0)),
        }

    def _run_job_with_retries(self, app_db_url: str, job_id: str) -> None:
        """Execute a persisted job in its own DB session with retry & cancellation checks."""
        session_factory = get_session_factory(app_db_url)
        try:
            with session_factory() as db:
                job = db.get(BackgroundJob, job_id)
                if job is None:
                    return
                if job.cancel_requested or job.status == "cancelled":
                    job.status = "cancelled"
                    job.finished_at = datetime.now(UTC)
                    db.add(job)
                    db.commit()
                    return

                handler = self._handlers.get(job.job_type)
                if handler is None:
                    job.status = "failed"
                    job.error_message = f"No handler registered for job_type '{job.job_type}'."
                    job.finished_at = datetime.now(UTC)
                    db.add(job)
                    db.commit()
                    return

                payload = json.loads(job.payload_json or "{}")
                while True:
                    now = datetime.now(UTC)
                    claim_res: CursorResult[Any] = db.execute(
                        update(BackgroundJob)
                        .where(
                            BackgroundJob.id == job_id,
                            BackgroundJob.status == "queued",
                            BackgroundJob.cancel_requested.is_(False),
                            BackgroundJob.attempts < BackgroundJob.max_attempts,
                        )
                        .values(
                            status="running",
                            attempts=BackgroundJob.attempts + 1,
                            started_at=func.coalesce(BackgroundJob.started_at, now),
                        )
                    )  # type: ignore[assignment]
                    db.commit()
                    if (claim_res.rowcount or 0) != 1:
                        # Another worker already claimed it, or it was cancelled/completed.
                        current = db.get(BackgroundJob, job_id)
                        if (
                            current is not None
                            and current.cancel_requested
                            and current.status == "queued"
                        ):
                            current.status = "cancelled"
                            current.finished_at = datetime.now(UTC)
                            db.add(current)
                            db.commit()
                        return

                    job = db.get(BackgroundJob, job_id)
                    if job is None:
                        return

                    try:
                        result_obj = handler(db, job, payload)
                        job.status = "succeeded"
                        job.result_json = json.dumps(result_obj, default=str)
                        job.error_message = ""
                        job.finished_at = datetime.now(UTC)
                        db.add(job)
                        db.commit()
                        return
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "Background job %s attempt %d/%d failed: %s",
                            job.id,
                            job.attempts,
                            job.max_attempts,
                            type(exc).__name__,
                        )
                        db.rollback()
                        job = db.get(BackgroundJob, job_id)
                        if job is None:
                            return
                        job.error_message = f"{type(exc).__name__}: {exc}"[:500]
                        if job.cancel_requested:
                            job.status = "cancelled"
                            job.finished_at = datetime.now(UTC)
                            db.add(job)
                            db.commit()
                            return
                        if job.attempts >= job.max_attempts:
                            job.status = "failed"
                            job.finished_at = datetime.now(UTC)
                            db.add(job)
                            self._notify_permanent_failure(db, job, job.error_message)
                            db.commit()
                            return
                        job.status = "queued"
                        db.add(job)
                        db.commit()
                        time.sleep(min(0.2 * job.attempts, 1.0))
        finally:
            self._futures.pop(job_id, None)


job_manager = JobManager(max_workers=4)
