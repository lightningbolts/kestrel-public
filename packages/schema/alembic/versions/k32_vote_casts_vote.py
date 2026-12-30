"""Index vote casts by vote, for tallies.

Revision ID: k32_vote_casts_vote
Revises: k34_search
Create Date: 2026-11-21

A roll call's Aye and Nay totals count every cast on the vote, linked to a person or not. The
existing indexes lead on person_id or skip unlinked casts, so a tally scanned the table. The
voting record (decision 0039) and core.vote_tallies both look casts up by vote_id alone.
"""

from sqlfile import run_sql_file

revision = "k32_vote_casts_vote"
down_revision = "k34_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
