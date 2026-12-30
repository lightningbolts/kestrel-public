"""Index three hot lookups: statute as-of, committees, committee sittings (K-791, decision 0743).

Revision ID: k791_hot_lookup_idx
Revises: k780_part_bills
Create Date: 2026-12-12
"""

from sqlfile import run_sql_file

revision = "k791_hot_lookup_idx"
down_revision = "k780_part_bills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
