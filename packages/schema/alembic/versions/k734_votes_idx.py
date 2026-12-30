"""Index a committee's roll calls (K-734).

Revision ID: k734_votes_idx
Revises: k734_bill_actions_idx
Create Date: 2026-12-10

find_bills' committee filter and count_bills' committee grouping read one committee's votes.
"""

from sqlfile import run_sql_file

revision = "k734_votes_idx"
down_revision = "k734_bill_actions_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
