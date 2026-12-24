#!/usr/bin/env bash
# Create or update the AWS stack, build and push the image, and restart the app.
# Needs: AWS CLI logged in (aws login), Docker running.
# Usage: deploy/deploy.sh [stack-name]
set -euo pipefail
export MSYS_NO_PATHCONV=1  # stop Git Bash on Windows rewriting /aws/... arguments

STACK="${1:-file-share-app}"
REGION="${AWS_REGION:-$(aws configure get region)}"
cd "$(dirname "$0")/.."

PREFIX_LIST=$(aws ec2 describe-managed-prefix-lists --region "$REGION" \
  --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
  --query 'PrefixLists[0].PrefixListId' --output text)

echo "==> Deploying stack $STACK in $REGION"
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" \
  --template-file deploy/cloudformation.yml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides "CloudFrontPrefixList=$PREFIX_LIST" \
  --no-fail-on-empty-changeset

output() {
  aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
REPO=$(output RepositoryUri)
INSTANCE=$(output InstanceId)
URL=$(output Url)
TAG=$(git rev-parse --short HEAD)$(git diff --quiet HEAD || echo -dirty)

echo "==> Building and pushing $REPO:$TAG"
docker build --platform linux/amd64 -t "$REPO:$TAG" -t "$REPO:latest" .
# Log in with a throwaway Docker config: Windows Credential Manager rejects the long ECR token.
PUSH_CONFIG=$(mktemp -d)
command -v cygpath >/dev/null && PUSH_CONFIG=$(cygpath -m "$PUSH_CONFIG")  # Windows path for docker.exe
trap 'rm -rf "$PUSH_CONFIG"' EXIT
# A non-empty "auths" stops Docker auto-detecting a credential store; logins go in this file.
echo '{"auths": {"placeholder.invalid": {}}}' > "$PUSH_CONFIG/config.json"
aws ecr get-login-password --region "$REGION" \
  | docker --config "$PUSH_CONFIG" login --username AWS --password-stdin "${REPO%%/*}"
docker --config "$PUSH_CONFIG" push "$REPO:$TAG"
docker --config "$PUSH_CONFIG" push "$REPO:latest"

echo "==> Restarting the app on $INSTANCE"
for i in $(seq 40); do  # a new instance takes a minute or two to register with SSM
  [ "$(aws ssm describe-instance-information --region "$REGION" \
      --filters "Key=InstanceIds,Values=$INSTANCE" \
      --query 'InstanceInformationList[0].PingStatus' --output text)" = Online ] && break
  echo "    waiting for the instance to come online..."; sleep 15
done
# On a new instance, let first-boot setup (user data) finish before running run.sh.
COMMAND=$(aws ssm send-command --region "$REGION" --instance-ids "$INSTANCE" \
  --document-name AWS-RunShellScript \
  --parameters 'commands=["cloud-init status --wait > /dev/null || true","/opt/app/run.sh"]' \
  --query Command.CommandId --output text)
while :; do
  STATUS=$(aws ssm get-command-invocation --region "$REGION" --command-id "$COMMAND" \
    --instance-id "$INSTANCE" --query Status --output text 2>/dev/null || echo Pending)
  case "$STATUS" in
    Success) break ;;
    Pending|InProgress|Delayed) sleep 5 ;;
    *) aws ssm get-command-invocation --region "$REGION" --command-id "$COMMAND" \
         --instance-id "$INSTANCE" --query StandardErrorContent --output text
       echo "Restart failed: $STATUS"; exit 1 ;;
  esac
done

echo "==> Done: $URL"
