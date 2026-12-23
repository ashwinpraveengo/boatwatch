#!/usr/bin/env bash
# Browser end-to-end tests against an isolated copy of the stack.
#
# Starts compose project "boatwatch-e2e" on port 8091 (its own database
# volume), runs the Playwright suite, then removes that project and volume.
# The demo stack on port 8080 and its data are not touched.
#
# Needs: docker, node + npm (first run: `cd frontend && npm ci && npx playwright install chromium`).
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=boatwatch-e2e
PORT=${E2E_PORT:-8091}
export BOATWATCH_PORT=$PORT

cleanup() { docker compose -p "$PROJECT" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "Starting isolated stack '$PROJECT' on port $PORT..."
docker compose -p "$PROJECT" up -d --wait --build
cd frontend
BOATWATCH_URL="http://127.0.0.1:$PORT" E2E_COMPOSE_PROJECT="$PROJECT" npx playwright test "$@"
