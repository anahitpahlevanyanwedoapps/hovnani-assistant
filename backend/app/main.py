"""FastAPI app: only wiring. Every router is mounted under /api."""

from fastapi import APIRouter, FastAPI

from app import health
from app.auth import router as auth

app = FastAPI(
    title="Hovnani Assistant API", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json"
)

api = APIRouter(prefix="/api")
api.include_router(health.router)  # GET  /api/health
api.include_router(auth.router)  # POST /api/auth/{register,login,logout}, GET /api/users/me

app.include_router(api)
