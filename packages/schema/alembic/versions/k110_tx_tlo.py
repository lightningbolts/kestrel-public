"""The Texas Legislature Online fast adapter (K-110, decision 0230).

Revision ID: k110_tx_tlo
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `tx-tlo` adapter gets its 1-hour freshness target, in session only.
"""

from sqlfile import run_sql_file

revision = "k110_tx_tlo"
down_revision = "k109_ca_leginfo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
