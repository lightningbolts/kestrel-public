"""Add core.statute_nodes.child_count: each node's live children, stored at load (K-709).

Revision ID: k709_statute_child_counts
Revises: k694_code_bills
Create Date: 2026-12-09

The law pages counted every listed node's children with one subquery per row on each page open:
3.3 s cold for Kentucky's 540 chapters, and past the web role's 2 s limit for California and
Texas. The statute loader now stores the count, and the pages read it (rule 25, decision 0690).
"""

from sqlfile import run_sql_file

revision = "k709_statute_child_counts"
down_revision = "k694_code_bills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
