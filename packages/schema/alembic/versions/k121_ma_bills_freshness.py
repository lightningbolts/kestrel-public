"""The Massachusetts bill action runner's freshness target (K-121, decision 0237).

Revision ID: k121_ma_bills_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ma-malegislature-bills` reads the bills on the day's calendars and hearing agendas on every
run, so its target is 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k121_ma_bills_freshness"
down_revision = "k120_al_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
