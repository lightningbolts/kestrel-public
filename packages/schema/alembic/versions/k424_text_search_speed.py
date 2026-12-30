"""Answer bill text search from a window of the newest chunks (K-424, decision 0482).

Revision ID: k424_text_search_speed
Revises: k425_as_of_index
Create Date: 2026-12-03

Btrees on core.bill_text_search (version_date) and (session_id, version_date) let a search find
the date of the k-th newest chunk, of all legislatures or of one, and read, with the GIN index,
only the matches dated on or after it, instead of every match's heap row.
"""

from sqlfile import run_sql_file

revision = "k424_text_search_speed"
down_revision = "k425_as_of_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
