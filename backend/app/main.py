"""Application factory.

`uvicorn app.main:app` serves the API, the WebSocket and the built React
console from one origin, so the browser never needs CORS.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response

from app.auth.tokens import TokenService, load_or_create_jwt_secret
from app.clock import Clock, SystemClock
from app.config import Settings, get_settings
from app.db.session import make_engine, make_session_factory
from app.errors import register_error_handlers
from app.routers import alerts, audit, auth, health, ingest, live, sensors, simulator
from app.runtime import Runtime
from app.services.simulator_client import SimulatorClient

# The console loads nothing from outside this server. The policy makes that a
# browser-enforced rule rather than a promise: an external font, script or
# image would be blocked (and show up as a console error) even if a dependency
# tried to fetch one.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",  # chart library sets inline style attributes
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)


class _QuietAccessFilter(logging.Filter):
    """Drop access-log lines for the 10 ingest requests per second and the
    healthcheck, so the log shows what people and alerts actually did."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return "/internal/ingest" not in message and "GET /health " not in message


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or get_settings()
    clock = clock or SystemClock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        session_factory = make_session_factory(engine)
        secret = (
            settings.jwt_secret.get_secret_value()
            if settings.jwt_secret
            else await load_or_create_jwt_secret(session_factory)
        )
        runtime = Runtime(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
            tokens=TokenService(secret, settings.token_ttl_s),
            simulator=SimulatorClient(settings.simulator_url, settings.simulator_control_token.get_secret_value()),
        )
        await runtime.start()
        app.state.runtime = runtime
        try:
            yield
        finally:
            await runtime.stop()
            await engine.dispose()

    app = FastAPI(
        title="BoatWatch API",
        version="1.0.0",
        description="Single-boat sensor health console. See docs/API.md for examples.",
        lifespan=lifespan,
    )
    register_error_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/assets/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    for module in (health, auth, sensors, alerts, simulator, audit, ingest, live):
        app.include_router(module.router)

    static_dir = Path(settings.static_dir)
    if (static_dir / "index.html").is_file():
        # Low priority: API routes above always win over static files.
        app.frontend("/", directory=static_dir, check_dir=False)

    logging.getLogger("uvicorn.access").addFilter(_QuietAccessFilter())
    return app


def build() -> FastAPI:
    """Entry point for `uvicorn app.main:build --factory`."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one simulator status poll per second
    return create_app()
