#!/bin/bash
# One-time setup of a fresh Amazon Linux 2023 instance for the Hovnani Assistant. Idempotent: safe to run again.
# The app stack (deploy/cloudformation/app.yml) passes it as EC2 user data, so it runs once at the first boot.
# The workflow drops comment-only lines and sends it base64-encoded as a stack parameter (max 4096 characters, the
# job prints the size). Editing a command line = a stop/start of the instance on the next release.
# It can also be pasted into a Session Manager shell (`sudo bash bootstrap-ec2.sh`).
#
# Installs Docker + the Compose plugin + AWS CLI + cron, enables them, creates /opt/hovnani-assistant/{data,backups}
# and a 2 GB swap file. No buildx and no git: images are built by GitHub Actions and pulled from ECR.
# After this, deployments come only from the GitHub "Deploy" workflow (docs/deploy-aws.md).
set -euo pipefail

COMPOSE_VERSION="${COMPOSE_VERSION:-latest}" # or pin, e.g. v2.40.0
APP_DIR=/opt/hovnani-assistant

echo "== packages"
dnf install -y docker cronie python3 awscli-2 openssl >/dev/null
systemctl enable --now docker crond

echo "== docker compose plugin"
plugin=/usr/local/lib/docker/cli-plugins/docker-compose
if ! docker compose version >/dev/null 2>&1; then
    mkdir -p "$(dirname "$plugin")"
    if [[ "$COMPOSE_VERSION" == latest ]]; then
        url="https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m)"
    else
        url="https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-$(uname -m)"
    fi
    curl -fsSL "$url" -o "$plugin"
    chmod +x "$plugin"
fi
docker compose version

echo "== app directories"
mkdir -p "$APP_DIR/data" "$APP_DIR/backups" "$APP_DIR/deploy"
chown 10001:10001 "$APP_DIR/data" # the backend container runs as uid 10001
chmod 700 "$APP_DIR/backups"

echo "== swap (2 GB)"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
    if [[ ! -f /swapfile ]]; then
        dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
        chmod 600 /swapfile
        mkswap /swapfile >/dev/null
    fi
    swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab

echo "== checks"
imds_token=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60" || true)
AWS_DEFAULT_REGION=$(curl -sf -H "X-aws-ec2-metadata-token: $imds_token" \
    http://169.254.169.254/latest/meta-data/placement/region || true)
export AWS_DEFAULT_REGION
systemctl is-active --quiet amazon-ssm-agent && echo "ssm agent: running" || echo "WARNING: amazon-ssm-agent is not running"
aws sts get-caller-identity --query Arn --output text || echo "WARNING: no instance role credentials (role attached? IMDS hop limit 2?)"
echo "bootstrap done"
