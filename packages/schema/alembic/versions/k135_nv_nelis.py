"""The Nevada fast adapter's freshness target (K-135, decision 0184).

Revision ID: k135_nv_nelis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`nv-nelis` walks every Nevada bill's NELIS overview, about 25 minutes a pass in session, so its
target is 1 hour in session.
"""

from sqlfile import run_sql_file

revision = "k135_nv_nelis"
down_revision = "k134_la_legis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
