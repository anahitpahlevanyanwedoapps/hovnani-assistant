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
| `uv run alembic revision --autogenerate -m "..."` | new migration after changing `app/models/` |

## Layout

```
app/
├── main.py            # creates the FastAPI app, mounts every router under /api
├── health.py          # GET /api/health
├── core/
│   ├── settings.py    # env config (SECRET_KEY, COOKIE_SECURE, DATABASE_URL)
│   └── db.py          # async engine (PRAGMA foreign_keys=ON), get_async_session
├── models/
│   ├── __init__.py    # imports every model (Alembic reads Base.metadata)
│   ├── base.py        # declarative Base
│   └── user.py        # User, AccessToken (session rows)
└── auth/
    ├── schemas.py     # UserCreate (register body), UserRead (/users/me)
    ├── manager.py     # UserManager: password rule, user DB access
    ├── backend.py     # "session" cookie + DB session strategy, current_active_user
    └── router.py      # /auth/register, /auth/login, /auth/logout, /users/me
alembic/               # async migrations (render_as_batch=True for SQLite)
tests/                 # pytest, in-memory SQLite
```
