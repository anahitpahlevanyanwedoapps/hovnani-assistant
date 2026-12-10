# Hovnani Assistant

A chat assistant web app that answers only from curated sources. Monorepo:

- `frontend/`: React 19 + TS + Vite 8 + Material UI 9, react-i18next (**hy default**, en), axios,
  TanStack Query, react-hook-form + zod, react-router 8.
- `backend/`: FastAPI on Python 3.12 (managed by **uv**), SQLAlchemy 2 async + aiosqlite, Alembic,
  FastAPI Users for auth. SQLite file at `backend/data/assistant.db` (in Docker: `./data`).
- `docs/api-contract.md`: the HTTP contract between the two. Keep it in sync with any API change.

## Commands

Backend (run in `backend/`):
- `uv sync`: install everything. uv downloads Python 3.12 itself, because the system Python is 3.8, so don't use it.
- `uv run pytest`: tests (in-memory SQLite, see `tests/conftest.py`)
- `uv run ruff check . && uv run ruff format --check .`: lint and format check
- `uv run alembic upgrade head` / `uv run alembic revision --autogenerate -m "..."`
- `uv run uvicorn app.main:app --reload`: http://localhost:8000/api/health

Frontend (run in `frontend/`):
- `npm run dev`: http://localhost:5173. It proxies `/api` to `DEV_API_PROXY_TARGET` (default `http://127.0.0.1:8000`).
  On this dev machine port 8000 is taken by a Wacom service, so `frontend/.env.local` points it at `:8001` and the
  backend runs with `--port 8001`.
- `npm run lint`, `npm run typecheck`, `npm run build`. There is no frontend test runner yet.
- Auth and chat call the real backend. `VITE_USE_MOCK_CHAT=true` (default off) swaps chat for the old in-browser mock
  in `src/api/mock/mockChatApi.ts` for UI-only work. It's loaded via dynamic import, so it's dropped when off.

Before saying a change is done, run the relevant lint, typecheck and tests, and report the results honestly.

## Backend conventions
- Layout: `app/main.py` (wiring only), `app/core/` (settings, db), `app/models/` (one file per area, all
  re-exported from `app/models/__init__.py`), and one package per feature, keeping everything for it together:
  `app/auth/` (`schemas`, `manager`, `backend`, `router`), `app/chat/` (HTTP + `ai/`: the LangGraph graph, nodes,
  prompts and `ai/knowledge/` Knowledge Base search), `app/review/`, `app/ingestion/` (`api/` receives documents,
  `pipeline/` turns them into Knowledge Base chunks), `app/observability/` (request id, logs, graph traces via a
  LangChain callback, admin `/api/admin/traces`; no user text in traces, see `docs/observability.md`). `app/knowledge/` holds what several features share: the
  collections (`collections.yaml`). New features follow the same shape. Small endpoints like `app/health.py` are
  single modules.
- All routers are mounted under the `/api` prefix in `app/main.py`.
- Config only via `app/core/settings.py` (pydantic-settings, reads `backend/.env`). `SECRET_KEY` is required
  (at least 32 chars). Never hard-code secrets, and never commit `.env` or `data/`. Document new settings in `backend/.env.example`.
- DB access through the `get_async_session` dependency (`app/core/db.py`). App connections set `PRAGMA foreign_keys=ON`.
  An endpoint that waits on something slow (the LLM) must not hold a session: use `get_session_maker` and open
  short sessions before and after (see `app/chat/router.py`). SQLite allows only one writer at a time.
- Chat: `app/chat/` (router, schemas, `store.py` for DB access) + `models/chat.py` (`conversation`, `message`).
  Every query is filtered by the signed-in user, and someone else's conversation answers 404. The AI graph
  (`app/chat/ai/`) never touches the DB: the router passes it the last 10 messages as history.
- Ingestion: `app/ingestion/` (may become its own service, so it imports nothing from `app/chat/`). Its tables
  (`documents`, `document_chunks`) live in `app/ingestion/models.py`, registered in `app/models/__init__.py`.
  `api/`: content apps POST documents (no auth yet); the file + a row with status `received`. `pipeline/`: the
  worker moves documents received → chunked → ingesting → ready (extract → choose chunker by (source, file type)
  → split → enrich → upload → ingest). Never log document text. See `docs/ingestion.md`.
- Models subclass `Base` (`app/models/base.py`), and new model modules must be imported in `app/models/__init__.py`, or
  Alembic won't see them. Every schema change gets an Alembic migration (`render_as_batch=True`
  for SQLite). Migrations intentionally run **without** foreign keys on, because batch table rebuilds could cascade-delete.
- Use the FastAPI Users library for auth (hashing, register/login/logout/current user). Don't hand-roll it.
  Session = `CookieTransport` (cookie `session`, httponly, SameSite=strict) + `DatabaseStrategy`.
  Users must never be able to set `is_superuser` / `is_verified` / `is_active`.
- Tests use `httpx.AsyncClient` + `ASGITransport` with the `client` / `session_maker` fixtures.
- Ruff: line length 110; rules are set in `pyproject.toml`.

## Frontend conventions
- Import via the `@/` alias (maps to `src/`). Prettier: single quotes, width 120, trailing commas.
- All API calls go through `src/api` (the `Api` interface in `client.ts`, implemented by `realApi.ts` and the mock).
  Components never call axios directly.
- Every user-visible string goes in **both** `src/i18n/locales/hy.json` and `en.json`. Armenian is the default.
- Keep the existing MUI theme (`src/theme/theme.ts`) and look. Don't restyle unless asked.
- Zod schemas in `src/auth/schemas.ts` use i18n keys as messages. API errors map to text in `src/auth/errorMessage.ts`.
- Clear the TanStack Query cache on logout so one user's data never leaks to the next.

## Current direction (Nov 2026)
Moving to the **simplest email + password auth**: register, login, logout and `GET /api/users/me`, using a cookie
session stored in SQLite, deployed as two Docker containers (nginx frontend on :8080 proxying `/api/` to the backend).
Out of scope for now: email verification, forgot/reset password, Google sign-in, reCAPTCHA, rate limits, refresh tokens.
Those older features (JWT + refresh rotation, captcha, Google) are gone, so don't build on them.
Chat is real: conversations and messages are stored in SQLite. Answers come from the LangGraph graph (`app/chat/ai`):
guardrails → route (collection) → retrieve from the **Amazon Bedrock Knowledge Base** (read-only, always filtered by
`collection`; the writer contract is `docs/knowledge-contract.md`) → answer with `[n]` citations → output_check.
The chat side never writes knowledge. Only the ingestion pipeline (`app/ingestion/pipeline/kb_writer.py`) writes:
chunk files + `.metadata.json` to S3 and `IngestKnowledgeBaseDocuments`, and only with `KB_WRITER_PROVIDER=bedrock`
(default `none`: documents stop at `chunked`). Every AWS part has a fake provider. Answers are returned as one JSON response for now; SSE streaming is the next chat step.

## Rules for the upcoming chat-backend task (streaming answers, LangGraph + AWS Bedrock)
Not part of the auth task. Apply them when the chat backend is built:
- The request body also carries `language` (`'hy'|'en'`, from frontend i18n), which goes to `ChatState.language`.
- History for the graph = the last 10 saved messages **before** the new user message (don't send the question twice).
- Token filter: forward only chunks whose `metadata["langgraph_node"]` is in `app.chat.ai.graph.STREAMING_NODES` (answer, converse, clarify).
- SQLite + streaming: never hold one DB session for the whole stream. Use a short session to save the user message,
  close it, stream the graph, then use a new short session to save the answer.
- Client disconnect mid-stream: cancel the graph run, don't save a half answer, and log it. Cap one answer at 60 s and
  send an error event if it runs over.
- SSE headers: `Cache-Control: no-cache`, `X-Accel-Buffering: no` (so nginx never buffers). Send an SSE ping every 15 s.
- `BEDROCK_MODEL_ID` comes from settings as-is (it may be a cross-region inference profile like `eu.…`/`us.…`), so never
  hard-code it. If Bedrock returns AccessDenied, send an error event with code `llm_unavailable` and log a clear message.
- The compiled graph must not need the DB or the HTTP request, so `langgraph dev` can load `backend/app/chat/ai/graph.py`.
- Frontend: disable the input while streaming. On an error event, show the existing retry alert and put the user's
  text back in the input.

## Docker and AWS deployment
- **Any Docker, deploy or server task follows the `deploy-aws` skill** (`.claude/skills/deploy-aws/SKILL.md`); the
  full guide is `docs/deploy-aws.md`. Local: `docker compose up -d --build` (http://localhost:8080).
- Production is deployed only by GitHub Actions: CI (`.github/workflows/ci.yml`) on `main`/PRs; a tag `vX.Y.Z` runs
  `.github/workflows/deploy.yml` (checks -> ECR -> SSM -> `deploy/deploy.sh` on the EC2 instance `vars.EC2_INSTANCE_ID`).
  The instance is a **t2.micro only** and, like the other AWS resources, created once by hand (`docs/deploy-aws.md`).
  Rollback = run Deploy with an older tag. Settings are the GitHub environment secret `BACKEND_ENV` (template `backend/.env.production.example`),
  sent encrypted for the instance; a new
  setting goes there too. Plain HTTP on :80 for now (test accounts only, `COOKIE_SECURE=false`).
- No AWS keys anywhere: GitHub uses OIDC, the instance its role. `docker-compose.local-aws.yml` is local only.
- Never push tags, run the Deploy workflow, run commands on the server or change AWS resources without explicit
  approval; give the user the commands.

## Working style
- For multi-step tasks, work one step at a time: after each step run the checks, list what to verify manually, and
  wait for confirmation before continuing.
- Windows dev machine: shell commands may run in PowerShell 5.1 or Git Bash, so use the right syntax for each.
- If Vite reports an unresolved `@/...` import while `npm run typecheck` passes, restart the dev server and delete
  `node_modules/.vite`. It's a stale cache, not a code problem.

## AI prompts and evaluation
- Prompt files live in `backend/app/chat/ai/prompts/` and are versioned by their first line (`<!-- version: vN -->`).
  **Any prompt change follows the `prompt-change` skill** (`.claude/skills/prompt-change/SKILL.md`): one change per
  version, run the evaluation before/after, log the effect in `docs/prompt-changes.md`, revert if a safety case gets
  worse. Never edit a prompt without bumping its version.
- Evaluation: `cd backend && uv run python eval/run_eval.py --delay 5 --retries 3 --backoff 10` (real Bedrock per
  `backend/.env`; cases in `backend/eval/cases.yaml`; results in `backend/eval/results/`). See `docs/validation.md`.
- Code changes to the AI flow (nodes, graph, retrieval) also get an eval run and a short "code change" entry in
  `docs/prompt-changes.md`, so the numbers stay traceable.
