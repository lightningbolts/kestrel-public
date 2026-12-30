"""Index each feed's newest finished live read per legislature (K-833, decision 0754).

Revision ID: k833_live_read_idx
Revises: k790_runs_live_health
Create Date: 2026-12-13
"""

from sqlfile import run_sql_file

revision = "k833_live_read_idx"
down_revision = "k790_runs_live_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
