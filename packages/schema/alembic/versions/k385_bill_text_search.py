"""Index bill text for full-text search (K-385, decision 0448).

Revision ID: k385_bill_text_search
Revises: k364_floor_sponsor_kind
Create Date: 2026-12-02

core.bill_text_search holds one tsvector per chunk of each live version's text, with no text, and a
GIN index. A trigger on core.bill_versions drops a version's rows when it is removed or its text
changes, and queues an index_text job for the bill (kestrel_ingest.text.search_index).
"""

from sqlfile import run_sql_file

revision = "k385_bill_text_search"
down_revision = "k364_floor_sponsor_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
