#!/usr/bin/env bash
# Выпускает авторизованный ключ для External Secrets Operator и кладет его в кластер.
# Ключ не попадает в Terraform state. Повторный запуск ротирует ключ.
# Использование: infrastructure/scripts/bootstrap-eso.sh <staging|production>
set -euo pipefail

ENV="${1:?укажите окружение: staging или production}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/environments/$ENV"

CLUSTER_ID="$(terraform output -raw cluster_id)"
ESO_SA_ID="$(terraform output -json service_accounts | python3 -c 'import json,sys; print(json.load(sys.stdin)["eso"])')"

yc managed-kubernetes cluster get-credentials "$CLUSTER_ID" --external --force

KEY_FILE="$(mktemp)"
trap 'rm -f "$KEY_FILE"' EXIT
yc iam key create --service-account-id "$ESO_SA_ID" --output "$KEY_FILE" >/dev/null

kubectl create secret generic yc-lockbox-auth \
  --namespace external-secrets \
  --from-file=authorized-key="$KEY_FILE" \
  --dry-run=client -o yaml | kubectl apply -f -

# ID секретов Lockbox и имена бакетов для оверлея kustomize: replacements.yaml
# подставляет их в ExternalSecret и конфиг batch-джоб. Сами значения не секретны.
LOCKBOX_ENV="$ROOT/../deployment/kubernetes/overlays/$ENV/lockbox.env"
python3 - "$(terraform output -json lockbox_secrets)" "$(terraform output -json buckets)" >"$LOCKBOX_ENV" <<'EOF'
import json, sys
secrets, buckets = json.loads(sys.argv[1]), json.loads(sys.argv[2])
for key in ("app", "alerting", "grafana", "mlops", "loki", "ci"):
    print(f"{key}={secrets[key]}")
print(f"reports_bucket={buckets['reports']}")
print(f"mlflow_bucket={buckets['mlflow']}")
EOF

echo "External Secrets настроен для $ENV; ID записаны в $LOCKBOX_ENV"
echo "Дальше: kubectl apply -k deployment/kubernetes/overlays/$ENV (или workflow deploy)"
