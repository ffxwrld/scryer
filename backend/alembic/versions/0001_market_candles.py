"""Create instruments, market_candles_1m hypertable, and continuous aggregates.

Revision ID: 0001_market_candles
Revises: None
Create Date: 2026-12-13 21:55:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_market_candles"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS instruments (
            symbol          TEXT PRIMARY KEY,
            asset_class     TEXT NOT NULL CHECK (asset_class IN ('crypto', 'equity', 'fx')),
            base_currency   TEXT NOT NULL,
            quote_currency  TEXT NOT NULL,
            source          TEXT NOT NULL,
            is_active       BOOLEAN NOT NULL DEFAULT TRUE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        INSERT INTO instruments (symbol, asset_class, base_currency, quote_currency, source)
        VALUES
            ('BTCUSDT', 'crypto', 'BTC', 'USDT', 'binance'),
            ('ETHUSDT', 'crypto', 'ETH', 'USDT', 'binance')
        ON CONFLICT (symbol) DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS market_candles_1m (
            time        TIMESTAMPTZ NOT NULL,
            symbol      TEXT NOT NULL REFERENCES instruments(symbol) ON DELETE RESTRICT,
            open        NUMERIC(20, 8) NOT NULL,
            high        NUMERIC(20, 8) NOT NULL,
            low         NUMERIC(20, 8) NOT NULL,
            close       NUMERIC(20, 8) NOT NULL,
            volume      NUMERIC(20, 8) NOT NULL,
            is_closed   BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (symbol, time)
        )
        """
    )

    op.execute(
        """
        SELECT create_hypertable(
            'market_candles_1m',
            'time',
            chunk_time_interval => INTERVAL '7 days',
            if_not_exists => TRUE
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_market_candles_1m_symbol_time_desc
            ON market_candles_1m (symbol, time DESC)
        """
    )

    op.execute(
        """
        ALTER TABLE market_candles_1m SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'symbol',
            timescaledb.compress_orderby = 'time DESC'
        )
        """
    )

    cagg_defs = (
        ("cagg_market_candles_5m", "5 minutes"),
        ("cagg_market_candles_15m", "15 minutes"),
        ("cagg_market_candles_1h", "1 hour"),
        ("cagg_market_candles_1d", "1 day"),
    )

    with op.get_context().autocommit_block():
        for view_name, bucket_interval in cagg_defs:
            op.execute(
                f"""
                CREATE MATERIALIZED VIEW IF NOT EXISTS {view_name}
                WITH (timescaledb.continuous) AS
                SELECT
                    time_bucket(INTERVAL '{bucket_interval}', time) AS time,
                    symbol,
                    first(open, time)   AS open,
                    max(high)           AS high,
                    min(low)            AS low,
                    last(close, time)   AS close,
                    sum(volume)         AS volume,
                    bool_and(is_closed) AS is_closed
                FROM market_candles_1m
                GROUP BY 1, 2
                WITH NO DATA
                """
            )
            op.execute(
                f"""
                ALTER MATERIALIZED VIEW {view_name}
                    SET (timescaledb.materialized_only = false)
                """
            )

        op.execute(
            """
            SELECT add_continuous_aggregate_policy(
                'cagg_market_candles_5m',
                start_offset => INTERVAL '3 hours',
                end_offset => INTERVAL '5 minutes',
                schedule_interval => INTERVAL '5 minutes',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_continuous_aggregate_policy(
                'cagg_market_candles_15m',
                start_offset => INTERVAL '12 hours',
                end_offset => INTERVAL '15 minutes',
                schedule_interval => INTERVAL '15 minutes',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_continuous_aggregate_policy(
                'cagg_market_candles_1h',
                start_offset => INTERVAL '2 days',
                end_offset => INTERVAL '1 hour',
                schedule_interval => INTERVAL '30 minutes',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_continuous_aggregate_policy(
                'cagg_market_candles_1d',
                start_offset => INTERVAL '14 days',
                end_offset => INTERVAL '1 day',
                schedule_interval => INTERVAL '1 hour',
                if_not_exists => TRUE
            )
            """
        )

        op.execute(
            """
            SELECT add_compression_policy(
                'market_candles_1m',
                INTERVAL '7 days',
                if_not_exists => TRUE
            )
            """
        )

        op.execute(
            """
            SELECT add_retention_policy(
                'market_candles_1m',
                INTERVAL '90 days',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_retention_policy(
                'cagg_market_candles_5m',
                INTERVAL '180 days',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_retention_policy(
                'cagg_market_candles_15m',
                INTERVAL '365 days',
                if_not_exists => TRUE
            )
            """
        )
        op.execute(
            """
            SELECT add_retention_policy(
                'cagg_market_candles_1h',
                INTERVAL '730 days',
                if_not_exists => TRUE
            )
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP MATERIALIZED VIEW IF EXISTS cagg_market_candles_1d CASCADE")
        op.execute("DROP MATERIALIZED VIEW IF EXISTS cagg_market_candles_1h CASCADE")
        op.execute("DROP MATERIALIZED VIEW IF EXISTS cagg_market_candles_15m CASCADE")
        op.execute("DROP MATERIALIZED VIEW IF EXISTS cagg_market_candles_5m CASCADE")

    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.execute("DROP TABLE IF EXISTS market_candles_1m")
    op.execute("DROP TABLE IF EXISTS instruments")
