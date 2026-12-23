#!/usr/bin/env bash
# Prove the stack works with no internet, without touching the host network.
#
# Starts an isolated copy of the stack (project "boatwatch-offline") on an
# internal Docker network (compose.offline.yaml: no route outside), then runs
# scripts/offline_check.py inside the api container: it checks that DNS and
# outbound TCP fail, and exercises login, all three faults, recovery and the
# viewer refusal over the local network. Uses only locally built images
# (`--pull never`, no `--build`). Removes the isolated stack afterwards.
#
# This complements, not replaces, the manual Wi-Fi-off run described in the
# README (which also covers the browser).
set -euo pipefail
cd "$(dirname "$0")/.."
P=boatwatch-offline
F=(-f compose.yaml -f compose.offline.yaml)

cleanup() { docker compose -p "$P" "${F[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker compose -p "$P" "${F[@]}" up -d --wait --pull never --no-build
echo "network internal: $(docker network inspect "${P}_default" --format '{{.Internal}}')"
docker compose -p "$P" "${F[@]}" exec -T api python - < scripts/offline_check.py
