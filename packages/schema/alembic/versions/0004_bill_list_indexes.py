"""Indexes for the public bill list's filters and sorts (K-31).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-21

One index per list order (latest action, newest introduced, bill number), for every legislature
and for one, so a keyset page reads only its own rows; a GIN index for the subject filter; and an
index from a person to the bills they sponsor. docs/decisions/0044-bill-filters.md
"""

from sqlfile import run_sql_file

revision = "0004"
down_revision = "k32_vote_casts_vote"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
