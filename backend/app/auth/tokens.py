"""Signed access tokens (JWT, HS256).

The token only proves *who* the caller is. The role is always re-read from the
database on every request, so a token can never grant more than the user's
current role, and a deactivated user is locked out immediately.
"""

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import AppSetting

ISSUER = "boatwatch"
ALGORITHM = "HS256"


class TokenError(Exception):
    pass


@dataclass(frozen=True)
class TokenClaims:
    user_id: int
    expires_at: datetime


class TokenService:
    def __init__(self, secret: str, ttl_s: int) -> None:
        if len(secret) < 32:
            raise ValueError("JWT secret must be at least 32 characters")
        self._secret = secret
        self._ttl = timedelta(seconds=ttl_s)

    def issue(self, user_id: int, username: str, now: datetime) -> tuple[str, datetime]:
        expires_at = now + self._ttl
        claims = {
            "sub": str(user_id),
            "name": username,
            "iss": ISSUER,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM), expires_at

    def verify(self, token: str, now: datetime) -> TokenClaims:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],  # never accept "none" or another algorithm
                issuer=ISSUER,
                options={"require": ["sub", "exp", "iat", "iss"], "verify_exp": False, "verify_iat": False},
            )
            expires_at = datetime.fromtimestamp(claims["exp"], tz=now.tzinfo)
            user_id = int(claims["sub"])
        except (jwt.PyJWTError, ValueError, TypeError) as exc:
            raise TokenError("invalid token") from exc
        # Expiry is checked against the injectable clock, not the library's own
        # wall clock, so tests can move time and the rule is applied in one place.
        if expires_at <= now:
            raise TokenError("token expired")
        return TokenClaims(user_id=user_id, expires_at=expires_at)


async def load_or_create_jwt_secret(session_factory: async_sessionmaker[AsyncSession]) -> str:
    """Return the persisted signing key, generating it on first start.

    INSERT ... ON CONFLICT DO NOTHING makes this safe if two API processes
    start at the same time: both end up reading the same stored key.
    """
    async with session_factory() as session, session.begin():
        await session.execute(
            insert(AppSetting)
            .values(key="jwt_secret", value=secrets.token_urlsafe(48))
            .on_conflict_do_nothing(index_elements=["key"])
        )
        row = await session.get(AppSetting, "jwt_secret")
        assert row is not None
        return row.value
