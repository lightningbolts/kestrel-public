"""An index on a version's URL, to reuse its text (K-289, decision 0367).

Revision ID: k289_version_url_index
Revises: k256_role_start_known
Create Date: 2026-11-29

A text fetch looks for another version with text read from the same URL before it fetches.
"""

from sqlfile import run_sql_file

revision = "k289_version_url_index"
down_revision = "k256_role_start_known"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
