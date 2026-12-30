"""The Wyoming fast adapter's freshness target (K-137, decision 0172).

Revision ID: k137_wy_wyoleg
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`wy-wyoleg` reads the Wyoming Legislature's OData change list every 2 minutes, so its target is
5 minutes in session. Open States keeps its own 6-hour row for Wyoming as the backstop.
"""

from sqlfile import run_sql_file

revision = "k137_wy_wyoleg"
down_revision = "k136_ak_basis_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
