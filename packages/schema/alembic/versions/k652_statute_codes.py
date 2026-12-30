"""Add core.statute_codes: every loaded code, for the web's list (K-652, decision 0662).

Revision ID: k652_statute_codes
Revises: k647_bill_facet_counts
Create Date: 2026-12-08

The /law hub listed a hard-coded registry, so every state adapter needed a web change. The
normalizer now writes one row per code here when a load finishes, and the web reads this table
instead (rule 2). Washington and the U.S. Code are seeded from the rows already stored.
"""

from sqlfile import run_sql_file

revision = "k652_statute_codes"
down_revision = "k647_bill_facet_counts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
