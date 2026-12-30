"""Index a committee's sponsored bills (K-734).

Revision ID: k734_bill_sponsors_idx
Revises: k734_votes_idx
Create Date: 2026-12-10

find_bills' committee filter and count_bills' committee grouping read one committee's
sponsorships.
"""

from sqlfile import run_sql_file

revision = "k734_bill_sponsors_idx"
down_revision = "k734_votes_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
