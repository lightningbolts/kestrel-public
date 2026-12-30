"""The Hawaii fast adapter's freshness target (K-145, decision 0173).

Revision ID: k145_hi_capitol
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

`hi-capitol` reads the Hawaii Legislature's six status reports every 5 minutes, so its target is
10 minutes in session. Open States stays as Hawaii's backstop.
"""

from sqlfile import run_sql_file

revision = "k145_hi_capitol"
down_revision = "k144_nd_legis_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
