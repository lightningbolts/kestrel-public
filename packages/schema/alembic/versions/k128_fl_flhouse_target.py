"""The Florida fast adapter's freshness target (K-128, decision 0168).

Revision ID: k128_fl_flhouse_target
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `fl-flhouse` adapter reads the bills on the day's calendars and agendas at every run, so it
gets a 30-minute target in session. Every other Florida bill arrives through the citators within
an hour.
"""

from sqlfile import run_sql_file

revision = "k128_fl_flhouse_target"
down_revision = "k127_in_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
