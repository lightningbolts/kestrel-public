"""Puerto Rico's SUTRA fast adapter (K-150).

Revision ID: k150_pr_sutra
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `pr-sutra` adapter gets its 15-minute freshness target.
"""

from sqlfile import run_sql_file

revision = "k150_pr_sutra"
down_revision = "k148_ne_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
