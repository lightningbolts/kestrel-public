"""The Oregon fast adapter's freshness target (K-119, decision 0235).

Revision ID: k119_or_olis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`or-olis` reads the Oregon Legislature's OData change lists every 2 minutes, so its target is
5 minutes in session. Open States keeps its own 6-hour row for Oregon as the backstop.
"""

from sqlfile import run_sql_file

revision = "k119_or_olis"
down_revision = "k118_md_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
