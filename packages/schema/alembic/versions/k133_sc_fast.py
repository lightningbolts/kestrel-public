"""South Carolina fast adapter freshness target (K-133, decision 0170).

Revision ID: k133_sc_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `sc-statehouse` adapter (scstatehouse.gov status activity reports) gets its 10-minute
freshness target in session.
"""

from sqlfile import run_sql_file

revision = "k133_sc_fast"
down_revision = "k132_ut_legislature"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
