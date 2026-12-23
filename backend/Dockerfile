# syntax=docker/dockerfile:1
# Build context: repository root (see compose.yaml).

# --- Stage 1: build the React console into static files ---------------------
FROM node:22-alpine AS console
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Stage 2: the API (also serves the console) ------------------------------
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/alembic.ini backend/docker-entrypoint.sh ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=console /src/dist ./static
RUN useradd --system --uid 10001 --no-create-home boatwatch
USER boatwatch
EXPOSE 8000
CMD ["sh", "/app/docker-entrypoint.sh"]

# --- Stage 3: tests (docker compose -f compose.test.yaml run --rm backend-tests)
FROM runtime AS test
USER root
COPY backend/requirements-dev.txt backend/pyproject.toml ./
RUN pip install -r requirements-dev.txt
COPY backend/tests ./tests
USER boatwatch
CMD ["pytest", "-q", "-p", "no:cacheprovider"]
