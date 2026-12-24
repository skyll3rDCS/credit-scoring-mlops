#!/usr/bin/env bash
# Печатает export AWS_* для S3 backend, читая ключи из Lockbox.
# Использование: eval "$(infrastructure/scripts/backend-env.sh [SECRET_ID])"
set -euo pipefail

SECRET_ID="${1:-${TF_STATE_SECRET_ID:-}}"
SECRET_NAME="${TF_STATE_SECRET_NAME:-credit-scoring-terraform-s3}"

if [[ -n "$SECRET_ID" ]]; then
  payload="$(yc lockbox payload get --id "$SECRET_ID" --format json)"
else
  payload="$(yc lockbox payload get --name "$SECRET_NAME" --format json)"
fi

python3 - "$payload" <<'EOF'
import json
import shlex
import sys

entries = {item["key"]: item.get("text_value", "") for item in json.loads(sys.argv[1])["entries"]}
for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
    print(f"export {key}={shlex.quote(entries[key])}")
EOF
