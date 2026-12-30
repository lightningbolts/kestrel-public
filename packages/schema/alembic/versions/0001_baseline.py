"""Baseline: core, ingest, ml, roles, and grants, split from schema.sql.

Revision ID: 0001
Revises:
Create Date: 2026-11-19
"""

from sqlfile import run_sql_file

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
