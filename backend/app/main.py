"""FastAPI app: only wiring. Every router is mounted under /api."""

from fastapi import APIRouter, FastAPI

from app import health
from app.auth import router as auth
from app.chat import router as chat
from app.review import router as review

app = FastAPI(
    title="Hovnani Assistant API", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json"
)

api = APIRouter(prefix="/api")
api.include_router(health.router)  # GET  /api/health
api.include_router(auth.router)  # POST /api/auth/{register,login,logout}, GET /api/users/me
# GET/DELETE /api/conversations[/{id}], GET /api/conversations/{id}/messages, POST /api/chat/messages
api.include_router(chat.router)
# POST /api/messages/{id}/feedback; superusers: GET /api/admin/review, POST /api/admin/review/{id}
api.include_router(review.router)

app.include_router(api)
