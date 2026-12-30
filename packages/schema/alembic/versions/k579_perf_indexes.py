"""Add missing hot-path indexes on core and ingest tables (K-579, PERF-06, decision 0614).

Revision ID: k579_perf_indexes
Revises: k575_relations_related
Create Date: 2026-12-06
"""

from sqlfile import run_sql_file

revision = "k579_perf_indexes"
down_revision = "k575_relations_related"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
