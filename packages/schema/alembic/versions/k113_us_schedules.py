"""The House floor schedule and the House and Senate committee meetings (K-113, decision 0253).

Revision ID: k113_us_schedules
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `us-schedules` adapter gets its 15-minute freshness target in session.
"""

from sqlfile import run_sql_file

revision = "k113_us_schedules"
down_revision = "k112_nc_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
