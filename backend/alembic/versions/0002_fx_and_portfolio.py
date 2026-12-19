"""Create market_candles_1d, fx_rates, portfolios, and portfolio_transactions.

Revision ID: 0002_fx_and_portfolio
Revises: 0001_market_candles
Create Date: 2026-12-19 16:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_fx_and_portfolio"
down_revision: str | None = "0001_market_candles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS market_candles_1d (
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
            'market_candles_1d',
            'time',
            chunk_time_interval => INTERVAL '90 days',
            if_not_exists => TRUE
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_market_candles_1d_symbol_time_desc
            ON market_candles_1d (symbol, time DESC)
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS fx_rates (
            time    TIMESTAMPTZ NOT NULL,
            pair    TEXT NOT NULL,
            rate    NUMERIC(20, 8) NOT NULL CHECK (rate > 0),
            source  TEXT NOT NULL,
            PRIMARY KEY (pair, time)
        )
        """
    )

    op.execute(
        """
        SELECT create_hypertable(
            'fx_rates',
            'time',
            chunk_time_interval => INTERVAL '30 days',
            if_not_exists => TRUE
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_fx_rates_pair_time_desc
            ON fx_rates (pair, time DESC)
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolios (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name          TEXT NOT NULL,
            base_currency TEXT NOT NULL DEFAULT 'PLN',
            is_demo       BOOLEAN NOT NULL DEFAULT FALSE,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolios_single_demo
            ON portfolios (is_demo)
            WHERE is_demo = TRUE
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolio_transactions (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            portfolio_id    UUID NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
            symbol          TEXT NOT NULL REFERENCES instruments(symbol) ON DELETE RESTRICT,
            side            TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
            quantity        NUMERIC(20, 8) NOT NULL CHECK (quantity > 0),
            price           NUMERIC(20, 8) NOT NULL CHECK (price > 0),
            currency        TEXT NOT NULL,
            fx_rate_to_base NUMERIC(20, 8) NOT NULL CHECK (fx_rate_to_base > 0),
            fee             NUMERIC(20, 8) NOT NULL DEFAULT 0 CHECK (fee >= 0),
            executed_at     TIMESTAMPTZ NOT NULL
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_portfolio_tx_portfolio_executed
            ON portfolio_transactions (portfolio_id, executed_at ASC, id ASC)
        """
    )

    op.execute(
        """
        INSERT INTO instruments (symbol, asset_class, base_currency, quote_currency, source)
        VALUES
            ('SPY',  'equity', 'SPY',  'USD', 'yahoo'),
            ('AAPL', 'equity', 'AAPL', 'USD', 'yahoo'),
            ('MSFT', 'equity', 'MSFT', 'USD', 'yahoo'),
            ('NVDA', 'equity', 'NVDA', 'USD', 'yahoo')
        ON CONFLICT (symbol) DO NOTHING
        """
    )

    op.execute(
        """
        INSERT INTO portfolios (id, name, base_currency, is_demo)
        VALUES (
            '00000000-0000-4000-8000-000000000001',
            'Scryer Demo Portfolio (PLN)',
            'PLN',
            TRUE
        )
        ON CONFLICT DO NOTHING
        """
    )

    op.execute(
        """
        INSERT INTO portfolio_transactions (
            id,
            portfolio_id,
            symbol,
            side,
            quantity,
            price,
            currency,
            fx_rate_to_base,
            fee,
            executed_at
        )
        VALUES
            (
                '00000000-0000-4000-8000-000000000101',
                '00000000-0000-4000-8000-000000000001',
                'SPY',
                'BUY',
                18.00000000,
                540.00000000,
                'USD',
                4.01500000,
                19.00000000,
                '2026-04-15T14:30:00+00:00'
            ),
            (
                '00000000-0000-4000-8000-000000000102',
                '00000000-0000-4000-8000-000000000001',
                'AAPL',
                'BUY',
                25.00000000,
                212.50000000,
                'USD',
                3.99200000,
                15.00000000,
                '2026-05-20T15:00:00+00:00'
            ),
            (
                '00000000-0000-4000-8000-000000000103',
                '00000000-0000-4000-8000-000000000001',
                'BTCUSDT',
                'BUY',
                0.02500000,
                68500.00000000,
                'USDT',
                4.04500000,
                12.00000000,
                '2026-06-18T10:00:00+00:00'
            ),
            (
                '00000000-0000-4000-8000-000000000104',
                '00000000-0000-4000-8000-000000000001',
                'MSFT',
                'BUY',
                10.00000000,
                418.00000000,
                'USD',
                4.06800000,
                15.00000000,
                '2026-07-10T14:45:00+00:00'
            ),
            (
                '00000000-0000-4000-8000-000000000105',
                '00000000-0000-4000-8000-000000000001',
                'NVDA',
                'BUY',
                25.00000000,
                118.40000000,
                'USD',
                4.11200000,
                12.50000000,
                '2026-08-22T16:15:00+00:00'
            ),
            (
                '00000000-0000-4000-8000-000000000106',
                '00000000-0000-4000-8000-000000000001',
                'ETHUSDT',
                'BUY',
                0.45000000,
                2650.00000000,
                'USDT',
                4.13500000,
                10.00000000,
                '2026-09-12T12:00:00+00:00'
            )
        ON CONFLICT (id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute("DROP TABLE IF EXISTS portfolio_transactions")
    op.execute("DROP TABLE IF EXISTS portfolios")
    op.execute("DROP TABLE IF EXISTS fx_rates")
    op.execute("DROP TABLE IF EXISTS market_candles_1d")
    op.execute("DELETE FROM market_candles_1m WHERE symbol IN ('SPY', 'AAPL', 'MSFT', 'NVDA')")
    op.execute("DELETE FROM instruments WHERE symbol IN ('SPY', 'AAPL', 'MSFT', 'NVDA')")
