"""Index the LDA filing behind a linked report (K-734).

Revision ID: k734_lda_filings_idx
Revises: k734_lobby_reports_idx
Create Date: 2026-12-10

find_lobbying reads a report's LDA filing for its document link, filed amounts, and the filing
uuid a lobby_bill_link's evidence names.
"""

from sqlfile import run_sql_file

revision = "k734_lda_filings_idx"
down_revision = "k734_lobby_reports_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
