"""The New Jersey bill runner's freshness target (K-117, decision 0234).

Revision ID: k117_nj_bills_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

nj-njleg-bills reads the legislature's hourly text database. Its target is 1 hour in session
(spec section 5).
"""

from sqlfile import run_sql_file

revision = "k117_nj_bills_freshness"
down_revision = "k114_oh_solar"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
