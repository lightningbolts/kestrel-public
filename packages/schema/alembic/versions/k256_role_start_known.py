"""A role start date the source did not give (K-256, decision 0334).

Revision ID: k256_role_start_known
Revises: k248_bulk_text_files
Create Date: 2026-11-29

core.person_roles.start_known is false when the people import set the start date itself,
because the source listed the role with no start date.
"""

from sqlfile import run_sql_file

revision = "k256_role_start_known"
down_revision = "k248_bulk_text_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
