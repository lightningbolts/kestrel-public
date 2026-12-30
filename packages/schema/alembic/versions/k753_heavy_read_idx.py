"""Index the reads that scanned whole tables (K-753).

Revision ID: k753_heavy_read_idx
Revises: k734_lda_filings_idx
Create Date: 2026-12-10

The dashboards' source list read all of core.votes for one session; the text backlog counted a
host's open jobs from all of ingest.jobs.
"""

from sqlfile import run_sql_file

revision = "k753_heavy_read_idx"
down_revision = "k734_lda_filings_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
