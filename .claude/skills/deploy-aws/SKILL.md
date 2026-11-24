---
name: deploy-aws
description: Build, run, release, deploy, roll back or troubleshoot the Hovnani Assistant: local Docker Compose, and the GitHub Actions pipeline (version tag -> CI -> ECR -> SSM Run Command -> EC2, settings from SSM Parameter Store, plain HTTP on port 80 for now, optional Caddy HTTPS later, SQLite backups to S3). Use whenever a task touches Dockerfiles, docker-compose*.yml, frontend/nginx.conf, .github/workflows/, deploy/ (deploy.sh, bootstrap-ec2.sh, backup-sqlite.sh, iam/, parameters.example.md, Caddyfile), backend/.env.production.example, or asks to release, deploy, roll back, change a production setting, add HTTPS, check production, back up or restore the database.
---

# Deploying the Assistant (GitHub Actions -> ECR -> SSM -> EC2)

The full guide is `docs/deploy-aws.md` (one-time AWS + GitHub setup, release, rollback, settings, backups,
troubleshooting). Read it first, together with the files the task touches. This skill says which path to follow
and which rules must never be broken.

**Current state: plain HTTP on port 80** (no domain, `COOKIE_SECURE=false`). Unencrypted: test accounts only.
HTTPS (Caddy) is prepared in `docker-compose.https.yml`; `deploy.sh` turns it on when the server's
`/opt/hovnani-assistant/.env` sets `DOMAIN`.

```
git push origin vX.Y.Z -> deploy.yml: test (= ci.yml) -> build (OIDC, push to ECR: :vX.Y.Z and :<sha>)
  -> deploy (environment production): SSM AWS-RunShellScript on vars.EC2_INSTANCE_ID
     -> refresh /opt/hovnani-assistant/{docker-compose*.yml,deploy/} (inline tar from the tag)
     -> deploy/deploy.sh vX.Y.Z: backend.env from Parameter Store /hovnani-assistant/prod/, backup,
        ECR pull, compose up -d, /api/health within 90 s, CURRENT_TAG, keep last 3 image tags
```

| What | How |
|---|---|
| local, fake providers | `docker compose up -d --build` -> http://localhost:8080 |
| local, real Bedrock | `docker compose -f docker-compose.yml -f docker-compose.local-aws.yml up -d --build` (`AWS_PROFILE` in the shell or root `.env`, a profile that exists, e.g. `default`) |
| release | `git tag vX.Y.Z && git push origin vX.Y.Z` |
| rollback / redeploy / apply a changed setting | Actions -> Deploy -> Run workflow (from `main`) with the tag |
| server health | `curl -s http://<Elastic IP>/api/health` (after HTTPS: `https://<DOMAIN>/api/health`) |
| server logs (Session Manager) | `docker logs --tail 200 assistant-backend-1`, `cat /opt/hovnani-assistant/CURRENT_TAG` |

## Pick the path

### A. Changing Docker, compose, workflow or deploy files
1. Make the change. Keep `frontend/nginx.conf` rules: `/api/` keeps the prefix, `proxy_buffering off`, the three
   security headers repeated in every `location` that sets `add_header`, SPA fallback, `/assets/` immutable cache.
   `docker-compose.prod.yml` must keep `build: !reset null`, ECR `image:` with `${ECR_REGISTRY}`/`${IMAGE_TAG}`,
   `env_file: !override` (`/opt/hovnani-assistant/backend.env`) and `volumes: !override` (`/opt/hovnani-assistant/data`).
2. Verify locally:
   - `docker compose build`; for Dockerfile changes also `docker buildx build --platform linux/arm64 backend/`
     (and `frontend/`): the instance may be a t4g.
   - `docker compose config --quiet` (no root `.env` needed) and
     `ECR_REGISTRY=123456789012.dkr.ecr.us-east-1.amazonaws.com IMAGE_TAG=v0.0.0 docker compose -f docker-compose.yml -f docker-compose.prod.yml config --no-env-resolution`
     (check: no `build`, one env file, the `/opt` volume, port 80).
   - Shell scripts: `bash -n deploy/*.sh` (and `shellcheck` if available). Workflows: valid YAML; every input used
     in `run:` goes through `env:`, never `${{ inputs.* }}` inline.
   - Files bundled by the deploy job (compose files, `deploy/deploy.sh`, `deploy/backup-sqlite.sh`,
     `deploy/Caddyfile`) must stay small (the job fails above 32 KB gzipped). A new server-side file must be added
     to the `tar` list in `deploy.yml`.
   - Smoke-test the local stack through :8080 (health, register + login, one chat answer, `/admin/review` API 403
     for a normal user, headers). Delete test users. Stop the local `uv run uvicorn` first (same SQLite file).
3. Update `docs/deploy-aws.md` (and `deploy/iam/README.md`, `README.md` if affected) in the same change.

### B. One-time setup / first deployment
Walk the user through "One-time setup in AWS" and "One-time setup in GitHub" in the guide, one step at a time,
waiting for confirmation after each: ECR repos, backup bucket, Parameter Store (`deploy/parameters.example.md`),
instance role (`deploy/iam/instance-role-policy.json` + `AmazonSSMManagedInstanceCore`), security group **port 80
only**, instance (IMDSv2 hop limit 2, `deploy/bootstrap-ec2.sh`, Elastic IP, SSM agent online), OIDC provider,
deploy role (`github-deploy-role-trust.json` + `-policy.json`), GitHub variables, `production` environment, tag
ruleset. Existing manual instance: "Moving from the manual setup". Then the first tag, `make-admin` on a test
account. Remind every time: unencrypted, test accounts only.

### C. Release
1. Locally before: `uv run pytest`, `uv run ruff check .`, `npm run lint`, `npm run typecheck`, `docker compose build`.
   AI flow or prompt changes: the eval was run and logged in `docs/prompt-changes.md`.
2. New setting? It's in `backend/.env.example`, `backend/.env.production.example` and
   `deploy/parameters.example.md`, and the user created the parameter **before** the tag is pushed.
3. The user commits, merges to `main` and pushes the tag (only commit/tag/push when the user asks). Then read the
   Deploy run's output with them.

### D. Rollback
Run the Deploy workflow with the previous tag (`deploy-history.log`). It reuses the images in ECR, no rebuild.
If the bad release ran a migration, restore the backup `deploy.sh` took before it (guide "Backups") first.

### E. Change a production setting
Change the parameter in Parameter Store, then run the Deploy workflow with the **current** tag.

### F. Adding HTTPS
Guide "Adding HTTPS later": DNS A record -> Elastic IP, open 443 (keep 80), `DOMAIN` + `ACME_EMAIL` in
`/opt/hovnani-assistant/.env`, parameter `COOKIE_SECURE=true`, redeploy the current tag, check the certificate
(`docker logs assistant-caddy-1`), redirect and `Secure` cookie.

### G. Troubleshooting
Use the table in the guide. Most common:
| Symptom | Cause |
|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | trust policy repo/tag/environment mismatch, OIDC provider missing |
| deploy step `Undeliverable` / times out | SSM agent offline: `AmazonSSMManagedInstanceCore`, outbound internet, instance id/region |
| `no parameters under /hovnani-assistant/prod/` | wrong region/path, missing `ssm:GetParametersByPath` |
| `not healthy after 90s` | backend logs in the job output: settings validation, migration, data dir not owned by 10001 |
| login doesn't stick | `COOKIE_SECURE` must be `false` on http, `true` after HTTPS |
| answers "not covered", `NoCredentialsError` / `AccessDenied` in logs | instance role, IMDS hop limit 2, Bedrock statements vs ids |
| **HTTPS only:** no certificate | `docker logs assistant-caddy-1`: DNS, ports 80/443, `DOMAIN` |

## Rules
- **Outward-facing actions need explicit approval each time**: creating or changing AWS resources or parameters,
  running commands on the instance (including `aws ssm send-command`), running the Deploy workflow, pushing commits
  or tags, deleting images or backups. By default give the user the commands.
- **No AWS keys anywhere.** GitHub uses OIDC (`vars.AWS_DEPLOY_ROLE_ARN`), the instance uses its role. Non-secret
  ids go in GitHub *variables*; there are no GitHub secrets. Never add `AWS_PROFILE` or keys to Parameter Store,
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
- Security group: 80 only now (80 + 443 after HTTPS); never SSH.
- One backend process (SQLite = one writer): no extra uvicorn workers or replicas.
- Not live while the emergency texts still have `[TODO: ...]` numbers (a prompt change: `prompt-change` skill).
- After every step: say what was checked, list what the user should verify, and stop for confirmation.
