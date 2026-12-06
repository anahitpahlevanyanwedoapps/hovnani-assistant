"""FastAPI app: only wiring. Every router is mounted under /api."""

from fastapi import APIRouter, FastAPI

from app import health
from app.auth import router as auth
from app.chat import router as chat
from app.ingestion.api import router as ingestion
from app.ingestion.pipeline.worker import worker_lifespan
from app.memory import router as memory
from app.review import router as review

# lifespan: the ingestion worker runs in the background when INGEST_WORKER_ENABLED=true (off by default)
app = FastAPI(
    title="Hovnani Assistant API",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=worker_lifespan,
)

api = APIRouter(prefix="/api")
api.include_router(health.router)  # GET  /api/health
api.include_router(auth.router)  # POST /api/auth/{register,login,logout}, GET /api/users/me
# GET/DELETE /api/conversations[/{id}], GET /api/conversations/{id}/messages, POST /api/chat/messages
api.include_router(chat.router)
# GET/DELETE /api/users/me/memory (the remembered child's age)
api.include_router(memory.router)
# POST /api/messages/{id}/feedback; superusers: GET /api/admin/review, POST /api/admin/review/{id}
api.include_router(review.router)
# POST /api/ingest/documents/{text,file}, GET /api/ingest/documents/{app}/{source_id}[/chunks] (no auth)
api.include_router(ingestion.router)

app.include_router(api)
