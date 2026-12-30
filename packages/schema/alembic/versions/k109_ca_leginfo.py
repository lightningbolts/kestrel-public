"""California's daily adapter (K-109, decision 0160).

Revision ID: k109_ca_leginfo
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `ca-leginfo` adapter keeps its copy of the Legislature's pubinfo rows, one document per
bill, so a nightly incremental zip (only the rows that changed) can rebuild each changed bill's
whole snapshot. Its freshness target is 1 day in session.
"""

from sqlfile import run_sql_file

revision = "k109_ca_leginfo"
down_revision = "k108_pa_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
