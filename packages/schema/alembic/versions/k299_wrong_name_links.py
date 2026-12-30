"""Undo the sponsor and cast links the old initial rule made wrongly (K-299, decision 0374).

Revision ID: k299_wrong_name_links
Revises: k294_bill_events_run
Create Date: 2026-11-30

The rows go back to no person. The catch-up relink then links each to the right member where the
new matcher finds one. No event is written.
"""

from sqlfile import run_sql_file

revision = "k299_wrong_name_links"
down_revision = "k294_bill_events_run"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
