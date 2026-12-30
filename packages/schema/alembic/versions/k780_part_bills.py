"""Add core.statute_part_bills: a large structural part's bills, for its page (K-780).

Revision ID: k780_part_bills
Revises: k762_poll_targets
Create Date: 2026-12-11

A structural part's page counted and listed its bills from every link under it at request time:
Cal. Gov. Code read 108,696 links in 1.24 s and passed the web role's 2 s statement timeout under
load. The loader now writes one row per (part, bill) here for each part whose ancestors name at
least 5,000 links, and the page reads them (rule 25; decision 0736).
"""

from sqlfile import run_sql_file

revision = "k780_part_bills"
down_revision = "k762_poll_targets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
