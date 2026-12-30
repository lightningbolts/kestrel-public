"""Washington PDC lobbying (K-245, decision 0329).

Revision ID: k245_pdc_lobbying
Revises: k252_schema_revision
Create Date: 2026-11-28

The L-2 monthly reports go into core.lobby_reports, one row per report and funding source, with
change detection and the bill numbers and subjects lobbied. Two new tables hold the lobbyist
employment registrations (L-1) and the employers' annual L-3 totals.
"""

from sqlfile import run_sql_file

revision = "k245_pdc_lobbying"
down_revision = "k252_schema_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
