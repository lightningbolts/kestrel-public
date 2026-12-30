"""Oklahoma House floor votes (K-152, decision 0178).

Revision ID: k152_ok_okhouse
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `ok-okhouse` roll call runner gets its 5-minute freshness target, in session only.
"""

from sqlfile import run_sql_file

revision = "k152_ok_okhouse"
down_revision = "k151_senate_floor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
