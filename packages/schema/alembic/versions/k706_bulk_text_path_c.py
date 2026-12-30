"""Index ingest.bulk_text_files by path in byte order, for prefix reads (K-706).

Revision ID: k706_bulk_text_path_c
Revises: k709_statute_child_counts
Create Date: 2026-12-09

`text.bulk.seen` read a source's file markers with `path like <prefix>%`, which no generic plan
reads through an index, so each call read every row of the source (1,821 calls and 27.4 million
rows in eleven days). It now reads one folder at a time by a range of this index (decision 0687).
"""

from sqlfile import run_sql_file

revision = "k706_bulk_text_path_c"
down_revision = "k709_statute_child_counts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
