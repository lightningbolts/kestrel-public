"""Page every legislature's floor roll calls from one index (K-1047).

Revision ID: k1047_votes_floor_newest
Revises: k1044_votes_motion_trgm
Create Date: 2026-12-24

The list of every legislature's floor roll calls read a page from each of 154 chambers and merged
them, and a common search word walked most roll calls: 5 s and more in production. This index holds
the floor roll calls of every chamber in the list's order (decision 0914).
"""

from sqlfile import run_sql_file

revision = "k1047_votes_floor_newest"
down_revision = "k1044_votes_motion_trgm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
