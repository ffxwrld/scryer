"""Add source_broker and target_weights to portfolios.

Revision ID: 0003_portfolio_risk_and_brokers
Revises: 0002_fx_and_portfolio
Create Date: 2026-12-21 15:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_portfolio_risk_and_brokers"
down_revision: str | None = "0002_fx_and_portfolio"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        ALTER TABLE portfolios
            ADD COLUMN IF NOT EXISTS source_broker TEXT NOT NULL DEFAULT 'demo'
                CHECK (source_broker IN ('demo', 'xtb', 'ibkr')),
            ADD COLUMN IF NOT EXISTS target_weights JSONB NULL
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        ALTER TABLE portfolios
            DROP COLUMN IF EXISTS target_weights,
            DROP COLUMN IF EXISTS source_broker
        """
    )
