"""The Kentucky Legislative Record fast adapter (K-125, decision 0238).

Revision ID: k125_ky_lrc
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

The `ky-lrc` adapter gets its 15-minute freshness target, in session only.
"""

from sqlfile import run_sql_file

revision = "k125_ky_lrc"
down_revision = "k124_ms_fast_target"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
