"""The Michigan fast adapter's freshness target (K-111, decision 0161).

Revision ID: k111_mi_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `mi-legislature` adapter (billupdate.xml and LITWebServices) gets its 5-minute in-session
freshness target, so the health page knows it before the adapter's first run.
"""

from sqlfile import run_sql_file

revision = "k111_mi_fast"
down_revision = "k110_tx_tlo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
