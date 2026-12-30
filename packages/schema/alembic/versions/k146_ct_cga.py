"""The Connecticut fast adapter's freshness target (K-146, decision 0259).

Revision ID: k146_ct_cga
Revises: k103_bill_identifier_stats
Create Date: 2026-11-27

The `ct-cga` adapter reads the General Assembly's hourly FTP files, so its target is 1 hour in
session (decision 0151).
"""

from sqlfile import run_sql_file

revision = "k146_ct_cga"
down_revision = "k145_hi_capitol"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
