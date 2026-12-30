"""The Alaska fast adapter's freshness target (K-136, decision 0240).

Revision ID: k136_ak_basis_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `ak-basis` adapter reads the Legislature's BASIS change list at every cron start in session:
its target is 5 minutes, in session only.
"""

from sqlfile import run_sql_file

revision = "k136_ak_basis_freshness"
down_revision = "k135_nv_nelis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
