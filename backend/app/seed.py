"""Idempotent demo data: the sensor catalogue and the two demo accounts.

Run on every container start (after migrations). Sensors are upserted so the
table always matches app/sensors.py. Users are only inserted if missing, so a
restart never overwrites an account.
"""

import asyncio
import logging

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.passwords import hash_password
from app.config import Settings, get_settings
from app.db.models import Sensor, User
from app.db.session import make_engine, make_session_factory
from app.sensors import SENSORS

log = logging.getLogger("boatwatch.seed")


async def seed(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    async with session_factory() as session, session.begin():
        for spec in SENSORS.values():
            values = {
                "id": spec.id,
                "kind": spec.kind,
                "display_name": spec.name,
                "expected_hz": spec.expected_hz,
                "description": spec.description,
            }
            stmt = insert(Sensor).values(**values)
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_={k: stmt.excluded[k] for k in values if k != "id"},
                )
            )

        demo_users = [
            ("viewer", "Demo Viewer", "viewer", settings.demo_viewer_password.get_secret_value()),
            ("operator", "Demo Operator", "operator", settings.demo_operator_password.get_secret_value()),
        ]
        for username, display_name, role, password in demo_users:
            result = await session.execute(
                insert(User)
                .values(username=username, display_name=display_name, role=role, password_hash=hash_password(password))
                .on_conflict_do_nothing(index_elements=["username"])
                .returning(User.id)
            )
            if result.scalar_one_or_none() is not None:
                log.info("created demo account %r (role %s)", username, role)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        await seed(make_session_factory(engine), settings)
        log.info("seed complete")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
