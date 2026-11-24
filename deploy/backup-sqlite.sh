#!/usr/bin/env bash
# Consistent SQLite backup of the Assistant database, uploaded to S3.
#
#   BACKUP_BUCKET=my-assistant-backups bash deploy/backup-sqlite.sh
#
# 1. In the backend container, Python's sqlite3 backup API copies /app/data/assistant.db while the app keeps
#    running (a consistent snapshot, unlike cp), checks it with PRAGMA integrity_check and gzips it to
#    backend/data/backups/assistant-<UTC timestamp>.db.gz. Only the last $KEEP (default 14) local copies stay.
# 2. On the host, the AWS CLI uploads it to s3://$BACKUP_BUCKET/assistant/ with the instance role.
#
# Nightly at 03:15 UTC (root's crontab: `sudo crontab -e`), see docs/deploy-aws.md:
#   15 3 * * * BACKUP_BUCKET=my-assistant-backups bash /opt/assistant/deploy/backup-sqlite.sh >> /var/log/assistant-backup.log 2>&1
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

# BACKUP_BUCKET from the environment, else from the root .env
if [[ -z "${BACKUP_BUCKET:-}" && -f .env ]]; then
    BACKUP_BUCKET="$(sed -n 's/^BACKUP_BUCKET=//p' .env | tail -n 1 | tr -d '\r"')"
fi
: "${BACKUP_BUCKET:?Set BACKUP_BUCKET (environment or root .env)}"
KEEP="${KEEP:-14}"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
name="assistant-${stamp}.db.gz"

echo "$(date -u +%FT%TZ) backup ${name}"
"${COMPOSE[@]}" exec -T -e BACKUP_NAME="$name" -e KEEP="$KEEP" backend python - <<'PY'
import gzip, os, shutil, sqlite3
from pathlib import Path

db = Path("/app/data/assistant.db")
out_dir = Path("/app/data/backups")
out_dir.mkdir(exist_ok=True)
name = os.environ["BACKUP_NAME"]
tmp = out_dir / (name.removesuffix(".gz") + ".tmp")

src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
dst = sqlite3.connect(tmp)
with dst:
    src.backup(dst)  # consistent snapshot even while the app writes
src.close()
ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
dst.close()
if ok != "ok":
    tmp.unlink()
    raise SystemExit(f"integrity_check failed: {ok}")

with tmp.open("rb") as f_in, gzip.open(out_dir / name, "wb") as f_out:
    shutil.copyfileobj(f_in, f_out)
tmp.unlink()

keep = int(os.environ["KEEP"])
for old in sorted(out_dir.glob("assistant-*.db.gz"))[:-keep]:
    old.unlink()
print(f"saved {out_dir / name}")
PY

aws s3 cp --only-show-errors "backend/data/backups/${name}" "s3://${BACKUP_BUCKET}/assistant/${name}"
echo "$(date -u +%FT%TZ) uploaded s3://${BACKUP_BUCKET}/assistant/${name}"
