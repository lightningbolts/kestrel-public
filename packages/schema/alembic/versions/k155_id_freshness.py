"""Idaho fast adapter freshness target (K-155, decision 0245).

Revision ID: k155_id_freshness
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `id-legislature` adapter reads the Legislature's status list page every 15 minutes in
session. The statuses change when the day's journals post.
"""

from sqlfile import run_sql_file

revision = "k155_id_freshness"
down_revision = "k154_il_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
