from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request

from scryer.api.market import ScryerApiError
from scryer.schemas.auth import UserRole
from scryer.services.auth_service import (
    AuthenticatedUser as AuthenticatedUser,
)
from scryer.services.auth_service import (
    AuthService,
    InvalidAccessTokenError,
)


async def get_optional_current_user(request: Request) -> AuthenticatedUser | None:
    auth_header = request.headers.get("Authorization")
    if auth_header is None:
        return None

    if not auth_header.startswith("Bearer "):
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_ACCESS_TOKEN",
            meta={},
        )

    token = auth_header[len("Bearer ") :].strip()
    if not token:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_ACCESS_TOKEN",
            meta={},
        )

    auth_service: AuthService = request.app.state.auth_service
    try:
        return auth_service.decode_access_token(token)
    except InvalidAccessTokenError as exc:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_ACCESS_TOKEN",
            meta={},
        ) from exc


async def get_current_user(
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
) -> AuthenticatedUser:
    if user is None:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_AUTHENTICATION_REQUIRED",
            meta={},
        )
    return user


def require_role(
    required_role: UserRole,
) -> Callable[[AuthenticatedUser], Coroutine[Any, Any, AuthenticatedUser]]:
    async def _require_role(
        user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ) -> AuthenticatedUser:
        if user.role != required_role:
            error_code = "ERR_ADMIN_REQUIRED" if required_role == "admin" else "ERR_FORBIDDEN"
            raise ScryerApiError(
                status_code=403,
                error_code=error_code,
                meta={},
            )
        return user

    return _require_role
