"""Two bill event types for lobbying and committee sign-ins (K-1041).

Revision ID: k1041_lobbying_events
Revises: k1069_order_law_events
Create Date: 2026-12-24

`lobbying.reported`: an organization's federal registration or report, or Washington L-2 report,
names a bill for the first time in its session. `testimony.added`: organizations signed in on a bill
at a hearing, or their positions changed (Arizona and Texas). Both go through core.record_event()
(rule 26), at most one per bill or hearing item per day of detection (decision 0911).
`core.lobby_bill_links.via` gains 'registration': a federal registration that names a bill, kept
apart from the reports the money totals are made of.

The stored rows are checked by the next revision, k1041_validate_events, so this one's exclusive
locks end at once.
"""

from sqlfile import run_sql_file

revision = "k1041_lobbying_events"
down_revision = "k1069_order_law_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
