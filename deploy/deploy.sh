#!/usr/bin/env bash
# Deploys one release on the EC2 instance. Run as root, normally by the GitHub "Deploy" workflow through SSM:
#
#   ECR_REGISTRY=<account>.dkr.ecr.<region>.amazonaws.com AWS_DEFAULT_REGION=<region> \
#     bash /opt/hovnani-assistant/deploy/deploy.sh v1.2.3
#
# 1. writes /opt/hovnani-assistant/backend.env from SSM Parameter Store /hovnani-assistant/prod/ (chmod 600)
# 2. backs up the database (deploy/backup-sqlite.sh) if it exists, because the new version may migrate it
# 3. logs in to ECR, pulls the images tagged <tag>, docker compose up -d
# 4. waits up to 90 s for http://localhost/api/health; on failure prints the backend logs and exits 1
# 5. records the tag in CURRENT_TAG (+ deploy-history.log) and removes images older than the last 3 tags
#
# ECR_REGISTRY and the region are derived from the instance (STS + IMDS) when not given.
# HTTPS: if /opt/hovnani-assistant/.env sets DOMAIN, docker-compose.https.yml (Caddy) is added automatically.
set -euo pipefail

TAG="${1:?usage: deploy.sh <tag>  (e.g. v1.2.3)}"
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a release tag: $TAG" >&2; exit 1; }

APP_DIR=/opt/hovnani-assistant
PARAM_PATH=/hovnani-assistant/prod/
HEALTH_URL=http://localhost/api/health
HEALTH_TIMEOUT=90
KEEP_TAGS=3

cd "$APP_DIR"
log() { echo "$(date -u +%FT%TZ) $*"; }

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

# ---------- 1. backend.env from Parameter Store ----------
log "reading settings from Parameter Store ${PARAM_PATH}"
umask 077
aws ssm get-parameters-by-path --path "$PARAM_PATH" --recursive --with-decryption --output json \
    > "$APP_DIR/.params.json"
python3 - "$APP_DIR/.params.json" "$APP_DIR/backend.env.new" <<'PY'
import json, re, sys

params = json.load(open(sys.argv[1]))["Parameters"]
if not params:
    sys.exit("no parameters under /hovnani-assistant/prod/ (see deploy/parameters.example.md)")
lines = []
for p in sorted(params, key=lambda p: p["Name"]):
    key = p["Name"].rsplit("/", 1)[-1]
    value = p["Value"]
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
        sys.exit(f"bad parameter name {p['Name']!r}: the last part must be an UPPER_CASE setting name")
    if "\n" in value or "'" in value:
        sys.exit(f"{key}: value must not contain a newline or a single quote")
    lines.append(f"{key}='{value}'")  # single quotes: compose takes the value literally (no $ expansion)
names = {line.split("=", 1)[0] for line in lines}
for required in ("SECRET_KEY", "ENVIRONMENT"):
    if required not in names:
        sys.exit(f"{required} is missing in Parameter Store")
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
print(f"{len(lines)} settings: {', '.join(sorted(names))}")  # names only, never values
PY
rm -f "$APP_DIR/.params.json"
chmod 600 "$APP_DIR/backend.env.new"
mv "$APP_DIR/backend.env.new" "$APP_DIR/backend.env"
umask 022

# ---------- compose files ----------
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
if [[ -f .env ]] && grep -q '^DOMAIN=.' .env; then
    COMPOSE+=(-f docker-compose.https.yml)
    log "HTTPS on (DOMAIN set in $APP_DIR/.env)"
fi

# ---------- 2. backup before a possible migration ----------
mkdir -p data backups
chown 10001:10001 data
if [[ -f data/assistant.db ]]; then
    bash deploy/backup-sqlite.sh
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
