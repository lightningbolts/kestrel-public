"""The Georgia fast adapter's freshness target (K-115 via K-232, decision 0309).

Revision ID: k232_ga_legis_freshness
Revises: k224_fiscal_sources
Create Date: 2026-11-28

The `ga-legis` runner polls the legislature's site API at every cron start in session.
"""

from sqlfile import run_sql_file

revision = "k232_ga_legis_freshness"
down_revision = "k224_fiscal_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
