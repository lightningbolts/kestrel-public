"""North Carolina fast adapter freshness target (K-112, decision 0159).

Revision ID: k112_nc_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `nc-ncleg` adapter (ncleg.gov chamber action feeds) gets its 5-minute freshness target
in session.
"""

from sqlfile import run_sql_file

revision = "k112_nc_fast"
down_revision = "k111_mi_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
