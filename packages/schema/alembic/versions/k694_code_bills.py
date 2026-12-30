"""Add core.statute_code_bills: every bill that changes a code, for its page (K-694).

Revision ID: k694_code_bills
Revises: k652_statute_codes
Create Date: 2026-12-09

A code's page counted and listed its bills from every link at request time, which passed the
2 s statement timeout on the largest codes. The loader now writes one row per bill here with the
activity rollup, and the page reads it (rule 25).
"""

from sqlfile import run_sql_file

revision = "k694_code_bills"
down_revision = "k652_statute_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
