#!/usr/bin/env bash
# Installs the newest fog release (git tag fog-v1.2.3) and goes back if it does not start.
# The fog node fetches releases itself, so the hospital never has to open a port to the internet.
# Usage: scripts/update.sh            newest release
#        scripts/update.sh fog-v1.0.0 a certain release
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -z "${1:-}" ]; then git fetch --quiet --tags || { echo "No internet, nothing changed."; exit 0; }; fi
TAG="${1:-$(git tag -l 'fog-v*' | sort -V | tail -1)}"
[ -n "$TAG" ] || { echo "No release found."; exit 1; }
CURRENT="$(kubectl -n fog get deploy api -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true)"
if [ "${CURRENT##*:}" = "$TAG" ]; then echo "Already running $TAG."; exit 0; fi

git checkout --quiet "$TAG"
if [ -n "$CURRENT" ]; then   # a fresh backup before every change
  kubectl -n fog create job "before-${TAG//[^a-z0-9]/-}-$(date +%s)" --from=cronjob/backup
fi
kubectl kustomize k8s | sed "s/:RELEASE\$/:$TAG/" | kubectl apply -f -
if kubectl -n fog rollout status deploy/api --timeout=180s && kubectl -n fog rollout status deploy/worker --timeout=180s
then echo "Now running $TAG."
else
  echo "$TAG did not start."
  if [ -n "$CURRENT" ]; then
    kubectl -n fog set image deploy/api api="$CURRENT"
    kubectl -n fog set image deploy/worker worker="$CURRENT"
    kubectl -n fog rollout status deploy/api --timeout=180s
    echo "Went back to ${CURRENT##*:}."
  fi
  exit 1
fi
