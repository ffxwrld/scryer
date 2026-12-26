"""Create sec_cik_map and sec_form4_transactions tables and indexes.

Revision ID: 0005_sec_form4
Revises: 0004_anomaly_events
Create Date: 2026-12-22 23:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_sec_form4"
down_revision: str | None = "0004_anomaly_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sec_cik_map (
            symbol      TEXT PRIMARY KEY,
            cik         CHAR(10) NOT NULL CHECK (cik ~ '^[0-9]{10}$'),
            entity_name TEXT NULL,
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        INSERT INTO sec_cik_map (symbol, cik, entity_name)
        VALUES
            ('AAPL', '0000320193', 'Apple Inc.'),
            ('MSFT', '0000789019', 'Microsoft Corporation'),
            ('NVDA', '0001045810', 'NVIDIA Corporation')
        ON CONFLICT (symbol) DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sec_form4_transactions (
            id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            accession_number    TEXT NOT NULL,
            transaction_index   INT NOT NULL CHECK (transaction_index >= 0),
            symbol              TEXT NOT NULL,
            cik                 CHAR(10) NOT NULL CHECK (cik ~ '^[0-9]{10}$'),
            insider_name        TEXT NOT NULL,
            insider_title       TEXT NULL,
            is_director         BOOLEAN NOT NULL DEFAULT FALSE,
            is_officer          BOOLEAN NOT NULL DEFAULT FALSE,
            is_amendment        BOOLEAN NOT NULL DEFAULT FALSE,
            is_derivative       BOOLEAN NOT NULL DEFAULT FALSE,
            transaction_code    TEXT NOT NULL,
            transaction_date    DATE NOT NULL,
            filing_accepted_at  TIMESTAMPTZ NOT NULL,
            shares              NUMERIC(20, 8) NOT NULL CHECK (shares > 0),
            price_per_share     NUMERIC(20, 8) NULL CHECK (
                price_per_share IS NULL OR price_per_share >= 0
            ),
            total_value_usd     NUMERIC(20, 8) NULL CHECK (
                total_value_usd IS NULL OR total_value_usd >= 0
            ),
            footnote_text       TEXT NULL,
            source_url          TEXT NOT NULL,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_sec_form4_accession_tx_idx UNIQUE (accession_number, transaction_index)
        )
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_sec_form4_symbol_tx_date_desc
            ON sec_form4_transactions (symbol, transaction_date DESC, filing_accepted_at DESC)
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_sec_form4_filing_accepted_desc
            ON sec_form4_transactions (filing_accepted_at DESC)
        """
    )

    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_sec_form4_code_tx_date
            ON sec_form4_transactions (transaction_code, transaction_date DESC)
            WHERE transaction_code = 'P' AND is_derivative = FALSE
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")

    op.execute("DROP TABLE IF EXISTS sec_form4_transactions CASCADE")
    op.execute("DROP TABLE IF EXISTS sec_cik_map CASCADE")
