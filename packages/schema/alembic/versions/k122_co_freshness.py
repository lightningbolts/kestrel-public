"""The Colorado fast adapter's freshness target (K-122, decision 0257).

Revision ID: k122_co_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `co-leg` adapter reads the General Assembly's bill search sorted by last action; its target
is 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k122_co_freshness"
down_revision = "k121_ma_bills_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
