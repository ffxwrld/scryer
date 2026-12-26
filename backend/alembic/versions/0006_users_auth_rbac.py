"""Create users, refresh_tokens tables and portfolios.owner_id column.

Revision ID: 0006_users_auth_rbac
Revises: 0005_sec_form4
Create Date: 2026-12-26 14:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_users_auth_rbac"
down_revision: str | None = "0005_sec_form4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email         TEXT UNIQUE NOT NULL
                          CHECK (email = LOWER(TRIM(email)) AND LENGTH(email) <= 254),
            password_hash TEXT NOT NULL,
            role          TEXT NOT NULL DEFAULT 'user'
                          CHECK (role IN ('user', 'admin')),
            is_active     BOOLEAN NOT NULL DEFAULT TRUE,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS refresh_tokens (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            family_id      UUID NOT NULL,
            token_hash     CHAR(64) UNIQUE NOT NULL,
            expires_at     TIMESTAMPTZ NOT NULL,
            revoked_at     TIMESTAMPTZ NULL,
            replaced_by_id UUID NULL REFERENCES refresh_tokens(id) ON DELETE SET NULL,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id
            ON refresh_tokens (user_id)
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_family_id
            ON refresh_tokens (family_id)
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_active_expires
            ON refresh_tokens (expires_at)
            WHERE revoked_at IS NULL
        """
    )

    op.execute(
        """
        ALTER TABLE portfolios
            ADD COLUMN IF NOT EXISTS owner_id UUID NULL REFERENCES users(id) ON DELETE CASCADE
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_portfolios_owner_id
            ON portfolios (owner_id)
            WHERE owner_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute("DROP INDEX IF EXISTS idx_portfolios_owner_id")
    op.execute("ALTER TABLE portfolios DROP COLUMN IF EXISTS owner_id")
    op.execute("DROP TABLE IF EXISTS refresh_tokens CASCADE")
    op.execute("DROP TABLE IF EXISTS users CASCADE")
