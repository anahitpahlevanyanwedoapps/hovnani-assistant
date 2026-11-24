# Hovnani Assistant backend (FastAPI + SQLite). Builds for linux/amd64 and linux/arm64:
#   docker build -t assistant-backend backend/
#   docker buildx build --platform linux/amd64,linux/arm64 -t assistant-backend backend/

# ---------- build: install the locked dependencies into /app/.venv ----------
FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /bin/uv

# use the image's Python (never download one), copy files instead of hard-linking, precompile .pyc
ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=python3.12 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ---------- runtime ----------
FROM python:3.12-slim

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# fixed uid/gid so the host can give the data directory to it (docs/deploy-aws.md: chown 10001:10001)
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /home/app --create-home app

WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# only what the server needs: no tests/, eval/ or .env (see .dockerignore)
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# SQLite lives in /app/data (DATABASE_URL=sqlite+aiosqlite:///./data/assistant.db), mounted as a volume
RUN mkdir -p /app/data && chown app:app /app/data && chmod 0755 /usr/local/bin/docker-entrypoint.sh

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"]

ENTRYPOINT ["docker-entrypoint.sh"]
