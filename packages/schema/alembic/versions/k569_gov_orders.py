"""The Connecticut and Hawaii governor executive order adapters (K-569, decision 0607).

Revision ID: k569_gov_orders
Revises: k561_code_levels
Create Date: 2026-12-05

Adds the two paged governor order lists as freshness targets; no table changes. Both are read
once a day, like the Federal, Washington, and batch-1 state lists.
"""

from sqlfile import run_sql_file

revision = "k569_gov_orders"
down_revision = "k566_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
