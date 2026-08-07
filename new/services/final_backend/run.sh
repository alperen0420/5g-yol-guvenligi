#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

set -a
source services/final_backend/final-backend.env
set +a
export PYTHONPATH="$repo_root/src"

exec .venv-backend/bin/uvicorn final_backend.app:create_app \
  --factory \
  --host 0.0.0.0 \
  --port 8080 \
  --proxy-headers \
  --forwarded-allow-ips "*"
