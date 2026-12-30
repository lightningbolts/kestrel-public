"""The Delaware fast adapter's freshness target (K-143, decision 0149 section 1).

Revision ID: k143_de_legis
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

`de-legis` reads the General Assembly's own stage feeds and Daily Records every 5 minutes in
session, so its target is 5 minutes, in session only.
"""

from sqlfile import run_sql_file

revision = "k143_de_legis"
down_revision = "k142_sd_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
