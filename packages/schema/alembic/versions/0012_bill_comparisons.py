"""Stored comparisons of bills across legislatures (K-58).

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-22

core.bill_comparisons holds the machine-written synthesis of how 2 to 6 bills differ, written by
the compare_bills job in the text worker (the normalizer). A partial index on ingest.jobs counts
each signed-in user's comparison requests for the per-user daily limit (AGENTS.md rule 18).
docs/decisions/0069-compare-bills.md
"""

from sqlfile import run_sql_file

revision = "0012"
down_revision = "0015"  # K58-RECHAIN
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
