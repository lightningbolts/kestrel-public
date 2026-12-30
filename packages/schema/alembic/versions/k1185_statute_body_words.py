"""Index the words of each statute's text, for the law on a topic (K-1185).

Revision ID: k1185_statute_body_words
Revises: k1041_validate_events
Create Date: 2026-12-26

A topic's law was looked up by headings alone. California's and Maryland's sections have none that
say anything, and elsewhere a rule under another heading was missed (decision 0963).
"""

from sqlfile import run_sql_file

revision = "k1185_statute_body_words"
down_revision = "k1041_validate_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
