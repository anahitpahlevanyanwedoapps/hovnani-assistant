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
│   ├── user.py        # User, AccessToken (session rows)
│   └── chat.py        # Conversation, Message
├── chat/
│   ├── schemas.py     # request/response models (camelCase JSON)
│   ├── store.py       # DB reads/writes (always filtered by user)
│   └── router.py      # /conversations, /conversations/{id}/messages, /chat/messages
├── auth/
│   ├── schemas.py     # UserCreate (register body), UserRead (/users/me)
│   ├── manager.py     # UserManager: password rule, user DB access
│   ├── backend.py     # "session" cookie + DB session strategy, current_active_user
│   └── router.py      # /auth/register, /auth/login, /auth/logout, /users/me
└── ai/                # LangGraph pipeline (standalone: no DB, no HTTP request)
    ├── state.py       # ChatState
    ├── nodes/         # one module per node: guardrails, route, retrieve, answer, output_check, refuse
    ├── graph.py       # build_graph(), module-level `graph`
    ├── llm.py         # get_llm(): fake or Bedrock
    ├── run.py         # terminal runner
    └── prompts/system_hy.md
alembic/               # async migrations (render_as_batch=True for SQLite)
tests/                 # pytest, in-memory SQLite, fake LLM
langgraph.json         # LangGraph Studio config
```

## AI graph

```
START → guardrails ─┬─ blocked → refuse → END
                    └─ ok → route → retrieve → answer → output_check → END
```

Not connected to the API yet: it runs from the terminal and in LangGraph Studio.

| Node | Now | Later |
|---|---|---|
| `guardrails` | blocks an empty question or one over 2000 chars | prompt-injection and off-topic checks |
| `route` | always `collection = "general"` | classifier: parenting / school / faith / …, plus `referral` |
| `retrieve` | no passages | vector search in the chosen collection |
| `answer` | **real**: system prompt + history + question (+ passages) → LLM, streamed | citations from the passages used |
| `output_check` | always `status = "answered"` | no diagnosis or doses, sources present, right language |
| `refuse` | polite refusal in `hy` / `en`, `status = "blocked"` | – |

**Run it from the terminal** (streams the answer, then prints the final state as JSON):

```bash
uv run python -m app.ai.run "Ինչպե՞ս օգնել երեխային քնել"
uv run python -m app.ai.run "How do I help my child sleep?" --lang en
```

**Open it in LangGraph Studio:**

```bash
uv run --with "langgraph-cli[inmem]" --with colorama langgraph dev
```

This opens Studio in the browser (API on http://127.0.0.1:2024). Pick the `assistant` graph and send input such as
`{"question": "...", "language": "hy"}`. Use `uv run --with` and not `uvx`: `uvx` runs the CLI in its own isolated
environment, which doesn't have this project's packages, so the graph can't be imported. `colorama` is needed on Windows.

**Switch to AWS Bedrock** in `backend/.env`:

```bash
LLM_PROVIDER=bedrock
BEDROCK_MODEL_ID=eu.anthropic.claude-...   # copied as-is from the Bedrock console (inference profile ids work)
AWS_REGION=eu-central-1
AWS_PROFILE=your-profile                    # locally; on EC2 the instance IAM role is used
```

Credentials always come from the default AWS chain. Never put access keys in code or `.env`.
The default `LLM_PROVIDER=fake` streams a canned Armenian answer and needs no network. Tests always use it.
