"""Record which process owns a run.

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-25

A run left 'running' by a process that died keeps the web app's source line on it. The host
and process id of the writer let `kestrel_ingest.pipeline.stale_runs` tell a run whose process
is gone from one still loading (decision 0110). Null for a run whose writer does not record it.
"""

from sqlfile import run_sql_file

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
