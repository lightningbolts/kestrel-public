"""More summary lengths per bill version (K-61).

Revision ID: 0015
Revises: 0011
Create Date: 2026-11-22

One new core table written by the text worker (the normalizer): core.summary_lengths, a
one-sentence summary, a 100-word summary, and a legal detail of each version, per prompt version.
docs/decisions/0072-summary-lengths.md
"""

from sqlfile import run_sql_file

revision = "0015"
down_revision = "0011"  # K61-RECHAIN
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
