# syntax=docker/dockerfile:1
# Build context: repository root (see compose.yaml).
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /sim
COPY simulator/requirements.txt ./
RUN pip install -r requirements.txt
COPY simulator/boatsim ./boatsim
RUN useradd --system --uid 10001 --no-create-home boatsim
USER boatsim
EXPOSE 9000
CMD ["uvicorn", "boatsim.app:build", "--factory", "--host", "0.0.0.0", "--port", "9000", "--no-access-log", "--no-server-header"]

FROM runtime AS test
USER root
COPY simulator/requirements-dev.txt simulator/pyproject.toml ./
RUN pip install -r requirements-dev.txt
COPY simulator/tests ./tests
USER boatsim
CMD ["pytest", "-q", "-p", "no:cacheprovider"]
