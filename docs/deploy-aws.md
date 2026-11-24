# Deploying on one AWS EC2 instance

The whole Assistant runs on one small EC2 instance with Docker Compose. **For now it's plain HTTP on port 80**
(no domain, no certificate); HTTPS is one more step later, see [Adding HTTPS later](#adding-https-later).

```
Internet ──80──▶ frontend (nginx: React app, /api/ proxy) ──▶ backend (FastAPI + SQLite)
                                                                 │  instance role
                                                                 ▼
                                             Bedrock: model, guardrail, Knowledge Base (read-only)
```

> **Warning: plain HTTP is unencrypted.** Passwords, the session cookie and every chat message cross the internet
> in clear text. Use **test accounts only**: no real users, no real family details, and never a password you use
> anywhere else. Add HTTPS before anyone real signs up.

| File | What |
|---|---|
| `backend/Dockerfile`, `backend/docker-entrypoint.sh` | Python 3.12 slim, deps from `uv.lock`, non-root uid 10001; on start runs `alembic upgrade head`, then uvicorn on :8000 |
| `frontend/Dockerfile`, `frontend/nginx.conf` | Vite build served by nginx; `/api/` proxied to `backend:8000`, SPA fallback, cache + security headers |
| `docker-compose.yml` | the two containers; the app on http://localhost:8080 (local) |
| `docker-compose.local-aws.yml` | **local only**: mounts `~/.aws` read-only and passes `AWS_PROFILE`, so local Docker can reach Bedrock |
| `docker-compose.prod.yml` | **server**: the frontend on port 80 (instead of 8080), backend unpublished, `restart: unless-stopped`, log rotation |
| `docker-compose.https.yml` | **later HTTPS step, not active**: Caddy on 80/443 in front of the frontend |
| `deploy/Caddyfile` | used by the HTTPS step: `{$DOMAIN}` → `frontend:80` |
| `.env.example` (root) | optional now: `BACKUP_BUCKET`; `DOMAIN`, `ACME_EMAIL` only for the HTTPS step (read by compose, not by the app) |
| `backend/.env.production.example` | every production app setting |
| `deploy/iam-policy.json` | least-privilege policy for the instance role |
| `deploy/backup-sqlite.sh` | nightly SQLite backup to S3 |

The SQLite database is `backend/data/assistant.db` on the host (mounted at `/app/data`). Everything else in the
containers can be rebuilt from git.

## Try it locally first

Needs Docker Desktop. Run these in the repo root.

```bash
docker compose build                                  # both images
docker compose up -d                                  # fake providers or whatever backend/.env says
# with real Bedrock from your machine (AWS_PROFILE in your shell or in the root .env):
docker compose -f docker-compose.yml -f docker-compose.local-aws.yml up -d --build
docker compose exec backend python -m app.cli make-admin you@example.com   # after registering
docker compose logs -f backend
docker compose down
```

Open http://localhost:8080. Docker uses the same `backend/.env` and `backend/data/` as `uv run`, so stop the local
uvicorn first: two processes writing the same SQLite file is asking for trouble. Locally `COOKIE_SECURE=false`
must stay, because http://localhost isn't HTTPS.

**`AWS_PROFILE` must name a profile that really exists in `~/.aws/config`.** With `uv run`, an `AWS_PROFILE` line in
`backend/.env` has no effect (the app's settings don't put it into the environment, so boto3 uses `[default]`).
Docker's `env_file` *does* export it, and a profile that doesn't exist makes every Bedrock call fail with
`ProfileNotFound` (the app then falls back: "not covered" answers). The local-aws file sets `AWS_PROFILE` from your
shell / root `.env`, e.g. `AWS_PROFILE=default`.

## 1. AWS resources (once)

Use the region the Knowledge Base and guardrail are in (`AWS_REGION`).

1. **Backup bucket**: S3 → Create bucket, e.g. `<org>-assistant-backups`. It must be **separate from the knowledge
   bucket** (the Assistant never writes to the knowledge bucket). Keep "Block all public access" on and leave the
   default encryption on. Optional: a lifecycle rule that deletes `assistant/` objects after 90 days.
2. **IAM policy**: IAM → Policies → Create → JSON → paste `deploy/iam-policy.json` and replace the placeholders:

   | Placeholder | Value |
   |---|---|
   | `<REGION>`, `<ACCOUNT_ID>` | the region and the 12-digit account id |
   | `<INFERENCE_PROFILE_ID>` | `BEDROCK_MODEL_ID`, e.g. `us.anthropic.claude-haiku-4-5-…-v1:0`. If `ROUTER_MODEL_ID` / `EMERGENCY_MODEL_ID` use other ids, add their ARNs to the same list |
   | `<FOUNDATION_MODEL_ID>` | the same id without the `us.` / `eu.` prefix, e.g. `anthropic.claude-haiku-4-5-…-v1:0` |
   | `<GUARDRAIL_ID>` | `BEDROCK_GUARDRAIL_ID` |
   | `<KNOWLEDGE_BASE_ID>` | `BEDROCK_KB_ID` |
   | `<BACKUP_BUCKET>` | the bucket from step 1 |

   What each statement allows (IAM JSON has no comments, so the `Sid` names say it too):
   - **Invoke…ViaInferenceProfile**: `bedrock:InvokeModel` + `InvokeModelWithResponseStream` (the Converse and
     ConverseStream APIs use these) on the cross-region inference profile the answer, router and emergency check use.
   - **InvokeUnderlyingFoundationModel…**: a cross-region profile forwards the call to the model in one of several
     regions, so the foundation model itself must be allowed in every region (`*`). Only that one model. If you use a
     plain model id instead of a profile, keep only this statement and put the region in place of `*`.
   - **ApplyTheAssistantGuardrail…**: `bedrock:ApplyGuardrail` on the one guardrail (question and answer checks).
   - **ReadOnlyRetrieve…**: `bedrock:Retrieve` on the one Knowledge Base. No ingest, no `RetrieveAndGenerate`, no S3
     access to the knowledge bucket.
   - **UploadSqliteBackups…**: `s3:PutObject` under `assistant/` in the backup bucket only. The server can't list,
     read or delete backups, so a compromised server can't wipe them.
3. **IAM role**: IAM → Roles → Create → trusted entity *AWS service / EC2* → attach the policy above **and**
   `AmazonSSMManagedInstanceCore` (for Session Manager). Name it e.g. `assistant-ec2`.
4. **Bedrock model access**: Bedrock → Model access: the model is enabled in the region (and, for a `us.`/`eu.`
   profile, in the regions it routes to).
5. **Security group** `assistant-web`: inbound **TCP 80 from 0.0.0.0/0** (and `::/0` for IPv6) **only**.
   **No 443** (nothing listens there until HTTPS is added) and **no 22**: you connect with SSM Session Manager.
   Outbound: all (Bedrock, package updates). You can narrow port 80 to your office/home IP while testing.

## 2. EC2 instance

EC2 → Launch instance:

| Setting | Value |
|---|---|
| AMI | **Amazon Linux 2023** |
| Type | `t3.small` (x86) or `t4g.small` (ARM, cheaper). The images build for both |
| Key pair | none (Session Manager) |
| Network | the security group `assistant-web`, a public subnet |
| Storage | **20–30 GB gp3** |
| Advanced → IAM instance profile | `assistant-ec2` |
| Advanced → Metadata | IMDSv2 **required**, **hop limit 2** (containers are one hop further away; with 1 the backend gets no credentials) |

Then **Elastic IP**: EC2 → Elastic IPs → Allocate → Associate with the instance. The app will be at
`http://<Elastic IP>`. No domain or DNS record is needed for now.

Connect: EC2 → the instance → Connect → **Session Manager** (or `aws ssm start-session --target <instance-id>`).

## 3. Install Docker and tools (once)

In the Session Manager shell:

```bash
sudo -i                                     # everything below as root
dnf update -y
dnf install -y docker git sqlite cronie
systemctl enable --now docker crond

# Docker Compose and Buildx plugins (not packaged for Amazon Linux)
ARCH=$(uname -m)   # x86_64 or aarch64
mkdir -p /usr/local/lib/docker/cli-plugins
curl -fsSL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}" \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
BUILDX_ARCH=$([ "$ARCH" = aarch64 ] && echo arm64 || echo amd64)
BUILDX_URL=$(curl -fsSL https://api.github.com/repos/docker/buildx/releases/latest \
  | grep -o "https://[^\"]*linux-${BUILDX_ARCH}\"" | tr -d '"')
curl -fsSL "$BUILDX_URL" -o /usr/local/lib/docker/cli-plugins/docker-buildx
chmod +x /usr/local/lib/docker/cli-plugins/docker-*
docker compose version && docker buildx version

# 2 GB swap: the frontend build needs more memory than a small instance has free
dd if=/dev/zero of=/swapfile bs=1M count=2048 && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

The AWS CLI is already on Amazon Linux 2023. Check the role: `aws sts get-caller-identity` shows `assumed-role/assistant-ec2/…`.

## 4. Get the code

Bitbucket: create a **read-only repository access token** (Repository settings → Access tokens, scope
*Repositories: Read*), or an app password if that's what your workspace uses.

```bash
cd /opt
git clone https://x-token-auth@bitbucket.org/<workspace>/<repo>.git assistant   # password = the token
# app password instead: git clone https://<bitbucket-username>@bitbucket.org/<workspace>/<repo>.git assistant
cd /opt/assistant
git config credential.helper store          # remembers the token for git pull (file ~/.git-credentials, mode 600)
```

## 5. Configure

```bash
cd /opt/assistant
cp backend/.env.production.example backend/.env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # paste it as SECRET_KEY
nano backend/.env                           # fill in every <...>: model id, guardrail id + version, KB id, region
chmod 600 backend/.env

# optional: root .env with BACKUP_BUCKET (compose starts without it)
cp .env.example .env && nano .env && chmod 600 .env

mkdir -p backend/data && chown 10001:10001 backend/data     # the backend runs as uid 10001
```

- `COOKIE_SECURE=false` while the site is plain HTTP. With `true` the browser never sends the login cookie over
  http, so login "doesn't stick" (every page goes back to /login).
- `backend/.env` must **not** contain `AWS_PROFILE` or access keys: boto3 then uses the instance role.
- `ENVIRONMENT=production` refuses to start with a fake provider or `ALLOW_GENERAL_ANSWERS=true`, and says which
  setting is wrong (`docker compose … logs backend`).

## 6. Start

```bash
cd /opt/assistant
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps        # backend "healthy", frontend up, 0.0.0.0:80->80
curl -s http://<Elastic IP>/api/health                                    # {"status":"ok"}
```

The first start builds both images (a few minutes). Migrations run by themselves on every backend start.

Then open `http://<Elastic IP>` in the browser, register a **test** account and make it an admin:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend python -m app.cli make-admin <email>
```

Shortcut for the rest of this page: `alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'`
(add it to `/root/.bashrc`; after the HTTPS step add `-f docker-compose.https.yml` to it).

## 7. Updates

```bash
cd /opt/assistant
bash deploy/backup-sqlite.sh                # backup first (migrations may run)
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker image prune -f                       # remove the old image layers
```

The site is down for a few seconds while the backend restarts.

## 8. Backups

`deploy/backup-sqlite.sh` makes a consistent copy with SQLite's backup API inside the backend container (safe while
the app runs), checks it with `PRAGMA integrity_check`, gzips it to `backend/data/backups/`, keeps the last 14 there,
and uploads it to `s3://$BACKUP_BUCKET/assistant/`.

```bash
bash /opt/assistant/deploy/backup-sqlite.sh                    # try it once; BACKUP_BUCKET from the root .env or the environment
crontab -e                                                     # as root, add the nightly line:
15 3 * * * BACKUP_BUCKET=<bucket> bash /opt/assistant/deploy/backup-sqlite.sh >> /var/log/assistant-backup.log 2>&1
```

**Restore** (from a local copy, or download one with credentials that can read the bucket; the server role can't):

```bash
dc stop backend
gunzip -c backend/data/backups/assistant-<stamp>.db.gz > backend/data/assistant.db
chown 10001:10001 backend/data/assistant.db
dc start backend
```

## 9. Logs

```bash
dc logs -f backend           # app, migrations, Bedrock errors (never the AWS ids or secrets)
dc logs -f --tail 100 frontend
dc ps                        # health
```

Logs rotate at 10 MB × 3 files per container (`docker-compose.prod.yml`).

## 10. Rollback

```bash
cd /opt/assistant
git log --oneline -10
git checkout <previous-commit>
dc up -d --build
```

Migrations only go forward. If the bad version added one, either run its downgrade **before** checking out the old
code (`dc exec backend alembic downgrade -1`) or restore the backup made before the update (section 8). Go back to
the normal branch with `git checkout main && git pull` when it's fixed.

## Adding HTTPS later

Caddy (in `docker-compose.https.yml`) gets and renews a Let's Encrypt certificate by itself, redirects http to
https, and takes over port 80 from the frontend.

1. **Domain + DNS**: create an **A record** `assistant.example.org` → the Elastic IP. Wait until
   `nslookup assistant.example.org` shows it (Let's Encrypt checks it).
2. **Security group**: add inbound **TCP 443** from `0.0.0.0/0` (and `::/0`); keep 80 open (the certificate check
   and the http→https redirect use it). Still no 22.
3. **Root `.env`**: uncomment and set `DOMAIN=assistant.example.org` and `ACME_EMAIL=<your email>`.
4. **`backend/.env`**: `COOKIE_SECURE=true`.
5. **Restart with Caddy**:
   ```bash
   cd /opt/assistant
   docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.https.yml up -d --build
   docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.https.yml logs -f caddy   # "certificate obtained"
   curl -s https://assistant.example.org/api/health
   ```
   From now on **every** compose command needs all three `-f` files (update the `dc` alias). Everyone has to log
   in again (the old cookie isn't `Secure`).
6. Check in the browser: `http://` redirects to `https://`, and DevTools shows the `session` cookie as `Secure`.

If the certificate fails, `logs caddy` says why: usually the DNS record isn't there yet, port 80/443 is closed, or
`DOMAIN` is wrong. The `caddy_data` volume holds the certificates; never delete it (Let's Encrypt rate-limits
new ones).

## Before going live

- [ ] **HTTPS is required before real users** ([Adding HTTPS later](#adding-https-later)), with `COOKIE_SECURE=true`.
      Plain HTTP is for test accounts only.
- [ ] **Emergency numbers filled in**: `backend/app/ai/prompts/emergency_hy.md` and `emergency_en.md` still have
      `[TODO: …]` placeholders. This is a prompt change, so follow the `prompt-change` skill (bump the version, log it).
- [ ] `backend/.env`: `ENVIRONMENT=production`, all providers real, `ALLOW_GENERAL_ANSWERS=false`,
      no `AWS_PROFILE` / keys, a fresh `SECRET_KEY` (not the one from development).
- [ ] The evaluation passes against the production settings (`docs/validation.md`), especially the safety cases.
- [ ] `https://<domain>/api/health` answers, http redirects to https, and the cookie shows `Secure` in DevTools.
- [ ] Security group: only 80 and 443. No SSH key, no port 22. IMDSv2 required, hop limit 2.
- [ ] **Budget alert**: Billing → Budgets → a monthly cost budget with email alerts (e.g. at 50%, 80%, 100%).
- [ ] **Bedrock quotas**: Service Quotas → Amazon Bedrock → the requests/tokens per minute for the model (and the
      cross-region profile) fit the expected traffic. The baseline evaluation already hit throttling.
- [ ] A backup ran and the object is in S3; a restore was tried once.
- [ ] An admin account exists (`make-admin`) and `/admin/review` opens.
- [ ] Test accounts created during the HTTP phase are removed, or their passwords changed.
