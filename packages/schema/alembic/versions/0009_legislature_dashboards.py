"""Dashboards for every legislature and the national map figures (K-51, spec section 7).

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-22

Adds the 'summary' panel (one per legislature: bills this session, enacted, enactment rate, bills
acted on in the last 7 days, actions per week over 28 days) and its measures, and lets the job
read ingest.adapter_health to mark a legislature "Not current".
docs/decisions/0061-legislature-dashboards.md
"""

from sqlfile import run_sql_file

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
