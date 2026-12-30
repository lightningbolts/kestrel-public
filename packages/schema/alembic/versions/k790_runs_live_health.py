"""Index live run history for the health check (K-790, decision 0742).

Revision ID: k790_runs_live_health
Revises: k791_hot_lookup_idx
Create Date: 2026-12-11
"""

from sqlfile import run_sql_file

revision = "k790_runs_live_health"
down_revision = "k791_hot_lookup_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
