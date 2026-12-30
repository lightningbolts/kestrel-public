"""Rhode Island roll calls and text versions (K-153, decision 0187).

Revision ID: k153_ri_votes_text
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `ri-rilegislature` adapter gets its 15-minute freshness target, in session only.
"""

from sqlfile import run_sql_file

revision = "k153_ri_votes_text"
down_revision = "k152_ok_okhouse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
