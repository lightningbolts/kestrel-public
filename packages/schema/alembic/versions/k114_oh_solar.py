"""The Ohio fast adapter's freshness target (K-114, decision 0231).

Revision ID: k114_oh_solar
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `oh-solar` adapter reads the SOLAR API every 2 minutes in session: 5 minutes for new versions
and for actions on the day's calendared and agenda bills.
"""

from sqlfile import run_sql_file

revision = "k114_oh_solar"
down_revision = "k113_us_schedules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
