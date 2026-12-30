"""The coverage grid and its incidents (K-175, decision 0265).

Revision ID: k175_coverage
Revises: k174_voting_seats
Create Date: 2026-11-27

ingest.coverage holds one cell per jurisdiction, chamber, and measure, written each night by
kestrel_ingest.coverage; ingest.coverage_incidents holds the alerts for cells short with no
reason or that fell since the last run.
"""

from sqlfile import run_sql_file

revision = "k175_coverage"
down_revision = "k174_voting_seats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
