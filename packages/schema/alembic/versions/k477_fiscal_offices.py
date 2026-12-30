"""Fiscal offices whose notes the NC, SC, VA and WI sources name (K-477, decision 0529).

Revision ID: k477_fiscal_offices
Revises: k478_fiscal_offices
Create Date: 2026-12-04

Four more fiscal offices whose notes Kestrel links to but does not parse: North Carolina's Fiscal
Research Division and Virginia's Department of Planning and Budget (named in payloads the bill
adapters already read), Wisconsin's fiscal estimates as the Legislative Reference Bureau lists
them (named on the bill page), and South Carolina's Revenue and Fiscal Affairs Office (each
bill's fiscal impact statement listing).
"""

from sqlfile import run_sql_file

revision = "k477_fiscal_offices"
down_revision = "k478_fiscal_offices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
