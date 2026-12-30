"""Each legislature's bills and actions by week for the dashboards map's time slider (K-475,
decision 0527).

Revision ID: k475_dashboard_weeks
Revises: k468_fiscal_offices
Create Date: 2026-12-04

The dashboard job writes, for each legislature and bill-type group, the bills introduced, the bills
enacted, and the bills acted on in each of the last 104 weeks, with the number of actions. The map
ships the counts to the browser once and adds up any From and To range there, so moving the slider
runs no query (AGENTS.md rule 25); a range's bill list reads the same rows.
"""

from sqlfile import run_sql_file

revision = "k475_dashboard_weeks"
down_revision = "k468_fiscal_offices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
