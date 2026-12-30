"""An index on a legislature's bills by change time, to date panels by their newest check
(K-425, decision 0483).

Revision ID: k425_as_of_index
Revises: k385_bill_text_search
Create Date: 2026-12-03

A panel's feed time moves past the count only while no bill of the legislature has changed since.
"""

from sqlfile import run_sql_file

revision = "k425_as_of_index"
down_revision = "k385_bill_text_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
