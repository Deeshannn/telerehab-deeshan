#!/usr/bin/env bash
# Copies fog/.env and fog/certs into Kubernetes. Run again after changing either, then restart:
#   kubectl -n fog rollout restart deploy
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
kubectl apply -f k8s/namespace.yaml
kubectl -n fog create secret generic fog-secrets --dry-run=client -o yaml \
  --from-literal=POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
  --from-literal=DATABASE_URL="postgresql://fog:$POSTGRES_PASSWORD@db:5432/fog" \
  --from-literal=HOSPITAL_CODE="$HOSPITAL_CODE" \
  --from-literal=CONSOLE_PASSWORD="$CONSOLE_PASSWORD" \
  --from-literal=CLOUD_URL="$CLOUD_URL" \
  --from-literal=CLOUD_FOG_ID="$CLOUD_FOG_ID" \
  --from-literal=CLOUD_KEY="$CLOUD_KEY" | kubectl apply -f -
kubectl -n fog create secret tls fog-certs --cert=certs/fog.crt --key=certs/fog.key \
  --dry-run=client -o yaml | kubectl apply -f -
