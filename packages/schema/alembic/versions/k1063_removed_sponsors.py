"""Index a person's withdrawn sponsorships (K-1063).

Revision ID: k1063_removed_sponsors
Revises: k1050_link_reads
Create Date: 2026-12-24

The exact count of what is new from followed legislators starts from those legislators instead of
from every event (decision 0927). Current sponsorships have a person index; withdrawn ones, which
the count and the feed also show, did not, so finding them read the whole table.
"""

from sqlfile import run_sql_file

revision = "k1063_removed_sponsors"
down_revision = "k1050_link_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
