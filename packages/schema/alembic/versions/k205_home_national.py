"""The home page's national lists as one precomputed row (K-205).

Revision ID: k205_home_national
Revises: k188_cold_loads
Create Date: 2026-11-28

The week of bill actions, the newest floor roll calls, and the count of every floor roll call
across legislatures, which the home page read live, written each hour by kestrel_ml.dashboards
into ml.dashboard_home (decision 0289).
"""

from sqlfile import run_sql_file

revision = "k205_home_national"
down_revision = "k188_cold_loads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
