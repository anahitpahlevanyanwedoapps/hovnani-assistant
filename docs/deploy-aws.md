# Deploying on AWS (GitHub Actions → CloudFormation → ECR → SSM → EC2)

The Assistant runs on one small EC2 instance with Docker Compose. Nobody builds, edits or logs in on the server: a
**version tag** starts the pipeline. The pipeline also owns the infrastructure: it creates the AWS resources with
CloudFormation on the first release and updates them (or does nothing) on every later one.

```
git push origin v1.4.0
   │
   ▼  GitHub Actions  .github/workflows/deploy.yml
 test (same checks as CI)
   ─▶ infra  (OIDC → CloudFormation stack "hovnani-assistant" from deploy/cloudformation/app.yml, through the
   │          execution role: create if missing, update if changed, no-op otherwise; refuses to replace the instance)
   ─▶ build  (ECR: backend + frontend images, tags v1.4.0 and <commit sha>)
   ─▶ deploy (environment "production", optional reviewer)
          0. wait until the instance is online in SSM (first release: while its user data runs)
          1. SSM: ask the instance for its public key (its key pair is created there on first use)
          2. encrypt the secret BACKEND_ENV with it
          3. SSM: send compose files + scripts of the tag + the encrypted settings, run deploy/deploy.sh v1.4.0
          4. print http://<Elastic IP>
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
| `.github/workflows/deploy.yml` | on tag `v*.*.*`: test → infra → build + push to ECR → deploy via SSM. Run by hand with a tag = rollback / redeploy / apply changed settings (no infra change, no build) |
| `deploy/cloudformation/bootstrap.yml` | **run once by a person**: GitHub OIDC provider (optional), CloudFormation execution role, instance-role permissions boundary, GitHub deploy role |
| `deploy/cloudformation/app.yml` | the app stack, deployed by every release: security group, instance role + profile, EC2 instance, Elastic IP, ECR repositories, backup bucket |
| `.github/scripts/cfn-deploy.sh` | the infra job: change set, replacement guard, execute, wait |
| `.github/scripts/stack-outputs.sh` | reads the stack outputs (instance id, IP, repositories, bucket) |
| `.github/scripts/ssm-run.sh` | sends an SSM command, waits, prints the server output, fails if it failed |
| `deploy/deploy.sh` | on the instance: decrypt the settings into `backend.env`, backup, ECR pull, `up -d`, health check, `CURRENT_TAG`, backup cron, image cleanup |
| `deploy/bootstrap-ec2.sh` | the instance's user data (first boot): Docker, Compose plugin, AWS CLI, cron, openssl, `/opt/hovnani-assistant/{data,backups}`, swap |
| `deploy/backup-sqlite.sh` | consistent SQLite backup on the instance, uploaded to S3 (before every deploy + nightly) |
| `deploy/iam/` | the instance role policy as plain JSON, explained in `deploy/iam/README.md` (app.yml holds the same statements) |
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

## One-time setup

Everything else (instance, Elastic IP, security group, instance role, ECR repositories, backup bucket) is created by
the **first release**. Only these steps are manual.

### 1. AWS: the bootstrap stack (once, by a person with admin rights)

Pick the **deploy region** (ECR + instance, `vars.AWS_REGION`). Bedrock may be in another region.

1. **Bedrock model access**: the model is enabled in the Bedrock region (and the regions a `us.`/`eu.` profile
   routes to).
2. CloudFormation console, **in the deploy region** → Create stack → *Upload a template file* →
   `deploy/cloudformation/bootstrap.yml`. Stack name `hovnani-assistant-bootstrap`. Parameters:
   - `GitHubRepository`: `anahitpahlevanyanwedoapps/hovnani-assistant` (default).
   - `CreateGitHubOidcProvider`: **`false` if IAM → Identity providers already lists
     `token.actions.githubusercontent.com`** (only one per account; it already exists in the current account),
     else `true`.
   - `AppStackName` (`hovnani-assistant`) and `AllowedInstanceTypes`: keep the defaults.
   - Acknowledge "CloudFormation might create IAM resources with custom names" → Submit.
3. When it's `CREATE_COMPLETE`, copy the **Outputs** `DeployRoleArn` and `ExecutionRoleArn`.
4. **Budget alert**: Billing → Budgets → monthly cost budget with email alerts. Bedrock calls are never free.

What the bootstrap stack creates:

| Resource | Name | Can do |
|---|---|---|
| deploy role (GitHub OIDC) | `hovnani-assistant-pipeline-deploy` | only tag `v*` and environment `production` of this repo; create/update **only** the stack `hovnani-assistant` and only via the execution role; push to the two ECR repos; SSM Run Command (`AWS-RunShellScript`) only on instances tagged `Project=hovnani-assistant` |
| execution role (CloudFormation) | `hovnani-assistant-pipeline-cfn-exec` | the app stack's resources only: instance types from `AllowedInstanceTypes`, Amazon images, stop/terminate only `Project=hovnani-assistant`-tagged EC2 resources, roles/profiles `hovnani-assistant-*` **with** the boundary below, ECR repos and S3 buckets `hovnani-assistant-*`. Never the `pipeline-*` roles, no resource import |
| permissions boundary | `hovnani-assistant-pipeline-instance-boundary` | the most the instance role can ever get (Bedrock, ECR pull, S3 `PutObject` under `assistant/`, SSM agent), even if a bad template asks for more |

Re-run the bootstrap stack (Update → replace template) only when `bootstrap.yml` changes.

### 2. GitHub

1. **Repository variables** (Settings → Secrets and variables → Actions → *Variables*):

   | Variable | Value |
   |---|---|
   | `AWS_REGION` | the deploy region, e.g. `us-east-1` |
   | `AWS_DEPLOY_ROLE_ARN` | bootstrap output `DeployRoleArn` |
   | `CFN_EXECUTION_ROLE_ARN` | bootstrap output `ExecutionRoleArn` |
   | `BEDROCK_GUARDRAIL_ARN` | `arn:aws:bedrock:<bedrock region>:<account>:guardrail/<BEDROCK_GUARDRAIL_ID>` |
   | `BEDROCK_KNOWLEDGE_BASE_ARN` | `arn:aws:bedrock:<bedrock region>:<account>:knowledge-base/<BEDROCK_KB_ID>` |
   | `BEDROCK_MODEL_ARNS` | comma-separated: `arn:aws:bedrock:<bedrock region>:<account>:inference-profile/<BEDROCK_MODEL_ID>` (+ `ROUTER_MODEL_ID` / `EMERGENCY_MODEL_ID` if different) |
   | `BEDROCK_FOUNDATION_MODEL_ARNS` | comma-separated: `arn:aws:bedrock:*::foundation-model/<model id without us./eu.>` for each model |
   | `TARGET_PLATFORM` | `linux/amd64` (the default; t2.micro is x86 only) |

   Optional:

   | Variable | Default | When |
   |---|---|---|
   | `EC2_INSTANCE_TYPE` | `t2.micro` | leave unset: **only t2.micro is allowed** (project rule, enforced by `AllowedValues` in `app.yml` and `AllowedInstanceTypes` in `bootstrap.yml`; another type needs both widened) |
   | `BACKUP_BUCKET_NAME` | `hovnani-assistant-backups-<account>` | another name (must start with `hovnani-assistant-`) |
   | `CREATE_ECR_REPOSITORIES` | `true` | `false` if `hovnani-assistant-backend` / `-frontend` already exist outside the stack |
   | `CREATE_BACKUP_BUCKET` | `true` | `false` if the backup bucket already exists outside the stack |
   | `EC2_AMI_ID` | the running image | `latest` or an `ami-…` to change the OS image (**replaces the instance**, see below) |
   | `ALLOW_INSTANCE_REPLACEMENT` | `false` | `true` only for one release that must replace the instance |

2. **Environment** `production` (Settings → Environments → New environment):
   - **Environment secret `BACKEND_ENV`**: the whole production settings file, made from
     `backend/.env.production.example` (`ENVIRONMENT=production`, a fresh long `SECRET_KEY`, real providers and ids,
     `COOKIE_SECURE=false` while plain HTTP, `BACKUP_BUCKET` = the stack output `BackupBucket`). No AWS keys or
     `AWS_PROFILE` (they are refused).
   - Optional **Required reviewers** (a person approves every deploy).
   - **Deployment branches and tags** → *Selected*: tag `v*.*.*` and branch `main` (a rollback is started from `main`).
3. **Protect release tags**: Settings → Rules → Rulesets → new *tag* ruleset for `v*`, so only maintainers can create
   release tags (a tag can change the infrastructure template).
4. Optional: branch protection for `main` that requires the CI checks.

### 3. First release

Push a tag ([Release](#release)). The infra job creates the stack (a few minutes), the deploy job waits up to 10
minutes for the new instance to come online in SSM (its user data installs Docker), then deploys. The last step
prints `App: http://<Elastic IP>`. Then register a **test** account and make it an admin (below).

## Release

```bash
git checkout main && git pull
git tag v1.4.0            # semantic version: vMAJOR.MINOR.PATCH
git push origin v1.4.0
```

Actions → **Deploy** shows the run: checks → infrastructure → images → (approval) → deploy. The infra job prints the
change set (or "No infrastructure changes."). The deploy step prints the server output (setting *names*, backup,
pull, health) and fails if the instance isn't healthy within 90 s. Then open `http://<Elastic IP>`;
`curl -s http://<Elastic IP>/api/health` → `{"status":"ok"}`.

First deployment only: register a **test** account in the browser, then make it an admin. Nobody logs in on the
server, so the pipeline does it: Actions → **Deploy** → *Run workflow* → tag = the current release,
**make_admin** = the account's email. It redeploys the same release and then runs `make-admin` (the email is
visible in the SSM command history).

## Infrastructure changes

The stack `hovnani-assistant` is changed **only** by editing `deploy/cloudformation/app.yml` (or a GitHub variable)
and releasing a tag. Don't change its resources in the console (drift); a manual change is overwritten or breaks
the next update. Rollbacks (*Run workflow*) never touch the stack.

The SQLite database lives on the instance's disk, so what matters is whether a change **replaces the instance**:

| Change | Effect |
|---|---|
| tags, instance role policy (Bedrock ARN variables), security group rules, IMDS options, ECR / bucket settings | in place, no interruption |
| `EC2_INSTANCE_TYPE`, any command line in `deploy/bootstrap-ec2.sh` (user data) | in place with a **stop/start**: 1–2 min downtime, same disk, same Elastic IP |
| OS image (`EC2_AMI_ID`), `Architecture`/`TARGET_PLATFORM` (x86 ↔ arm), disk size/type (`BlockDeviceMappings`), subnet/AZ, key pair, network interfaces | **replaces the instance**: a new, empty disk |
| the Elastic IP resource itself | a new public IP |

Safety nets:
- The workflow passes the image the instance already runs (`ImageId`), so a newer Amazon Linux AMI never replaces it
  by surprise. Security updates come from `dnf` on the running instance; a new image is a deliberate replacement.
- `cfn-deploy.sh` **refuses** any change set that replaces or removes `Instance`, `ElasticIp` or the association,
  unless `ALLOW_INSTANCE_REPLACEMENT=true`.
- `deploy.sh` backs the database up to S3 before every deploy (and nightly).
- The root volume has `DeleteOnTermination: false`; ECR repositories and the bucket have `DeletionPolicy: Retain`.
  A replaced instance's old volume stays (as "available" in EC2 → Volumes, ~$1.60/month for 20 GB) until you delete it.
- Names are fixed (`hovnani-assistant-*`), nothing random, so re-running a release changes nothing.

### Replacing the instance (and restoring the data)

1. Make sure a fresh backup is in S3: run *Deploy* with the current tag (it backs up first), then
   `aws s3 ls s3://<BackupBucket>/assistant/ | tail -n 3`.
2. Set the variable `ALLOW_INSTANCE_REPLACEMENT=true` (plus the change, e.g. `EC2_AMI_ID=latest`), push a new tag.
   The new instance gets the same Elastic IP and starts with an empty database.
3. Restore the backup on the new instance (next section), check the site, then **delete the variable
   `ALLOW_INSTANCE_REPLACEMENT`** (and set `EC2_AMI_ID` back to empty: the stack now remembers the new image).
4. Delete the old volume in EC2 → Volumes (state *available*, tag `Project=hovnani-assistant`) once you're sure.

### Restore a backup on a (new) instance

The instance role can only *upload* backups, not read them, so an admin hands the file over with a short-lived
presigned URL. Locally, with your own AWS credentials:

```bash
aws s3 ls s3://<BackupBucket>/assistant/ | tail -n 5
aws s3 presign s3://<BackupBucket>/assistant/assistant-<stamp>.db.gz --expires-in 600
```

Then, within 10 minutes, as root on the instance (Systems Manager → Session Manager, or Run Command
`AWS-RunShellScript` on the instance id):

```
cd /opt/hovnani-assistant && docker stop assistant-backend-1
curl -fsSL '<presigned URL>' -o /tmp/restore.db.gz
gunzip -c /tmp/restore.db.gz > data/assistant.db && chown 10001:10001 data/assistant.db && rm /tmp/restore.db.gz
docker start assistant-backend-1
```

The backend runs `alembic upgrade head` on start, so an older backup is migrated forward. Check
`http://<Elastic IP>/api/health` and log in with an existing account.

### Moving from the manually created instance

The first setup created the instance, roles and security group by hand. The stack doesn't adopt them; it builds a
new instance next to the old one, and you switch over:

1. Run the bootstrap stack (`CreateGitHubOidcProvider=false`: the provider exists) and set the GitHub variables.
   In the current account the ECR repositories and the bucket `hovnani-assistant-backups-<account>` already exist, so
   set `CREATE_ECR_REPOSITORIES=false` and `CREATE_BACKUP_BUCKET=false` (the stack then only uses them). Change
   `AWS_DEPLOY_ROLE_ARN` to the new deploy role and **delete the variable `EC2_INSTANCE_ID`**.
2. Push a new tag. The stack creates a new instance with a **new Elastic IP** (the job prints it) and deploys the
   release there. The old instance keeps running untouched.
3. Optional (test accounts only, so this can be skipped): back up the old database (Session Manager on the old
   instance: `bash /opt/hovnani-assistant/deploy/backup-sqlite.sh`) and restore it on the new one (above).
4. Check the new site: health, register/login, one chat answer, `make_admin`.
5. Then clean up the manual resources: terminate the old instance, **release its Elastic IP** (an unattached
   Elastic IP is billed), delete the security group `hovnani-assistant-web`, the instance profile + role
   `hovnani-assistant-ec2` and the old deploy role `hovnani-assistant-github-deploy`.

## Rollback

Actions → **Deploy** → *Run workflow* (from `main`) → **tag** = the previous release. It skips tests, the infra job
and the build, and deploys the images already in ECR to the stack's instance, with that tag's compose files and the
**current** `BACKEND_ENV`.

Migrations only go forward. If the bad release added one, the old code may not run on the new schema: restore the
backup `deploy.sh` made right before the bad deploy (see [Backups](#backups)), then roll back.

An infrastructure change is undone by a new release with the template fixed, not by a rollback.

## Change a setting

1. Edit the environment secret `BACKEND_ENV` (Settings → Environments → production). GitHub never shows the old
   value, so keep the source text somewhere safe (e.g. a password manager), edit it there and paste it again.
2. Actions → **Deploy** → *Run workflow* → tag = the **current** release. `deploy.sh` rewrites `backend.env` and
   compose recreates the backend because its environment changed.

A new setting in the code also needs: `backend/.env.example` + `backend/.env.production.example`, and the line added
to `BACKEND_ENV` **before** the release is deployed. A new Bedrock model / guardrail / Knowledge Base also needs its
ARN in the matching `BEDROCK_*` variable, then a **release** (the instance role is part of the stack).

## Backups

`deploy/backup-sqlite.sh` makes a consistent copy with SQLite's backup API (safe while the app runs), checks it
with `PRAGMA integrity_check`, gzips it to `/opt/hovnani-assistant/backups/`, keeps the last 14 and uploads it to
`s3://$BACKUP_BUCKET/assistant/` (`BACKUP_BUCKET` from `BACKEND_ENV`; S3 keeps them 90 days). It runs **before
every deployment** and nightly at 03:15 UTC (`deploy.sh` installs `/etc/cron.d/hovnani-assistant-backup`).

Restore on the same instance (as an admin through SSM; the commands run as root):

```
cd /opt/hovnani-assistant && docker stop assistant-backend-1
gunzip -c backups/assistant-<stamp>.db.gz > data/assistant.db && chown 10001:10001 data/assistant.db
docker start assistant-backend-1
```

On a new instance the local `backups/` is empty: use [the S3 restore](#restore-a-backup-on-a-new-instance).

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
full history is in Systems Manager → Run Command → Command history. The stack's history is in CloudFormation →
`hovnani-assistant` → Events.

## Adding HTTPS later

1. **Domain + DNS**: an **A record** `assistant.example.org` → the Elastic IP; wait until `nslookup` shows it.
2. **Security group**: in `deploy/cloudformation/app.yml`, `WebSecurityGroup`, add inbound **TCP 443** (IPv4 + IPv6;
   keep 80: certificate check and http→https redirect). Still no 22. It's applied by the next release, in place.
3. **`BACKEND_ENV`**: add `DOMAIN=assistant.example.org` and `ACME_EMAIL=<email>`, and set `COOKIE_SECURE=true`.
   `deploy.sh` then adds `docker-compose.https.yml` (Caddy on 80/443) by itself.
4. **Release** a new tag (security group + settings). The deploy output shows `HTTPS on for …`.
5. Check: `curl -s https://assistant.example.org/api/health`, http redirects to https, the `session` cookie is
   `Secure` in DevTools. Everyone logs in again. Never delete the `assistant_caddy_data` volume (Let's Encrypt
   rate-limits new certificates).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| any job: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | deploy role trust: wrong repository, tag isn't `v…`, or the deploy job's environment isn't named `production`; OIDC provider missing (bootstrap with `CreateGitHubOidcProvider=true`) |
| infra: `CFN_ROLE_ARN is empty` / `GUARDRAIL_ARN is empty` … | a GitHub variable is missing ([One-time setup](#2-github)) |
| infra: `not authorized to perform: iam:PassRole` / `cloudformation:CreateChangeSet` | `CFN_EXECUTION_ROLE_ARN` / `AWS_DEPLOY_ROLE_ARN` don't belong to the same bootstrap stack, or the stack name isn't `hovnani-assistant` |
| infra: stack events show `AccessDenied` for the execution role | the template needs a permission `bootstrap.yml` doesn't grant: extend the execution role there and update the bootstrap stack (a person, in the console) |
| infra: `already exists` for `hovnani-assistant-backend` / the bucket | the resource exists outside the stack: `CREATE_ECR_REPOSITORIES=false` / `CREATE_BACKUP_BUCKET=false` |
| infra: `The first creation … failed (ROLLBACK_COMPLETE)` | read the reason in CloudFormation → Events, fix it, delete the stack in the console, re-run the job |
| infra: `This release would replace or remove: Instance …` | intended? [Replacing the instance](#replacing-the-instance-and-restoring-the-data). Not intended? revert the template / variable change |
| infra: `not supported for instance type` / `architecture` | `TARGET_PLATFORM` must be `linux/amd64` (t2.micro is x86 only); `EC2_INSTANCE_TYPE` must be unset or `t2.micro` |
| deploy: `is not online in SSM after 10 minutes` | new instance still booting (re-run the job), or no outbound internet / role lacks `AmazonSSMManagedInstanceCore` |
| `AccessDenied` on ECR push / `ssm:SendCommand` | deploy role: repository names, region; the instance must be tagged `Project=hovnani-assistant` |
| `The secret BACKEND_ENV is empty or missing` | add it as an **environment** secret of `production` (or a repository secret) |
| warning `BACKUP_BUCKET in BACKEND_ENV is not the stack's backup bucket` | set `BACKUP_BUCKET=<stack output BackupBucket>` in the secret |
| `BACKEND_ENV line N: expected NAME=value` / `must not set AWS_PROFILE` / `has no SECRET_KEY` | fix the secret's text; the line itself is never printed |
| `X is not in ECR (was this tag ever released?)` | rollback to a tag whose images were never built or were expired by the lifecycle rule (last 20 kept) |
| decrypt error in `deploy.sh` | the instance's key pair changed between the two SSM steps (e.g. the instance was replaced): re-run the job |
| ECR login / pull denied on the instance | instance role lacks the ECR statements, or IMDS hop limit 1 |
| `not healthy after 90s` + backend logs | settings validation (`ENVIRONMENT=production refuses…`), migration error, `/app/data is not writable` |
| login doesn't stick (back to /login) | on plain http `COOKIE_SECURE` must be `false`; after HTTPS `true` |
| site not reachable on `http://<Elastic IP>` | security group lacks 80, Elastic IP not associated (stack events) |
| every answer "not covered", logs show `NoCredentialsError` / `AccessDeniedException` | `BEDROCK_*` ARN variables don't match the model / guardrail / KB ids (fix them, release); model access not enabled; IMDS hop limit 2 |
| `ThrottlingException` | Bedrock quotas (Service Quotas) |
| backup upload fails | `BACKUP_BUCKET` in `BACKEND_ENV`, instance role `s3:PutObject` on `assistant/*` |
| t2.micro runs out of memory | 1 GB + 2 GB swap from the bootstrap; if the backend is still killed, a bigger type needs the t2.micro-only rule changed (both templates), then a stop/start |

## Before going live

- [ ] **HTTPS is required before real users** ([Adding HTTPS later](#adding-https-later)), with `COOKIE_SECURE=true`.
      Plain HTTP is for test accounts only.
- [ ] **Emergency numbers filled in**: `backend/app/ai/prompts/emergency_hy.md` and `emergency_en.md` still have
      `[TODO: …]` placeholders. This is a prompt change, so follow the `prompt-change` skill (bump the version, log it).
- [ ] `BACKEND_ENV`: `ENVIRONMENT=production`, all providers real, `ALLOW_GENERAL_ANSWERS=false`, a fresh
      `SECRET_KEY` (not the development one), `BACKUP_BUCKET` set.
- [ ] The evaluation passes against the production settings (`docs/validation.md`), especially the safety cases.
- [ ] Security group: 80 (+ 443 after HTTPS) only, no 22, no key pair. IMDSv2 required, hop limit 2 (all in `app.yml`).
- [ ] GitHub: `production` environment with a required reviewer, `v*` tag ruleset, no AWS keys anywhere.
- [ ] **Budget alert** set; **Bedrock quotas** fit the expected traffic. The baseline evaluation already hit throttling.
- [ ] A backup is in S3 and a restore was tried once; a rollback was tried once.
- [ ] An admin account exists (`make-admin`) and `/admin/review` opens.
- [ ] Test accounts from the HTTP phase are removed, or their passwords changed.
- [ ] The manually created instance, its Elastic IP and the old roles are gone ([Moving from the manually created instance](#moving-from-the-manually-created-instance)).
