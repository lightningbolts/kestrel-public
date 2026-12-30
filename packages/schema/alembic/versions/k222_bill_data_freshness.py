"""Bill data freshness per jurisdiction (K-222, decision 0303).

Revision ID: k222_bill_data_freshness
Revises: k205_home_national
Create Date: 2026-11-28

Each jurisdiction gets a `bill-data` freshness target of 2 days that applies in and out of
session: the health check counts the newest fetch by any of its bill sources.
"""

from sqlfile import run_sql_file

revision = "k222_bill_data_freshness"
down_revision = "k205_home_national"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
