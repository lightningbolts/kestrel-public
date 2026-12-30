"""The New York fast adapter's freshness target (K-107, decision 0207).

Revision ID: k107_ny_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ny-nysenate` reads the Open Legislation update feed every 2 minutes in session, so a bill
change should reach core.bill_events within 5 minutes.
"""

from sqlfile import run_sql_file

revision = "k107_ny_fast"
down_revision = "k66_fiscal_rollups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
