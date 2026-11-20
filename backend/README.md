# Backend (next step)

FastAPI (Python 3.12) + SQLAlchemy 2 + Alembic + PostgreSQL/pgvector.

Implement `../docs/api-contract.md`:
1. Models: `users`, `auth_identities`, `refresh_tokens`, `email_codes`, `conversations`, `messages`
   (later: `collections`, `sources`, `chunks` for the knowledge base)
2. `/auth/*` endpoints + `get_current_user` / `require_role` dependencies
3. `/conversations`, `/chat/messages` with a stubbed answer until the AI flow (retrieval + model) is confirmed
4. pytest: register → verify → login → refresh rotation → reuse detection → logout

Packages: `fastapi uvicorn[standard] sqlalchemy alembic psycopg[binary] pydantic-settings pwdlib[argon2] pyjwt google-auth httpx slowapi pytest`
