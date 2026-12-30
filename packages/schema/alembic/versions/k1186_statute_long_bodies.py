"""List the few very long statutes, which the word index holds only in part (K-1186).

Revision ID: k1186_statute_long_bodies
Revises: k1185_statute_body_words
Create Date: 2026-12-26

The word index covers a text's first 200,000 characters, and places in it are sure only for the
first 16,383 words. 213 of 1.62 million texts are longer; a comparison reads those through
(decision 0964).
"""

from sqlfile import run_sql_file

revision = "k1186_statute_long_bodies"
down_revision = "k1185_statute_body_words"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
