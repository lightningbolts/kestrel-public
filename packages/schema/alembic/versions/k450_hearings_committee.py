"""Read a committee's hearings from an index (K-450, decision 0506).

Revision ID: k450_hearings_committee
Revises: k440_web_reads
Create Date: 2026-12-03

One index on core.hearings by committee and start time. A committee page's upcoming and past
hearings, the hearings page's committee filter and menu, and the hearings in the site search read
it instead of every hearing of the legislature, or of every legislature.
"""

from sqlfile import run_sql_file

revision = "k450_hearings_committee"
down_revision = "k440_web_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
