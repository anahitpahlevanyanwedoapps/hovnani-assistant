#!/usr/bin/env bash
# Deploys one release on the EC2 instance. Run as root, normally by the GitHub "Deploy" workflow through SSM:
#
#   ECR_REGISTRY=<account>.dkr.ecr.<region>.amazonaws.com AWS_DEFAULT_REGION=<region> \
#     bash /opt/hovnani-assistant/deploy/deploy.sh v1.2.3
#
# 1. settings: decrypts incoming/settings.enc (the GitHub secret BACKEND_ENV, encrypted by the workflow with this
#    instance's public key) into /opt/hovnani-assistant/backend.env (chmod 600). Without new settings the
#    existing backend.env is kept.
# 2. backs up the database (deploy/backup-sqlite.sh) if it exists, because the new version may migrate it,
#    and installs the nightly backup cron job
# 3. logs in to ECR, pulls the images tagged <tag>, docker compose up -d
# 4. waits up to 90 s for http://localhost/api/health; on failure prints the backend logs and exits 1
# 5. records the tag in CURRENT_TAG (+ deploy-history.log) and removes images older than the last 3 tags
#
# HTTPS: if the settings (or /opt/hovnani-assistant/.env) contain DOMAIN, docker-compose.https.yml (Caddy) is added.
set -euo pipefail

TAG="${1:?usage: deploy.sh <tag>  (e.g. v1.2.3)}"
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a release tag: $TAG" >&2; exit 1; }

APP_DIR=/opt/hovnani-assistant
KEY="$APP_DIR/deploy-key.pem"
IN="$APP_DIR/incoming"
HEALTH_URL=http://localhost/api/health
HEALTH_TIMEOUT=90
KEEP_TAGS=3

cd "$APP_DIR"
log() { echo "$(date -u +%FT%TZ) $*"; }
# the decrypted settings must never stay behind, also when the deploy fails
trap 'rm -rf "$IN"' EXIT

# A fresh instance may still be running deploy/bootstrap-ec2.sh (user data): wait for it.
if command -v cloud-init >/dev/null 2>&1; then
    cloud-init status --wait >/dev/null 2>&1 || true
fi
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
    echo "docker / docker compose missing: run deploy/bootstrap-ec2.sh on the instance" >&2
    exit 1
fi

# ---------- region and registry ----------
if [[ -z "${AWS_DEFAULT_REGION:-}" ]]; then
    imds_token=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
    AWS_DEFAULT_REGION=$(curl -sf -H "X-aws-ec2-metadata-token: $imds_token" \
        http://169.254.169.254/latest/meta-data/placement/region)
fi
export AWS_DEFAULT_REGION
if [[ -z "${ECR_REGISTRY:-}" ]]; then
    account=$(aws sts get-caller-identity --query Account --output text)
    ECR_REGISTRY="${account}.dkr.ecr.${AWS_DEFAULT_REGION}.amazonaws.com"
fi
export ECR_REGISTRY IMAGE_TAG="$TAG"
log "deploying $TAG"

# ---------- 1. settings ----------
if [[ -f "$IN/settings.enc" ]]; then
    log "decrypting the settings sent by the workflow"
    umask 077
    openssl pkeyutl -decrypt -inkey "$KEY" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 \
        -in "$IN/settings.key.enc" -out "$IN/settings.key"
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 -md sha256 -pass "file:$IN/settings.key" \
        -in "$IN/settings.enc" -out "$IN/settings.env"
    python3 - "$IN/settings.env" "$APP_DIR/backend.env.new" <<'PY'
import re, sys

FORBIDDEN = {"AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"}
settings = {}
for n, raw in enumerate(open(sys.argv[1], encoding="utf-8"), 1):
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    line = line.removeprefix("export ").strip()
    m = re.fullmatch(r"([A-Z][A-Z0-9_]*)=(.*)", line)
    if not m:
        sys.exit(f"BACKEND_ENV line {n}: expected NAME=value")  # never echo the line: it may hold a secret
    key, value = m[1], m[2].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    if key in FORBIDDEN:
        sys.exit(f"BACKEND_ENV must not set {key}: the instance role is used")
    if "'" in value:
        sys.exit(f"{key}: value must not contain a single quote")
    settings[key] = value
for required in ("SECRET_KEY", "ENVIRONMENT"):
    if not settings.get(required):
        sys.exit(f"BACKEND_ENV has no {required}")
with open(sys.argv[2], "w", encoding="utf-8") as f:
    for key in sorted(settings):
        f.write(f"{key}='{settings[key]}'\n")  # single quotes: compose takes the value literally (no $ expansion)
print(f"{len(settings)} settings: {', '.join(sorted(settings))}")  # names only, never values
PY
    chmod 600 "$APP_DIR/backend.env.new"
    mv "$APP_DIR/backend.env.new" "$APP_DIR/backend.env"
    rm -rf "$IN"
    umask 022
elif [[ -f "$APP_DIR/backend.env" ]]; then
    log "no new settings sent: keeping the existing backend.env"
else
    echo "no settings: neither incoming/settings.enc nor backend.env exists" >&2
    exit 1
fi

# NAME from backend.env (values are single-quoted), else from the optional $APP_DIR/.env
setting() {
    local v
    v=$(sed -n "s/^$1='\(.*\)'\$/\1/p" "$APP_DIR/backend.env" | tail -n 1)
    if [[ -z "$v" && -f "$APP_DIR/.env" ]]; then
        v=$(sed -n "s/^$1=//p" "$APP_DIR/.env" | tail -n 1 | tr -d '\r"')
    fi
    printf '%s' "$v"
}

# ---------- compose files ----------
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
DOMAIN=$(setting DOMAIN)
if [[ -n "$DOMAIN" ]]; then
    ACME_EMAIL=$(setting ACME_EMAIL)
    export DOMAIN ACME_EMAIL
    COMPOSE+=(-f docker-compose.https.yml)
    log "HTTPS on for $DOMAIN"
fi

# ---------- 2. backup before a possible migration + nightly cron ----------
mkdir -p data backups
chown 10001:10001 data
BACKUP_BUCKET=$(setting BACKUP_BUCKET)
export BACKUP_BUCKET
if [[ -f data/assistant.db ]]; then
    bash deploy/backup-sqlite.sh
fi
if [[ -d /etc/cron.d ]]; then
    echo "15 3 * * * root bash $APP_DIR/deploy/backup-sqlite.sh >> /var/log/assistant-backup.log 2>&1" \
        > /etc/cron.d/hovnani-assistant-backup
    chmod 644 /etc/cron.d/hovnani-assistant-backup
fi

# ---------- 3. pull and start ----------
log "logging in to ECR ${ECR_REGISTRY}"
aws ecr get-login-password | docker login --username AWS --password-stdin "$ECR_REGISTRY" >/dev/null
"${COMPOSE[@]}" pull --quiet
"${COMPOSE[@]}" up -d --remove-orphans

# ---------- 4. health ----------
log "waiting for ${HEALTH_URL} (up to ${HEALTH_TIMEOUT}s)"
deadline=$((SECONDS + HEALTH_TIMEOUT))
until curl -fsS --max-time 5 "$HEALTH_URL" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
        log "FAILED: $TAG is not healthy after ${HEALTH_TIMEOUT}s"
        "${COMPOSE[@]}" ps || true
        echo "----- backend logs -----"
        "${COMPOSE[@]}" logs --no-color --tail 100 backend || true
        echo "Previous release: $(cat CURRENT_TAG 2>/dev/null || echo none). Roll back by running the Deploy workflow with it."
        exit 1
    fi
    sleep 3
done
"${COMPOSE[@]}" ps

# ---------- 5. record and clean up ----------
echo "$TAG" > CURRENT_TAG
echo "$(date -u +%FT%TZ) $TAG" >> deploy-history.log
for repo in hovnani-assistant-backend hovnani-assistant-frontend; do
    # newest first; keep the last $KEEP_TAGS release tags (the running one is always among them)
    docker images "${ECR_REGISTRY}/${repo}" --format '{{.CreatedAt}}\t{{.Tag}}' \
        | { grep -P '\tv\d+\.\d+\.\d+$' || true; } | sort -r | tail -n +$((KEEP_TAGS + 1)) | cut -f2 \
        | while read -r old; do
            [[ "$old" == "$TAG" ]] && continue
            docker rmi "${ECR_REGISTRY}/${repo}:${old}" >/dev/null && log "removed ${repo}:${old}"
        done
done
docker image prune -f >/dev/null
log "deployed $TAG: OK"
