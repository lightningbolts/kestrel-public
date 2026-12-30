"""Index the words of each statute's text together with its state (K-1187).

Revision ID: k1187_statute_state_words
Revises: k1186_statute_long_bodies
Create Date: 2026-12-26

A comparison looks up some thirty pairs of words for each state. With words alone in the index, each
lookup read the matches of all 42 states and threw 41 away (decision 0965).
"""

from sqlfile import run_sql_file

revision = "k1187_statute_state_words"
down_revision = "k1186_statute_long_bodies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
