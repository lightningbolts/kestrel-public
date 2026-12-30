"""Store floor sponsors as their own sponsor kind (K-364, decision 0434).

Revision ID: k364_floor_sponsor_kind
Revises: k326_votes_list_idx
Create Date: 2026-12-01

core.bill_sponsors.kind gains 'floor': the member who carries a bill on a chamber's floor (Idaho's
"Floor Sponsor" line, Utah's floorSponsor). Utah's stored floor sponsors, written as cosponsors
until now, are re-kinded in place, so the adapter's next read finds them and writes no event.
"""

from sqlfile import run_sql_file

revision = "k364_floor_sponsor_kind"
down_revision = "k326_votes_list_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
