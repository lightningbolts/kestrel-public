"""Executive orders from the President and governors (K-60).

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-22

One new core table, core.executive_orders, written by the normalizer from the Federal Register
and Washington Governor adapters, and freshness targets for both adapters.
docs/decisions/0071-executive-orders.md
"""

from sqlfile import run_sql_file

revision = "0014"
down_revision = "0013"  # K60-RECHAIN: the head of main when this merges
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
