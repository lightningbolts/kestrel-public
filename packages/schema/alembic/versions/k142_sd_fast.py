"""The South Dakota fast adapter's freshness target (K-142, decision 0149).

Revision ID: k142_sd_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `sd-legislature` adapter polls the Legislature's BillStatus payload every 5 minutes in
session, so its target is 5 minutes while a session is current.
"""

from sqlfile import run_sql_file

revision = "k142_sd_fast"
down_revision = "k141_mt_legmt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
