"""Add ml.law_counts: each legislature's orders, hearings, and code (K-594, decision 0622).

Revision ID: k594_law_counts
Revises: k587_bill_counts_enacted
Create Date: 2026-12-06

The dashboards maps, public and workspace, shade each state by its executive orders, hearings,
and statutes. Counting those tables while a reader waits breaks rule 25, so the hourly
dashboards job (kestrel_ml.dashboards) keeps one row per legislature here.
"""

from sqlfile import run_sql_file

revision = "k594_law_counts"
down_revision = "k587_bill_counts_enacted"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
