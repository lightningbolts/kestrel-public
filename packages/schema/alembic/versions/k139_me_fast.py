"""The Maine fast adapter's freshness target (K-139, decision 0171).

Revision ID: k139_me_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`me-legislature` reads the Bill Tracker backend's Stamp and Rollcall change lists at every cron
start while Maine is in session, so its target is 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k139_me_fast"
down_revision = "k138_nh_gencourt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
