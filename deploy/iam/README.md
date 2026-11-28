# IAM policies for the Hovnani Assistant

IAM JSON can't contain comments, so every statement has a descriptive `Sid`, and this file explains them.
Replace every `<PLACEHOLDER>` before pasting a file into the IAM console. Never commit the filled-in versions.

| Placeholder | Value |
|---|---|
| `<ACCOUNT_ID>` | the 12-digit AWS account id |
| `<DEPLOY_REGION>` | region of the EC2 instance and ECR (`vars.AWS_REGION` in GitHub) |
| `<REGION>` | region of Bedrock: the guardrail, Knowledge Base and model (`AWS_REGION` setting). Often the same |
| `<INFERENCE_PROFILE_ID>` | `BEDROCK_MODEL_ID`, e.g. `us.anthropic.claude-haiku-4-5-…-v1:0`; add more ARNs if `ROUTER_MODEL_ID` / `EMERGENCY_MODEL_ID` differ |
| `<FOUNDATION_MODEL_ID>` | the same id without the `us.` / `eu.` prefix |
| `<GUARDRAIL_ID>`, `<KNOWLEDGE_BASE_ID>` | `BEDROCK_GUARDRAIL_ID`, `BEDROCK_KB_ID` |
| `<BACKUP_BUCKET>` | the backup bucket (not the knowledge bucket) |
| `<EC2_INSTANCE_ID>` | `i-…` (`vars.EC2_INSTANCE_ID`); update it whenever the instance is replaced |
| `<GITHUB_OWNER>/<GITHUB_REPO>` | the GitHub repository, e.g. `my-org/hovnani-assistant` |
| `<SUB_PREFIX>` | the repository's OIDC subject prefix: `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` → `sub_claim_prefix`. With GitHub's **immutable subject** it looks like `repo:<owner>@<owner id>/<repo>@<repo id>`, not `repo:<owner>/<repo>`; the trust policy must match it or every job fails with `Not authorized to perform sts:AssumeRoleWithWebIdentity` |

## instance-role-policy.json: the EC2 instance role

Attach it to the instance role **together with** the AWS managed policy `AmazonSSMManagedInstanceCore` (the SSM
agent needs it for Run Command and Session Manager).

| Sid | Why |
|---|---|
| `InvokeAnswerRouterEmergencyModelsViaInferenceProfile` | `bedrock:InvokeModel` / `InvokeModelWithResponseStream` (used by Converse / ConverseStream) on the cross-region inference profile |
| `InvokeUnderlyingFoundationModelInEveryRegionTheProfileRoutesTo` | a cross-region profile forwards to the model in one of several regions, so that one model is allowed in `*` regions. With a plain model id, keep only this one and use the region instead of `*` |
| `ApplyTheAssistantGuardrailToQuestionsAndAnswers` | `bedrock:ApplyGuardrail` on the one guardrail |
| `ReadOnlyRetrieveFromTheKnowledgeBase` | `bedrock:Retrieve` on the one Knowledge Base. No ingest, no S3 access to the knowledge bucket |
| `EcrLoginToken` | `docker login` to ECR (this action has no resource-level permissions) |
| `PullTheTwoAssistantImages` | pull only the two Assistant repositories |
| `UploadSqliteBackupsOnlyUnderTheAssistantPrefix` | `s3:PutObject` under `assistant/` in the backup bucket only. The server can't list, read or delete backups, so a compromised server can't wipe them (a restore uses a presigned URL, see the guide) |

The instance role reads **no** settings from AWS: they come from the GitHub secret `BACKEND_ENV`, encrypted by the
workflow with a key pair that only exists on the instance (`/opt/hovnani-assistant/deploy-key.pem`).

## github-deploy-role-trust.json + github-deploy-role-policy.json: the GitHub Actions deploy role

Trust policy (`GitHubActionsOidcThisRepoReleaseTagsAndProductionEnvironmentOnly`): only GitHub's OIDC provider,
audience `sts.amazonaws.com`, and only two token subjects of **this** repository:
- `ref:refs/tags/v*`: the *build* job of a tag push (pushes images).
- `environment:production`: the *deploy* job. A job that uses a GitHub environment gets this subject instead of
  the ref, also for a rollback started by hand. Limit who can use it with the environment's protection rules
  (required reviewer, allowed tags `v*.*.*` and branch `main`), and protect `v*` tags with a tag ruleset.

| Sid | Why |
|---|---|
| `EcrLoginToken` | `docker login` to ECR |
| `PushAndCheckTheTwoAssistantImages` | push layers and images to the two repositories; `DescribeImages` checks whether a tag is already built (re-runs, rollbacks) |
| `RunShellScriptOnTheAssistantInstanceOnly` | `ssm:SendCommand` only with the `AWS-RunShellScript` document and only on this instance (fetch the instance's public key, then deploy) |
| `ReadTheResultOfTheDeployCommandAndTheAgentStatus` | `ssm:GetCommandInvocation` to wait for the command and print its output; `ssm:DescribeInstanceInformation` to wait until the instance is online in SSM (neither has resource-level permissions) |

The deploy role has **no** Bedrock or S3 access. The settings travel from GitHub inside the SSM command, but only
encrypted (RSA-OAEP + AES-256), so the SSM command history never shows them in plain text.
