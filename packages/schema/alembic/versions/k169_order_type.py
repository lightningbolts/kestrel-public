"""The order type and the first four state governor adapters (K-169, decision 0596).

Revision ID: k169_order_type
Revises: k496_az_jlbc
Create Date: 2026-12-05

Adds core.executive_orders.order_type so a proclamation, memorandum, directive, or
administrative order is not shown as an executive order. Existing rows stay executive_order.
The four state lists are read once a day, like the Federal and Washington lists.
"""

from sqlfile import run_sql_file

revision = "k169_order_type"
down_revision = "k496_az_jlbc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
