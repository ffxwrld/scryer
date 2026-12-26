from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.auth import RefreshToken, User
from scryer.models.portfolio import Portfolio
from scryer.schemas.auth import UserRole


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class EmailAlreadyRegisteredError(Exception):
    """Raised when registering an email that already exists."""


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    email: str
    password_hash: str
    role: UserRole
    is_active: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RefreshTokenRecord:
    id: UUID
    user_id: UUID
    family_id: UUID
    token_hash: str
    expires_at: datetime
    revoked_at: datetime | None
    replaced_by_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RefreshRotationResult:
    status: Literal["ok", "not_found", "reused", "expired", "account_disabled"]
    user: UserRecord | None = None
    new_token: RefreshTokenRecord | None = None


@dataclass(frozen=True, slots=True)
class AdminCounts:
    users_count: int
    active_users_count: int
    portfolios_count: int
    demo_portfolios_count: int
    private_portfolios_count: int


class AuthRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        role: UserRole = "user",
    ) -> UserRecord:
        stmt = (
            insert(User)
            .values(
                email=email,
                password_hash=password_hash,
                role=role,
                is_active=True,
            )
            .returning(
                User.id,
                User.email,
                User.password_hash,
                User.role,
                User.is_active,
                User.created_at,
            )
        )
        try:
            async with self._engine.begin() as conn:
                row = (await conn.execute(stmt)).one()
        except IntegrityError as exc:
            raise EmailAlreadyRegisteredError(email) from exc

        return UserRecord(
            id=row.id,
            email=row.email,
            password_hash=row.password_hash,
            role=cast(UserRole, row.role),
            is_active=bool(row.is_active),
            created_at=_ensure_utc(row.created_at),
        )

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        stmt = (
            select(
                User.id,
                User.email,
                User.password_hash,
                User.role,
                User.is_active,
                User.created_at,
            )
            .where(User.email == email)
            .limit(1)
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt)).first()

        if row is None:
            return None

        return UserRecord(
            id=row.id,
            email=row.email,
            password_hash=row.password_hash,
            role=cast(UserRole, row.role),
            is_active=bool(row.is_active),
            created_at=_ensure_utc(row.created_at),
        )

    async def get_user_by_id(self, user_id: UUID) -> UserRecord | None:
        stmt = (
            select(
                User.id,
                User.email,
                User.password_hash,
                User.role,
                User.is_active,
                User.created_at,
            )
            .where(User.id == user_id)
            .limit(1)
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt)).first()

        if row is None:
            return None

        return UserRecord(
            id=row.id,
            email=row.email,
            password_hash=row.password_hash,
            role=cast(UserRole, row.role),
            is_active=bool(row.is_active),
            created_at=_ensure_utc(row.created_at),
        )

    async def create_refresh_token(
        self,
        *,
        user_id: UUID,
        family_id: UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> RefreshTokenRecord:
        stmt = (
            insert(RefreshToken)
            .values(
                user_id=user_id,
                family_id=family_id,
                token_hash=token_hash,
                expires_at=_ensure_utc(expires_at),
            )
            .returning(
                RefreshToken.id,
                RefreshToken.user_id,
                RefreshToken.family_id,
                RefreshToken.token_hash,
                RefreshToken.expires_at,
                RefreshToken.revoked_at,
                RefreshToken.replaced_by_id,
                RefreshToken.created_at,
            )
        )
        async with self._engine.begin() as conn:
            row = (await conn.execute(stmt)).one()

        return RefreshTokenRecord(
            id=row.id,
            user_id=row.user_id,
            family_id=row.family_id,
            token_hash=row.token_hash,
            expires_at=_ensure_utc(row.expires_at),
            revoked_at=_ensure_utc(row.revoked_at) if row.revoked_at is not None else None,
            replaced_by_id=row.replaced_by_id,
            created_at=_ensure_utc(row.created_at),
        )

    async def rotate_refresh_token_tx(
        self,
        *,
        token_hash: str,
        new_token_hash: str,
        new_expires_at: datetime,
        now_utc: datetime,
    ) -> RefreshRotationResult:
        now = _ensure_utc(now_utc)
        expires = _ensure_utc(new_expires_at)

        async with self._engine.begin() as conn:
            token_query = text(
                """
                SELECT
                    id,
                    user_id,
                    family_id,
                    token_hash,
                    expires_at,
                    revoked_at,
                    replaced_by_id,
                    created_at
                FROM refresh_tokens
                WHERE token_hash = :token_hash
                FOR UPDATE
                """
            )
            token_row = (await conn.execute(token_query, {"token_hash": token_hash})).first()
            if token_row is None:
                return RefreshRotationResult(status="not_found")

            if token_row.revoked_at is not None or token_row.replaced_by_id is not None:
                await conn.execute(
                    text(
                        """
                        UPDATE refresh_tokens
                        SET revoked_at = :now
                        WHERE family_id = :family_id
                          AND revoked_at IS NULL
                        """
                    ),
                    {"now": now, "family_id": token_row.family_id},
                )
                return RefreshRotationResult(status="reused")

            if _ensure_utc(token_row.expires_at) <= now:
                await conn.execute(
                    text(
                        """
                        UPDATE refresh_tokens
                        SET revoked_at = :now
                        WHERE id = :token_id
                          AND revoked_at IS NULL
                        """
                    ),
                    {"now": now, "token_id": token_row.id},
                )
                return RefreshRotationResult(status="expired")

            user_query = text(
                """
                SELECT id, email, password_hash, role, is_active, created_at
                FROM users
                WHERE id = :user_id
                FOR SHARE
                """
            )
            user_row = (await conn.execute(user_query, {"user_id": token_row.user_id})).first()
            if user_row is None or not bool(user_row.is_active):
                await conn.execute(
                    text(
                        """
                        UPDATE refresh_tokens
                        SET revoked_at = :now
                        WHERE family_id = :family_id
                          AND revoked_at IS NULL
                        """
                    ),
                    {"now": now, "family_id": token_row.family_id},
                )
                return RefreshRotationResult(status="account_disabled")

            insert_stmt = text(
                """
                INSERT INTO refresh_tokens (user_id, family_id, token_hash, expires_at)
                VALUES (:user_id, :family_id, :token_hash, :expires_at)
                RETURNING
                    id,
                    user_id,
                    family_id,
                    token_hash,
                    expires_at,
                    revoked_at,
                    replaced_by_id,
                    created_at
                """
            )
            new_row = (
                await conn.execute(
                    insert_stmt,
                    {
                        "user_id": token_row.user_id,
                        "family_id": token_row.family_id,
                        "token_hash": new_token_hash,
                        "expires_at": expires,
                    },
                )
            ).one()

            await conn.execute(
                text(
                    """
                    UPDATE refresh_tokens
                    SET revoked_at = :now,
                        replaced_by_id = :replaced_by_id
                    WHERE id = :old_id
                    """
                ),
                {
                    "now": now,
                    "replaced_by_id": new_row.id,
                    "old_id": token_row.id,
                },
            )

        user_record = UserRecord(
            id=user_row.id,
            email=user_row.email,
            password_hash=user_row.password_hash,
            role=cast(UserRole, user_row.role),
            is_active=bool(user_row.is_active),
            created_at=_ensure_utc(user_row.created_at),
        )
        new_token_record = RefreshTokenRecord(
            id=new_row.id,
            user_id=new_row.user_id,
            family_id=new_row.family_id,
            token_hash=new_row.token_hash,
            expires_at=_ensure_utc(new_row.expires_at),
            revoked_at=_ensure_utc(new_row.revoked_at) if new_row.revoked_at is not None else None,
            replaced_by_id=new_row.replaced_by_id,
            created_at=_ensure_utc(new_row.created_at),
        )
        return RefreshRotationResult(
            status="ok",
            user=user_record,
            new_token=new_token_record,
        )

    async def revoke_family_by_token_hash(self, token_hash: str, now_utc: datetime) -> bool:
        now = _ensure_utc(now_utc)
        async with self._engine.begin() as conn:
            row = (
                await conn.execute(
                    select(RefreshToken.family_id)
                    .where(RefreshToken.token_hash == token_hash)
                    .limit(1)
                )
            ).first()
            if row is None:
                return False

            await conn.execute(
                text(
                    """
                    UPDATE refresh_tokens
                    SET revoked_at = :now
                    WHERE family_id = :family_id
                      AND revoked_at IS NULL
                    """
                ),
                {"now": now, "family_id": row.family_id},
            )
        return True

    async def get_admin_counts(self) -> AdminCounts:
        users_stmt = select(
            func.count(User.id).label("users_count"),
            func.count(User.id).filter(User.is_active.is_(True)).label("active_users_count"),
        )
        portfolios_stmt = select(
            func.count(Portfolio.id).label("portfolios_count"),
            func.count(Portfolio.id).filter(Portfolio.is_demo.is_(True)).label("demo_count"),
            func.count(Portfolio.id).filter(Portfolio.owner_id.is_not(None)).label("private_count"),
        )
        async with self._engine.connect() as conn:
            user_row = (await conn.execute(users_stmt)).one()
            portfolio_row = (await conn.execute(portfolios_stmt)).one()

        return AdminCounts(
            users_count=int(user_row.users_count or 0),
            active_users_count=int(user_row.active_users_count or 0),
            portfolios_count=int(portfolio_row.portfolios_count or 0),
            demo_portfolios_count=int(portfolio_row.demo_count or 0),
            private_portfolios_count=int(portfolio_row.private_count or 0),
        )
