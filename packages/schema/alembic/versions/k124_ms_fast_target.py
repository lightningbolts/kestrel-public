"""The Mississippi fast adapter's freshness target (K-124, decision 0165).

Revision ID: k124_ms_fast_target
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ms-billstatus` polls the session's change list every 2 minutes and reads only the measures
whose listing changed, so its data may be at most 5 minutes old while Mississippi is in session.
"""

from sqlfile import run_sql_file

revision = "k124_ms_fast_target"
down_revision = "k123_ks_fast_adapter"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
