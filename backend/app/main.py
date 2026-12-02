"""FastAPI application factory."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Request
from starlette.exceptions import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.routes import documents, invoices, misc
from app.config import get_settings
from app.db import create_all, get_engine
from app.logging_setup import configure_logging
from app.security import RateLimiter, SecurityMiddleware, require_api_key

log = logging.getLogger(__name__)

ERROR_CODES = {400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 409: "CONFLICT",
               413: "PAYLOAD_TOO_LARGE", 422: "VALIDATION_ERROR", 429: "RATE_LIMITED", 503: "UNAVAILABLE"}


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)
    if settings.auto_create_tables:
        create_all()

    app = FastAPI(
        title="DocIntel — AI Document Intelligence API",
        version="1.0.0",
        description="Upload invoices/receipts (PDF, images, Excel, CSV), extract structured data with OCR + LLM, "
                    "validate, review, cross-verify and search. Authenticate with the `X-API-Key` header.",
    )
    app.add_middleware(SecurityMiddleware, limiter=RateLimiter(settings.rate_limit_per_minute, settings.redis_url))
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["X-API-Key", "Content-Type", "X-Request-ID"],
    )

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return JSONResponse({"error": {"code": ERROR_CODES.get(exc.status_code, "ERROR"), "message": exc.detail}},
                            status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return JSONResponse({"error": {"code": "VALIDATION_ERROR", "message": "Invalid request", "details": errors}},
                            status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse({"error": {"code": "INTERNAL_ERROR", "message": "Internal server error"}}, status_code=500)

    deps = [Depends(require_api_key)]
    app.include_router(documents.router, prefix="/api/v1", dependencies=deps)
    app.include_router(invoices.router, prefix="/api/v1", dependencies=deps)
    app.include_router(misc.router, prefix="/api/v1", dependencies=deps)

    @app.get("/health", tags=["ops"], summary="Liveness probe")
    def health():
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"], summary="Readiness probe (database + broker)")
    def ready():
        checks = {}
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # pragma: no cover
            checks["database"] = f"error: {type(exc).__name__}"
        if settings.queue_mode == "celery":
            try:
                import redis

                redis.Redis.from_url(settings.redis_url, socket_timeout=1).ping()
                checks["broker"] = "ok"
            except Exception as exc:  # pragma: no cover
                checks["broker"] = f"error: {type(exc).__name__}"
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse({"status": "ready" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)

    return app


app = create_app()
