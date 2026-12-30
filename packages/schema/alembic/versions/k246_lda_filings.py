"""Federal Lobbying Disclosure Act filings (K-246, decision 0324).

Revision ID: k246_lda_filings
Revises: k233_person_roles_district
Create Date: 2026-11-28

LD-1 registrations and LD-2 quarterly reports from LDA.gov: registrants, clients, lobbyists,
issue codes, activities, and the bills each activity names.
"""

from sqlfile import run_sql_file

revision = "k246_lda_filings"
down_revision = "k233_person_roles_district"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
