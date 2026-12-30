"""Partial indexes for the people import's cast fill and the restage died walk (K-185).

Revision ID: k185_cast_fill_indexes
Revises: k190_bill_menus
Create Date: 2026-11-27

The people import looked up its people's casts with no party through vote_casts_person_lookup,
which holds every cast, and read each one from the table to test party_at_vote: 571,000 casts
for Texas, and the read hit the 2-minute statement timeout in five states on 2026-11-27. The
restage's died walk read all 3.8 million actions to find the few that say a bill died, and
timed out on Hawaii. Each new index holds only the rows those lookups want (decision 0273).
"""

from sqlfile import run_sql_file

revision = "k185_cast_fill_indexes"
down_revision = "k190_bill_menus"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
