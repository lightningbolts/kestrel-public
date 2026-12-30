"""Find floor roll calls by words in the motion across every legislature (K-1044).

Revision ID: k1044_votes_motion_trgm
Revises: k1033_topic_counts
Create Date: 2026-12-24

The floor votes page now lists every legislature's roll calls ("All legislatures"), by keyset, one
chamber's floor index at a time. A search there for a rare word in the motion walked every chamber's
whole floor index, about a second at 1.5 million roll calls. This trigram index on the floor roll
calls' motions answers which roll calls match before the page is read (decision 0912).
"""

from sqlfile import run_sql_file

revision = "k1044_votes_motion_trgm"
down_revision = "k1033_topic_counts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
