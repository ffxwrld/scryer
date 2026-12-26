from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

UserRole = Literal["user", "admin"]


def _normalize_email(raw: str) -> str:
    return raw.strip().lower()


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        normalized = _normalize_email(value)
        if not (1 <= len(normalized) <= 254):
            raise ValueError("Email length must be between 1 and 254 characters")
        if any(ch.isspace() for ch in normalized):
            raise ValueError("Email must not contain whitespace")
        if normalized.count("@") != 1:
            raise ValueError("Email must contain a single '@'")
        local_part, domain_part = normalized.split("@", 1)
        if not local_part or not domain_part:
            raise ValueError("Email local and domain parts must be non-empty")
        if "." not in domain_part or domain_part.startswith(".") or domain_part.endswith("."):
            raise ValueError("Email domain must contain a valid '.'")
        return normalized


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        normalized = _normalize_email(value)
        if not (1 <= len(normalized) <= 254):
            raise ValueError("Email must be non-empty and at most 254 characters")
        return normalized


class AuthUserDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    email: str
    role: UserRole
    created_at: int


class AuthTokenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: AuthUserDTO


class LogoutResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logged_out: bool = True
