"""Index the diff_versions jobs by key (K-300, decision 0375).

Revision ID: k300_diff_versions_jobs
Revises: k299_wrong_name_links
Create Date: 2026-11-30

A text publish keeps a reader's requested diff by finding its diff_versions job in any status. With
no index that serves every status, the check scanned all of ingest.jobs on every publish.
"""

from sqlfile import run_sql_file

revision = "k300_diff_versions_jobs"
down_revision = "k299_wrong_name_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
