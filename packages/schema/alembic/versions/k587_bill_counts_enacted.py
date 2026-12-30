"""Add the enacted count to ml.bill_counts (K-587, decision 0616).

Revision ID: k587_bill_counts_enacted
Revises: k581_drop_dup_indexes
Create Date: 2026-12-06

The /law hub and /dashboards counted every live bill and every enacted bill on a cache miss
(14 s and 4.6 s on production), past the web app's read ceiling, so both pages returned 500.
ml.bill_counts already holds each session's bill count; it now holds the enacted count too.
A constant default makes the new column a catalog-only change.
"""

from sqlfile import run_sql_file

revision = "k587_bill_counts_enacted"
down_revision = "k581_drop_dup_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
