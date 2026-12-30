"""Detailed summaries of bill versions and related bills by text similarity (K-54).

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-22

Three new core tables written by the text worker (the normalizer): core.detailed_summaries, one
structured machine summary per version and prompt version; core.bill_minhash, one MinHash
signature of each bill's newest text with its LSH band keys; and core.related_bills, up to ten
similar bills in the same jurisdiction and ten in others.
docs/decisions/0065-detailed-summaries-and-related-bills.md
"""

from sqlfile import run_sql_file

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
