"""Statistics for the bill-number search expression (decision 0154).

Revision ID: k103_bill_identifier_stats
Revises: 0030
Create Date: 2026-11-26

The planner never reads expression statistics from a partial index, so for the bill-number arm of
a search it assumed half a percent of all bills matched (about 2,500) instead of a few dozen. With
that guess it read the bills in date order to fill a page, which reads every bill when a search
matches fewer than a page. Extended statistics on the same expression give it the real figure.
"""

from sqlfile import run_sql_file

revision = "k103_bill_identifier_stats"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
