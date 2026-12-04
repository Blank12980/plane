#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${WORKER_URL:-}" ]]; then
  echo "Usage: WORKER_URL=https://gizmo-telegram-bot.<subdomain>.workers.dev $0" >&2
  exit 1
fi

WORKER_URL="${WORKER_URL%/}"
echo "Checking $WORKER_URL/health ..."
for i in $(seq 1 10); do
  curl -sS --connect-timeout 5 --max-time 15 \
    -o /dev/null -w "Attempt ${i}: HTTP %{http_code} time=%{time_total}s\n" \
    "${WORKER_URL}/health"
  sleep 2
done
