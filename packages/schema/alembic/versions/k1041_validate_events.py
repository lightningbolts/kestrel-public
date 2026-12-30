"""Check the stored rows against K-1041's constraints, and index the registration links (K-1041).

Revision ID: k1041_validate_events
Revises: k1041_lobbying_events
Create Date: 2026-12-24

Its own revision, so its own transaction (`transaction_per_migration`): PostgreSQL keeps an
exclusive lock until the transaction ends, so validating beside the constraint's replacement would
have stopped every adapter's events for as long as the scan took (decision 0911).
"""

from sqlfile import run_sql_file

revision = "k1041_validate_events"
down_revision = "k1041_lobbying_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
