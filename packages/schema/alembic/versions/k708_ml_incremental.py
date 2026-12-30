"""Index ingest.runs by finish time, and record each legislature's last full vote count (K-708).

Revision ID: k708_ml_incremental
Revises: k706_bulk_text_path_c
Create Date: 2026-12-09

The ML jobs asked "did a run change this scope?" once per scope each hour, and each ask scanned
ingest.runs: 49,271 calls, 71,208 s, 8.2 M pages since 2026-11-28. They now read the runs that
finished since their oldest count once per job, through this index. The voting-record job recounts
only the sessions with events between its daily full counts, so it keeps when it last counted
everything (docs/decisions/0689-ml-incremental-reads.md).
"""

from sqlfile import run_sql_file

revision = "k708_ml_incremental"
down_revision = "k706_bulk_text_path_c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
