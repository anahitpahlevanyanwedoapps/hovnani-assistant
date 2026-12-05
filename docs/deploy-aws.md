# Deploying on AWS (GitHub Actions → ECR → SSM → EC2)

The Assistant runs on one small EC2 instance (**t2.micro only**) with Docker Compose. Nobody builds, edits or logs in
on the server: a **version tag** starts the pipeline, and the server only pulls released images. The AWS resources
(instance, Elastic IP, security group, roles, ECR repositories, backup bucket) are created once by hand
([One-time setup in AWS](#one-time-setup-in-aws)).

```
git push origin v1.4.0
   │
   ▼  GitHub Actions  .github/workflows/deploy.yml
 test (same checks as CI) ─▶ build (OIDC → ECR: backend + frontend images, tags v1.4.0 and <commit sha>)
                                      │
                                      ▼  deploy  (environment "production", optional reviewer)
          0. wait until vars.EC2_INSTANCE_ID is online in SSM (a new instance: while its user data runs)
          1. SSM: ask the instance for its public key (its key pair is created there on first use)
          2. encrypt the secret BACKEND_ENV with it
          3. SSM: send compose files + scripts of the tag + the encrypted settings, run deploy/deploy.sh v1.4.0
          4. print vars.APP_URL
                                      │
                                      ▼  EC2  /opt/hovnani-assistant
          decrypt → backend.env (600)   backup → S3   docker compose pull + up -d   /api/health (90 s)   CURRENT_TAG

Internet ──80──▶ frontend (nginx: React app, /api/ proxy) ──▶ backend (FastAPI + SQLite) ──instance role──▶ Bedrock
```

> **Warning: the site is plain HTTP for now, so traffic is unencrypted.** Passwords, the session cookie and every
> chat message cross the internet in clear text. Use **test accounts only**: no real users, no real family
> details, never a password used anywhere else. Add HTTPS ([Adding HTTPS later](#adding-https-later)) before
> anyone real signs up.

No AWS keys exist anywhere: GitHub assumes a deploy role with **OIDC**, and the instance uses its **instance
role**. The production settings are one GitHub secret, **`BACKEND_ENV`**. The workflow encrypts it with the
instance's own public key before it goes into the SSM command, so the SSM command history (readable by anyone
with SSM access in the account) never shows it in plain text.

| File | What |
|---|---|
| `.github/workflows/ci.yml` | on push to `main` and pull requests: backend (uv, ruff, pytest) + frontend (npm ci, lint, typecheck, build) |
| `.github/workflows/deploy.yml` | on tag `v*.*.*`: test → build + push to ECR → deploy via SSM. Run by hand with a tag = rollback / redeploy / apply changed settings |
| `.github/scripts/ssm-run.sh` | sends an SSM command, waits, prints the server output, fails if it failed |
| `deploy/deploy.sh` | on the instance: decrypt the settings into `backend.env`, backup, ECR pull, `up -d`, health check, `CURRENT_TAG`, backup cron, image cleanup |
| `deploy/bootstrap-ec2.sh` | the instance's user data (first boot): Docker, Compose plugin, AWS CLI, cron, openssl, `/opt/hovnani-assistant/{data,backups}`, swap |
| `deploy/backup-sqlite.sh` | consistent SQLite backup on the instance, uploaded to S3 (before every deploy + nightly) |
| `deploy/iam/` | IAM policies with placeholders, explained in `deploy/iam/README.md` |
| `backend/.env.production.example` | template for the `BACKEND_ENV` secret |
| `docker-compose.yml` | local: builds from source, http://localhost:8080 |
| `docker-compose.prod.yml` | server: ECR images `${ECR_REGISTRY}/…:${IMAGE_TAG}`, `/opt/hovnani-assistant/backend.env`, data in `/opt/hovnani-assistant/data`, port 80, restarts, log rotation |
| `docker-compose.https.yml`, `deploy/Caddyfile` | later HTTPS step (Caddy), not active |
| `docker-compose.local-aws.yml` | **local only**: your `~/.aws` profile for Bedrock |

On the instance, `/opt/hovnani-assistant/` holds: `docker-compose*.yml` and `deploy/` (refreshed by every deploy),
`backend.env` (written by every deploy, mode 600), `deploy-key.pem` (the instance's private key, mode 600; never
leaves the instance), `data/assistant.db` (the database), `backups/`, `CURRENT_TAG`, `deploy-history.log`.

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

One **deploy region** for ECR and the instance (`vars.AWS_REGION`); Bedrock may be in another region (the
`AWS_REGION` *setting*). Fill the placeholders in `deploy/iam/*.json` as `deploy/iam/README.md` says. The user
doing this needs IAM, EC2, ECR and S3 rights; it does **not** need SSM or CloudFormation.

1. **ECR repositories** `hovnani-assistant-backend` and `hovnani-assistant-frontend`: tag immutability **on**, scan
   on push. Lifecycle: expire untagged images after 7 days, keep the last 20 images.
2. **Backup bucket**, e.g. `hovnani-assistant-backups-<account>`, **separate from the knowledge bucket**: block all
   public access, default encryption, lifecycle "delete `assistant/` after 90 days".
3. **Instance role** `hovnani-assistant-ec2` (trusted entity: EC2) with an inline policy from
   `deploy/iam/instance-role-policy.json` (filled in) **and** the managed policy `AmazonSSMManagedInstanceCore`;
   an instance profile with the same name containing the role.
4. **Bedrock model access**: the model is enabled in the Bedrock region (and the regions a `us.`/`eu.` profile
   routes to).
   Only with `RERANK_PROVIDER=bedrock`: also **Cohere Rerank 3.5** (`cohere.rerank-v3-5:0`; available in us-east-1,
   us-west-2, eu-central-1, ca-central-1, ap-northeast-1). The policy's two rerank statements (`bedrock:Rerank` on
   `*`, as AWS requires, and `bedrock:InvokeModel` on the rerank model) are needed for it; your **local IAM user**
   (eval runs, `docker-compose.local-aws.yml`) needs the same two. Cohere is a Marketplace model: whoever enables
   it the first time needs `aws-marketplace:ViewSubscriptions` / `aws-marketplace:Subscribe` (an admin in the
   console, not the instance role). Without access, every rerank call is AccessDenied: the app logs a hint, uses
   the vector order and flags `rerank_error`. `RERANK_PROVIDER=llm` needs none of this: it calls the router /
   answer model, which the policy already allows.
5. **Security group** `hovnani-assistant-web`: inbound **TCP 80** from `0.0.0.0/0` (and `::/0`) **only**. No 443
   until HTTPS, **no 22** (nothing logs in on the server). Outbound: all.
6. **EC2 instance**: **t2.micro** (project rule: no other type; x86 → `TARGET_PLATFORM=linux/amd64`), Amazon Linux
   2023, no key pair, the security group above, **20 GB gp3** (encrypted), instance profile `hovnani-assistant-ec2`,
   metadata **IMDSv2 required, hop limit 2** (containers need it for the role's credentials), CPU credits
   **standard**, **user data** = `deploy/bootstrap-ec2.sh`, tags `Name` and `Project` = `hovnani-assistant`. Then
   allocate an **Elastic IP** and associate it. The app will be at `http://<Elastic IP>`. CLI equivalent (AMI =
   newest `al2023-ami-2023.*-kernel-6.*-x86_64` owned by `amazon`):

   ```bash
   aws ec2 run-instances --image-id <ami> --instance-type t2.micro --subnet-id <default subnet> \
     --security-group-ids <sg> --iam-instance-profile Name=hovnani-assistant-ec2 \
     --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2,HttpEndpoint=enabled \
     --credit-specification CpuCredits=standard \
     --block-device-mappings '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":20,"VolumeType":"gp3","Encrypted":true}}]' \
     --user-data file://deploy/bootstrap-ec2.sh \
     --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=hovnani-assistant},{Key=Project,Value=hovnani-assistant}]'
   aws ec2 associate-address --allocation-id <eipalloc> --instance-id <i-…> --allow-reassociation
   ```
7. **GitHub OIDC provider** (once per account; may already exist): IAM → Identity providers → OpenID Connect →
   `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
8. **Deploy role** `hovnani-assistant-github-deploy`: trust policy `deploy/iam/github-deploy-role-trust.json` and
   inline policy `deploy/iam/github-deploy-role-policy.json` (filled in: account, repository, **instance id**).
9. **Budget alert**: Billing → Budgets → monthly cost budget with email alerts. Bedrock calls are never free.

## One-time setup in GitHub

1. **Repository variables** (Settings → Secrets and variables → Actions → *Variables*; repository level, not
   environment level):

   | Variable | Value |
   |---|---|
   | `AWS_DEPLOY_ROLE_ARN` | `arn:aws:iam::<account>:role/hovnani-assistant-github-deploy` |
   | `AWS_REGION` | the deploy region, e.g. `us-east-1` |
   | `EC2_INSTANCE_ID` | `i-…` |
   | `APP_URL` | `http://<Elastic IP>` (printed at the end of every deploy) |
   | `TARGET_PLATFORM` | `linux/amd64` (t2.micro; the default) |

2. **Environment** `production` (Settings → Environments → New environment):
   - **Environment secret `BACKEND_ENV`**: the whole production settings file, made from
     `backend/.env.production.example` (`ENVIRONMENT=production`, a fresh long `SECRET_KEY`, real providers and ids,
     `COOKIE_SECURE=false` while plain HTTP, `BACKUP_BUCKET`). No AWS keys or `AWS_PROFILE` (they are refused).
     With the GitHub CLI: `gh secret set BACKEND_ENV --env production -f <file>`.
   - Optional **Required reviewers** (a person approves every deploy).
   - **Deployment branches and tags** → *Selected*: tag `v*.*.*` and branch `main` (a rollback is started from `main`).
3. **Protect release tags**: Settings → Rules → Rulesets → new *tag* ruleset for `v*`, so only maintainers can create
   release tags.
4. Optional: branch protection for `main` that requires the CI checks.

## Release

```bash
git checkout main && git pull
git tag v1.4.0            # semantic version: vMAJOR.MINOR.PATCH
git push origin v1.4.0
```

Actions → **Deploy** shows the run: checks → images → (approval) → deploy. The deploy job waits up to 10 minutes for
the instance to be online in SSM (a fresh instance is still running its user data), prints the server output
(setting *names*, backup, pull, health) and fails if the instance isn't healthy within 90 s. The last step prints
`APP_URL`; `curl -s http://<Elastic IP>/api/health` → `{"status":"ok"}`.

First deployment only: register a **test** account in the browser, then make it an admin. Nobody logs in on the
server, so the pipeline does it: Actions → **Deploy** → *Run workflow* → tag = the current release,
**make_admin** = the account's email. It redeploys the same release and then runs `make-admin` (the email is
visible in the SSM command history).

## Rollback

Actions → **Deploy** → *Run workflow* (from `main`) → **tag** = the previous release. It skips tests and the build
and deploys the images already in ECR, with that tag's compose files and the **current** `BACKEND_ENV`.

Migrations only go forward. If the bad release added one, the old code may not run on the new schema: restore the
backup `deploy.sh` made right before the bad deploy (see [Backups](#backups)), then roll back.

## Change a setting

1. Edit the environment secret `BACKEND_ENV` (Settings → Environments → production). GitHub never shows the old
   value, so keep the source text somewhere safe (e.g. a password manager), edit it there and paste it again.
2. Actions → **Deploy** → *Run workflow* → tag = the **current** release. `deploy.sh` rewrites `backend.env` and
   compose recreates the backend because its environment changed.

A new setting in the code also needs: `backend/.env.example` + `backend/.env.production.example`, and the line added
to `BACKEND_ENV` **before** the release is deployed.

## Replacing the instance

The database lives on the instance's disk. To move to a new instance (new OS image, broken instance, ...):

1. Fresh backup: run *Deploy* with the current tag (it backs up first), check
   `aws s3 ls s3://<BACKUP_BUCKET>/assistant/ | tail -n 3`.
2. Launch the new t2.micro exactly as in [One-time setup in AWS](#one-time-setup-in-aws) step 6, move the Elastic
   IP to it (`associate-address --allow-reassociation`), **stop** (don't terminate yet) the old one.
3. Deploy role policy: replace the instance id in `RunShellScriptOnTheAssistantInstanceOnly`. GitHub variable
   `EC2_INSTANCE_ID` = the new id.
4. Run *Deploy* with the current tag (it waits for SSM), then restore the backup (next section).
5. Check the site, then terminate the old instance.

### Restore a backup on a new instance

The instance role can only *upload* backups, not read them, so an admin hands the file over with a short-lived
presigned URL. Locally, with your own AWS credentials:

```bash
aws s3 ls s3://<BACKUP_BUCKET>/assistant/ | tail -n 5
aws s3 presign s3://<BACKUP_BUCKET>/assistant/assistant-<stamp>.db.gz --expires-in 600
```

Then, within 10 minutes, as root on the instance (Systems Manager → Session Manager, or Run Command
`AWS-RunShellScript` on the instance id):

```
cd /opt/hovnani-assistant && docker stop assistant-backend-1
curl -fsSL '<presigned URL>' -o /tmp/restore.db.gz
gunzip -c /tmp/restore.db.gz > data/assistant.db && chown 10001:10001 data/assistant.db && rm /tmp/restore.db.gz
docker start assistant-backend-1
```

The backend runs `alembic upgrade head` on start, so an older backup is migrated forward.

## Backups

`deploy/backup-sqlite.sh` makes a consistent copy with SQLite's backup API (safe while the app runs), checks it
with `PRAGMA integrity_check`, gzips it to `/opt/hovnani-assistant/backups/`, keeps the last 14 and uploads it to
`s3://$BACKUP_BUCKET/assistant/` (`BACKUP_BUCKET` from `BACKEND_ENV`). It runs **before every deployment** and
nightly at 03:15 UTC (`deploy.sh` installs `/etc/cron.d/hovnani-assistant-backup`).

Restore on the same instance (as an admin through SSM; the commands run as root):

```
cd /opt/hovnani-assistant && docker stop assistant-backend-1
gunzip -c backups/assistant-<stamp>.db.gz > data/assistant.db && chown 10001:10001 data/assistant.db
docker start assistant-backend-1
```

## Logs and status

The Deploy job prints the server output of every deployment (and the backend logs when it fails). With SSM rights
(an admin), the same commands as root on the instance:

```
cat /opt/hovnani-assistant/CURRENT_TAG; tail /opt/hovnani-assistant/deploy-history.log
docker ps
docker logs --tail 200 assistant-backend-1
tail /var/log/assistant-backup.log
```

Logs rotate at 10 MB × 3 files per container. The SSM output in the Actions log is cut at 24000 characters; the
full history is in Systems Manager → Run Command → Command history.

## Adding HTTPS later

1. **Domain + DNS**: an **A record** `assistant.example.org` → the Elastic IP; wait until `nslookup` shows it.
2. **Security group**: add inbound **TCP 443** (keep 80: certificate check and http→https redirect). Still no 22.
3. **`BACKEND_ENV`**: add `DOMAIN=assistant.example.org` and `ACME_EMAIL=<email>`, and set `COOKIE_SECURE=true`.
   `deploy.sh` then adds `docker-compose.https.yml` (Caddy on 80/443) by itself. Set `APP_URL` to the https URL.
4. **Redeploy** the current tag. The output shows `HTTPS on for …`.
5. Check: `curl -s https://assistant.example.org/api/health`, http redirects to https, the `session` cookie is
   `Secure` in DevTools. Everyone logs in again. Never delete the `assistant_caddy_data` volume (Let's Encrypt
   rate-limits new certificates).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| build or deploy job: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | trust policy: the subject doesn't match. This repository uses GitHub's **immutable subject** (`repo:<owner>@<id>/<repo>@<id>:…`, see `<SUB_PREFIX>` in `deploy/iam/README.md`); also: tag isn't `v…`, the deploy job's environment isn't named `production`, OIDC provider missing |
| `Set the GitHub variable EC2_INSTANCE_ID` | the repository variable is missing (it must be repository-level, not environment-level) |
| `AccessDenied` on ECR push / `ssm:SendCommand` / `DescribeInstanceInformation` | deploy role policy: repository names, region, account, **instance id** (update it after replacing the instance) |
| `is not online in SSM after 10 minutes` | fresh instance still booting (re-run), instance role lacks `AmazonSSMManagedInstanceCore`, no outbound internet, wrong `EC2_INSTANCE_ID` / region |
| `The secret BACKEND_ENV is empty or missing` | add it as an **environment** secret of `production` (or a repository secret) |
| `BACKEND_ENV line N: expected NAME=value` / `must not set AWS_PROFILE` / `has no SECRET_KEY` | fix the secret's text; the line itself is never printed |
| `X is not in ECR (was this tag ever released?)` | rollback to a tag whose images were never built or were expired by the lifecycle rule |
| decrypt error in `deploy.sh` | the instance's key pair changed between the two SSM steps (e.g. the instance was replaced): re-run the job |
| ECR login / pull denied on the instance | instance role lacks the ECR statements, or IMDS hop limit 1 |
| `not healthy after 90s` + backend logs | settings validation (`ENVIRONMENT=production refuses…`), migration error, `/app/data is not writable` |
| login doesn't stick (back to /login) | on plain http `COOKIE_SECURE` must be `false`; after HTTPS `true` |
| site not reachable on `http://<Elastic IP>` | security group lacks 80, Elastic IP not associated |
| every answer "not covered", logs show `NoCredentialsError` / `AccessDeniedException` | instance role / IMDS hop limit 2; Bedrock statements don't match the model, guardrail or KB ids; model access not enabled |
| `ThrottlingException` | Bedrock quotas (Service Quotas) |
| backup upload fails | `BACKUP_BUCKET` in `BACKEND_ENV`, instance role `s3:PutObject` on `assistant/*` |
| t2.micro runs out of memory | 1 GB + 2 GB swap from the bootstrap; if the backend is still killed, a bigger type needs the t2.micro-only rule changed first |

## Before going live

- [ ] **HTTPS is required before real users** ([Adding HTTPS later](#adding-https-later)), with `COOKIE_SECURE=true`.
      Plain HTTP is for test accounts only.
- [ ] **Emergency numbers filled in**: emergency messages contain general instructions only; verified Armenian
      hotline numbers must be added to `backend/app/chat/ai/prompts/emergency_hy.md` and `emergency_en.md` (and both
      files bumped) before real users. This is a prompt change, so follow the `prompt-change` skill.
- [ ] `BACKEND_ENV`: `ENVIRONMENT=production`, all providers real, `ALLOW_GENERAL_ANSWERS=false`, a fresh
      `SECRET_KEY` (not the development one), `BACKUP_BUCKET` set.
- [ ] The evaluation passes against the production settings (`docs/validation.md`), especially the safety cases.
- [ ] Security group: 80 (+ 443 after HTTPS) only, no 22, no key pair. IMDSv2 required, hop limit 2.
- [ ] GitHub: `production` environment with a required reviewer, `v*` tag ruleset, no AWS keys anywhere.
- [ ] **Budget alert** set; **Bedrock quotas** fit the expected traffic. The baseline evaluation already hit throttling.
- [ ] A backup is in S3 and a restore was tried once; a rollback was tried once.
- [ ] An admin account exists (`make-admin`) and `/admin/review` opens.
- [ ] Test accounts from the HTTP phase are removed, or their passwords changed.
