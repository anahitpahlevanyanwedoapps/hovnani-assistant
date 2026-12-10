"""FastAPI app: only wiring. Every router is mounted under /api."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app import health
from app.auth import router as auth
from app.auth.bootstrap import ensure_admin_safely
from app.chat import router as chat
from app.core.settings import get_settings
from app.ingestion.api import router as ingestion
from app.ingestion.pipeline.worker import worker_lifespan
from app.memory import router as memory
from app.observability import router as observability
from app.observability.logs import setup_logging
from app.observability.middleware import RequestIdMiddleware
from app.review import router as review

# text or JSON log lines with the request id on each (LOG_FORMAT, LOG_LEVEL)
setup_logging(get_settings().log_format, get_settings().log_level)


@asynccontextmanager
async def lifespan(app_: FastAPI) -> AsyncIterator[None]:
    """Startup: the first admin from ADMIN_EMAIL / ADMIN_PASSWORD (if set), then the ingestion worker, which
    runs in the background when INGEST_WORKER_ENABLED=true (off by default)."""
    from app.core.db import session_maker

    await ensure_admin_safely(session_maker)
    async with worker_lifespan(app_):
        yield


app = FastAPI(
    title="Hovnani Assistant API",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
# every request gets an id (X-Request-ID response header; in logs and traces)
app.add_middleware(RequestIdMiddleware)

api = APIRouter(prefix="/api")
api.include_router(health.router)  # GET  /api/health
api.include_router(auth.router)  # POST /api/auth/{register,login,logout}, GET /api/users/me
# GET/DELETE /api/conversations[/{id}], GET /api/conversations/{id}/messages, POST /api/chat/messages
api.include_router(chat.router)
# GET/DELETE /api/users/me/memory (the remembered child's age)
api.include_router(memory.router)
# POST /api/messages/{id}/feedback; superusers: GET /api/admin/review, POST /api/admin/review/{id}
api.include_router(review.router)
# superusers: GET /api/admin/traces[/{id}] (what the AI graph did per chat request)
api.include_router(observability.router)
# POST /api/ingest/documents/{text,file}, GET /api/ingest/documents/{app}/{source_id}[/chunks] (no auth)
api.include_router(ingestion.router)

app.include_router(api)
