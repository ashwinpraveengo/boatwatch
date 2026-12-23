"""Runtime configuration, read from BOATWATCH_* environment variables.

Every value has a default that works inside docker compose, so a fresh clone
starts without a .env file. Secrets that have demo defaults are clearly named
as demo values and can be overridden through the environment.
"""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOATWATCH_", extra="ignore")

    database_url: str = "postgresql+asyncpg://boatwatch:boatwatch-demo@db:5432/boatwatch"

    # Authentication. If jwt_secret is not provided, a random secret is generated
    # on first start and stored in the database (see app/auth/secrets.py), so no
    # signing key is ever committed to the repository.
    jwt_secret: SecretStr | None = None
    token_ttl_s: int = Field(default=8 * 3600, ge=60, le=7 * 24 * 3600)

    # Demo accounts created on first start. Demo-only credentials, documented in
    # the README; a real deployment must override them.
    demo_viewer_password: SecretStr = SecretStr("viewer-demo")
    demo_operator_password: SecretStr = SecretStr("operator-demo")

    # Shared secrets between the API and the simulator on the internal network.
    ingest_token: SecretStr = SecretStr("demo-ingest-token")
    simulator_control_token: SecretStr = SecretStr("demo-control-token")
    simulator_url: str = "http://simulator:9000"

    vessel_id: str = "USV-01"
    vessel_name: str = "Kestrel"

    # Timestamp policy for incoming readings (see docs/DESIGN.md#timestamps).
    max_future_skew_s: float = Field(default=2.0, ge=0)
    max_reading_age_s: float = Field(default=24 * 3600, gt=0)
    max_batch_readings: int = Field(default=1000, ge=1, le=10000)

    # Background loop periods. 0 disables a loop (used by tests that drive the
    # runtime by hand for deterministic timing).
    watchdog_interval_s: float = Field(default=0.1, ge=0)
    broadcast_interval_s: float = Field(default=0.25, ge=0)
    simulator_poll_interval_s: float = Field(default=1.0, ge=0)
    retention_interval_s: float = Field(default=600.0, ge=0)

    startup_grace_s: float = Field(default=10.0, ge=0)
    retention_hours: float = Field(default=24.0, gt=0)

    # WebSocket limits.
    ws_auth_timeout_s: float = 5.0
    ws_max_clients: int = 32
    ws_queue_size: int = 4
    ws_send_timeout_s: float = 5.0

    # Directory holding the built React console. Served only if it exists.
    static_dir: str = "/app/static"


@lru_cache
def get_settings() -> Settings:
    return Settings()
