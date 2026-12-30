"""Drop the foreign keys production still has on core.statute_code_bills (K-712).

Revision ID: k712_code_bills_fks
Revises: k708_ml_incremental
Create Date: 2026-12-09

Production applied K-694's first version of k694_code_bills, which created the table with three
foreign keys; K-697 then edited the revision to create none, so a fresh database and schema.sql
have none and production differs from them (decision 0686, amended for K-712). On a fresh
database each drop is a no-op.
"""

from sqlfile import run_sql_file

revision = "k712_code_bills_fks"
down_revision = "k708_ml_incremental"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
