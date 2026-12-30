"""More filters and orders on the public bill list (K-49).

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-22

Indexes for the new orders (earliest action, oldest introduced, title A to Z and Z to A), for
every legislature, for one, and for one session; a GIN index for the bill type filter; and the
search vector now covers the bill's subjects. docs/decisions/0059-more-bill-filters.md
"""

from sqlfile import run_sql_file

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
