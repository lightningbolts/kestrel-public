"""Cold loads under a second for /votes, /dashboards, and /people?sort=tenure (K-188).

Revision ID: k188_cold_loads
Revises: k192_person_page_reads
Create Date: 2026-11-27

An index for a chamber's roles by start date, the start of service of each member's listed seat
in ml.member_activity, and the national dashboard table as one precomputed row (decision 0278).
"""

from sqlfile import run_sql_file

revision = "k188_cold_loads"
down_revision = "k192_person_page_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
