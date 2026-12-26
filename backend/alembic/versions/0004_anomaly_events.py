"""Create anomaly_events hypertable, indexes, and policies.

Revision ID: 0004_anomaly_events
Revises: 0003_portfolio_risk_and_brokers
Create Date: 2026-12-22 14:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_anomaly_events"
down_revision: str | None = "0003_portfolio_risk_and_brokers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS anomaly_events (
            id              UUID NOT NULL DEFAULT gen_random_uuid(),
            detected_at     TIMESTAMPTZ NOT NULL,
            symbol          TEXT NOT NULL,
            anomaly_type    TEXT NOT NULL CHECK (
                anomaly_type IN (
                    'VOLUME_SPIKE',
                    'PRICE_MOVE',
                    'PORTFOLIO_DRAWDOWN',
                    'WEIGHT_DRIFT'
                )
            ),
            severity        TEXT NOT NULL CHECK (severity IN ('MEDIUM', 'HIGH', 'CRITICAL')),
            z_score         NUMERIC(12, 4) NULL,
            metric_value    NUMERIC(20, 8) NOT NULL,
            baseline_mean   NUMERIC(20, 8) NULL,
            baseline_std    NUMERIC(20, 8) NULL,
            metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
            delivery_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
                delivery_status IN ('PENDING', 'SENT', 'SKIPPED', 'FAILED')
            ),
            PRIMARY KEY (id, detected_at)
        )
        """
    )

    op.execute(
        """
        SELECT create_hypertable(
            'anomaly_events',
            'detected_at',
            chunk_time_interval => INTERVAL '7 days',
            if_not_exists => TRUE
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_anomaly_events_symbol_detected_desc
            ON anomaly_events (symbol, detected_at DESC)
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_anomaly_events_detected_desc
            ON anomaly_events (detected_at DESC)
        """
    )

    op.execute(
        """
        ALTER TABLE anomaly_events SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'symbol',
            timescaledb.compress_orderby = 'detected_at DESC'
        )
        """
    )

    with op.get_context().autocommit_block():
        op.execute(
            """
            SELECT add_compression_policy(
                'anomaly_events',
                INTERVAL '14 days',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_retention_policy(
                'anomaly_events',
                INTERVAL '180 days',
                if_not_exists => TRUE
            )
            """
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute("DROP TABLE IF EXISTS anomaly_events CASCADE")
