"""Schedule the daily pg_partman maintenance with pg_cron where the host has it (Supabase).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-19

Hosts without pg_cron (local Docker, CI) run the same call from the worker's cron instead:
infra/cron/crontab and `python -m kestrel_ingest.maintenance`.
"""

from sqlfile import run_sql_file

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
