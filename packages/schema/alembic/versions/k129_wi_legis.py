"""The Wisconsin fast adapter's freshness target (K-129, decision 0164).

Revision ID: k129_wi_legis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `wi-legis` adapter reads the vote lists, the day's floor calendars and committee meetings,
and the bills on them every 5 minutes in session; other bills come round in about an hour.
"""

from sqlfile import run_sql_file

revision = "k129_wi_legis"
down_revision = "k128_fl_flhouse_target"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
