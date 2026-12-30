"""Five more state governor executive order lists (K-566, decision 0604).

Revision ID: k566_gov_orders
Revises: k561_code_levels
Create Date: 2026-12-06

Arizona, Delaware, Florida, Georgia, and Michigan are read once a day, like the Federal and
Washington lists and the four states from batch 1. There is no table change: every order goes
into core.executive_orders, which already takes any jurisdiction.
"""

from sqlfile import run_sql_file

revision = "k566_gov_orders"
down_revision = "k568_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
