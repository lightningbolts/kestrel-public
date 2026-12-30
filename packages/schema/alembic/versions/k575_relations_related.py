"""Index bill relations by the related bill (K-575, decision 0611).

Revision ID: k575_relations_related
Revises: k570_gov_orders
Create Date: 2026-12-06

The bill connections graph (K-576) reads a bill's relations in both directions, and K-575 adds
prior_session rows, so a lookup by related_bill_id needs its own index (rule 25: no heavy query
when a page opens).
"""

from sqlfile import run_sql_file

revision = "k575_relations_related"
down_revision = "k570_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
