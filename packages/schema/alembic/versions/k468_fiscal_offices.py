"""Fiscal offices whose notes ten more bill adapters name (K-468, decision 0521).

Revision ID: k468_fiscal_offices
Revises: k464_fiscal_link_sources
Create Date: 2026-12-04

Ten more fiscal offices whose notes Kestrel links to but does not parse, each named in a payload
its state's bill adapter already reads: Pennsylvania's Appropriations Committees, Iowa's
Legislative Services Agency, Louisiana's and Nebraska's Legislative Fiscal Offices, Kentucky's
Legislative Research Commission, Kansas's Division of the Budget, Delaware's Controller General,
Idaho's Statements of Purpose, New Mexico's Legislative Finance Committee, and Missouri's
Oversight Division.
"""

from sqlfile import run_sql_file

revision = "k468_fiscal_offices"
down_revision = "k464_fiscal_link_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
