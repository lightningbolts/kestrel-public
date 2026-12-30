"""District population: the Census Bureau's Vintage 2025 estimate (K-77).

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-24

core.districts gains the population estimate it displays, its reference date, and the
ingest.raw_objects row of the county estimates file it was scaled to. population stays the 2020
Census count, the baseline. docs/decisions/0084-census-population.md
"""

from sqlfile import run_sql_file

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
