"""Bill counts kept ahead of time, and an index for bill-number search (decision 0148).

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-26

The public bill list counted every bill on a cache miss (about 9 seconds for all of them), listed
the bill types by reading every bill (about 2 seconds), and matched a bill number with an ilike
that no index served, so every word search read the whole bills table. ml.bill_counts holds each
session's bill count and bill types, written by kestrel_ml.dashboards when it recounts a
legislature, and bills_identifier_compact serves the bill-number match.
"""

from sqlfile import run_sql_file

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
