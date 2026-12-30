"""Precomputed member activity for the people directory's sorts (K-50).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-22

ml.member_activity holds, per person, the seat the directory lists, the bills sponsored and
cosponsored, and the latest day of sponsorship or a recorded vote, so /people sorts by them and
lists former members without counting on open (AGENTS.md rule 25). Written only by
kestrel_ml.members, as kestrel_ml.
docs/decisions/0060-people-filters.md
"""

from sqlfile import run_sql_file

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
