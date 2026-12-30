"""Every row that names a legislator is tied to the stored roles (K-225).

Revision ID: k225_legislator_links
Revises: k222_bill_data_freshness
Create Date: 2026-11-28

Sponsors gain `entity` (person, committee, office); a trigger fills a linked cast's party and
district from the role when the cast is written; core.cast_roles reads the role when a copy
is missing, and the vote views read it (decision 0306).
"""

from sqlfile import run_sql_file

revision = "k225_legislator_links"
down_revision = "k222_bill_data_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
