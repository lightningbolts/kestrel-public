"""The fiscal roll-up for a session (K-66, decision 0248).

Revision ID: k66_fiscal_rollups
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

One new core table, core.fiscal_rollups: a session's fiscal note cost by biennium, fund, and
agency, with the bills whose notes did not parse on their own line, precomputed by
kestrel_ingest.fiscal.rollup after each fiscal note read so a page only reads it (rule 25).
"""

from sqlfile import run_sql_file

revision = "k66_fiscal_rollups"
down_revision = "k103_bill_identifier_stats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
