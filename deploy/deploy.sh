#!/usr/bin/env bash
# Deploy template.yaml with the parameters in deploy/.env.aws (git-ignored; see
# deploy/README.md). Secret values are masked in the output.
#   deploy/build.sh && deploy/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."
STACK="${STACK:-inventory-app}"
REGION="${AWS_REGION:-$(aws configure get region)}"

# shellcheck disable=SC2046 # one word per Key=Value; values contain no spaces
sam deploy --template-file template.yaml --stack-name "$STACK" --region "$REGION" \
  --resolve-s3 --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND \
  --no-confirm-changeset --no-fail-on-empty-changeset \
  --parameter-overrides $(grep -E '^[A-Za-z]+=.' deploy/.env.aws) 2>&1 |
  python3 -c '
import sys
vals = [l.split("=", 1)[1].strip() for l in open("deploy/.env.aws")
        if "=" in l and not l.startswith("#") and len(l.split("=", 1)[1].strip()) >= 12]
for line in sys.stdin:
    for v in vals:
        line = line.replace(v, "***")
    sys.stdout.write(line)
    sys.stdout.flush()
'
