#!/usr/bin/env bash
# Создает инфраструктуру remote state (бакет, YDB, SA) и таблицу блокировок.
# Требования: yc (авторизован), terraform, aws cli.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/bootstrap"

terraform init -input=false
terraform apply -input=false

BUCKET="$(terraform output -raw state_bucket)"
DOCAPI="$(terraform output -raw lock_document_api_endpoint)"
SECRET_ID="$(terraform output -raw terraform_s3_secret_id)"

eval "$("$ROOT/scripts/backend-env.sh" "$SECRET_ID")"

if ! aws dynamodb describe-table --table-name tfstate-lock \
  --endpoint-url "$DOCAPI" --region ru-central1 >/dev/null 2>&1; then
  aws dynamodb create-table \
    --table-name tfstate-lock \
    --attribute-definitions AttributeName=LockID,AttributeType=S \
    --key-schema AttributeName=LockID,KeyType=HASH \
    --endpoint-url "$DOCAPI" --region ru-central1 >/dev/null
  echo "Таблица блокировок tfstate-lock создана"
fi

for env in staging production; do
  target="$ROOT/environments/$env/backend.hcl"
  [[ -f "$target" ]] && continue
  cat >"$target" <<EOF
bucket         = "$BUCKET"
key            = "$env/terraform.tfstate"
dynamodb_table = "tfstate-lock"
endpoints = {
  s3       = "https://storage.yandexcloud.net"
  dynamodb = "$DOCAPI"
}
EOF
  echo "Создан $target"
done

echo "Готово. Дальше: cd environments/<env> && terraform init -backend-config=backend.hcl"
