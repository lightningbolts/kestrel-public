"""Five more governor executive order lists (K-568, decision 0606).

Revision ID: k568_gov_orders
Revises: k561_code_levels
Create Date: 2026-12-05

Puerto Rico, Alabama, Alaska, Arkansas, and California join the executive order sources. The
table and pages already take any jurisdiction; this adds one freshness target per list, read
once a day like the others.
"""

from sqlfile import run_sql_file

revision = "k568_gov_orders"
down_revision = "k567_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
