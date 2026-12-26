from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from scryer.api.client_ip import extract_client_ip
from scryer.api.deps import AuthenticatedUser, get_current_user
from scryer.api.market import ScryerApiError
from scryer.config import Settings
from scryer.schemas.auth import (
    AuthTokenResponse,
    AuthUserDTO,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
)
from scryer.schemas.market import ErrorResponse
from scryer.services.auth_repo import AuthRepo, EmailAlreadyRegisteredError, UserRecord
from scryer.services.auth_service import (
    AccountDisabledError,
    AuthRateLimitedError,
    AuthService,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RefreshTokenExpiredError,
    RefreshTokenReusedError,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _to_user_dto(user: UserRecord) -> AuthUserDTO:
    return AuthUserDTO(
        id=str(user.id),
        email=user.email,
        role=user.role,
        created_at=int(user.created_at.timestamp()),
    )


def _set_refresh_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=raw_token,
        max_age=settings.jwt_refresh_token_ttl_days * 86400,
        path="/api/v1/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/api/v1/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=201,
    responses={
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    settings: Settings = request.app.state.settings
    auth_service: AuthService = request.app.state.auth_service
    client_ip = extract_client_ip(request, settings.trust_proxy_headers)

    try:
        session = await auth_service.register_user(
            email=payload.email,
            password=payload.password,
            client_ip=client_ip,
        )
    except AuthRateLimitedError as exc:
        raise ScryerApiError(
            status_code=429,
            error_code="ERR_AUTH_RATE_LIMITED",
            meta={"retry_after_seconds": exc.retry_after_seconds},
        ) from exc
    except EmailAlreadyRegisteredError as exc:
        raise ScryerApiError(
            status_code=409,
            error_code="ERR_EMAIL_ALREADY_REGISTERED",
            meta={},
        ) from exc

    _set_refresh_cookie(response, settings, session.refresh_token)
    return AuthTokenResponse(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=_to_user_dto(session.user),
    )


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    settings: Settings = request.app.state.settings
    auth_service: AuthService = request.app.state.auth_service
    client_ip = extract_client_ip(request, settings.trust_proxy_headers)

    try:
        session = await auth_service.login_user(
            email=payload.email,
            password=payload.password,
            client_ip=client_ip,
        )
    except AuthRateLimitedError as exc:
        raise ScryerApiError(
            status_code=429,
            error_code="ERR_AUTH_RATE_LIMITED",
            meta={"retry_after_seconds": exc.retry_after_seconds},
        ) from exc
    except InvalidCredentialsError as exc:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_CREDENTIALS",
            meta={},
        ) from exc
    except AccountDisabledError as exc:
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_ACCOUNT_DISABLED",
            meta={},
            clear_auth_cookie=True,
        ) from exc

    _set_refresh_cookie(response, settings, session.refresh_token)
    return AuthTokenResponse(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=_to_user_dto(session.user),
    )


@router.post(
    "/refresh",
    response_model=AuthTokenResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def refresh(
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    settings: Settings = request.app.state.settings
    auth_service: AuthService = request.app.state.auth_service
    raw_token = request.cookies.get(settings.auth_cookie_name)

    try:
        session = await auth_service.refresh_session(raw_token)
    except InvalidRefreshTokenError as exc:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_REFRESH_TOKEN",
            meta={},
            clear_auth_cookie=True,
        ) from exc
    except RefreshTokenReusedError as exc:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_REFRESH_TOKEN_REUSED",
            meta={},
            clear_auth_cookie=True,
        ) from exc
    except RefreshTokenExpiredError as exc:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_REFRESH_TOKEN_EXPIRED",
            meta={},
            clear_auth_cookie=True,
        ) from exc
    except AccountDisabledError as exc:
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_ACCOUNT_DISABLED",
            meta={},
            clear_auth_cookie=True,
        ) from exc

    _set_refresh_cookie(response, settings, session.refresh_token)
    return AuthTokenResponse(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=_to_user_dto(session.user),
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    responses={500: {"model": ErrorResponse}},
)
async def logout(
    request: Request,
    response: Response,
) -> LogoutResponse:
    settings: Settings = request.app.state.settings
    auth_service: AuthService = request.app.state.auth_service
    raw_token = request.cookies.get(settings.auth_cookie_name)

    await auth_service.logout_session(raw_token)
    _clear_refresh_cookie(response, settings)
    return LogoutResponse(logged_out=True)


@router.get(
    "/me",
    response_model=AuthUserDTO,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def get_me(
    request: Request,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthUserDTO:
    auth_repo: AuthRepo = request.app.state.auth_repo
    user = await auth_repo.get_user_by_id(current_user.id)
    if user is None:
        raise ScryerApiError(
            status_code=401,
            error_code="ERR_INVALID_ACCESS_TOKEN",
            meta={},
        )
    if not user.is_active:
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_ACCOUNT_DISABLED",
            meta={},
        )
    return _to_user_dto(user)
