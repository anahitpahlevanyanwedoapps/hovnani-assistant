#!/usr/bin/env bash
# Consistent SQLite backup of the Assistant database on the EC2 instance, uploaded to S3. Runs on the host as root.
#
#   BACKUP_BUCKET=my-assistant-backups bash /opt/hovnani-assistant/deploy/backup-sqlite.sh
#
# Python's sqlite3 backup API copies /opt/hovnani-assistant/data/assistant.db while the app keeps running (a
# consistent snapshot, unlike cp), checks it with PRAGMA integrity_check, gzips it to
# /opt/hovnani-assistant/backups/assistant-<UTC timestamp>.db.gz and keeps the last $KEEP (default 14) there.
# With BACKUP_BUCKET set it also uploads it to s3://$BACKUP_BUCKET/assistant/ (instance role); without it, local only.
# deploy/deploy.sh runs it before every deployment. Nightly cron, see docs/deploy-aws.md:
#   (deploy.sh installs it as /etc/cron.d/hovnani-assistant-backup; BACKUP_BUCKET comes from the settings)
#   15 3 * * * root bash /opt/hovnani-assistant/deploy/backup-sqlite.sh >> /var/log/assistant-backup.log 2>&1
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/hovnani-assistant}"
DB="$APP_DIR/data/assistant.db"
OUT_DIR="$APP_DIR/backups"
KEEP="${KEEP:-14}"

# BACKUP_BUCKET from the environment, else from the settings (backend.env, written by deploy.sh from the
# GitHub secret BACKEND_ENV), else from $APP_DIR/.env
if [[ -z "${BACKUP_BUCKET:-}" && -f "$APP_DIR/backend.env" ]]; then
    BACKUP_BUCKET="$(sed -n "s/^BACKUP_BUCKET='\(.*\)'\$/\1/p" "$APP_DIR/backend.env" | tail -n 1)"
fi
if [[ -z "${BACKUP_BUCKET:-}" && -f "$APP_DIR/.env" ]]; then
    BACKUP_BUCKET="$(sed -n 's/^BACKUP_BUCKET=//p' "$APP_DIR/.env" | tail -n 1 | tr -d '\r"')"
fi

[[ -f "$DB" ]] || { echo "no database at $DB" >&2; exit 1; }

# the AWS CLI on the instance has no default region (cron): take it from instance metadata
if [[ -n "${BACKUP_BUCKET:-}" && -z "${AWS_DEFAULT_REGION:-}" ]]; then
    imds_token=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
    AWS_DEFAULT_REGION=$(curl -sf -H "X-aws-ec2-metadata-token: $imds_token" \
        http://169.254.169.254/latest/meta-data/placement/region)
    export AWS_DEFAULT_REGION
fi
mkdir -p "$OUT_DIR"
name="assistant-$(date -u +%Y%m%dT%H%M%SZ).db.gz"

echo "$(date -u +%FT%TZ) backup ${name}"
python3 - "$DB" "$OUT_DIR" "$name" "$KEEP" <<'PY'
import gzip, shutil, sqlite3, sys
from pathlib import Path

db, out_dir, name, keep = sys.argv[1], Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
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
(out_dir / name).chmod(0o600)

for old in sorted(out_dir.glob("assistant-*.db.gz"))[:-keep]:
    old.unlink()
print(f"saved {out_dir / name}")
PY

if [[ -n "${BACKUP_BUCKET:-}" ]]; then
    aws s3 cp --only-show-errors "${OUT_DIR}/${name}" "s3://${BACKUP_BUCKET}/assistant/${name}"
    echo "$(date -u +%FT%TZ) uploaded s3://${BACKUP_BUCKET}/assistant/${name}"
else
    echo "$(date -u +%FT%TZ) BACKUP_BUCKET not set: kept locally only"
fi
