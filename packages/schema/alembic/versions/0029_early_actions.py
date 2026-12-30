"""Early floor results from unofficial sources (K-151, decision 0152).

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-26

core.early_actions holds a floor result read from a source that is faster than the official
record and is not that record: the Senate Periodical Press Gallery floor log first, and the House
floor source of K-106 next. Each row is a hint until the official action confirms or corrects it.
"""

from sqlfile import run_sql_file

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
