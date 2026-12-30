"""After enactment: effective dates, expirations, and partial vetoes (K-68, decision 0256).

Revision ID: k68_after_enactment
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

Three core tables the normalizer fills from Washington session laws (core.enactments,
core.enactment_dates, core.vetoed_sections), and two event types for the date alerts:
law.effective and law.expires.
"""

from sqlfile import run_sql_file

revision = "k68_after_enactment"
down_revision = "k156_vt_milestones"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
