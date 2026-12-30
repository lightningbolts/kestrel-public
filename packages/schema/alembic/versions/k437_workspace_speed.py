"""Read the followed legislators' feed from the newest events (K-437, decision 0495).

Revision ID: k437_workspace_speed
Revises: k430_web_query_speed
Create Date: 2026-12-03

A partial btree on core.bill_events (detected_at) holding only the three event types the
Followed legislators feed shows, so the feed and its new count walk the newest events instead of
every cast and sponsorship the followed people ever had. kestrel_web gets jit = off: a web read
is short, and the new count's estimate crossed jit_above_cost, where compiling took 0.8 s.
"""

from sqlfile import run_sql_file

revision = "k437_workspace_speed"
down_revision = "k430_web_query_speed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
