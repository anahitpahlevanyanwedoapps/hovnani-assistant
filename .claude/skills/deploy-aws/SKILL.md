---
name: deploy-aws
description: Build, run, deploy, update, roll back or troubleshoot the Hovnani Assistant with Docker Compose, locally or on the AWS EC2 server (plain HTTP on port 80 for now, optional Caddy HTTPS later, instance role, SQLite backups to S3). Use whenever a task touches Dockerfiles, docker-compose*.yml, frontend/nginx.conf, deploy/ (Caddyfile, iam-policy.json, backup-sqlite.sh), backend/.env.production.example, or asks to deploy, release, update the server, add HTTPS, check production, back up or restore the database.
---

# Deploying the Assistant (Docker Compose, one EC2 instance)

The full step-by-step guide is `docs/deploy-aws.md`. Read it first, together with the files the task touches.
This skill says which path to follow and which rules must never be broken.

**Current state: plain HTTP on port 80** (no domain, no certificate, `COOKIE_SECURE=false`). Traffic is
unencrypted: test accounts only. HTTPS (Caddy) is prepared in `docker-compose.https.yml` but not active.

```
now:    internet -80-> frontend (nginx: SPA + /api/ proxy) -> backend (FastAPI + SQLite, uid 10001)
later:  internet -80/443-> caddy (Let's Encrypt) -> frontend -> backend
                                                                  | EC2 instance role
                                                                  v
                                             Bedrock model, guardrail, Knowledge Base (read-only)
```

| Where | Command (repo root) |
|---|---|
| local, fake providers | `docker compose up -d --build` -> http://localhost:8080 |
| local, real Bedrock | `docker compose -f docker-compose.yml -f docker-compose.local-aws.yml up -d --build` (needs `AWS_PROFILE` in the shell or root `.env`, a profile that exists in `~/.aws/config`, e.g. `default`) |
| server (HTTP, now) | `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build` -> `http://<Elastic IP>` |
| server (HTTPS, later) | add `-f docker-compose.https.yml` to **every** compose command |

Health check on the server: `curl -s http://<Elastic IP>/api/health` (after HTTPS: `https://<DOMAIN>/api/health`).

## Pick the path

### A. Changing Docker / deploy files
1. Make the change. Keep `frontend/nginx.conf` rules: `/api/` keeps the prefix, `proxy_buffering off`, the three
   security headers repeated in every `location` that sets `add_header`, SPA fallback, `/assets/` immutable cache.
2. Verify locally:
   - `docker compose build`, and for Dockerfile changes also
     `docker buildx build --platform linux/arm64 backend/` (and `frontend/`): the server may be a t4g (ARM).
   - Compose configs (must work **without** a root `.env`):
     `docker compose config --quiet`,
     `docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet`, and for the HTTPS file
     `DOMAIN=x.example.org ACME_EMAIL=a@example.org docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.https.yml config --quiet`
   - Start the stack and smoke-test through :8080: `/api/health`, register + login, one chat answer, the
     `/admin/review` API (403 for a normal user), headers with `curl -sI`. Delete any test user you created.
   - Stop the local `uv run uvicorn` first: Docker uses the same `backend/data/assistant.db`.
3. Update `docs/deploy-aws.md` (and `README.md` if commands changed) in the same change.

### B. First deployment (HTTP)
Walk the user through `docs/deploy-aws.md` sections 1-6 one at a time and wait for confirmation after each:
AWS resources (backup bucket, IAM policy from `deploy/iam-policy.json` with placeholders filled in, role +
`AmazonSSMManagedInstanceCore`, security group **port 80 only**, no 443, no 22), EC2 (Amazon Linux 2023, IMDSv2
hop limit 2, Elastic IP; no DNS record), install, clone, configure (`COOKIE_SECURE=false`), start, `make-admin`
on a test account, health check at `http://<Elastic IP>/api/health`, backup + cron.
Remind the user every time: unencrypted, test accounts only, no reused passwords.

### C. Adding HTTPS
Follow "Adding HTTPS later" in the guide: domain + DNS A record -> Elastic IP, open 443 (keep 80), `DOMAIN` and
`ACME_EMAIL` in the root `.env`, `COOKIE_SECURE=true` in `backend/.env`, restart with the three `-f` files, check
`logs caddy` for the certificate, http -> https redirect, `Secure` cookie. Then update the `dc` alias and tell the
user that every later command needs `-f docker-compose.https.yml` too.

### D. Update / release
1. Locally before: `uv run pytest`, `uv run ruff check .`, `npm run lint`, `npm run typecheck`, `docker compose build`.
   If the AI flow or prompts changed, the eval was run (`docs/prompt-changes.md` has the entry).
2. The changes are committed and pushed (only commit when the user asks).
3. Give the user the server commands (they run them in Session Manager; add `-f docker-compose.https.yml` once
   HTTPS is on):
   ```bash
   cd /opt/assistant
   bash deploy/backup-sqlite.sh
   git pull
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
   curl -s http://<Elastic IP>/api/health
   docker image prune -f
   ```
4. If a new setting was added: it must be in `backend/.env.example` **and** `backend/.env.production.example`,
   and the user must add it to the server's `backend/.env` **before** `up`.

### E. Rollback
`git checkout <previous-commit>` + the same `up -d --build`. Migrations only go forward: if the bad version
added one, run `docker compose ... exec backend alembic downgrade -1` **before** checking out the old code, or
restore the backup taken before the update (guide section 8).

### F. Troubleshooting (ask the user for the output, or read it locally)
| Symptom | Look at / cause |
|---|---|
| login doesn't stick (back to /login after signing in) | on plain http `COOKIE_SECURE` must be `false` (with `true` the browser never sends the cookie over http); after HTTPS it must be `true` |
| backend restarts / unhealthy | `logs backend`: settings validation (`ENVIRONMENT=production refuses...`), `/app/data is not writable` (-> `chown 10001:10001 backend/data`), migration error |
| site not reachable on `http://<Elastic IP>` | security group lacks port 80, `ps` doesn't show `0.0.0.0:80->80`, Elastic IP not associated |
| every answer "not covered", logs show `ProfileNotFound` / `NoCredentialsError` / `Unable to locate credentials` | an `AWS_PROFILE` that doesn't exist; on the server: `AWS_PROFILE` or keys in `backend/.env`, missing instance role, or IMDS hop limit 1 |
| `AccessDeniedException` | IAM policy: model / inference-profile / foundation-model ARN, guardrail or KB id don't match the settings; Bedrock model access not enabled |
| `ThrottlingException` | Bedrock quotas (Service Quotas) |
| 502 from nginx | backend down: `ps`, `logs backend` |
| backup fails | `/var/log/assistant-backup.log`: `BACKUP_BUCKET`, IAM `s3:PutObject` on `assistant/*` |
| **HTTPS step only:** no certificate / HTTPS fails | `logs caddy`: DNS A record not pointing at the Elastic IP yet, port 80 or 443 closed, wrong `DOMAIN` |
| **HTTPS step only:** compose says `DOMAIN` / `ACME_EMAIL` missing | set them in the root `.env` |
| **HTTPS step only:** port 80 "already allocated" | the frontend still publishes 80: run compose with all three `-f` files so the HTTPS file resets it |

## Rules
- **Outward-facing actions need explicit approval each time**: anything that creates or changes AWS resources,
  runs commands on the server (including `aws ssm send-command`), pushes code, or deletes backups. By default,
  give the user the commands instead of running them.
- **Plain HTTP = test accounts only.** Never call the site ready for real users before HTTPS with
  `COOKIE_SECURE=true` is in place.
- **Secrets never go into git, images, logs or chat**: `backend/.env`, root `.env`, `SECRET_KEY`, tokens. Don't
  print `.env` values (show key names only). Never write real account ids, ARNs or resource ids into committed
  files: `deploy/iam-policy.json` keeps its `<PLACEHOLDERS>`.
- **The server uses the instance role only**: no `AWS_PROFILE`, no access keys in `backend/.env`, and
  `docker-compose.local-aws.yml` is never used on the server.
- Production `backend/.env`: `ENVIRONMENT=production`, every provider real, `ALLOW_GENERAL_ANSWERS=false`,
  a fresh `SECRET_KEY` (never the development one), `COOKIE_SECURE` matching the scheme (false on http, true on https).
- Always back up before an update or anything that runs migrations. Never delete `backend/data/`, and after the
  HTTPS step never delete the `caddy_data` volume (certificates).
- Security group: port 80 only now (80 + 443 after HTTPS); never SSH (Session Manager).
- One backend process (SQLite = one writer): don't add uvicorn workers or a second backend replica.
- Not live while the emergency texts still have `[TODO: ...]` phone numbers. Filling them in is a prompt change:
  use the `prompt-change` skill, with numbers the user has verified.
- After every step: say what was checked, list what the user should verify, and stop for confirmation.
