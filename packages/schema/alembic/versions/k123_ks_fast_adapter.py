"""The Kansas fast adapter's freshness target (K-123, decision 0166).

Revision ID: k123_ks_fast_adapter
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ks-kslegislature` reads the Kansas Legislature's events list every 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k123_ks_fast_adapter"
down_revision = "k122_co_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
