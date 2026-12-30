"""Index the live versions with no text (K-312, decision 0385).

Revision ID: k312_no_text_versions
Revises: k147_nm_fast
Create Date: 2026-11-30

The bulk text jobs and the text backlog read the versions with no text of a state or of the
current sessions. With no index that holds only those, each read visited every version.
"""

from sqlfile import run_sql_file

revision = "k312_no_text_versions"
down_revision = "k147_nm_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
