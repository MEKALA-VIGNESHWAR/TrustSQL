"""FastAPI application entry point for TrustSQL."""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.ask import router as ask_router
from app.api.auth import router as auth_router
from app.api.dashboards import router as dashboards_router
from app.api.deps import limiter
from app.api.eval import router as eval_router
from app.api.feedback import router as feedback_router
from app.api.health import router as health_router
from app.api.reports import router as reports_router
from app.api.schema import router as schema_router
from app.api.semantic import router as semantic_router
from app.api.sources import router as sources_router
from app.api.uploads import router as uploads_router
from app.api.workspaces import router as workspaces_router
from app.config import Settings, get_settings
from app.core.embeddings import preload_embedder_async
from app.core.errors import AppError
from app.core.jobs import job_manager
from app.core.logging import configure_logging, request_id_ctx
from app.core.observability import (
    ensure_tracing_configured,
    metrics_registry,
    trace_span,
)
from app.db.session import check_migrations_current, get_engine, get_session_factory
from app.schemas.health import ErrorResponse

logger = logging.getLogger("trustsql.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    ensure_tracing_configured(cfg.app_name)
    job_manager.configure_settings(cfg)

    is_prod = cfg.app_env == "production"

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Verify migrations (when enforced) and preload embeddings off the event loop."""
        if (cfg.enforce_migrations or is_prod) and not check_migrations_current(cfg.app_db_url):
            raise RuntimeError(
                "Pending Alembic migrations detected; run 'alembic upgrade head' before startup."
            )
        if cfg.retrieval_preload_embeddings:
            await preload_embedder_async(cfg.embedding_model)
        try:
            job_manager.recover_unfinished_jobs(cfg.app_db_url, run_async=True)
        except Exception:  # noqa: BLE001
            logger.debug("Skipping startup job recovery (tables not initialized yet).")
        try:
            yield
        finally:
            job_manager.shutdown(wait=False)

    application = FastAPI(
        title="TrustSQL API",
        version=cfg.app_version,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: cfg

    application.state.limiter = limiter

    if is_prod:
        application.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=cfg.get_trusted_hosts_list(),
        )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.get_cors_origins_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def security_and_size_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Enforce max request size and attach standard security headers."""
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > cfg.max_request_bytes:
            return JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={
                    "code": "REQUEST_TOO_LARGE",
                    "message": "Request body exceeds maximum allowed size.",
                    "request_id": "",
                },
            )
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        return response

    @application.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Bind a request_id per request, log completion, and attach X-Request-ID."""
        incoming_id = request.headers.get("X-Request-ID", "").strip()
        req_id = incoming_id[:64] if incoming_id else uuid4().hex[:16]
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()
        try:
            with trace_span(
                "http.request",
                {"http.method": request.method, "http.target": request.url.path, "request.id": req_id},
            ):
                response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            metrics_registry.observe_http_request(
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=duration_ms,
            )
            logger.info(
                "Request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        finally:
            request_id_ctx.reset(token)

    def _get_req_id(request: Request) -> str:
        """Resolve request_id from contextvar or request.state."""
        return request_id_ctx.get("") or str(getattr(request.state, "request_id", ""))

    @application.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        """Handle domain AppError with structured JSON and request_id."""
        req_id = _get_req_id(request)
        metrics_registry.record_error(exc.code)
        logger.warning(
            "Application error: %s",
            exc.message,
            extra={"code": exc.code, "status_code": exc.status_code},
        )
        payload = ErrorResponse(
            code=exc.code,
            message=exc.message,
            request_id=req_id,
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        """Normalize HTTPException into ErrorResponse."""
        req_id = _get_req_id(request)
        payload = ErrorResponse(
            code=f"HTTP_{exc.status_code}",
            message=str(exc.detail),
            request_id=req_id,
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Normalize request validation errors without exposing internal details."""
        del exc
        req_id = _get_req_id(request)
        payload = ErrorResponse(
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            request_id=req_id,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=payload.model_dump(),
        )

    @application.exception_handler(RateLimitExceeded)
    async def rate_limit_handler(
        request: Request, exc: RateLimitExceeded
    ) -> JSONResponse:
        """Return structured 429 ErrorResponse when rate limit is exceeded."""
        del exc
        req_id = _get_req_id(request)
        payload = ErrorResponse(
            code="RATE_LIMITED",
            message="Too many requests. Please try again later.",
            request_id=req_id,
        )
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content=payload.model_dump(),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        """Log unexpected errors and return a safe structured 500 response."""
        req_id = _get_req_id(request)
        token = request_id_ctx.set(req_id)
        try:
            logger.exception(
                "Unhandled exception on %s %s: %s",
                request.method,
                request.url.path,
                exc,
            )
        finally:
            request_id_ctx.reset(token)
        payload = ErrorResponse(
            code="INTERNAL_ERROR",
            message="An unexpected internal error occurred.",
            request_id=req_id,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=payload.model_dump(),
        )

    application.include_router(health_router, prefix="/api")
    application.include_router(ask_router, prefix="/api")
    application.include_router(feedback_router, prefix="/api")
    application.include_router(eval_router, prefix="/api")

    if cfg.metrics_enabled:

        @application.get("/api/metrics", include_in_schema=False)
        def prometheus_metrics() -> PlainTextResponse:
            """Expose Prometheus metrics (HTTP, Ask stages, DB pool, and worker jobs)."""
            pool_stats: dict[str, int] = {}
            try:
                pool: object = get_engine(cfg.app_db_url).pool
                for attr, key in (
                    ("size", "pool_size"),
                    ("checkedin", "checked_in"),
                    ("checkedout", "checked_out"),
                    ("overflow", "overflow"),
                ):
                    fn = getattr(pool, attr, None)
                    if callable(fn):
                        pool_stats[key] = int(fn())
            except Exception:  # noqa: BLE001
                pool_stats = {}

            worker_stats: dict[str, int] | None = None
            try:
                factory = get_session_factory(cfg.app_db_url)
                with factory() as db:
                    worker_stats = job_manager.get_worker_metrics(db)
            except Exception:  # noqa: BLE001
                worker_stats = None

            body = metrics_registry.render_prometheus(
                db_pool_stats=pool_stats or None,
                worker_stats=worker_stats,
            )
            return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
    application.include_router(auth_router, prefix="/api")
    application.include_router(workspaces_router, prefix="/api")
    application.include_router(sources_router, prefix="/api")
    application.include_router(schema_router, prefix="/api")
    application.include_router(semantic_router, prefix="/api")
    application.include_router(uploads_router, prefix="/api")
    application.include_router(dashboards_router, prefix="/api")
    application.include_router(reports_router, prefix="/api")
    return application


app = create_app()
