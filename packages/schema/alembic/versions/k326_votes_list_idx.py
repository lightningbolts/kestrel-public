"""Index the floor vote list's roll calls (K-326, decision 0399).

Revision ID: k326_votes_list_idx
Revises: k320_home_sources
Create Date: 2026-11-30

The floor vote list counts and pages one legislature's floor roll calls. Its only index,
votes_chamber_roll_calls, holds committee roll calls too, so the count read every one of the
chamber's roll calls from the table to drop the committee votes.
"""

from sqlfile import run_sql_file

revision = "k326_votes_list_idx"
down_revision = "k320_home_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
