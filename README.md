# Hovnani Assistant

The chat assistant: a web chat that answers **only from curated sources** (books, articles, later Hovnani content),
cites the source and page, says when something isn't covered, and shows a notice when a question needs a doctor
or specialist. Before searching, it analyzes the parent's situation from the text (child's age or grade, context,
what was already tried); when the answer depends on a missing age or grade it asks once, with quick replies, and
it shows how well the sources support each answer (confidence label). It never asks for personal data such as
names, city, school or medical history. Product apps (e.g. Hovnani Parenting) may build on it later.

```
assistant/
├── frontend/     React 19 + TypeScript + Vite + Material UI (Hovnani theme), react-i18next (hy default / en)
├── backend/      FastAPI (next step) — implements docs/api-contract.md
└── docs/
    └── api-contract.md
```

## Documentation

| Doc | What |
|---|---|
| [docs/validation.md](docs/validation.md) | input / output checks, situation analysis, asking for missing information, confidence, failure handling, review flags and feedback, tests, evaluation |
| [docs/prompt-changes.md](docs/prompt-changes.md) | how prompts are changed and measured; log of every prompt change with eval results |
| [docs/rerank.md](docs/rerank.md) | the reranking stage between retrieval and answer: providers (`llm`, `bedrock`), settings, failure behavior, decision |
| [docs/api-contract.md](docs/api-contract.md) | the HTTP API between frontend and backend |
| [docs/knowledge-contract.md](docs/knowledge-contract.md) | rules for apps that write to the Knowledge Base |
| [docs/ingestion.md](docs/ingestion.md) | ingestion: the API where content apps add documents (text posts, PDF/DOCX/XLSX files), and the pipeline that chunks them and puts them in the Knowledge Base |
| [backend/README.md](backend/README.md) | backend setup, AI graph, settings, guardrails, evaluation |
| [docs/deploy-aws.md](docs/deploy-aws.md) | CI/CD and deployment: GitHub Actions → ECR → SSM → one EC2 t2.micro (plain HTTP for now, HTTPS later), one-time AWS + GitHub setup, releases, rollback, settings in the GitHub secret `BACKEND_ENV`, backups, local Docker test |

Run everything with Docker (repo root): `docker compose up -d --build` → http://localhost:8080. To use real Bedrock
from your machine add `-f docker-compose.local-aws.yml` (see [docs/deploy-aws.md](docs/deploy-aws.md)).

CI runs on every push to `main` and every pull request (`.github/workflows/ci.yml`). **Release** = push a version
tag: `git tag v1.4.0 && git push origin v1.4.0` → checks, images to ECR, deployment to EC2
(`.github/workflows/deploy.yml`). Rollback = run the Deploy workflow with the previous tag.

Validation commands (in `backend/`): `uv run pytest` (tests, never call AWS) ·
`uv run python eval/run_eval.py` (evaluation with the configured providers) ·
`uv run python -m app.cli make-admin <email>` (lets a user open `/admin/review` to review flagged answers).
The first admin can also be created automatically: set `ADMIN_EMAIL` and `ADMIN_PASSWORD` (12+ characters) in
`backend/.env` (production: the `BACKEND_ENV` secret), and every startup creates that account if it is missing.

## Run the frontend (no backend needed)

```bash
cd frontend
npm install
copy .env.example .env.local     # Windows (macOS/Linux: cp)
npm run dev                       # http://localhost:5173
```

With `VITE_USE_MOCK_API=true` (the default) the app uses a **built-in mock API** in the browser:
register → the verification code is shown on screen → chat with canned answers and source chips.
Mock data is in `localStorage` (clear site data to reset).
`npm run build` uses the **real API** unless `VITE_USE_MOCK_API=true` is set explicitly, and then the mock code is not in the bundle.

Try in the chat:
- a normal question → answer with book + page chips
- a question with "ջերմություն" / "fever" / "դեղ" → medical notice (red)
- a question with "աղոթք" / "prayer" → faith source chip (links to hovnani.am)
- a very short message (< 6 chars) → "not covered in my sources"

## Switching to the real backend
Set `VITE_USE_MOCK_API=false`. Vite proxies `/api` → `http://localhost:8000` (FastAPI).
No UI changes: both implementations satisfy `frontend/src/api/client.ts`.

## Security (frontend side)
- Access token **only in memory**; refresh token is an **httpOnly cookie** set by the backend (never readable by JS).
- Requests go through **axios** (`src/api/http.ts`); **axios-auth-refresh** handles 401 → one shared refresh → retry. If refresh fails → session-expired notice on the login page.
- Every request sends `X-Requested-With` (CSRF guard); same-origin `/api` so cookies stay first-party.
- reCAPTCHA v3 on register / login / resend-code / forgot-password; verified by the backend.
- Google sign-in = Google Identity Services ID token → `POST /api/auth/google` → backend verifies and issues our own session.
- Generic auth errors (no "this email doesn't exist"); React Query cache cleared on logout.
- No WebSockets: answers will stream over SSE later.

## Keys you'll need (later)
| Key | Where |
|---|---|
| Google OAuth Web client ID | `frontend/.env.local` → `VITE_GOOGLE_CLIENT_ID` and backend `.env` |
| reCAPTCHA v3 site key | `frontend/.env.local` → `VITE_RECAPTCHA_SITE_KEY` |
| reCAPTCHA v3 secret key | **backend `.env` only** |

Google Cloud Console → Authorized JavaScript origins: `http://localhost:5173` and the production domain.
