import logging
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Dict, Any

import httpx
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse

from src import __version__
from src.config import get_settings
from src.database import check_database_readiness
from src.logging_utils import configure_logging
from src.api.errors import normalize_request_id, register_error_handlers, resolve_request_id
from src.api.ingestions import router as ingestion_router
from src.api.documents import router as documents_router
from src.api.queries import router as query_router
from src.api.reindex import router as reindex_router
from src.api.reviews import router as review_router

settings = get_settings()

configure_logging(level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)

logger = logging.getLogger("opsbrain.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    logger.info(
        f"Starting OpsBrain API v{__version__} [Environment: {settings.ENVIRONMENT}]"
    )
    yield
    logger.info("Shutting down OpsBrain API")


app = FastAPI(
    title="OpsBrain API",
    description="Enterprise Second Brain for IT Operations Context & Incident Investigation",
    version=__version__,
    lifespan=lifespan,
)


class _RequestSizeLimitMiddleware:
    """ASGI middleware enforcing API_MAX_REQUEST_BYTES on Content-Length and streams."""

    def __init__(self, app_asgi, *, max_bytes: int) -> None:
        self.app = app_asgi
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw_request_id = headers.get(b"x-request-id", b"").decode("latin-1").strip()
        request_id = normalize_request_id(raw_request_id)
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_bytes:
                    await self._send_413(scope, receive, send, request_id)
                    return
            except ValueError:
                pass

        method = scope.get("method", "GET").upper()
        if method in {"POST", "PUT", "PATCH"}:
            buffered: list[dict] = []
            total_bytes = 0
            while True:
                message = await receive()
                if message.get("type") != "http.request":
                    buffered.append(message)
                    break
                total_bytes += len(message.get("body", b""))
                if total_bytes > self.max_bytes:
                    await self._send_413(scope, receive, send, request_id)
                    return
                buffered.append(message)
                if not message.get("more_body", False):
                    break

            idx = 0

            async def replay_receive():
                nonlocal idx
                if idx < len(buffered):
                    msg = buffered[idx]
                    idx += 1
                    return msg
                return await receive()

            await self.app(scope, replay_receive, send)
            return

        await self.app(scope, receive, send)

    async def _send_413(self, scope, receive, send, request_id: str) -> None:
        resp = JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content={
                "error": {
                    "code": "request_too_large",
                    "message": "Request body exceeds maximum allowed size.",
                    "retryable": False,
                },
                "request_id": request_id,
            },
            headers={"X-Request-Id": request_id},
        )
        await resp(scope, receive, send)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    """Emit sanitized structured access logs for every HTTP request."""
    request_id = resolve_request_id(request)
    started = perf_counter()
    response = await call_next(request)
    duration_ms = round((perf_counter() - started) * 1000.0, 2)
    logger.info(
        "%s %s -> %s (%.2f ms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
        extra={
            "request_id": request_id,
            "event": "http.request",
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


register_error_handlers(app)
# Register after error handlers so size limit wraps the outermost ASGI layer.
app.add_middleware(_RequestSizeLimitMiddleware, max_bytes=settings.API_MAX_REQUEST_BYTES)
app.include_router(ingestion_router)
app.include_router(documents_router)
app.include_router(query_router)
app.include_router(reindex_router)
app.include_router(review_router)


@app.get("/", tags=["General"])
async def root() -> Dict[str, str]:
    """Root endpoint returning basic service info."""
    return {
        "name": "OpsBrain API",
        "version": __version__,
        "status": "running",
        "docs_url": "/docs",
    }


@app.get("/health", tags=["Health"])
async def health_check(response: Response) -> Dict[str, Any]:
    """Comprehensive health and readiness check for OpsBrain API, PostgreSQL and pgvector."""
    db_readiness = await check_database_readiness()

    is_healthy = db_readiness["connected"] and db_readiness["pgvector_ready"]

    if not is_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "healthy" if is_healthy else "unhealthy",
        "app": "OpsBrain API",
        "version": __version__,
        "environment": settings.ENVIRONMENT,
        "components": {
          "database": {
            "connected": db_readiness["connected"],
            "pgvector_ready": db_readiness["pgvector_ready"],
            "error": db_readiness["error"],
          }
        },
    }


@app.get("/health/liveness", tags=["Health"])
async def liveness() -> Dict[str, str]:
    """Liveness probe: verifies that the application process is running."""
    return {"status": "alive"}


async def check_ollama_readiness() -> Dict[str, Any]:
    """Check whether local Ollama responds on /api/tags within timeout."""
    base_url = settings.OLLAMA_BASE_URL.rstrip("/")
    try:
        async with httpx.AsyncClient(
            base_url=base_url,
            timeout=settings.OLLAMA_READINESS_TIMEOUT_SECONDS,
            trust_env=False,
        ) as client:
            resp = await client.get("/api/tags")
        if resp.status_code == 200:
            return {"reachable": True, "error": None}
        return {"reachable": False, "error": f"http_{resp.status_code}"}
    except httpx.RequestError:
        return {"reachable": False, "error": "ollama_unreachable"}


@app.get("/health/readiness", tags=["Health"])
async def readiness(response: Response) -> Dict[str, Any]:
    """Full readiness probe checking PostgreSQL/pgvector and local Ollama."""
    db_readiness = await check_database_readiness()
    ollama_readiness = await check_ollama_readiness()
    is_ready = (
        db_readiness["connected"]
        and db_readiness["pgvector_ready"]
        and ollama_readiness["reachable"]
    )
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if is_ready else "not_ready",
        "app": "OpsBrain API",
        "version": __version__,
        "environment": settings.ENVIRONMENT,
        "components": {
            "database": db_readiness,
            "ollama": ollama_readiness,
        },
    }
