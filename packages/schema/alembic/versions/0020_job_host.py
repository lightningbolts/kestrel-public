"""The host of each text fetch job, so workers take jobs whose host is free (decision 0093).

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-25

ingest.jobs gets a host column. A trigger fills it for every new fetch_text job from its version's
URL, and this migration fills it for the open ones. A partial index lets a claim find the next
job for one host at once.
"""

from sqlfile import run_sql_file

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
