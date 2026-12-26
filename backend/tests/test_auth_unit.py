from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import argon2
import jwt
import pytest
from pydantic import ValidationError

from scryer.config import Settings
from scryer.schemas.auth import LoginRequest, RegisterRequest
from scryer.services.auth_repo import UserRecord
from scryer.services.auth_service import AuthService, InvalidAccessTokenError

STRONG_TEST_SECRET = "9f4b8c2a1e7d6035a9c4b8e2f1d03764a5b9c8d7e6f50123456789abcdef0123"


class _DummyAuthRepo:
    pass


class _DummyRedis:
    pass


def _make_auth_service(secret: str = STRONG_TEST_SECRET, ttl_minutes: int = 15) -> AuthService:
    settings = Settings(
        app_env="test",
        jwt_secret_key=secret,
        jwt_access_token_ttl_minutes=ttl_minutes,
    )
    return AuthService(
        auth_repo=cast(Any, _DummyAuthRepo()),
        redis_client=cast(Any, _DummyRedis()),
        settings=settings,
    )


def _sample_user(role: str = "user") -> UserRecord:
    return UserRecord(
        id=uuid4(),
        email="investor@scryer.pl",
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$dummy$dummy",
        role=cast(Any, role),
        is_active=True,
        created_at=datetime.now(UTC),
    )


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@pytest.mark.asyncio
async def test_argon2id_hash_and_verify_via_to_thread_unique_salts_and_rejection() -> None:
    service = _make_auth_service()
    password = "Strong!Password2026"

    hash_one = await service.hash_password(password)
    hash_two = await service.hash_password(password)

    assert hash_one != password
    assert hash_one.startswith("$argon2id$")
    assert hash_two.startswith("$argon2id$")
    assert hash_one != hash_two  # Unique random salts per hash

    assert await service.verify_password(hash_one, password) is True
    assert await service.verify_password(hash_two, password) is True
    assert await service.verify_password(hash_one, "Wrong!Password2026") is False

    # Also verify raw argon2 PasswordHasher works cleanly under asyncio.to_thread
    hasher = argon2.PasswordHasher()
    direct_hash = await asyncio.to_thread(hasher.hash, password)
    assert await asyncio.to_thread(hasher.verify, direct_hash, password) is True


def test_pyjwt_hs256_encode_decode_and_rejection_cases() -> None:
    service = _make_auth_service(ttl_minutes=15)
    user = _sample_user(role="admin")

    token, expires_in = service.create_access_token(user)
    assert expires_in == 900

    decoded = service.decode_access_token(token)
    assert decoded.id == user.id
    assert decoded.email == user.email
    assert decoded.role == "admin"

    # 1. Tampered signature rejected
    parts = token.split(".")
    assert len(parts) == 3
    tampered_char = "A" if parts[2][-1] != "A" else "B"
    tampered_token = f"{parts[0]}.{parts[1]}.{parts[2][:-1]}{tampered_char}"
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(tampered_token)

    # 2. Expired token rejected
    now = datetime.now(UTC)
    expired_payload = {
        "sub": str(user.id),
        "email": user.email,
        "role": "user",
        "type": "access",
        "iat": int((now - timedelta(minutes=20)).timestamp()),
        "exp": int((now - timedelta(minutes=5)).timestamp()),
        "jti": str(uuid4()),
    }
    expired_token = jwt.encode(expired_payload, STRONG_TEST_SECRET, algorithm="HS256")
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(expired_token)

    # 3. alg=none token rejected
    none_header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    valid_payload = _b64url(
        json.dumps(
            {
                "sub": str(user.id),
                "email": user.email,
                "role": "admin",
                "type": "access",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=10)).timestamp()),
                "jti": str(uuid4()),
            }
        ).encode("utf-8")
    )
    none_token = f"{none_header}.{valid_payload}."
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(none_token)

    # 4. Wrong algorithm (e.g. HS384 / RS256 header mismatch) rejected
    hs384_token = jwt.encode(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": "user",
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
            "jti": str(uuid4()),
        },
        STRONG_TEST_SECRET,
        algorithm="HS384",
    )
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(hs384_token)

    rs256_header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
    rs256_spoofed = f"{rs256_header}.{valid_payload}.{parts[2]}"
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(rs256_spoofed)

    # 5. Wrong token type claim rejected
    refresh_typed = jwt.encode(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": "user",
            "type": "refresh",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
            "jti": str(uuid4()),
        },
        STRONG_TEST_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidAccessTokenError):
        service.decode_access_token(refresh_typed)


@pytest.mark.parametrize(
    "bad_secret",
    [
        "scryer_dev_jwt_secret_change_me_min_32_chars_0000",
        "my_production_secret_change_me_1234567890",
        "UPPERCASE_CHANGE_ME_SECRET_12345678901234",
        "too_short_secret_under_32",
        "   short_even_with_spaces   ",
    ],
)
def test_production_secret_guard_rejects_weak_and_default_secrets(bad_secret: str) -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", jwt_secret_key=bad_secret)


def test_production_secret_guard_accepts_strong_secret_and_allows_dev_default() -> None:
    prod_settings = Settings(app_env="production", jwt_secret_key=STRONG_TEST_SECRET)
    assert prod_settings.jwt_secret_key == STRONG_TEST_SECRET

    dev_settings = Settings(app_env="development")
    assert dev_settings.app_env == "development"


def test_refresh_token_sha256_hex_digest_is_deterministic_64_chars() -> None:
    raw_a = "opaque_refresh_token_value_alpha"
    raw_b = "opaque_refresh_token_value_beta"

    digest_a1 = AuthService.hash_refresh_token(raw_a)
    digest_a2 = AuthService.hash_refresh_token(raw_a)
    digest_b = AuthService.hash_refresh_token(raw_b)

    assert len(digest_a1) == 64
    assert all(ch in "0123456789abcdef" for ch in digest_a1)
    assert digest_a1 == digest_a2
    assert digest_a1 == hashlib.sha256(raw_a.encode("utf-8")).hexdigest()
    assert digest_a1 != digest_b

    gen_1 = AuthService.generate_refresh_token()
    gen_2 = AuthService.generate_refresh_token()
    assert gen_1 != gen_2
    assert len(gen_1) >= 48


def test_register_and_login_schemas_forbid_extra_fields_and_normalize_email() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest.model_validate(
            {
                "email": "attacker@example.com",
                "password": "Password123!",
                "role": "admin",
            }
        )

    with pytest.raises(ValidationError):
        RegisterRequest.model_validate(
            {
                "email": "attacker@example.com",
                "password": "Password123!",
                "is_active": False,
            }
        )

    with pytest.raises(ValidationError):
        RegisterRequest.model_validate({"email": "bad-email", "password": "Password123!"})

    with pytest.raises(ValidationError):
        RegisterRequest.model_validate({"email": "user@example.com", "password": "short"})

    valid_reg = RegisterRequest.model_validate(
        {"email": "  Investor@Scryer.PL ", "password": "Password123!"}
    )
    assert valid_reg.email == "investor@scryer.pl"

    valid_login = LoginRequest.model_validate({"email": "  Admin@Scryer.PL ", "password": "x"})
    assert valid_login.email == "admin@scryer.pl"
