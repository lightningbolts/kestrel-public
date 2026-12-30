"""More national map modes and dashboard metrics (K-59, spec section 7).

Revision ID: 0013
Revises: 0011
Create Date: 2026-11-22

Adds four dashboard panels (bottlenecks, passage_time, sponsor_success, bipartisan) and the
measures they and the new national map modes write: time to passage, bipartisan sponsorship,
the rising topic, and committee referrals reported out.
docs/decisions/0070-dashboard-metrics.md
"""

from sqlfile import run_sql_file

revision = "0013"
down_revision = "0012"  # K59-RECHAIN
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
