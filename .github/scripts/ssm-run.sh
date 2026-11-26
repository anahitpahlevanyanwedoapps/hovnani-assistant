#!/usr/bin/env bash
# Runs shell commands on the EC2 instance with SSM Run Command (AWS-RunShellScript), waits, prints the output and
# fails when the command fails. Used by .github/workflows/deploy.yml (needs INSTANCE_ID and AWS credentials).
#
#   .github/scripts/ssm-run.sh <params.json> <comment> <stdout-file> [timeout-minutes]
#
# params.json = {"commands": [...], "executionTimeout": ["900"]}. The command's stdout is also written to
# <stdout-file> (cut by SSM at 24000 characters).
set -euo pipefail

params="$1"
comment="$2"
stdout_file="$3"
timeout_min="${4:-20}"
: "${INSTANCE_ID:?INSTANCE_ID is not set}"

command_id=$(aws ssm send-command \
    --instance-ids "$INSTANCE_ID" \
    --document-name AWS-RunShellScript \
    --comment "${comment:0:100}" \
    --timeout-seconds 600 \
    --parameters "file://$params" \
    --query Command.CommandId --output text)
echo "SSM command $command_id: $comment"

status=Pending
for _ in $(seq 1 $((timeout_min * 6))); do
    sleep 10
    # right after sending, the invocation may not exist yet
    status=$(aws ssm get-command-invocation --command-id "$command_id" --instance-id "$INSTANCE_ID" \
        --query Status --output text 2>/dev/null || echo Pending)
    case "$status" in Pending | InProgress | Delayed) continue ;; *) break ;; esac
done

aws ssm get-command-invocation --command-id "$command_id" --instance-id "$INSTANCE_ID" > ssm-result.json || echo '{}' > ssm-result.json
jq -r '.StandardOutputContent // ""' ssm-result.json > "$stdout_file"
echo "::group::Server output ($comment)"
cat "$stdout_file"
echo "::endgroup::"
if [[ -n "$(jq -r '.StandardErrorContent // ""' ssm-result.json)" ]]; then
    echo "::group::Server errors ($comment)"
    jq -r '.StandardErrorContent' ssm-result.json
    echo "::endgroup::"
fi
rm -f ssm-result.json
echo "SSM status: $status"
if [[ "$status" != Success ]]; then
    echo "::error::'$comment' failed on the instance (status $status). See the server output above."
    exit 1
fi
