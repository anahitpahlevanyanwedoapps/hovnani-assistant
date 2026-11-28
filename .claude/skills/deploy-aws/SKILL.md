---
name: deploy-aws
description: Build, run, release, deploy, roll back or troubleshoot the Hovnani Assistant: local Docker Compose, and the GitHub Actions pipeline (version tag -> CI -> ECR -> SSM Run Command -> one t2.micro EC2 instance created by hand, settings from the GitHub secret BACKEND_ENV encrypted for the instance, plain HTTP on port 80 for now, optional Caddy HTTPS later, SQLite backups to S3). Use whenever a task touches Dockerfiles, docker-compose*.yml, frontend/nginx.conf, .github/workflows/, deploy/ (deploy.sh, bootstrap-ec2.sh, backup-sqlite.sh, iam/, Caddyfile), .github/scripts/, backend/.env.production.example, or asks to release, deploy, roll back, replace the instance, change a production setting, add HTTPS, check production, back up or restore the database.
---

# Deploying the Assistant (GitHub Actions -> ECR -> SSM -> EC2)

The full guide is `docs/deploy-aws.md` (one-time AWS + GitHub setup, release, rollback, settings, backups,
troubleshooting). Read it first, together with the files the task touches. This skill says which path to follow
and which rules must never be broken.

**Current state: plain HTTP on port 80** (no domain, `COOKIE_SECURE=false`). Unencrypted: test accounts only.
HTTPS (Caddy) is prepared in `docker-compose.https.yml`; `deploy.sh` turns it on when the server's
settings (`BACKEND_ENV`) contain `DOMAIN` and `ACME_EMAIL`.

```
git push origin vX.Y.Z -> deploy.yml: test (= ci.yml) -> build (OIDC, push to ECR: :vX.Y.Z and :<sha>)
  -> deploy (environment production) on vars.EC2_INSTANCE_ID: wait until Online in SSM (10 min)
     -> SSM #1: the instance returns its public key (key pair created there on first use)
     -> secret BACKEND_ENV encrypted with it (RSA-OAEP + AES-256): never plain text in SSM history
     -> SSM #2: refresh /opt/hovnani-assistant/{docker-compose*.yml,deploy/} + encrypted settings (inline tar)
     -> deploy/deploy.sh vX.Y.Z: decrypt -> backend.env (600), backup + backup cron,
        ECR pull, compose up -d, /api/health within 90 s, CURRENT_TAG, keep last 3 image tags
     -> prints vars.APP_URL
```

| What | How |
|---|---|
| local, fake providers | `docker compose up -d --build` -> http://localhost:8080 |
| local, real Bedrock | `docker compose -f docker-compose.yml -f docker-compose.local-aws.yml up -d --build` (`AWS_PROFILE` in the shell or root `.env`, a profile that exists, e.g. `default`) |
| release | `git tag vX.Y.Z && git push origin vX.Y.Z` |
| rollback / redeploy / apply a changed setting | Actions -> Deploy -> Run workflow (from `main`) with the tag |
| server health | `curl -s http://<Elastic IP>/api/health` (after HTTPS: `https://<DOMAIN>/api/health`) |
| server logs | the Deploy job output (backend logs on failure); nobody logs in on the server |
| make an admin | Run workflow with the current tag + input `make_admin` = email |

## Pick the path

### A. Changing Docker, compose, workflow or deploy files
1. Make the change. Keep `frontend/nginx.conf` rules: `/api/` keeps the prefix, `proxy_buffering off`, the three
   security headers repeated in every `location` that sets `add_header`, SPA fallback, `/assets/` immutable cache.
   `docker-compose.prod.yml` must keep `build: !reset null`, ECR `image:` with `${ECR_REGISTRY}`/`${IMAGE_TAG}`,
   `env_file: !override` (`/opt/hovnani-assistant/backend.env`) and `volumes: !override` (`/opt/hovnani-assistant/data`).
2. Verify locally:
   - `docker compose build`; for Dockerfile changes also `docker buildx build --platform linux/arm64 backend/`
     (and `frontend/`) only if arm ever comes back; today the instance is **t2.micro only** (x86, `linux/amd64`).
   - `docker compose config --quiet` (no root `.env` needed) and
     `ECR_REGISTRY=123456789012.dkr.ecr.us-east-1.amazonaws.com IMAGE_TAG=v0.0.0 docker compose -f docker-compose.yml -f docker-compose.prod.yml config --no-env-resolution`
     (check: no `build`, one env file, the `/opt` volume, port 80).
   - Shell scripts: `bash -n deploy/*.sh .github/scripts/*.sh` (and `uvx --from shellcheck-py shellcheck`).
     Workflows: valid YAML (`uvx --from actionlint-py actionlint`); every input used in `run:` goes through `env:`,
     never `${{ inputs.* }}` inline.
   - Files bundled by the deploy job (compose files, `deploy/deploy.sh`, `deploy/backup-sqlite.sh`,
     `deploy/Caddyfile`) must stay small (the job fails above 32 KB gzipped). A new server-side file must be added
     to the `tar` list in `deploy.yml`.
   - Smoke-test the local stack through :8080 (health, register + login, one chat answer, `/admin/review` API 403
     for a normal user, headers). Delete test users. Stop the local `uv run uvicorn` first (same SQLite file).
3. Update `docs/deploy-aws.md` (and `deploy/iam/README.md`, `README.md` if affected) in the same change.

### B. One-time setup / first deployment
Walk the user through "One-time setup in AWS" and "One-time setup in GitHub" in the guide, one step at a time,
waiting for confirmation after each: ECR repos, backup bucket,
instance role (`deploy/iam/instance-role-policy.json` + `AmazonSSMManagedInstanceCore`), security group **port 80
only**, instance (**t2.micro**, IMDSv2 hop limit 2, `deploy/bootstrap-ec2.sh` as user data, Elastic IP), OIDC
provider, deploy role (`github-deploy-role-trust.json` + `-policy.json` with the instance id), repository variables
(`AWS_DEPLOY_ROLE_ARN`, `AWS_REGION`, `EC2_INSTANCE_ID`, `APP_URL`, `TARGET_PLATFORM=linux/amd64`), `production`
environment, tag ruleset, the `BACKEND_ENV` environment secret (from `backend/.env.production.example`). Then the
first tag (it waits for SSM), `make_admin` on a test account. Remind every time: unencrypted, test accounts only.

### B2. Replacing the instance
Guide "Replacing the instance": fresh backup in S3, new t2.micro as in the setup, move the Elastic IP, stop the old
one, new instance id in the deploy role policy and `EC2_INSTANCE_ID`, deploy the current tag, restore the backup
with a presigned URL, then terminate the old instance.

### C. Release
1. Locally before: `uv run pytest`, `uv run ruff check .`, `npm run lint`, `npm run typecheck`, `docker compose build`.
   AI flow or prompt changes: the eval was run and logged in `docs/prompt-changes.md`.
2. New setting? It's in `backend/.env.example`, `backend/.env.production.example` and
   the line is in the `BACKEND_ENV` secret **before** the tag is pushed.
3. The user commits, merges to `main` and pushes the tag (only commit/tag/push when the user asks). Then read the
   Deploy run's output with them.

### D. Rollback
Run the Deploy workflow with the previous tag (`deploy-history.log`). It reuses the images in ECR, no rebuild.
If the bad release ran a migration, restore the backup `deploy.sh` took before it (guide "Backups") first.

### E. Change a production setting
Edit the environment secret `BACKEND_ENV` (paste the full text again), then run the Deploy workflow with the
**current** tag.

### F. Adding HTTPS
Guide "Adding HTTPS later": DNS A record -> Elastic IP, open 443 in the security group (keep 80),
`DOMAIN` + `ACME_EMAIL` in `BACKEND_ENV`, `COOKIE_SECURE=true` there, `APP_URL` = the https URL, redeploy the current tag, check the certificate
(`docker logs assistant-caddy-1`), redirect and `Secure` cookie.

### G. Troubleshooting
Use the table in the guide. Most common:
| Symptom | Cause |
|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | trust policy repo/tag/environment mismatch, OIDC provider missing |
| deploy: `not online in SSM after 10 minutes` | still booting (re-run), outbound internet, `AmazonSSMManagedInstanceCore`, `EC2_INSTANCE_ID` |
| `AccessDenied` on `ssm:SendCommand` | the deploy role policy still has the old instance id |
| `not healthy after 90s` | backend logs in the job output: settings validation, migration, data dir not owned by 10001 |
| login doesn't stick | `COOKIE_SECURE` must be `false` on http, `true` after HTTPS |
| answers "not covered", `NoCredentialsError` / `AccessDenied` in logs | instance role, IMDS hop limit 2, Bedrock statements vs ids |
| **HTTPS only:** no certificate | `docker logs assistant-caddy-1`: DNS, ports 80/443, `DOMAIN` |

## Rules
- **Outward-facing actions need explicit approval each time**: creating or changing AWS resources or parameters,
  running commands on the instance (including `aws ssm send-command`), running the Deploy workflow, pushing commits
  or tags, deleting images or backups. By default give the user the commands.
- **No AWS keys anywhere.** GitHub uses OIDC (`vars.AWS_DEPLOY_ROLE_ARN`), the instance uses its role. Non-secret
  ids go in GitHub *variables*; the only secret is `BACKEND_ENV`. Never put `AWS_PROFILE` or keys in it (deploy.sh refuses),
  and `docker-compose.local-aws.yml` is local only.
- **Secrets never go into git, images, logs, workflow output or chat**: `SECRET_KEY`, `.env` files, parameter
  values. `deploy.sh` prints setting *names* only; keep it that way. Committed IAM files keep their
  `<PLACEHOLDERS>`; never write real account ids, ARNs or resource ids into the repo.
- **Plain HTTP = test accounts only.** Never call the site ready for real users before HTTPS with
  `COOKIE_SECURE=true`.
- Production settings: `ENVIRONMENT=production`, every provider real, `ALLOW_GENERAL_ANSWERS=false`, a fresh
  SecureString `SECRET_KEY`, `COOKIE_SECURE` matching the scheme.
- Nothing is built or edited by hand on the server; every change ships as a tag. Never delete
  `/opt/hovnani-assistant/data`, `backups/`, or (after HTTPS) the `assistant_caddy_data` volume.
- `deploy.sh` always backs up before `up` (migrations); don't remove that.
- **Instance type: t2.micro only** (project rule). Never suggest or set another type without the user asking.
- Security group: 80 only now (80 + 443 after HTTPS); never SSH.
- One backend process (SQLite = one writer): no extra uvicorn workers or replicas.
- Not live while the emergency texts still have `[TODO: ...]` numbers (a prompt change: `prompt-change` skill).
- After every step: say what was checked, list what the user should verify, and stop for confirmation.
