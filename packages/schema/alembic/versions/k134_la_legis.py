"""The Louisiana fast adapter's freshness target (K-134, decision 0191).

Revision ID: k134_la_legis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`la-legis` reads every Louisiana bill page in a rotation that takes under an hour, so its target
is 1 hour in session. Open States keeps running for Louisiana as the backstop.
"""

from sqlfile import run_sql_file

revision = "k134_la_legis"
down_revision = "k133_sc_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
