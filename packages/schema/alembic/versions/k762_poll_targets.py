"""Sub-minute freshness targets for the first batch of pollers (K-762, decision 0726).

Revision ID: k762_poll_targets
Revises: k756_link_ancestors
Create Date: 2026-12-10

The House and Senate floor runners, the House schedule and committee runner, and New Jersey's
bill runner stay up in poll mode instead of starting from cron. The 15-second probes give the
speed; the target is only the health check's staleness bound, so each is 15 minutes, three
times the 5-minute safety sweep (as decision 0366 did for Idaho). `in_session_only` stays as it
was: out of session these sources still run at their idle pace (decision 0461).
"""

from sqlfile import run_sql_file

revision = "k762_poll_targets"
down_revision = "k756_link_ancestors"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
