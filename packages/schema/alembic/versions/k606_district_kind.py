"""Mark New Hampshire House floterial districts (K-606, decision 0634).

Revision ID: k606_district_kind
Revises: k594_law_counts
Create Date: 2026-12-06

A floterial district overlaps several base districts and elects its own members. It has no
Census GEOID and takes no census blocks, and the address lookup and the maps treat it apart from
a base district (decision 0634).
"""

from sqlfile import run_sql_file

revision = "k606_district_kind"
down_revision = "k594_law_counts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
