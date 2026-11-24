# Deploying on AWS (GitHub Actions → ECR → SSM → EC2)

The Assistant runs on one EC2 instance with Docker Compose. Nobody builds or edits files on the server: a
**version tag** starts the pipeline, and the server only pulls released images.

```
git push origin v1.4.0
   │
   ▼  GitHub Actions  .github/workflows/deploy.yml
 test (same checks as CI) ─▶ build (OIDC → ECR: backend + frontend images, tags v1.4.0 and <commit sha>)
                                      │
                                      ▼  deploy  (environment "production", optional reviewer)
                     SSM Run Command on the instance: refresh compose files + scripts, run deploy/deploy.sh v1.4.0
                                      │
                                      ▼  EC2  /opt/hovnani-assistant
          backend.env ◀── Parameter Store /hovnani-assistant/prod/*      backup ─▶ S3
          docker compose pull + up -d   ─▶ wait for /api/health (90 s)   ─▶ CURRENT_TAG

Internet ──80──▶ frontend (nginx: React app, /api/ proxy) ──▶ backend (FastAPI + SQLite) ──instance role──▶ Bedrock
```

> **Warning: the site is plain HTTP for now, so traffic is unencrypted.** Passwords, the session cookie and every
> chat message cross the internet in clear text. Use **test accounts only**: no real users, no real family
> details, never a password used anywhere else. Add HTTPS ([Adding HTTPS later](#adding-https-later)) before
> anyone real signs up.

No AWS keys exist anywhere: GitHub uses **OIDC** to assume a deploy role, and the instance uses its **instance
role**. Settings and secrets live in **Parameter Store** and never pass through GitHub.

| File | What |
|---|---|
| `.github/workflows/ci.yml` | on push to `main` and pull requests: backend (uv, ruff, pytest) + frontend (npm ci, lint, typecheck, build) |
| `.github/workflows/deploy.yml` | on tag `v*.*.*`: test → build + push to ECR → deploy via SSM. Run by hand with a tag = rollback / redeploy |
| `deploy/deploy.sh` | runs on the instance: `backend.env` from Parameter Store, backup, ECR pull, `up -d`, health check, `CURRENT_TAG`, image cleanup |
| `deploy/bootstrap-ec2.sh` | once per instance: Docker, Compose plugin, AWS CLI, cron, `/opt/hovnani-assistant/{data,backups}`, swap |
| `deploy/backup-sqlite.sh` | consistent SQLite backup on the instance, uploaded to S3 (before every deploy + nightly) |
| `deploy/iam/` | IAM policies with placeholders, explained in `deploy/iam/README.md` |
| `deploy/parameters.example.md` | the Parameter Store names, types and a CLI script to create them |
| `docker-compose.yml` | local: builds from source, http://localhost:8080 |
| `docker-compose.prod.yml` | server: ECR images `${ECR_REGISTRY}/…:${IMAGE_TAG}`, `/opt/hovnani-assistant/backend.env`, data in `/opt/hovnani-assistant/data`, port 80, restarts, log rotation |
| `docker-compose.https.yml`, `deploy/Caddyfile` | later HTTPS step (Caddy), not active |
| `docker-compose.local-aws.yml` | **local only**: your `~/.aws` profile for Bedrock |

On the instance, `/opt/hovnani-assistant/` holds: `docker-compose*.yml` and `deploy/` (refreshed by every deploy),
`backend.env` (written by every deploy, mode 600), `data/assistant.db` (the database), `backups/`, `CURRENT_TAG`,
`deploy-history.log`, and optionally `.env` (backups bucket, later the HTTPS domain).

## Local test

Run these in the repo root (needs Docker Desktop). Same images as production, built from source.

```bash
docker compose build
docker compose up -d                                   # fake providers or whatever backend/.env says
# with real Bedrock from your machine (AWS_PROFILE in your shell or in the root .env, e.g. default):
docker compose -f docker-compose.yml -f docker-compose.local-aws.yml up -d --build
docker compose exec backend python -m app.cli make-admin you@example.com   # after registering
docker compose logs -f backend
docker compose down
```

Open http://localhost:8080. Docker uses the same `backend/.env` and `backend/data/` as `uv run`, so stop the local
uvicorn first (two writers on one SQLite file). `COOKIE_SECURE=false` locally (http).

**`AWS_PROFILE` must name a profile that really exists in `~/.aws/config`.** With `uv run`, an `AWS_PROFILE` line in
`backend/.env` has no effect (the settings don't export it, so boto3 uses `[default]`). Docker's `env_file` *does*
export it, and a missing profile makes every Bedrock call fail with `ProfileNotFound` ("not covered" answers).

## One-time setup in AWS

Use one **deploy region** for ECR, Parameter Store and the instance (`vars.AWS_REGION`). Bedrock may be in another
region (the `AWS_REGION` *setting*). Fill the placeholders in `deploy/iam/*.json` as `deploy/iam/README.md` says.

1. **ECR repositories**: ECR → Create repository, twice: `hovnani-assistant-backend` and
   `hovnani-assistant-frontend`. Tag immutability **on** (a released tag can't be overwritten), scan on push on.
   Lifecycle rule: expire untagged images after 7 days; keep the last 20 images tagged `v`.
2. **Backup bucket**: S3 → Create bucket, e.g. `<org>-assistant-backups`, **separate from the knowledge bucket**.
   Block all public access on, default encryption on. Optional lifecycle: delete `assistant/` after 90 days.
3. **Parameter Store**: create every `/hovnani-assistant/prod/*` parameter, as in `deploy/parameters.example.md`
   (`SECRET_KEY` as SecureString, `COOKIE_SECURE=false` while plain HTTP).
4. **Instance role**: IAM → Policies → Create → JSON → `deploy/iam/instance-role-policy.json` (filled in) → name
   `hovnani-assistant-instance`. IAM → Roles → Create → *AWS service / EC2* → attach that policy **and**
   `AmazonSSMManagedInstanceCore` → name `hovnani-assistant-ec2`.
5. **Bedrock model access**: the model is enabled in the Bedrock region (and the regions a `us.`/`eu.` profile
   routes to).
6. **Security group** `hovnani-assistant-web`: inbound **TCP 80** from `0.0.0.0/0` (and `::/0`) **only**. No 443
   until HTTPS, **no 22** (Session Manager and SSM Run Command don't need it). Outbound: all.
7. **EC2 instance**:
   - **New instance**: Amazon Linux 2023, `t3.small` (x86; GitHub var `TARGET_PLATFORM=linux/amd64`) or
     `t4g.small` (ARM; `TARGET_PLATFORM=linux/arm64`), no key pair, security group above, **20–30 GB gp3**,
     IAM instance profile `hovnani-assistant-ec2`, Metadata: IMDSv2 required, **hop limit 2** (containers need
     it to get the role's credentials). Advanced → **User data**: paste `deploy/bootstrap-ec2.sh`.
   - **The existing instance**: Actions → Security → Modify IAM role → `hovnani-assistant-ec2`; Actions → Instance
     settings → Modify instance metadata options → IMDSv2 required, hop limit 2; swap its security group for the
     one above. Then Connect → **Session Manager**, `sudo -i`, create `/root/bootstrap-ec2.sh` with the contents of
     `deploy/bootstrap-ec2.sh` (e.g. `cat > /root/bootstrap-ec2.sh`, paste, Ctrl-D) and run `bash /root/bootstrap-ec2.sh`.
     If it still has the old manual setup, see [Moving from the manual setup](#moving-from-the-manual-setup).
   - **Elastic IP**: allocate and associate. The app will be at `http://<Elastic IP>`.
   - Check in Systems Manager → Fleet Manager that the instance is **Online** (the SSM agent is connected).
8. **GitHub OIDC provider** (once per account): IAM → Identity providers → Add → OpenID Connect → URL
   `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
9. **Deploy role**: IAM → Roles → Create → *Custom trust policy* → `deploy/iam/github-deploy-role-trust.json`
   (filled in: account id, `<GITHUB_OWNER>/<GITHUB_REPO>`) → add an inline policy from
   `deploy/iam/github-deploy-role-policy.json` (filled in) → name `hovnani-assistant-github-deploy`. Copy its ARN.
10. **Backups cron** (in Session Manager, as root, once): create `/opt/hovnani-assistant/.env` with
    `BACKUP_BUCKET=<bucket>` (mode 600), and `crontab -e`:
    ```
    15 3 * * * bash /opt/hovnani-assistant/deploy/backup-sqlite.sh >> /var/log/assistant-backup.log 2>&1
    ```
    The script arrives with the first deployment.
11. **Budget alert**: Billing → Budgets → monthly cost budget with email alerts (50 / 80 / 100 %).

## One-time setup in GitHub

1. **Repository variables** (Settings → Secrets and variables → Actions → *Variables*; ids aren't secrets, and
   there are **no** secrets to add):

   | Variable | Value |
   |---|---|
   | `AWS_DEPLOY_ROLE_ARN` | ARN of `hovnani-assistant-github-deploy` |
   | `AWS_REGION` | the deploy region (ECR, Parameter Store, instance) |
   | `EC2_INSTANCE_ID` | `i-…` |
   | `TARGET_PLATFORM` | `linux/amd64` (t3) or `linux/arm64` (t4g); default `linux/amd64` |

2. **Environment** `production` (Settings → Environments → New): optionally **Required reviewers** (a person
   approves every deploy); **Deployment branches and tags** → *Selected*: tag `v*.*.*` and branch `main`
   (a rollback is started from `main`).
3. **Protect release tags**: Settings → Rules → Rulesets → New *tag* ruleset for `v*`: restrict creation,
   update and deletion to maintainers. Whoever can push a `v*` tag can build a release.
4. **Branch protection** for `main` (optional, recommended): require the CI checks to pass before merging.

## Release

```bash
git checkout main && git pull
git tag v1.4.0            # semantic version: vMAJOR.MINOR.PATCH
git push origin v1.4.0
```

Actions → **Deploy** shows the run: checks → images → (approval) → deploy. The deploy step prints the server
output (settings names, backup, pull, health) and fails if the instance isn't healthy within 90 s. Then open
`http://<Elastic IP>` and check `curl -s http://<Elastic IP>/api/health` → `{"status":"ok"}`.

First deployment only: register a **test** account in the browser, then make it an admin in Session Manager:

```bash
sudo docker exec assistant-backend-1 python -m app.cli make-admin <email>
```

## Rollback

Actions → **Deploy** → *Run workflow* (from `main`) → **tag** = the previous release (see
`/opt/hovnani-assistant/deploy-history.log` or the Releases/tags list). It skips tests and the build and deploys
the images already in ECR, with that tag's compose files.

Migrations only go forward. If the bad release added one, the old code may not run on the new schema: restore the
backup `deploy.sh` made right before the bad deploy (see [Backups](#backups)), then roll back.

## Change a setting

1. Change the parameter (`deploy/parameters.example.md`), e.g.
   `aws ssm put-parameter --region <deploy region> --name /hovnani-assistant/prod/RETRIEVE_TOP_K --type String --overwrite --value 8`
2. Actions → **Deploy** → *Run workflow* → tag = the **current** release (`CURRENT_TAG`). `deploy.sh` rewrites
   `backend.env` and compose recreates the backend because its environment changed.

A new setting in the code also needs: `backend/.env.example` + `backend/.env.production.example` +
`deploy/parameters.example.md`, and the parameter created **before** the release is deployed.

## Backups

`deploy/backup-sqlite.sh` makes a consistent copy with SQLite's backup API (safe while the app runs), checks it
with `PRAGMA integrity_check`, gzips it to `/opt/hovnani-assistant/backups/`, keeps the last 14 and uploads it to
`s3://$BACKUP_BUCKET/assistant/`. It runs **before every deployment** and nightly by cron.

Restore (Session Manager, as root; a local copy, or download one with credentials that can read the bucket):

```bash
cd /opt/hovnani-assistant
docker stop assistant-backend-1
gunzip -c backups/assistant-<stamp>.db.gz > data/assistant.db
chown 10001:10001 data/assistant.db
docker start assistant-backend-1
```

## Logs and status (Session Manager)

```bash
cat /opt/hovnani-assistant/CURRENT_TAG; tail /opt/hovnani-assistant/deploy-history.log
docker ps                                   # health of both containers
docker logs -f --tail 200 assistant-backend-1
docker logs --tail 100 assistant-frontend-1
tail /var/log/assistant-backup.log
```

Logs rotate at 10 MB × 3 files per container. Plain `docker` commands are easiest on the server; `docker compose`
there needs `ECR_REGISTRY` and `IMAGE_TAG` set, which `deploy.sh` does.

## Moving from the manual setup

If the instance was set up by hand before (repo in `/opt/assistant`, database in `/opt/assistant/backend/data`):

```bash
sudo -i
cd /opt/assistant && docker compose -f docker-compose.yml -f docker-compose.prod.yml down
bash /root/bootstrap-ec2.sh                         # creates /opt/hovnani-assistant/...
cp -a /opt/assistant/backend/data/assistant.db /opt/hovnani-assistant/data/
chown -R 10001:10001 /opt/hovnani-assistant/data
```

Create the Parameter Store values from the old `/opt/assistant/backend/.env` (same names), then release a tag.
When the new deployment works, delete `/opt/assistant` (and the git credentials in `~/.git-credentials`).

## Adding HTTPS later

1. **Domain + DNS**: an **A record** `assistant.example.org` → the Elastic IP; wait until `nslookup` shows it.
2. **Security group**: add inbound **TCP 443** (keep 80: certificate check and http→https redirect). Still no 22.
3. **On the instance**: add to `/opt/hovnani-assistant/.env`: `DOMAIN=assistant.example.org` and
   `ACME_EMAIL=<email>`. `deploy.sh` then adds `docker-compose.https.yml` (Caddy on 80/443) by itself.
4. **Parameter**: `/hovnani-assistant/prod/COOKIE_SECURE` = `true`.
5. **Redeploy**: Actions → Deploy → Run workflow with the current tag. The output shows `HTTPS on`.
6. Check: `curl -s https://assistant.example.org/api/health`, http redirects to https, the `session` cookie is
   `Secure` in DevTools, and `docker logs assistant-caddy-1` says the certificate was obtained. Everyone logs in
   again. Never delete the `assistant_caddy_data` volume (Let's Encrypt rate-limits new certificates).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| build or deploy job: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | trust policy: wrong `<GITHUB_OWNER>/<GITHUB_REPO>`, tag isn't `v…`, or the deploy job's environment isn't named `production`; OIDC provider missing |
| `AccessDenied` on ECR push / `ssm:SendCommand` | deploy role policy: repository names, region, account, instance id |
| deploy waits, then `Undeliverable` / `InvalidInstanceId` | the SSM agent isn't online: instance role lacks `AmazonSSMManagedInstanceCore`, no outbound internet, wrong `EC2_INSTANCE_ID` / region |
| `X is not in ECR (was this tag ever released?)` | rollback to a tag whose images were never built or were expired by the lifecycle rule |
| `no parameters under /hovnani-assistant/prod/` / `SECRET_KEY is missing` | Parameter Store values in another region or path; instance role lacks `ssm:GetParametersByPath` |
| `AccessDeniedException ... kms` | SecureString with a customer-managed key: add the KMS statement with that key |
| ECR login / pull denied on the instance | instance role lacks the ECR statements, or IMDS hop limit 1 (containers and docker get no credentials) |
| `not healthy after 90s` + backend logs | settings validation (`ENVIRONMENT=production refuses…`), migration error, `/app/data is not writable` (`chown 10001:10001 /opt/hovnani-assistant/data`). Fix, then redeploy or roll back |
| login doesn't stick (back to /login) | on plain http `COOKIE_SECURE` must be `false`; after HTTPS `true` |
| site not reachable on `http://<Elastic IP>` | security group lacks 80, Elastic IP not associated, `docker ps` doesn't show `0.0.0.0:80->80` |
| every answer "not covered", logs show `NoCredentialsError` / `AccessDeniedException` | instance role / IMDS hop limit; Bedrock statements don't match the model, guardrail or KB ids; model access not enabled |
| `ThrottlingException` | Bedrock quotas (Service Quotas) |
| backup fails | `/var/log/assistant-backup.log`: `BACKUP_BUCKET`, `s3:PutObject` on `assistant/*` |
| HTTPS: no certificate | `docker logs assistant-caddy-1`: DNS not pointing at the Elastic IP yet, 80/443 closed, wrong `DOMAIN` |

The SSM output in the Actions log is cut at 24000 characters; the full history is in Systems Manager → Run
Command → Command history.

## Before going live

- [ ] **HTTPS is required before real users** ([Adding HTTPS later](#adding-https-later)), with `COOKIE_SECURE=true`.
      Plain HTTP is for test accounts only.
- [ ] **Emergency numbers filled in**: `backend/app/ai/prompts/emergency_hy.md` and `emergency_en.md` still have
      `[TODO: …]` placeholders. This is a prompt change, so follow the `prompt-change` skill (bump the version, log it).
- [ ] Parameter Store: `ENVIRONMENT=production`, all providers real, `ALLOW_GENERAL_ANSWERS=false`, no
      `AWS_PROFILE` / keys, a fresh `SECRET_KEY` (SecureString, not the development one).
- [ ] The evaluation passes against the production settings (`docs/validation.md`), especially the safety cases.
- [ ] Security group: 80 (+ 443 after HTTPS) only, no 22, no key pair. IMDSv2 required, hop limit 2.
- [ ] GitHub: `production` environment with a required reviewer, `v*` tag ruleset, no AWS secrets in the repo.
- [ ] **Budget alert** set; **Bedrock quotas** (Service Quotas → Amazon Bedrock, requests/tokens per minute for the
      model and the cross-region profile) fit the expected traffic. The baseline evaluation already hit throttling.
- [ ] A backup is in S3 and a restore was tried once; a rollback was tried once.
- [ ] An admin account exists (`make-admin`) and `/admin/review` opens.
- [ ] Test accounts from the HTTP phase are removed, or their passwords changed.
