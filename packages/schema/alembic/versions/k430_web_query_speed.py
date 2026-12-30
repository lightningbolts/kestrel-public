"""Indexes for the web app's slowest reads (K-430, decision 0500).

Revision ID: k430_web_query_speed
Revises: k424_text_search_speed
Create Date: 2026-12-03

A source line's newest run by adapter and legislature, a day's bill actions, and a window of
hearings, each read from an index instead of a walk of every run, bill, or hearing.
"""

from sqlfile import run_sql_file

revision = "k430_web_query_speed"
down_revision = "k424_text_search_speed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
