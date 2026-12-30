"""The Pennsylvania fast adapter's freshness targets (K-108, decision 0225).

Revision ID: k108_pa_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`pa-palegis` reads the hourly Bill History XML (1 hour) and `pa-palegis-votes` reads the House
and Senate votes feeds and the House Daily Session Update (5 minutes), in session only.
"""

from sqlfile import run_sql_file

revision = "k108_pa_fast"
down_revision = "k107_ny_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
