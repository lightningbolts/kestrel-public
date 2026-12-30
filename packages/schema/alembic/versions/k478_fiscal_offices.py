"""Fiscal offices whose notes the Connecticut, Illinois, Michigan, and Ohio adapters name (K-478,
decision 0530).

Revision ID: k478_fiscal_offices
Revises: k475_dashboard_weeks
Create Date: 2026-12-04

Five more fiscal offices whose notes Kestrel links to but does not parse: Connecticut's Office of
Fiscal Analysis, the Illinois state agencies that file notes under the Fiscal Note Act, Michigan's
House and Senate Fiscal Agencies, and Ohio's Legislative Service Commission.
"""

from sqlfile import run_sql_file

revision = "k478_fiscal_offices"
down_revision = "k475_dashboard_weeks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
