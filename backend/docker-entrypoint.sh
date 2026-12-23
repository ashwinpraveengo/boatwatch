#!/bin/sh
# Container start: migrate, seed, serve. Every step is idempotent, so this is
# safe on the first start and on every restart.
set -eu
echo "boatwatch: applying database migrations"
alembic upgrade head
echo "boatwatch: seeding sensors and demo accounts"
python -m app.seed
echo "boatwatch: starting API on :8000"
exec uvicorn app.main:build --factory --host 0.0.0.0 --port 8000 --no-server-header
