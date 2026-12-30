"""The Illinois fast adapter's freshness target (K-154, decision 0188).

Revision ID: k154_il_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `il-ilga` adapter (the Status of Bills report, the bill status pages, and the nightly
BillStatus XML) gets its 2-hour in-session freshness target.
"""

from sqlfile import run_sql_file

revision = "k154_il_fast"
down_revision = "k153_ri_votes_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
