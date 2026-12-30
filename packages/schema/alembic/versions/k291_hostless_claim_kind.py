"""The no-host claim index leads with the job kind (K-291, decision 0370).

Revision ID: k291_hostless_claim_kind
Revises: k289_version_url_index
Create Date: 2026-11-29

A text claim checks for a due job with no host of a higher priority among its own kinds. The old
index had no kind, so the check read every pending job with no host.
"""

from sqlfile import run_sql_file

revision = "k291_hostless_claim_kind"
down_revision = "k289_version_url_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
