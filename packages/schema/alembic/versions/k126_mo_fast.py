"""The Missouri fast adapter's freshness target (K-126, decision 0255).

Revision ID: k126_mo_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`mo-legislature` reads the Senate's daily action list every 2 minutes in session, so its target
is 5 minutes. House actions follow within an hour, on the House's own half-hour polling rule.
"""

from sqlfile import run_sql_file

revision = "k126_mo_fast"
down_revision = "k125_ky_lrc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
