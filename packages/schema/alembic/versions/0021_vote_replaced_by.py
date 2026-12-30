"""The roll call that replaced a retired copy, so links to the copy still work.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-25

When a primary source or a state's own roll call feed takes over another source's copy of a
roll call (decisions 0014 and 0095), the copy is retired. core.votes.replaced_by names the row
that replaced it, and the vote page sends a link to the copy there.
"""

from sqlfile import run_sql_file

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
