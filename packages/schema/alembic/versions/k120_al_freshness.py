"""The Alabama fast adapter's freshness target (K-120, decision 0236).

Revision ID: k120_al_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`al-alison` reads the ALISON GraphQL change list every 2 minutes in session, for a 5-minute
target.
"""

from sqlfile import run_sql_file

revision = "k120_al_freshness"
down_revision = "k119_or_olis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
