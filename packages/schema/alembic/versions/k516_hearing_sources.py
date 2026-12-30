"""Freshness targets for the West Virginia and DC hearings adapters (K-516, decision 0566).

Revision ID: k516_hearing_sources
Revises: k168_rcw_statutes
Create Date: 2026-12-05

`wv-wvlegis` and `dc-council` are hearings-only fast adapters (`primary=False`): Open States owns
their bills, so they have no bill freshness row, but the health check still needs a target for
their live runs. Cron starts each every 15 minutes in session and every 30 between sessions.
"""

from sqlfile import run_sql_file

revision = "k516_hearing_sources"
down_revision = "k168_rcw_statutes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
