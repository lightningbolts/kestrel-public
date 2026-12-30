"""Index a statute node's cite tail and a link's cite prefix, for the law pages (K-713).

Revision ID: k713_statute_page_reads
Revises: k712_code_bills_fks
Create Date: 2026-12-09

A state's law page found its node by the cite's right-hand end, which no index serves, so every
page read every node of the state; a section page's bills read every link of the state through a
LIKE prefix. Two indexes make both a few index lookups (decision 0693).
"""

from sqlfile import run_sql_file

revision = "k713_statute_page_reads"
down_revision = "k712_code_bills_fks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
