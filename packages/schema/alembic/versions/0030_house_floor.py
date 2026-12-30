"""The House Clerk floor summary and faster roll calls (K-106, decision 0153).

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-26

core.early_actions takes the House's kinds of floor vote ('concur', 'recommit'), the
`us-house-floor` adapter gets its 2-minute freshness target, and the House and Senate roll call
runner (`us-votes`) moves from 60 to 15 minutes.
"""

from sqlfile import run_sql_file

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
