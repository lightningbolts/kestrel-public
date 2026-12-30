"""Voting seats apart from delegates (K-174, decision 0263).

Revision ID: k174_voting_seats
Revises: k116_va_lis
Create Date: 2026-11-27

`core.person_roles.voting` marks a seat without a floor vote: the U.S. House's five delegates
and the resident commissioner, and the Maine House's tribal representatives. Seat charts and
the makeup panel count voting members against `core.chambers.seats` and show these apart.
The makeup panel gains a `delegates` measure for that count.
"""

from sqlfile import run_sql_file

revision = "k174_voting_seats"
down_revision = "k116_va_lis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
