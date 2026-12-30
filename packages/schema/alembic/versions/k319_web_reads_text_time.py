"""The web role reads when a version's text was fetched (K-319).

Revision ID: k319_web_reads_text_time
Revises: k312_no_text_versions
Create Date: 2026-11-30

A column grant on ingest.raw_objects (url, source, fetched_at, http_status) to kestrel_web, so
the bill text panel's source line gives the real read time (decision 0392).
"""

from sqlfile import run_sql_file

revision = "k319_web_reads_text_time"
down_revision = "k312_no_text_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
