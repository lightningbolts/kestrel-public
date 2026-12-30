"""Bulk text files: each listed file's time and size, per source (K-248, decision 0323).

Revision ID: k248_bulk_text_files
Revises: k245_pdc_lobbying
Create Date: 2026-11-28

The bulk text runners (Texas FTP, Illinois file repository) remember each file's listed time and
size, so a run fetches only files that changed (rule 4). A Texas session has tens of thousands of
files, too many for one ingest.cursors row.
"""

from sqlfile import run_sql_file

revision = "k248_bulk_text_files"
down_revision = "k245_pdc_lobbying"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
