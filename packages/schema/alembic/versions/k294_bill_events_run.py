"""Index core.bill_events by run (K-294, decision 0373).

Revision ID: k294_bill_events_run
Revises: k291_hostless_claim_kind
Create Date: 2026-11-29

The hourly dashboard and voting-record jobs recount a legislature after a live run only when that
run recorded an event, which they find by the event's run.
"""

from sqlfile import run_sql_file

revision = "k294_bill_events_run"
down_revision = "k291_hostless_claim_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
