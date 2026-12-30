"""The Arizona fast adapter's freshness target (K-488, decision 0540).

Revision ID: k488_az_fast
Revises: k477_fiscal_offices
Create Date: 2026-12-04

`az-legservice` reads the Legislature's own list of updated bills (`BillsUpdated`) every 5
minutes in session, so an action should reach core.bill_events within 15 minutes.
"""

from sqlfile import run_sql_file

revision = "k488_az_fast"
down_revision = "k477_fiscal_offices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
