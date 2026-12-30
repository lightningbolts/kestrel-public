"""The Iowa fast adapter's freshness target (K-131, decision 0162).

Revision ID: k131_ia_legis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ia-legis` reads Session Daily every 5 minutes in session, then each bill it names; roll calls
follow from the next journals. The health page holds it to 5 minutes while Iowa is in session.
"""

from sqlfile import run_sql_file

revision = "k131_ia_legis"
down_revision = "k130_mn_revisor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
