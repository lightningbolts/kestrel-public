"""Index the bill list's chamber filter and its source lines (K-317, decision 0390).

Revision ID: k317_runs_finished_idx
Revises: k319_web_reads_text_time
Create Date: 2026-11-30

The bill list's source line reads each adapter's latest succeeded run, and its chamber filter
counts the bills of every chamber of one kind. With no index for either, each read visited every
run or every bill.
"""

from sqlfile import run_sql_file

revision = "k317_runs_finished_idx"
down_revision = "k319_web_reads_text_time"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
