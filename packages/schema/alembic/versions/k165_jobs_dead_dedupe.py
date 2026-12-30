"""Find a version's dead text job by its key (decision 0221).

Revision ID: k165_jobs_dead_dedupe
Revises: k72_cited_summaries
Create Date: 2026-11-27

A reader's text request treats a version whose `fetch_text` job died as unavailable instead of
queuing the fetch again. The open-job index covers only pending and running jobs, so without this
index the check would read every job of the kind.
"""

from sqlfile import run_sql_file

revision = "k165_jobs_dead_dedupe"
down_revision = "k72_cited_summaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
