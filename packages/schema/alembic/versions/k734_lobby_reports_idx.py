"""Index the lobbying filings' period, names, and subjects (K-734).

Revision ID: k734_lobby_reports_idx
Revises: k734_bill_sponsors_idx
Create Date: 2026-12-10

find_lobbying orders by period and filters by client name, filer name, and LDA issue code.
"""

from sqlfile import run_sql_file

revision = "k734_lobby_reports_idx"
down_revision = "k734_bill_sponsors_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
