"""No alerts for Congress history: close the match_event jobs of pre-backfill BILLSTATUS runs.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-22

Data only. Live BILLSTATUS runs that started before any K-04 bulk backfill had finished recorded
the history of every bill core did not hold yet. Their pending match_event jobs are closed with
no deliveries (AGENTS.md rule 5); the events stay. docs/decisions/0051-congress-history-events.md
"""

from sqlfile import run_sql_file

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
