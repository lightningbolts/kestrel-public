"""Precomputed word diffs between two versions of a bill (K-12, spec section 6).

Revision ID: k12_version_diffs
Revises: 0002
Create Date: 2026-11-20

The worker computes each diff when a version's text arrives, so the bill page reads a stored
diff and never computes one in a web request (AGENTS.md rules 24 and 25).
"""

from sqlfile import run_sql_file

revision = "k12_version_diffs"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
