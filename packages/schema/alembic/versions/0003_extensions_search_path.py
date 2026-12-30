"""Make ids and pgcrypto calls work where pgcrypto lives in the extensions schema (Supabase).

Revision ID: 0003
Revises: k16_workspace_insights
Create Date: 2026-11-21

uuid_v7() no longer calls pgcrypto's gen_random_bytes, and every login role gets extensions on
its search path. docs/decisions/0030.
"""

from sqlfile import run_sql_file

revision = "0003"
down_revision = "k16_workspace_insights"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
