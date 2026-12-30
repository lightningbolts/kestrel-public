"""Precomputed voting records and ordered vote indexes for the person page (K-192).

Revision ID: k192_person_page_reads
Revises: k185_cast_fill_indexes
Create Date: 2026-11-27

A heavy voter's page took 12 to 17 seconds on a cold cache. Its voting record read
core.vote_cast_flags, which counts a party majority for every cast, and its recent votes joined
every one of the person's casts before keeping 15. kestrel_ml.members now writes each person's
per-session counts and party breaks into ml, and two partial indexes on core.votes let both reads
walk a chamber's or a session's roll calls newest first and stop at the page.
docs/decisions/0279-person-page-reads.md
"""

from sqlfile import run_sql_file

revision = "k192_person_page_reads"
down_revision = "k185_cast_fill_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
