from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.auth.passwords import verify_password
from app.db.models import User
from app.deps import current_user, get_runtime
from app.errors import ApiError
from app.runtime import Runtime
from app.schemas import LoginRequest, LoginResponse, UserOut
from app.services.audit import Actor

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest, runtime: Runtime = Depends(get_runtime)) -> LoginResponse:
    username = body.username.strip().lower()
    async with runtime.session_factory() as session:
        user = (
            await session.execute(select(User).where(User.username == username, User.is_active.is_(True)))
        ).scalar_one_or_none()
    # verify_password runs even for unknown users so both cases take similar time.
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise ApiError(401, "invalid_credentials", "Invalid username or password.")
    token, expires_at = runtime.tokens.issue(user.id, user.username, runtime.clock.now())
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=UserOut(username=user.username, display_name=user.display_name, role=user.role),
    )


@router.get("/me", response_model=UserOut)
async def me(user: Actor = Depends(current_user)) -> UserOut:
    return UserOut(username=user.username, display_name=user.display_name, role=user.role)
