"""Precomputed public dashboards and district maps (K-11, spec section 7).

Revision ID: k11_public_dashboards
Revises: k12_version_diffs
Create Date: 2026-11-20

Spec section 7 puts the dashboard tables in `ml`, so the dashboard job (kestrel_ml.dashboards)
writes them as kestrel_ml, the only writer of `ml` (AGENTS.md rule 2). Pages read them and run
no heavy query when they open (rule 25). docs/decisions/0016-k11-public-dashboards.md
"""

from sqlfile import run_sql_file

revision = "k11_public_dashboards"
down_revision = "k15_votes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
