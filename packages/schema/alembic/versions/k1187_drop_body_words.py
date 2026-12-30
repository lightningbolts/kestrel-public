"""Drop the index of statute words that leaves out the state (K-1187).

Revision ID: k1187_drop_body_words
Revises: k1187_statute_state_words
Create Date: 2026-12-26

statutes_state_words answers every query the older index did. The drop is a revision of its own, so
it takes its lock only after the build has committed (decision 0965).
"""

from sqlfile import run_sql_file

revision = "k1187_drop_body_words"
down_revision = "k1187_statute_state_words"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
