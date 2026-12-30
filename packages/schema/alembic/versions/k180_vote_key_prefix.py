"""An index for vote source-key prefixes (K-180).

Revision ID: k180_vote_key_prefix
Revises: k174_voting_seats
Create Date: 2026-11-27

Adapters look up their own votes with `source_key like 'nj-njleg:222:%'`. The database's
collation keeps the unique index on source_key from serving a prefix match, so each lookup read
the whole index (3.4 seconds for New Jersey on 2026-11-27, and New Jersey's votes run hit the
statement timeout). A text_pattern_ops index serves every such prefix.
"""

from sqlfile import run_sql_file

revision = "k180_vote_key_prefix"
down_revision = "k174_voting_seats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
