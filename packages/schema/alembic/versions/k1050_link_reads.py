"""Record which bill versions each code's statute links were built from (K-1050).

Revision ID: k1050_link_reads
Revises: k1047_votes_floor_newest
Create Date: 2026-12-24

The daily `statutes links` pass downloaded the body of every bill section (about 7.7 GB) to find
law cites, although few sections change in a day. A version's sections now carry a revision that a
trigger moves whenever they are written, and each code records the versions it has read, so the
pass reads only versions that are new or changed since (decision 0917).
"""

from sqlfile import run_sql_file

revision = "k1050_link_reads"
down_revision = "k1047_votes_floor_newest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
