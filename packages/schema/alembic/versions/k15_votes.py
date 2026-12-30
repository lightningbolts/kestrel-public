"""K-15 votes and chamber views: person source ids, the cast's member id, and the derived-value
views of spec section 15 (decision 0012).

Revision ID: k15_votes
Revises: 0002
Create Date: 2026-11-20
"""

from sqlfile import run_sql_file

revision = "k15_votes"
down_revision = "k12_version_diffs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
