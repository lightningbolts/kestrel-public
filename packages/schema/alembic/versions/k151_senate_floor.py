"""The Senate LIS floor activity file (K-151, decision 0244).

Revision ID: k151_senate_floor
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `us-senate-floor` adapter gets its freshness target: 1 day in session, because LIS posts a
day's file the next morning.
"""

from sqlfile import run_sql_file

revision = "k151_senate_floor"
down_revision = "k150_pr_sutra"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
