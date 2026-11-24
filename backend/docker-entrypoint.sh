#!/bin/sh
# Container start: apply migrations, then serve. Settings come from the environment (backend/.env via compose).
set -eu

if ! touch /app/data/.write-test 2>/dev/null; then
    echo "ERROR: /app/data is not writable by uid $(id -u). On the host run: sudo chown -R 10001:10001 backend/data" >&2
    exit 1
fi
rm -f /app/data/.write-test

alembic upgrade head

# One worker: SQLite allows a single writer. --proxy-headers: trust X-Forwarded-* from nginx/Caddy
# (the backend has no published port, so only the frontend container can reach it).
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="*"
