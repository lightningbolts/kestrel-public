"""The Maryland fast adapter's freshness target (K-118, decision 0254).

Revision ID: k118_md_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

`md-mgaleg` reads the floor proceedings every minute in session and the master list every 15
minutes: its target is 5 minutes in session, for floor actions (spec section 5).
"""

from sqlfile import run_sql_file

revision = "k118_md_fast"
down_revision = "k117_nj_bills_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
