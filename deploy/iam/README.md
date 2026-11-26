# IAM for the Hovnani Assistant

All IAM is created by CloudFormation now:

| Role / policy | Created by | What |
|---|---|---|
| `hovnani-assistant-pipeline-deploy` | `deploy/cloudformation/bootstrap.yml` (once, a person) | GitHub Actions deploy role (OIDC) |
| `hovnani-assistant-pipeline-cfn-exec` | `bootstrap.yml` | CloudFormation execution role for the app stack |
| `hovnani-assistant-pipeline-instance-boundary` | `bootstrap.yml` | permissions boundary of the instance role |
| `hovnani-assistant-instance` (role + instance profile) | `deploy/cloudformation/app.yml` (every release) | EC2 instance role |

The policies in `bootstrap.yml` carry descriptive `Sid`s and comments. This folder keeps the **instance role policy**
as plain JSON (`instance-role-policy.json`, with `<PLACEHOLDERS>`) because it's the one that changes with the app
(Bedrock models, guardrail, Knowledge Base). `app.yml` (`InstanceRole`) has the same statements, filled from GitHub
variables; **keep the two in sync**. Never commit filled-in versions (account ids, ARNs).

| Placeholder | Value (GitHub variable) |
|---|---|
| `<ACCOUNT_ID>`, `<DEPLOY_REGION>` | the stack's account and region (`AWS_REGION`) |
| `<REGION>` | region of Bedrock (`AWS_REGION` *setting*); part of the ARNs below |
| `<INFERENCE_PROFILE_ID>` | `BEDROCK_MODEL_ID` → `BEDROCK_MODEL_ARNS` (add `ROUTER_MODEL_ID` / `EMERGENCY_MODEL_ID` if different) |
| `<FOUNDATION_MODEL_ID>` | the same id without `us.` / `eu.` → `BEDROCK_FOUNDATION_MODEL_ARNS` |
| `<GUARDRAIL_ID>`, `<KNOWLEDGE_BASE_ID>` | `BEDROCK_GUARDRAIL_ARN`, `BEDROCK_KNOWLEDGE_BASE_ARN` |
| `<BACKUP_BUCKET>` | the stack output `BackupBucket` (`BACKUP_BUCKET_NAME`, default `hovnani-assistant-backups-<account>`) |

## instance-role-policy.json: the EC2 instance role

Attached **together with** the AWS managed policy `AmazonSSMManagedInstanceCore` (the SSM agent needs it for Run
Command and Session Manager), and capped by the boundary `hovnani-assistant-pipeline-instance-boundary`.

| Sid | Why |
|---|---|
| `InvokeAnswerRouterEmergencyModelsViaInferenceProfile` | `bedrock:InvokeModel` / `InvokeModelWithResponseStream` (used by Converse / ConverseStream) on the cross-region inference profile |
| `InvokeUnderlyingFoundationModelInEveryRegionTheProfileRoutesTo` | a cross-region profile forwards to the model in one of several regions, so that one model is allowed in `*` regions. With a plain model id, use the region instead of `*` |
| `ApplyTheAssistantGuardrailToQuestionsAndAnswers` | `bedrock:ApplyGuardrail` on the one guardrail |
| `ReadOnlyRetrieveFromTheKnowledgeBase` | `bedrock:Retrieve` on the one Knowledge Base. No ingest, no S3 access to the knowledge bucket |
| `EcrLoginToken` | `docker login` to ECR (this action has no resource-level permissions) |
| `PullTheTwoAssistantImages` | pull only the two Assistant repositories |
| `UploadSqliteBackupsOnlyUnderTheAssistantPrefix` | `s3:PutObject` under `assistant/` in the backup bucket only. The server can't list, read or delete backups, so a compromised server can't wipe them (restoring uses a presigned URL, see the guide) |

The instance role reads **no** settings from AWS: they come from the GitHub secret `BACKEND_ENV`, encrypted by the
workflow with a key pair that only exists on the instance (`/opt/hovnani-assistant/deploy-key.pem`).

## The deploy role (bootstrap.yml)

Trust (`GitHubActionsOidcThisRepoReleaseTagsAndProductionEnvironmentOnly`): only GitHub's OIDC provider, audience
`sts.amazonaws.com`, and only two token subjects of **this** repository:
- `ref:refs/tags/v*`: the *infra* and *build* jobs of a tag push.
- `environment:production`: the *deploy* job (also for a rollback started by hand from `main`). Limit who can use it
  with the environment's protection rules, and protect `v*` tags with a tag ruleset.

It can create/update/describe **only** the stack `hovnani-assistant`, only through the execution role (condition
`cloudformation:RoleArn`, `iam:PassRole` to `cloudformation.amazonaws.com` only), never import resources; push to the
two ECR repositories; `ssm:SendCommand` with `AWS-RunShellScript` only on instances tagged `Project=hovnani-assistant`;
read command results and SSM agent status; read the public Amazon Linux AMI parameter. **No** Bedrock, S3 or direct
EC2/IAM access. The settings travel inside the SSM command only encrypted (RSA-OAEP + AES-256).

## The execution role (bootstrap.yml)

Whoever can push a release tag can change `app.yml`, so the execution role is what limits a bad template:
- IAM: only `role/` and `instance-profile/hovnani-assistant-*`; creating or changing a role's policies requires the
  boundary (`iam:PermissionsBoundary` condition), attaching a managed policy only `AmazonSSMManagedInstanceCore`,
  removing a boundary is denied, the `hovnani-assistant-pipeline-*` roles and policies are off limits.
- EC2: `RunInstances` only for `AllowedInstanceTypes` and Amazon-owned images; terminate/stop/release/delete only
  resources tagged `Project=hovnani-assistant` (the workflow tags the whole stack). No `AttachVolume`.
- ECR repositories and S3 buckets named `hovnani-assistant-*` in this account (bucket-level actions only, no objects).
- CloudFormation only acts on resources of its own stack, and resource import is denied.
