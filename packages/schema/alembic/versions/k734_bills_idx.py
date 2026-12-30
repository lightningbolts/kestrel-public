"""Index the bill lookup's source bill type (K-734).

Revision ID: k734_bills_idx
Revises: k713_statute_page_reads
Create Date: 2026-12-10

find_bills and count_bills filter by a source bill type such as HB. billListWhere's other
filters read their own existing indexes; this one keeps the type filter an index read.
"""

from sqlfile import run_sql_file

revision = "k734_bills_idx"
down_revision = "k713_statute_page_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
