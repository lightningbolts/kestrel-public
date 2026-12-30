"""Dashboard figures for each bill type (K-453, decision 0509).

Revision ID: k453_bill_type_figures
Revises: k450_hearings_committee
Create Date: 2026-12-04

The dashboard job writes every bill figure again for each bill-type group (Bills, Resolutions,
and each kind of resolution a legislature has), so a dashboard or map filtered by bill type reads
precomputed rows (AGENTS.md rule 25). The "All" figures stay in ml.dashboard_figures with their
ids; the other groups go to ml.dashboard_type_figures, and each district's to
ml.district_shapes.type_figures.
"""

from sqlfile import run_sql_file

revision = "k453_bill_type_figures"
down_revision = "k450_hearings_committee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
