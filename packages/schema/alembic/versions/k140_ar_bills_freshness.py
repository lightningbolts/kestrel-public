"""The Arkansas bill action runner's freshness target (K-140, decision 0258).

Revision ID: k140_ar_bills_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ar-arkleg-bills` reads the day's Recent Activities list every 5 minutes and the bill page of
each bill that changed, so its target is 15 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k140_ar_bills_freshness"
down_revision = "k139_me_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
