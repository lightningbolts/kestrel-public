"""North Dakota fast adapter freshness target (K-144, decision 0242).

Revision ID: k144_nd_legis_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `nd-legis` adapter polls the Legislative Council's bills.json and roll_call.json with
conditional GETs every 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k144_nd_legis_freshness"
down_revision = "k143_de_legis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
