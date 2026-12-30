"""Vermont milestones from the Bills Passed lists (K-156, decision 0246).

Revision ID: k156_vt_milestones
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `vt-legislature-milestones` adapter gets its 30-minute freshness target, in session only.
"""

from sqlfile import run_sql_file

revision = "k156_vt_milestones"
down_revision = "k155_id_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
