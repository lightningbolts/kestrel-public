"""The Nebraska Legislature fast adapter's freshness target (K-148, decision 0261).

Revision ID: k148_ne_fast
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `ne-legislature` adapter reads the floor agenda's bills every few minutes in session, so an
action on an agenda bill is stored within 15 minutes.
"""

from sqlfile import run_sql_file

revision = "k148_ne_fast"
down_revision = "k146_ct_cga"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
