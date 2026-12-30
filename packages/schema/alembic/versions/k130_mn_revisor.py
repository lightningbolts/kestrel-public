"""The Minnesota bill action runner's freshness target (K-130, decision 0239).

Revision ID: k130_mn_revisor
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `mn-revisor` runner reads the House and Senate journals and re-reads the bills they name
from the Revisor's Bill Status API. Its target is 1 hour after the journal, in session.
"""

from sqlfile import run_sql_file

revision = "k130_mn_revisor"
down_revision = "k129_wi_legis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
