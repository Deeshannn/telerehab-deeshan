#!/usr/bin/env bash
# Releases the current commit to AWS: images, database changes, services, dashboard files.
# Used by GitHub Actions, and by you for the very first release. Needs: aws, docker, jq, git.
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_REGION="${AWS_REGION:-ap-south-1}" AWS_PAGER=""
NAME=telerehab
TAG="$(git rev-parse --short=12 HEAD)"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REGISTRY="$ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com"
SERVICES="auth clinical sync"

if [ "${SKIP_BUILD:-}" != 1 ]; then
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
  for s in $SERVICES; do
    echo "== build and push $s:$TAG"
    docker build --platform linux/amd64 --build-arg SERVICE="$s" -t "$REGISTRY/$NAME/$s:$TAG" -t "$REGISTRY/$NAME/$s:latest" cloud
    docker push "$REGISTRY/$NAME/$s:$TAG"
    docker push "$REGISTRY/$NAME/$s:latest"
  done
fi

declare -A NEW
for s in $SERVICES; do   # a new revision of each task definition, with the new image
  aws ecs describe-task-definition --task-definition "$NAME-$s" --query taskDefinition --output json |
    jq --arg image "$REGISTRY/$NAME/$s:$TAG" '.containerDefinitions[0].image = $image
      | {family, taskRoleArn, executionRoleArn, networkMode, containerDefinitions, requiresCompatibilities, cpu, memory}' \
    > /tmp/task.json
  NEW[$s]="$(aws ecs register-task-definition --cli-input-json file:///tmp/task.json \
    --query taskDefinition.taskDefinitionArn --output text)"
done

echo "== database changes"
NETWORK="$(aws ecs describe-services --cluster "$NAME" --services clinical --query 'services[0].networkConfiguration' --output json)"
TASK="$(aws ecs run-task --cluster "$NAME" --launch-type FARGATE --task-definition "${NEW[clinical]}" \
  --network-configuration "$NETWORK" --query 'tasks[0].taskArn' --output text \
  --overrides '{"containerOverrides":[{"name":"app","command":["python","manage.py","migrate"]}]}')"
aws ecs wait tasks-stopped --cluster "$NAME" --tasks "$TASK"
CODE="$(aws ecs describe-tasks --cluster "$NAME" --tasks "$TASK" --query 'tasks[0].containers[0].exitCode' --output text)"
[ "$CODE" = 0 ] || { echo "Migration failed (exit code $CODE). Nothing was released. See the log group /$NAME/clinical."; exit 1; }

echo "== release"
for s in $SERVICES; do
  aws ecs update-service --cluster "$NAME" --service "$s" --task-definition "${NEW[$s]}" --query service.serviceName --output text
done
# shellcheck disable=SC2086
aws ecs wait services-stable --cluster "$NAME" --services $SERVICES
for s in $SERVICES; do   # after an automatic rollback the service is stable too, but with the OLD version
  RUNNING="$(aws ecs describe-services --cluster "$NAME" --services "$s" --query 'services[0].taskDefinition' --output text)"
  [ "$RUNNING" = "${NEW[$s]}" ] || { echo "$s did not start and was rolled back. See the log group /$NAME/$s."; exit 1; }
done

echo "== dashboard"
aws s3 sync cloud/web "s3://$NAME-web-$ACCOUNT" --delete
read -r DIST DOMAIN < <(aws cloudfront list-distributions --output text \
  --query "DistributionList.Items[?Comment=='$NAME'].[Id,DomainName]")
aws cloudfront create-invalidation --distribution-id "$DIST" --paths '/*' --query Invalidation.Status --output text

echo "== check https://$DOMAIN"
for path in "/ 200" "/api/auth/me 401" "/api/clinical/patients 401"; do
  read -r url expected <<<"$path"
  got="$(curl -s -o /dev/null -w '%{http_code}' --retry 5 --retry-all-errors "https://$DOMAIN$url")"
  echo "$url -> $got (expected $expected)"
  [ "$got" = "$expected" ] || exit 1
done
echo "Released $TAG"
