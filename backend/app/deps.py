"""FastAPI dependencies: runtime access, authentication and role checks.

Authorization happens here, on the server, for every protected route. The
console hiding a button is a convenience; this is the actual control.
"""

from collections.abc import Awaitable, Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.errors import ApiError
from app.runtime import Runtime
from app.services import audit
from app.services.audit import Actor

_bearer = HTTPBearer(auto_error=False)
_CHALLENGE = {"WWW-Authenticate": "Bearer"}


def get_runtime(request: Request) -> Runtime:
    runtime: Runtime = request.app.state.runtime
    return runtime


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    runtime: Runtime = Depends(get_runtime),
) -> Actor:
    if credentials is None:
        raise ApiError(
            401,
            "not_authenticated",
            "Sign in required: send 'Authorization: Bearer <token>' using a token from POST /auth/login.",
            headers=_CHALLENGE,
        )
    result = await runtime.authenticate(credentials.credentials)
    if result is None:
        raise ApiError(
            401, "invalid_token", "Your session is invalid or has expired. Sign in again.", headers=_CHALLENGE
        )
    return result[0]


def require_operator(action: str, description: str) -> Callable[..., Awaitable[Actor]]:
    """Allow operators only. A refused attempt is written to the audit log."""

    async def dependency(
        request: Request, user: Actor = Depends(current_user), runtime: Runtime = Depends(get_runtime)
    ) -> Actor:
        if user.role == "operator":
            return user
        target = None
        if "alert_id" in request.path_params:
            target = f"alert:{request.path_params['alert_id']}"
        async with runtime.session_factory() as session, session.begin():
            await audit.record(
                session,
                audit.audit_event(
                    user,
                    action=action,
                    outcome="denied",
                    now=runtime.clock.now(),
                    target=target,
                    details={"method": request.method, "path": request.url.path},
                    client_ip=client_ip(request),
                ),
            )
        raise ApiError(
            403,
            "forbidden",
            f"Operators only: your role '{user.role}' is not allowed to {description}. This attempt was logged.",
            required_role="operator",
            your_role=user.role,
        )

    return dependency
