"""Drop redundant bills_origin_chamber index (K-581, PERF-18).

Revision ID: k581_drop_dup_indexes
Revises: k579_perf_indexes
Create Date: 2026-12-06

core.bills_origin_chamber (origin_chamber_id) where removed_at is null is a 100% strict
leftmost-prefix duplicate of core.bills_chamber_session (origin_chamber_id, session_id,
jurisdiction_id) where removed_at is null.
"""

from sqlfile import run_sql_file

revision = "k581_drop_dup_indexes"
down_revision = "k579_perf_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
