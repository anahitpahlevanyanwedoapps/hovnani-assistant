# Backend — FastAPI + SQLite

Python 3.12, managed with [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync                                   # creates .venv (downloads Python 3.12 if needed)
copy .env.example .env                    # Windows (macOS/Linux: cp) — then set SECRET_KEY
uv run alembic upgrade head               # creates ./data/assistant.db
uv run uvicorn app.main:app --reload      # http://localhost:8000/api/health
```

| Command | What |
|---|---|
| `uv run pytest` | tests (in-memory SQLite) |
| `uv run ruff check . && uv run ruff format --check .` | lint + format check |
| `uv run alembic revision --autogenerate -m "..."` | new migration after changing `app/models.py` |

Layout: `app/main.py` (FastAPI app, routers under `/api`), `app/settings.py` (env config),
`app/db.py` (async engine, `PRAGMA foreign_keys=ON`), `app/models.py` (SQLAlchemy models),
`alembic/` (async migrations, `render_as_batch=True` for SQLite).
