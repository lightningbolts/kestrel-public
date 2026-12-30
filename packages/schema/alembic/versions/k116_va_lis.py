"""The Virginia LIS fast adapter's freshness target (K-116, decision 0233).

Revision ID: k116_va_lis
Revises: k165_jobs_dead_dedupe
Create Date: 2026-11-26

The `va-lis` adapter listens on the LIS hub and reads each bill it names within a minute, so its
target is 5 minutes in session.
"""

from sqlfile import run_sql_file

revision = "k116_va_lis"
down_revision = "k165_jobs_dead_dedupe"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
