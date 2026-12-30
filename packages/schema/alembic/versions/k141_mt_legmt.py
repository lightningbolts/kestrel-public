"""The Montana fast adapter's freshness target (K-141, decision 0241).

Revision ID: k141_mt_legmt
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

`mt-legmt` reads api.legmt.gov every 5 minutes in session; a status change must reach
core.bill_events within 15 minutes.
"""

from sqlfile import run_sql_file

revision = "k141_mt_legmt"
down_revision = "k140_ar_bills_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
