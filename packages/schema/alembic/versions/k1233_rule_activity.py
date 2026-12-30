"""Add core.rule_activity: how many filings change each part of a rule code (K-1233).

Revision ID: k1233_rule_activity
Revises: k1187_drop_body_words
Create Date: 2026-12-28

The Rules pages draw a code as a treemap, icicle, outline, and web, shaded by the register filings
that change each part. Counting them for a title at request time walks every section under it, so
the rules jobs write one row per part here and the page reads them (rule 25; decision 1001).
"""

from sqlfile import run_sql_file

revision = "k1233_rule_activity"
down_revision = "k1187_drop_body_words"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
