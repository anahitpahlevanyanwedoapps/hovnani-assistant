#!/usr/bin/env bash
# Creates the app stack (deploy/cloudformation/app.yml) if it doesn't exist, or updates it. Used by the "infra" job of
# .github/workflows/deploy.yml. Safe to re-run: no changes = nothing happens.
#
# 1. refuses to touch a stack in a broken or busy state (and says what to do)
# 2. ImageId: EC2_AMI_ID if set ("latest" = newest AL2023), else the image the stack already uses (a new image would
#    REPLACE the instance and its disk), else the newest Amazon Linux 2023 for the architecture (first creation)
# 3. aws cloudformation deploy --no-execute-changeset, then prints the change set
# 4. refuses a change set that replaces or removes the instance or the Elastic IP, unless
#    ALLOW_INSTANCE_REPLACEMENT=true (the SQLite data is on the instance's disk: restore it from S3 afterwards)
# 5. executes it (new resources are deleted again if it rolls back) and waits
#
# Env: STACK, CFN_ROLE_ARN, INSTANCE_TYPE, PLATFORM (linux/amd64|linux/arm64), GUARDRAIL_ARN, KB_ARN, MODEL_ARNS,
# FOUNDATION_MODEL_ARNS (comma-separated), optional BACKUP_BUCKET_NAME, CREATE_BACKUP_BUCKET, CREATE_ECR_REPOSITORIES,
# EC2_AMI_ID, ALLOW_INSTANCE_REPLACEMENT.
set -euo pipefail

: "${STACK:?}" "${CFN_ROLE_ARN:?CFN_ROLE_ARN is empty: set the GitHub variable CFN_EXECUTION_ROLE_ARN}"
template=deploy/cloudformation/app.yml
guarded=(Instance ElasticIp ElasticIpAssociation)

for v in GUARDRAIL_ARN KB_ARN MODEL_ARNS FOUNDATION_MODEL_ARNS; do
    [[ -n "${!v:-}" ]] || { echo "::error::$v is empty: set the matching GitHub variable (docs/deploy-aws.md)"; exit 1; }
done

case "${PLATFORM:-linux/amd64}" in
    linux/amd64) arch=x86_64 ;;
    linux/arm64) arch=arm64 ;;
    *) echo "::error::TARGET_PLATFORM must be linux/amd64 or linux/arm64"; exit 1 ;;
esac

# ---------- 1. current state ----------
if out=$(aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].StackStatus' --output text 2>&1); then
    status=$out
elif [[ "$out" == *"does not exist"* ]]; then
    status=NONE
else
    echo "$out"; exit 1
fi
echo "stack $STACK: $status"
case "$status" in
    NONE | REVIEW_IN_PROGRESS | CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE | IMPORT_COMPLETE) ;;
    ROLLBACK_COMPLETE | ROLLBACK_FAILED)
        echo "::error::The first creation of $STACK failed ($status). Read the reason in CloudFormation -> $STACK -> Events," \
            "fix it, delete the stack in the console, then re-run this job."
        exit 1 ;;
    *)
        echo "::error::$STACK is $status. Wait until it is *_COMPLETE (or fix it in the console), then re-run."
        exit 1 ;;
esac

# ---------- 2. image ----------
latest() {
    aws ssm get-parameter --name "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-$arch" \
        --query Parameter.Value --output text
}
current=""
if [[ "$status" != NONE && "$status" != REVIEW_IN_PROGRESS ]]; then
    current=$(aws cloudformation describe-stacks --stack-name "$STACK" \
        --query "Stacks[0].Parameters[?ParameterKey=='ImageId'].ParameterValue | [0]" --output text)
    [[ "$current" == None ]] && current=""
fi
if [[ "${EC2_AMI_ID:-}" == latest ]]; then
    image=$(latest)
elif [[ -n "${EC2_AMI_ID:-}" ]]; then
    image=$EC2_AMI_ID
elif [[ -n "$current" ]]; then
    image=$current
else
    image=$(latest)
fi
echo "image: $image (running: ${current:-none})"

# ---------- user data ----------
# Without comment-only and blank lines (keeps the shebang): smaller, and editing a comment doesn't change the user
# data (a user data change stops and starts the instance).
user_data=$(sed -e '1!{/^[[:space:]]*#/d;/^[[:space:]]*$/d}' deploy/bootstrap-ec2.sh | base64 -w0)
if (( ${#user_data} > 4096 )); then
    echo "::error::deploy/bootstrap-ec2.sh is too big for user data via a stack parameter (base64 ${#user_data} > 4096)"
    exit 1
fi
echo "user data: ${#user_data} of 4096 characters"

# ---------- 3. change set ----------
params=(
    "InstanceType=${INSTANCE_TYPE:-t2.micro}"
    "Architecture=$arch"
    "ImageId=$image"
    "UserDataBase64=$user_data"
    "BedrockGuardrailArn=$GUARDRAIL_ARN"
    "BedrockKnowledgeBaseArn=$KB_ARN"
    "BedrockModelArns=$MODEL_ARNS"
    "BedrockFoundationModelArns=$FOUNDATION_MODEL_ARNS"
    "BackupBucketName=${BACKUP_BUCKET_NAME:-}"
    "CreateBackupBucket=${CREATE_BACKUP_BUCKET:-true}"
    "CreateEcrRepositories=${CREATE_ECR_REPOSITORIES:-true}"
)
aws cloudformation deploy \
    --stack-name "$STACK" \
    --template-file "$template" \
    --role-arn "$CFN_ROLE_ARN" \
    --capabilities CAPABILITY_NAMED_IAM \
    --no-fail-on-empty-changeset \
    --no-execute-changeset \
    --tags Project=hovnani-assistant \
    --parameter-overrides "${params[@]}" | tee cfn-deploy.txt

change_set=$(grep -o 'arn:aws[a-z-]*:cloudformation:[^ ]*:changeSet/[^ ]*' cfn-deploy.txt | head -n 1 || true)
if [[ -z "$change_set" ]]; then
    echo "No infrastructure changes."
    exit 0
fi

aws cloudformation describe-change-set --change-set-name "$change_set" --output json > change-set.json
echo "::group::Change set"
jq -r '.Changes[].ResourceChange | [.Action, .LogicalResourceId, .ResourceType, ("replacement: " + (.Replacement // "-"))] | @tsv' \
    change-set.json | column -t -s $'\t'
echo "::endgroup::"

# ---------- 4. replacement guard ----------
blocked=$(jq -r --args '
    [.Changes[].ResourceChange
     | select(.LogicalResourceId as $id | $ARGS.positional | index($id))
     | select(.Action == "Remove" or (.Action == "Modify" and (.Replacement == "True" or .Replacement == "Conditional")))
     | "\(.LogicalResourceId) (\(.Action), replacement: \(.Replacement // "-"))"] | join(", ")' \
    "${guarded[@]}" < change-set.json)
if [[ -n "$blocked" ]]; then
    if [[ "${ALLOW_INSTANCE_REPLACEMENT:-false}" == true ]]; then
        echo "::warning::Replacing: $blocked (ALLOW_INSTANCE_REPLACEMENT=true). Restore the database from S3 afterwards."
    else
        aws cloudformation delete-change-set --change-set-name "$change_set" || true
        echo "::error::This release would replace or remove: $blocked. The instance's disk holds the SQLite database." \
            "If that is intended: check a fresh backup is in S3, set the GitHub variable ALLOW_INSTANCE_REPLACEMENT=true," \
            "re-run, restore the backup (docs/deploy-aws.md, 'Replacing the instance'), then remove the variable."
        exit 1
    fi
fi

# ---------- 5. execute ----------
aws cloudformation execute-change-set --change-set-name "$change_set" --retain-except-on-create
if [[ "$status" == NONE || "$status" == REVIEW_IN_PROGRESS ]]; then wait_for=stack-create-complete; else wait_for=stack-update-complete; fi
echo "waiting for $wait_for (the first creation takes a few minutes)"
if ! aws cloudformation wait "$wait_for" --stack-name "$STACK"; then
    echo "::group::Failed stack events"
    # shellcheck disable=SC2016 # backticks are JMESPath literals
    aws cloudformation describe-stack-events --stack-name "$STACK" --max-items 40 \
        --query 'StackEvents[?contains(ResourceStatus, `FAILED`)].[Timestamp, LogicalResourceId, ResourceStatus, ResourceStatusReason]' \
        --output text || true
    echo "::endgroup::"
    echo "::error::Stack $wait_for failed. See the events above (or CloudFormation -> $STACK -> Events)."
    exit 1
fi
echo "Stack $STACK is up to date."
