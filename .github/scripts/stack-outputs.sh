#!/usr/bin/env bash
# Prints the outputs of the app stack as NAME=value lines (for $GITHUB_OUTPUT) and fails if one the pipeline needs is
# missing. Used by .github/workflows/deploy.yml.   STACK=hovnani-assistant .github/scripts/stack-outputs.sh
set -euo pipefail
: "${STACK:?}"

outputs=$(aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].Outputs' --output json)
for key in InstanceId PublicIp BackendRepo FrontendRepo BackupBucket; do
    value=$(jq -r --arg k "$key" '.[]? | select(.OutputKey == $k) | .OutputValue' <<<"$outputs")
    if [[ -z "$value" ]]; then
        echo "::error::stack $STACK has no output $key (was the infra job ever run for it?)" >&2
        exit 1
    fi
    echo "$key=$value"
done
