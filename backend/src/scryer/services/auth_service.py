import asyncio
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.schemas.auth import UserRole
from scryer.services.auth_repo import (
    AuthRepo,
    UserRecord,
)

_AUTH_RATE_LIMIT_LUA = """
local window_ms = tonumber(ARGV[1])
local max_requests = tonumber(ARGV[2])
local window_ttl = tonumber(ARGV[3])
local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff)
local count = redis.call('ZCARD', KEYS[1])
if count < max_requests then
    local seq = redis.call('INCR', KEYS[2])
    local member = tostring(now_ms) .. ':' .. tostring(seq)
    redis.call('ZADD', KEYS[1], now_ms, member)
    redis.call('EXPIRE', KEYS[1], window_ttl)
    redis.call('EXPIRE', KEYS[2], window_ttl)
    return {1, 0}
else
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    local retry_after = 1
    if #oldest >= 2 then
        local remaining_ms = tonumber(oldest[2]) + window_ms - now_ms
        retry_after = math.max(1, math.ceil(remaining_ms / 1000))
    end
    redis.call('EXPIRE', KEYS[1], window_ttl)
    redis.call('EXPIRE', KEYS[2], window_ttl)
    return {0, retry_after}
end
"""

_DUMMY_PASSWORD_HASH = PasswordHasher().hash("scryer-dummy-constant-time-guard-0000")


class InvalidAccessTokenError(Exception):
    """Raised when a bearer access token is missing required claims or invalid."""


class InvalidCredentialsError(Exception):
    """Raised on invalid email or password."""


class AccountDisabledError(Exception):
    """Raised when an authenticated or refreshing user account is disabled."""


class InvalidRefreshTokenError(Exception):
    """Raised when a refresh token cookie is missing or unknown."""


class RefreshTokenExpiredError(Exception):
    """Raised when a refresh token is expired."""


class RefreshTokenReusedError(Exception):
    """Raised when a revoked or already-rotated refresh token is re-presented."""


class AuthRateLimitedError(Exception):
    """Raised when login/register rate limit is exceeded."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"Auth rate limit exceeded; retry after {retry_after_seconds}s")


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    email: str
    role: UserRole


@dataclass(frozen=True, slots=True)
class AuthSessionResult:
    access_token: str
    expires_in: int
    refresh_token: str
    user: UserRecord


class AuthService:
    def __init__(
        self,
        *,
        auth_repo: AuthRepo,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._auth_repo = auth_repo
        self._redis = redis_client
        self._settings = settings
        self._hasher = PasswordHasher()
        self._rate_limit_script: Any = (
            self._redis.register_script(_AUTH_RATE_LIMIT_LUA)
            if hasattr(self._redis, "register_script")
            else None
        )

    def _verify_password_sync(self, password_hash: str, password: str) -> bool:
        try:
            return bool(self._hasher.verify(password_hash, password))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    async def hash_password(self, password: str) -> str:
        return await asyncio.to_thread(self._hasher.hash, password)

    async def verify_password(self, password_hash: str, password: str) -> bool:
        return await asyncio.to_thread(self._verify_password_sync, password_hash, password)

    @staticmethod
    def hash_refresh_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @staticmethod
    def generate_refresh_token() -> str:
        return secrets.token_urlsafe(48)

    def create_access_token(self, user: UserRecord) -> tuple[str, int]:
        ttl_seconds = self._settings.jwt_access_token_ttl_minutes * 60
        now_ts = int(datetime.now(UTC).timestamp())
        payload = {
            "sub": str(user.id),
            "email": user.email,
            "role": user.role,
            "type": "access",
            "iat": now_ts,
            "exp": now_ts + ttl_seconds,
            "jti": str(uuid4()),
        }
        token = jwt.encode(payload, self._settings.jwt_secret_key, algorithm="HS256")
        return token, ttl_seconds

    def decode_access_token(self, token: str) -> AuthenticatedUser:
        try:
            payload = jwt.decode(
                token,
                self._settings.jwt_secret_key,
                algorithms=["HS256"],
                options={"require": ["sub", "email", "role", "type", "iat", "exp", "jti"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidAccessTokenError() from exc

        if payload.get("type") != "access":
            raise InvalidAccessTokenError()

        raw_sub = payload.get("sub")
        raw_email = payload.get("email")
        raw_role = payload.get("role")
        if not isinstance(raw_sub, str) or not isinstance(raw_email, str) or not raw_email:
            raise InvalidAccessTokenError()
        if raw_role not in ("user", "admin"):
            raise InvalidAccessTokenError()

        try:
            user_id = UUID(raw_sub)
        except ValueError as exc:
            raise InvalidAccessTokenError() from exc

        return AuthenticatedUser(
            id=user_id,
            email=raw_email,
            role=cast(UserRole, raw_role),
        )

    async def check_rate_limit(
        self,
        *,
        action: Literal["login", "register"],
        client_ip: str,
    ) -> None:
        window_seconds = self._settings.auth_rate_limit_window_seconds
        window_ms = window_seconds * 1000
        max_attempts = self._settings.auth_rate_limit_max_attempts
        zset_key = f"scryer:auth:ratelimit:{action}:{client_ip}"
        seq_key = f"{zset_key}:seq"

        if self._rate_limit_script is None:
            self._rate_limit_script = self._redis.register_script(_AUTH_RATE_LIMIT_LUA)

        raw_result = await self._rate_limit_script(
            keys=[zset_key, seq_key],
            args=[window_ms, max_attempts, window_seconds],
        )
        result = cast(list[int], raw_result)
        allowed = bool(int(result[0]))
        if not allowed:
            retry_after = max(1, int(result[1]))
            raise AuthRateLimitedError(retry_after)

    async def _issue_session_for_user(self, user: UserRecord) -> AuthSessionResult:
        now_utc = datetime.now(UTC)
        family_id = uuid4()
        raw_refresh_token = self.generate_refresh_token()
        token_hash = self.hash_refresh_token(raw_refresh_token)
        expires_at = now_utc + timedelta(days=self._settings.jwt_refresh_token_ttl_days)

        await self._auth_repo.create_refresh_token(
            user_id=user.id,
            family_id=family_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        access_token, expires_in = self.create_access_token(user)
        return AuthSessionResult(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=raw_refresh_token,
            user=user,
        )

    async def register_user(
        self,
        *,
        email: str,
        password: str,
        client_ip: str,
    ) -> AuthSessionResult:
        await self.check_rate_limit(action="register", client_ip=client_ip)
        password_hash = await self.hash_password(password)
        user = await self._auth_repo.create_user(
            email=email,
            password_hash=password_hash,
            role="user",
        )
        return await self._issue_session_for_user(user)

    async def login_user(
        self,
        *,
        email: str,
        password: str,
        client_ip: str,
    ) -> AuthSessionResult:
        await self.check_rate_limit(action="login", client_ip=client_ip)
        user = await self._auth_repo.get_user_by_email(email)
        if user is None:
            await self.verify_password(_DUMMY_PASSWORD_HASH, password)
            raise InvalidCredentialsError()

        password_valid = await self.verify_password(user.password_hash, password)
        if not password_valid:
            raise InvalidCredentialsError()

        if not user.is_active:
            raise AccountDisabledError()

        return await self._issue_session_for_user(user)

    async def refresh_session(self, raw_refresh_token: str | None) -> AuthSessionResult:
        if not raw_refresh_token or not raw_refresh_token.strip():
            raise InvalidRefreshTokenError()

        now_utc = datetime.now(UTC)
        token_hash = self.hash_refresh_token(raw_refresh_token)
        new_raw_token = self.generate_refresh_token()
        new_token_hash = self.hash_refresh_token(new_raw_token)
        new_expires_at = now_utc + timedelta(days=self._settings.jwt_refresh_token_ttl_days)

        rotation = await self._auth_repo.rotate_refresh_token_tx(
            token_hash=token_hash,
            new_token_hash=new_token_hash,
            new_expires_at=new_expires_at,
            now_utc=now_utc,
        )

        if rotation.status == "not_found":
            raise InvalidRefreshTokenError()
        if rotation.status == "reused":
            raise RefreshTokenReusedError()
        if rotation.status == "expired":
            raise RefreshTokenExpiredError()
        if rotation.status == "account_disabled":
            raise AccountDisabledError()
        if rotation.user is None:
            raise InvalidRefreshTokenError()

        access_token, expires_in = self.create_access_token(rotation.user)
        return AuthSessionResult(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=new_raw_token,
            user=rotation.user,
        )

    async def logout_session(self, raw_refresh_token: str | None) -> None:
        if not raw_refresh_token or not raw_refresh_token.strip():
            return
        token_hash = self.hash_refresh_token(raw_refresh_token)
        await self._auth_repo.revoke_family_by_token_hash(token_hash, datetime.now(UTC))
