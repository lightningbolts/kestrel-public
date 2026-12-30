"""The Indiana fast adapter's freshness target (K-127, decision 0163).

Revision ID: k127_in_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`in-iga` re-reads every Indiana bill within an hour in session (and the day's agenda bills
every 15 minutes), so an action should reach core.bill_events within 1 hour.
"""

from sqlfile import run_sql_file

revision = "k127_in_fast"
down_revision = "k126_mo_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
