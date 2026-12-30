"""District population from the 2020 Census (K-77).

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-23

core.districts.population gains its source: the ingest.raw_objects row of the Census summary
file it came from. docs/decisions/0084-census-population.md
"""

from sqlfile import run_sql_file

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
