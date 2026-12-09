#!/usr/bin/env bash
# ssm-run.sh <instance-id> <shell command>: run a command on the instance through SSM Run Command and print its
# output. Exits with the command's status. No SSH, no open port: this is the only way in besides the VPN.
set -euo pipefail
instance=$1; shift
params=$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["300"]}))' "$*")
cid=$(aws ssm send-command --instance-ids "$instance" --document-name AWS-RunShellScript \
  --parameters "$params" --query Command.CommandId --output text)
for _ in $(seq 1 100); do
  status=$(aws ssm get-command-invocation --command-id "$cid" --instance-id "$instance" \
    --query Status --output text 2>/dev/null || echo Pending)
  case "$status" in Pending|InProgress|Delayed) sleep 3 ;; *) break ;; esac
done
aws ssm get-command-invocation --command-id "$cid" --instance-id "$instance" \
  --query StandardOutputContent --output text
err=$(aws ssm get-command-invocation --command-id "$cid" --instance-id "$instance" --query StandardErrorContent --output text)
[ -n "$err" ] && [ "$err" != "None" ] && echo "$err" >&2
[ "$status" = Success ]
