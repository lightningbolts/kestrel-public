"""Current state law, Washington first: the RCW tree and the bills that change each section
(K-168, decision 0599).

Revision ID: k168_rcw_statutes
Revises: k169_order_type
Create Date: 2026-12-05

core.statutes was empty: it gains the history and notes the Code Reviser prints with each
section, and the raw object and run that wrote each row. core.statute_nodes holds the title,
chapter, and section tree a reader walks, and core.statute_bill_links the bill sections that
amend, repeal, add to, or recodify each statute. The normalizer is the only writer of all three.
"""

from sqlfile import run_sql_file

revision = "k168_rcw_statutes"
down_revision = "k169_order_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
