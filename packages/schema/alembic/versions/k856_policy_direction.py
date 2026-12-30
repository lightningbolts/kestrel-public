"""Policy direction from a bill's detailed summary (K-856, decision 0764).

Revision ID: k856_policy_direction
Revises: k833_live_read_idx
Create Date: 2026-12-14
"""

from sqlfile import run_sql_file

revision = "k856_policy_direction"
down_revision = "k857_policy_embeddings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
