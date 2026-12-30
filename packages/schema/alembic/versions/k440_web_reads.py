"""Speed the web reads still over a second (K-440, decision 0498).

Revision ID: k440_web_reads
Revises: k437_workspace_speed
Create Date: 2026-12-03

Two indexes and lower autovacuum thresholds for core.bills. A bill list's total and its capped
match count with the chamber filter, in one legislature or one session, read only
bills_chamber_session, with no visit to the bills table. The members' vote grid (/reps) finds the
sessions of their casts from votes_session_of, with no visit to the votes table. core.bills is
vacuumed often enough that those index-only scans skip the table.
"""

from sqlfile import run_sql_file

revision = "k440_web_reads"
down_revision = "k437_workspace_speed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
