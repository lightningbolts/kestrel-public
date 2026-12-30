"""The New Hampshire fast adapter's freshness target (K-138, decision 0189).

Revision ID: k138_nh_gencourt
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`nh-gencourt` reads the General Court's dynamic data dump every few minutes in session, so the
health page holds it to 5 minutes while a session is current.
"""

from sqlfile import run_sql_file

revision = "k138_nh_gencourt"
down_revision = "k137_wy_wyoleg"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
