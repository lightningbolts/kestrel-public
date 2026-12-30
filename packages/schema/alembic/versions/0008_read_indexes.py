"""Indexes and a narrower party-majority lookup for the public pages (decision 0062).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-22

The bill page's sponsor list scanned all of core.bill_sponsors, because the only index on
bill_id skips sponsors with no linked person. core.vote_cast_flags joined the whole of
core.vote_party_majorities, which groups every party cast on every roll call, so one member's
voting record read the whole vote_casts table (about 750 ms on production). The view now looks up
each cast's party majority for that cast's vote alone, through a small covering index.
docs/decisions/0062-site-speed.md
"""

from sqlfile import run_sql_file

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
